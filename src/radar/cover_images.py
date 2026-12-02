"""Card images: one picture per opportunity space, taken from its own evidence.

The Cards view (2026-12-02) shows each space as an article preview, and an
article preview without a picture reads as a placeholder. The picture is not
generated and not stock: it is the `og:image` that one of the space's own
signal pages publishes, chosen by a person from the ones on offer. That keeps
the picture tied to the evidence — "this is what the source looked like" — and
keeps a model out of it.

Three things here are defensive rather than functional, and they are the reason
this is a module and not twenty lines in the API:

* **Every outbound request is to a public address.** The page URLs come from
  ingestion and the image URLs come from those pages' HTML, so both are
  attacker-influenced. Each hop — redirects included, which is why redirects are
  followed by hand — is resolved and refused if it lands on a private, loopback,
  link-local or reserved address (on App Service, 169.254.169.254 is the
  metadata endpoint).
* **Images are re-encoded before they are served.** The browser gets a JPEG this
  module wrote, never the publisher's bytes, so an SVG with a script in it or a
  polyglot file cannot be served from the radar's own origin.
* **Generic pictures are filtered.** Job boards and grant portals put the same
  logo on every page; a picker full of identical logos is worse than none.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import io
import ipaddress
import logging
import os
import re
import socket
import tempfile
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import requests

from .db import Database, unjs

log = logging.getLogger(__name__)

#: Hosts that never yield a usable picture from a plain GET: a consent wall
#: (Google News), a JavaScript shell (TED, Espacenet) or an API answering JSON.
#: Asking them costs a request per signal and returns nothing.
SKIP_HOSTS = frozenset({
    "news.google.com", "ted.europa.eu", "worldwide.espacenet.com",
    "openalex.org", "api.openalex.org", "www.bing.com", "bing.com",
})

#: File-name words that mark a site-wide picture rather than this page's.
_GENERIC_WORDS = re.compile(
    r"(logo|favicon|default|placeholder|fb[_-]?share|share[_-]?image|social[_-]?share|"
    r"og[_-]?default|site[_-]?image|blank|spacer|avatar)", re.I)

PAGE_TIMEOUT = 8
MAX_REDIRECTS = 4
MAX_HTML_BYTES = 600_000          # og tags live in <head>; the rest is not needed
MAX_IMAGE_BYTES = 8_000_000
MAX_WORKERS = 8
OUTPUT_WIDTH = 960                 # twice the widest the card draws it
MIN_SOURCE_WIDTH = 200             # smaller than this is an icon, not a picture

_IMAGE_MAGIC = (
    (b"\xff\xd8\xff", "jpeg"), (b"\x89PNG\r\n\x1a\n", "png"), (b"GIF87a", "gif"),
    (b"GIF89a", "gif"),
)


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


# -- safe fetching --------------------------------------------------------------

def _public_host(host: str) -> bool:
    """True when every address the host resolves to is publicly routable."""
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError, OSError):
        return False
    if not infos:
        return False
    for info in infos:
        try:
            address = ipaddress.ip_address(str(info[4][0]).split("%", 1)[0])
        except ValueError:
            return False
        mapped = getattr(address, "ipv4_mapped", None)
        if not (mapped or address).is_global:
            return False
    return True


def _allowed_url(url: str) -> bool:
    parts = urlparse(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    try:
        port = parts.port
    except ValueError:
        return False
    if port not in (None, 80, 443):
        return False
    return _public_host(parts.hostname)


def _fetch(session: requests.Session, url: str, *, accept: str, max_bytes: int,
           truncate: bool) -> tuple[str, bytes, str] | None:
    """GET a URL, following redirects by hand so every hop is checked.

    Returns (final url, body, content type), or None. With `truncate` the body
    is cut at `max_bytes` (HTML: only the head matters); without it a larger
    body is refused (images: a cut image is a broken one).
    """
    for _ in range(MAX_REDIRECTS + 1):
        if not _allowed_url(url):
            return None
        try:
            response = session.get(url, timeout=PAGE_TIMEOUT, allow_redirects=False,
                                   stream=True, headers={"Accept": accept})
        except requests.RequestException as exc:
            log.debug("Image fetch failed for %s: %s", url, exc)
            return None
        try:
            if response.status_code in (301, 302, 303, 307, 308):
                location = response.headers.get("location")
                if not location:
                    return None
                url = urljoin(url, location)
                continue
            if response.status_code != 200:
                return None
            body = bytearray()
            for chunk in response.iter_content(65_536):
                body += chunk
                if len(body) > max_bytes:
                    if not truncate:
                        return None
                    del body[max_bytes:]
                    break
            return url, bytes(body), response.headers.get("content-type", "")
        except requests.RequestException:
            return None
        finally:
            response.close()
    return None


# -- page parsing ---------------------------------------------------------------

class _HeadImages(HTMLParser):
    """Collect the picture a page declares for itself, in order of authority."""

    KEYS = ("og:image:secure_url", "og:image", "og:image:url", "twitter:image",
            "twitter:image:src")

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found: dict[str, str] = {}
        self.done = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.done:
            return
        if tag == "body":
            self.done = True
            return
        a = {k.lower(): (v or "").strip() for k, v in attrs}
        if tag == "meta":
            key = (a.get("property") or a.get("name") or "").lower()
            if key in self.KEYS and a.get("content"):
                self.found.setdefault(key, a["content"])
        elif tag == "link" and "image_src" in a.get("rel", "").lower() and a.get("href"):
            self.found.setdefault("image_src", a["href"])

    def handle_endtag(self, tag: str) -> None:
        if tag == "head":
            self.done = True


def page_image(html: str, base_url: str) -> str | None:
    """The absolute URL of the picture a page declares, or None."""
    parser = _HeadImages()
    try:
        parser.feed(html)
    except Exception:  # noqa: BLE001 — malformed HTML is normal; keep what was found
        pass
    for key in (*_HeadImages.KEYS, "image_src"):
        value = parser.found.get(key)
        if not value or value.startswith("data:"):
            continue
        absolute = urljoin(base_url, value)
        if urlparse(absolute).scheme in ("http", "https") and not absolute.lower().split("?")[0].endswith(".svg"):
            return absolute
    return None


def looks_generic(image_url: str) -> bool:
    """A site-wide picture by its file name (logos, default share cards)."""
    path = urlparse(image_url).path.rsplit("/", 1)[-1]
    return bool(_GENERIC_WORDS.search(path))


# -- the service ----------------------------------------------------------------

class CoverImages:
    def __init__(self, db: Database, image_dir: Path, user_agent: str):
        self.db = db
        self.image_dir = Path(image_dir)
        self.user_agent = user_agent

    def _session(self) -> requests.Session:
        session = requests.Session()
        session.headers.update({"User-Agent": self.user_agent,
                                "Accept-Encoding": "gzip, deflate"})
        return session

    # -- scanning a space's sources -------------------------------------------

    def _scan_signal(self, signal_id: str, url: str | None) -> tuple[str, str | None, str | None, str]:
        host = (urlparse(url or "").hostname or "").lower()
        if not url or host in SKIP_HOSTS:
            return signal_id, None, None, "skipped"
        fetched = _fetch(self._session(), url, accept="text/html,application/xhtml+xml",
                         max_bytes=MAX_HTML_BYTES, truncate=True)
        if fetched is None:
            return signal_id, None, None, "error"
        final_url, body, content_type = fetched
        if "html" not in content_type.lower():
            return signal_id, final_url, None, "none"
        image = page_image(body.decode("utf-8", errors="replace"), final_url)
        return signal_id, final_url, image, ("ok" if image else "none")

    def candidates(self, topic_id: str) -> dict[str, Any]:
        """Every picture this space's evidence pages offer.

        Pages are asked once and the answer kept — including "nothing" — so the
        second time anyone opens the picker it is instant. A space has at most a
        few dozen signals, so all of them are scanned in one go.
        """
        rows = self.db.query(
            """SELECT s.id, s.url, s.title, s.publisher, s.tier, s.published_at,
                      si.status, si.image_url
                 FROM opportunity_signals os
                 JOIN signals s ON s.id = os.signal_id
            LEFT JOIN signal_images si ON si.signal_id = s.id
                WHERE os.opportunity_id = ?
             ORDER BY s.tier ASC, s.published_at DESC""",
            (topic_id,),
        )
        pending = [r for r in rows if r["status"] is None]
        if pending:
            with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
                results = list(pool.map(lambda r: self._scan_signal(r["id"], r["url"]), pending))
            now = _now()
            with self.db.cursor() as cur:
                cur.executemany(
                    """INSERT INTO signal_images (signal_id, page_url, image_url, status, fetched_at)
                       VALUES (?,?,?,?,?)
                       ON CONFLICT(signal_id) DO UPDATE SET page_url=excluded.page_url,
                           image_url=excluded.image_url, status=excluded.status,
                           fetched_at=excluded.fetched_at""",
                    [(sid, page, image, status, now) for sid, page, image, status in results],
                )
            found = {sid: (image, status) for sid, _page, image, status in results}
        else:
            found = {}

        offered: list[dict[str, Any]] = []
        for row in rows:
            image, status = found.get(row["id"], (row["image_url"], row["status"]))
            if status == "ok" and image:
                offered.append({"signal_id": row["id"], "image_url": image,
                                "title": row["title"], "publisher": row["publisher"],
                                "published_at": row["published_at"]})

        # A picture more than one page uses is the site's, not the article's.
        shared = self._shared_images([c["image_url"] for c in offered])
        seen: set[str] = set()
        usable = []
        for candidate in offered:
            url = candidate["image_url"]
            if url in seen or url in shared or looks_generic(url):
                continue
            seen.add(url)
            usable.append({k: v for k, v in candidate.items() if k != "image_url"}
                          | {"src": image_src(candidate["signal_id"])})
        chosen = self.chosen(topic_id)
        return {
            "topic_id": topic_id,
            "scanned": len(rows),
            "skipped": sum(1 for r in rows
                           if found.get(r["id"], (None, r["status"]))[1] == "skipped"),
            "candidates": usable,
            "chosen": chosen,
        }

    def _shared_images(self, urls: list[str]) -> set[str]:
        if not urls:
            return set()
        placeholders = ",".join("?" * len(urls))
        rows = self.db.query(
            f"""SELECT image_url FROM signal_images WHERE image_url IN ({placeholders})
                GROUP BY image_url HAVING COUNT(DISTINCT COALESCE(page_url, signal_id)) > 1""",
            tuple(urls),
        )
        return {r["image_url"] for r in rows}

    # -- the choice -------------------------------------------------------------

    def chosen(self, topic_id: str) -> dict[str, Any] | None:
        row = self.db.query_one(
            """SELECT ti.signal_id, ti.chosen_by, ti.chosen_at, ti.fit, ti.reason, s.publisher, s.title
                 FROM topic_images ti LEFT JOIN signals s ON s.id = ti.signal_id
                WHERE ti.opportunity_id = ?""", (topic_id,))
        return _chosen_payload(row) if row else None

    def choose(self, topic_id: str, signal_id: str, username: str, *,
               fit: str | None = None, reason: str | None = None) -> dict[str, Any]:
        """Record the picture for a space. Only one its own sources offered."""
        row = self.db.query_one(
            """SELECT si.image_url FROM signal_images si
                 JOIN opportunity_signals os ON os.signal_id = si.signal_id
                WHERE os.opportunity_id = ? AND si.signal_id = ? AND si.status = 'ok'""",
            (topic_id, signal_id),
        )
        if row is None or not row["image_url"]:
            raise LookupError(f"{signal_id} offers no picture for {topic_id}")
        # Fetch now rather than on first view: a picture that cannot be
        # downloaded should fail the person choosing it, not every reader.
        if self.image_file(row["image_url"]) is None:
            raise ValueError("That picture could not be downloaded or is not a usable image.")
        with self.db.cursor() as cur:
            cur.execute(
                """INSERT INTO topic_images (opportunity_id, signal_id, image_url, chosen_by, chosen_at,
                                           fit, reason)
                   VALUES (?,?,?,?,?,?,?)
                   ON CONFLICT(opportunity_id) DO UPDATE SET signal_id=excluded.signal_id,
                       image_url=excluded.image_url, chosen_by=excluded.chosen_by,
                       chosen_at=excluded.chosen_at, fit=excluded.fit, reason=excluded.reason""",
                (topic_id, signal_id, row["image_url"], username, _now(), fit, reason),
            )
        return self.chosen(topic_id) or {}

    def clear(self, topic_id: str) -> None:
        with self.db.cursor() as cur:
            cur.execute("DELETE FROM topic_images WHERE opportunity_id = ?", (topic_id,))

    # -- bytes ----------------------------------------------------------------

    def image_url_for_signal(self, signal_id: str) -> str | None:
        row = self.db.query_one(
            "SELECT image_url FROM signal_images WHERE signal_id = ? AND status = 'ok'", (signal_id,))
        if row and row["image_url"]:
            return row["image_url"]
        row = self.db.query_one(
            "SELECT image_url FROM topic_images WHERE signal_id = ? LIMIT 1", (signal_id,))
        return row["image_url"] if row else None

    def image_file(self, image_url: str) -> Path | None:
        """The re-encoded JPEG for a picture URL, downloading it on first use."""
        name = hashlib.sha256(image_url.encode("utf-8")).hexdigest()[:40] + ".jpg"
        path = self.image_dir / name
        if path.exists():
            return path
        fetched = _fetch(self._session(), image_url, accept="image/avif,image/webp,image/*;q=0.8",
                         max_bytes=MAX_IMAGE_BYTES, truncate=False)
        if fetched is None:
            return None
        encoded = reencode(fetched[1])
        if encoded is None:
            return None
        self.image_dir.mkdir(parents=True, exist_ok=True)
        # Written beside the target and renamed, so a reader never sees half a file.
        fd, tmp = tempfile.mkstemp(dir=self.image_dir, suffix=".part")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(encoded)
            os.replace(tmp, path)
        except OSError:
            Path(tmp).unlink(missing_ok=True)
            raise
        return path


def reencode(data: bytes) -> bytes | None:
    """The picture as a fresh JPEG at card resolution, or None if it is not one.

    Without Pillow only plain JPEG/PNG/GIF bytes pass through unchanged; with it
    (it ships with reportlab) every format Pillow reads is accepted and nothing
    of the original file survives except the pixels.
    """
    try:
        from PIL import Image
    except ImportError:  # pragma: no cover — reportlab depends on Pillow
        return data if any(data.startswith(m) for m, _ in _IMAGE_MAGIC) else None
    try:
        Image.MAX_IMAGE_PIXELS = 40_000_000
        with Image.open(io.BytesIO(data)) as image:
            if image.format not in ("JPEG", "PNG", "GIF", "WEBP", "AVIF", "BMP"):
                return None
            image.seek(0)
            if image.width < MIN_SOURCE_WIDTH or image.height < MIN_SOURCE_WIDTH // 2:
                return None
            image = image.convert("RGBA") if image.mode in ("P", "LA", "RGBA") else image.convert("RGB")
            if image.mode == "RGBA":
                flat = Image.new("RGB", image.size, (255, 255, 255))
                flat.paste(image, mask=image.split()[-1])
                image = flat
            if image.width > OUTPUT_WIDTH:
                image = image.resize((OUTPUT_WIDTH, round(image.height * OUTPUT_WIDTH / image.width)),
                                     Image.LANCZOS)
            out = io.BytesIO()
            image.save(out, "JPEG", quality=82, optimize=True, progressive=True)
            return out.getvalue()
    except Exception:  # noqa: BLE001 — anything Pillow cannot read is not a picture
        return None


def image_src(signal_id: str) -> str:
    return f"/api/signal-images/{signal_id}"


def _chosen_payload(row) -> dict[str, Any]:
    return {"signal_id": row["signal_id"], "src": image_src(row["signal_id"]),
            "publisher": row["publisher"], "title": row["title"],
            "chosen_by": row["chosen_by"], "chosen_at": row["chosen_at"],
            "reason": row["reason"]}


# -- the card text ----------------------------------------------------------------

STORY_SECTION = "who_buys_and_why"
_STORY_PREFIX = re.compile(r"^\s*fictional example\s*[:.\-–—]\s*", re.I)
_SIGNAL_REF = re.compile(r"\s*\[?\(?SIG-[0-9A-Fa-f]{6,}\)?\]?")
_WORDS_PER_MINUTE = 220


def _clean(text: str) -> str:
    return re.sub(r"\s{2,}", " ", _SIGNAL_REF.sub("", text or "")).strip()


def cards(db: Database) -> dict[str, dict[str, Any]]:
    """What a card shows beyond the list row: the summary, the story, the picture.

    Served separately from /api/view so the radar and the list — which show
    none of it — do not carry a paragraph and a story per space on every
    filter change.
    """
    out: dict[str, dict[str, Any]] = {}
    for row in db.query("SELECT opportunity_id, sections FROM topic_descriptions"):
        sections = unjs(row["sections"], {}) or {}
        texts = {k: v.get("text", "") for k, v in sections.items()
                 if isinstance(v, dict) and isinstance(v.get("text"), str)}
        words = sum(len(t.split()) for t in texts.values())
        # "Fictional example: a global snack group…" — the label goes (the card
        # labels the story itself) and the sentence it leaves gets its capital.
        story = _STORY_PREFIX.sub("", _clean(texts.get(STORY_SECTION, "")))
        story = story[:1].upper() + story[1:]
        out[row["opportunity_id"]] = {
            "summary": _clean(texts.get("summary", "")) or None,
            "story": story or None,
            "reading_minutes": max(1, round(words / _WORDS_PER_MINUTE)) if words else None,
            "image": None,
        }
    for row in db.query(
        """SELECT ti.opportunity_id, ti.signal_id, ti.chosen_by, ti.chosen_at, ti.fit, ti.reason,
                  s.publisher, s.title
             FROM topic_images ti LEFT JOIN signals s ON s.id = ti.signal_id"""
    ):
        entry = out.setdefault(row["opportunity_id"], {"summary": None, "story": None,
                                                       "reading_minutes": None})
        entry["image"] = _chosen_payload(row)
    return out


# -- the automatic choice (`radar images auto`) -------------------------------------

#: Pictures shown to the judge per space. Ordered by source tier and recency,
#: so the first few are the most authoritative; more costs tokens and rarely
#: changes the answer.
MAX_JUDGED = 6
JUDGE_WIDTH = 512
AUTO = "auto"

JUDGE_SYSTEM = """You pick the picture for a card that previews ONE business opportunity for
Orange Business sales and strategy staff. The card is a small article preview: the picture
is drawn about 190 by 140 pixels in the top-right corner, beside the title. Its job is to make
a reader want to open the opportunity, and to look professional in front of a customer.

You are shown numbered candidate pictures in order (picture 1 is the first image, and so on).
Each comes from one of the opportunity's own evidence pages. Judge each one for FIT:

- "good": a clear photograph or clean illustration of the setting, the work, the equipment
  or the technology this opportunity is about, recognisable at thumbnail size, professional.
- "acceptable": clean and loosely related, but generic or about a neighbouring subject.
- "poor": anything else.

Always "poor", however related the subject:
- logos, wordmarks, brand banners, journal / book / report covers, conference posters;
- screenshots of documents, web pages, slides or code; anything that is mostly text;
- charts, tables, diagrams, flowcharts and academic figures that must be read to be understood;
- another company's brand or product name dominating the picture;
- close-ups of identifiable private individuals;
- anything sensational, violent, alarming, political, sexual or in poor taste;
- blurry, tiny, heavily watermarked or badly cropped pictures;
- pictures about a different industry or subject than this opportunity.

Be strict: an empty corner is better than a picture that does not fit. Answer in JSON only:
{"ratings": [{"index": <picture number>, "kind": "photo|illustration|diagram|chart|logo|document|cover|other",
  "fit": "good|acceptable|poor", "why": "<one short sentence>"}],
 "best": <the number of the best picture rated "good", or null if none is good>,
 "reason": "<one sentence for the record: why the best one fits, or why none does>"}"""


def _thumb(path: Path) -> bytes | None:
    """A smaller copy for the judge: low-detail vision reads 512px anyway."""
    try:
        from PIL import Image
        with Image.open(path) as image:
            if image.width > JUDGE_WIDTH:
                image = image.resize((JUDGE_WIDTH, round(image.height * JUDGE_WIDTH / image.width)))
            out = io.BytesIO()
            image.convert("RGB").save(out, "JPEG", quality=80)
            return out.getvalue()
    except Exception:  # noqa: BLE001
        return None


def _space_brief(db: Database, topic_id: str) -> str:
    topic = db.query_one(
        "SELECT statement, vertical, use_case, technology, why_now FROM opportunity_spaces WHERE id = ?",
        (topic_id,))
    if topic is None:
        raise LookupError(topic_id)
    card = cards(db).get(topic_id) or {}
    plain = lambda v: (v or "").replace("_", " ")  # noqa: E731
    lines = [
        f"Opportunity: {topic['statement']}",
        f"Vertical: {plain(topic['vertical'])}; use case: {plain(topic['use_case'])}; "
        f"technology: {plain(topic['technology'])}",
    ]
    if topic["why_now"]:
        lines.append(f"Why now: {topic['why_now']}")
    if card.get("summary"):
        lines.append(f"What it is: {card['summary']}")
    return "\n".join(lines)


def judge(llm, brief: str, captions: list[str], images: list[bytes], *,
          min_fit: str = "good") -> dict[str, Any]:
    """Ask a vision model which picture, if any, fits. Returns the checked verdict.

    The model's "best" is only accepted when it names a picture that it also
    rated "good" — an index out of range, or a best it rated less than good,
    counts as no choice, so a sloppy answer can only ever leave the cover.
    """
    numbered = "\n".join(f"Picture {i}: from {caption}" for i, caption in enumerate(captions, 1))
    response = llm.complete(
        JUDGE_SYSTEM, f"{brief}\n\nCandidates:\n{numbered}",
        json_mode=True, temperature=0.0, max_tokens=1500,
        apply_no_numbers_rule=False, images=images,
    )
    data = response.json() or {}
    ratings = {}
    for entry in data.get("ratings") or []:
        try:
            ratings[int(entry.get("index"))] = entry
        except (TypeError, ValueError):
            continue
    best = data.get("best")
    try:
        best = int(best) if best is not None else None
    except (TypeError, ValueError):
        best = None
    if best is not None and (not 1 <= best <= len(images)
                             or (ratings.get(best) or {}).get("fit") != "good"):
        best = None
    fit = "good" if best is not None else None
    # Looser mode: with no good picture, take the first one rated acceptable
    # (candidates arrive ordered by source tier and recency). Still never poor.
    if best is None and min_fit == "acceptable":
        for i in range(1, len(images) + 1):
            if (ratings.get(i) or {}).get("fit") == "acceptable":
                best, fit = i, "acceptable"
                break
    return {"best": best, "fit": fit, "reason": str(data.get("reason") or "").strip(),
            "ratings": [ratings.get(i, {"index": i, "fit": "poor", "why": "not rated"})
                        for i in range(1, len(images) + 1)],
            "model": response.model}


def auto_choose(service: CoverImages, llm, topic_id: str, *, apply: bool,
                force: bool = False, min_fit: str = "good") -> dict[str, Any]:
    """Pick a fitting picture for one space, or decide it keeps its cover.

    A person's choice is never overwritten. An earlier automatic choice is
    kept unless `force`, in which case the space is judged again — and if no
    picture is good any more, the automatic choice is removed.
    """
    existing = service.db.query_one(
        "SELECT chosen_by FROM topic_images WHERE opportunity_id = ?", (topic_id,))
    if existing and existing["chosen_by"] != AUTO:
        return {"topic_id": topic_id, "outcome": "kept", "reason": f"chosen by {existing['chosen_by']}"}
    if existing and not force:
        return {"topic_id": topic_id, "outcome": "kept", "reason": "already chosen automatically"}

    offered = service.candidates(topic_id)["candidates"]
    captions, images, ids = [], [], []
    for candidate in offered:
        if len(images) >= MAX_JUDGED:
            break
        url = service.image_url_for_signal(candidate["signal_id"])
        path = service.image_file(url) if url else None
        thumb = _thumb(path) if path else None
        if thumb is None:
            continue
        ids.append(candidate["signal_id"])
        images.append(thumb)
        captions.append(f"{candidate.get('publisher') or 'a source'} — "
                        f"{(candidate.get('title') or '')[:140]}")
    if not images:
        if apply and existing and force:
            service.clear(topic_id)
        return {"topic_id": topic_id, "outcome": "cover", "reason": "no usable picture in its sources",
                "judged": 0}

    verdict = judge(llm, _space_brief(service.db, topic_id), captions, images, min_fit=min_fit)
    result = {"topic_id": topic_id, "judged": len(images), "reason": verdict["reason"],
              "ratings": [{"signal_id": ids[r["index"] - 1] if 1 <= int(r.get("index", 0)) <= len(ids) else None,
                           "fit": r.get("fit"), "kind": r.get("kind"), "why": r.get("why")}
                          for r in verdict["ratings"]]}
    if verdict["best"] is None:
        if apply and existing and force:
            service.clear(topic_id)
        return result | {"outcome": "cover"}
    signal_id = ids[verdict["best"] - 1]
    reason = verdict["reason"]
    if verdict["fit"] == "acceptable":
        # The model's "reason" explains why nothing was GOOD; the record wants
        # why this one was taken anyway.
        rated = next((r for r in verdict["ratings"] if int(r.get("index", 0)) == verdict["best"]), {})
        reason = f"Acceptable fit: {rated.get('why') or 'loosely related to the space'}"
    if apply:
        service.choose(topic_id, signal_id, AUTO, fit=verdict["fit"], reason=reason)
    return result | {"outcome": "chosen", "signal_id": signal_id, "fit": verdict["fit"], "reason": reason}
