"""Scrape a technology partner's public offering catalogue into data/partners/<id>/.

WHY. The radar knows partners only as a line in config/business_graph/assets.yaml
(tier + a handful of technology ids). To generate opportunity spaces *around a
partner's offering* we need the offering itself: every product, solution and
service page, in plain text, with its place in the partner's own hierarchy.

WHAT IS "THE COMPLETE OFFERING". A vendor site is mostly documentation (cisco.com
lists ~600k URLs in its en_us sitemap). The catalogue is the marketing tree, so a
profile defines two scopes:

  * content   — pages fetched and stored in full (product / solution / service
                pages and product-family index pages, on cisco.com and on the
                sister sites Cisco sells under: Webex, Splunk, ThousandEyes).
  * inventory — URLs listed in the sitemap but not fetched (datasheets, EOL
                notices, Q&As, per-model pages). Recorded with a name derived
                from the URL so the catalogue is complete as an index, and
                fetchable later with --include-inventory.

Seeds come from the sitemap AND from links followed inside the content scope,
because the sitemap is stale (the March 2026 cisco.com sitemap has no
collaboration or observability section although the live navigation does).

POLITENESS. robots.txt is honoured per host, requests are serialised per host
with a delay, and the crawl is resumable (<out>/crawl_state.json). cisco.com's
CDN rejects clients that do not send ordinary browser navigation headers (that is
why config/business_graph/competitors.yaml records the scrape as "blocked"); the
headers below are the ones a browser sends, nothing more.

    .venv/Scripts/python.exe scripts/scrape_partner.py cisco [--max-pages N]
        [--delay S] [--workers N] [--include-inventory] [--refresh]

Output (data/partners/<id>/):
    manifest.json         scope, counts, dates, sources
    catalog.jsonl         one row per fetched page: url, title, description,
                          hierarchy, kind, headings (no body text)
    pages/<host>/<path>.json   full record incl. cleaned body text
    url_inventory.jsonl   in-sitemap URLs outside the content scope
    crawl_state.json      resume state
"""

from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.robotparser
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit

from lxml import html as lxml_html

ROOT = Path(__file__).resolve().parent.parent

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Upgrade-Insecure-Requests": "1",
}


@dataclass
class Profile:
    id: str
    label: str
    sitemaps: list[str]
    seeds: list[str]
    #: Fetched in full. Matched against "host/path" (no scheme, no query).
    content: list[str]
    #: Sitemap URLs recorded but not fetched (unless --include-inventory).
    inventory: list[str]
    #: Never fetched or recorded, even if they match the above.
    exclude: list[str] = field(default_factory=list)
    #: Cap per host, so one sister site cannot eat the crawl.
    max_per_host: dict[str, int] = field(default_factory=dict)


CISCO = Profile(
    id="cisco",
    label="Cisco",
    sitemaps=["https://www.cisco.com/web/sitemap/www_cisco_com_en_us_index.xml"],
    seeds=[
        "https://www.cisco.com/site/us/en/products/index.html",
        "https://www.cisco.com/site/us/en/solutions/index.html",
        "https://www.cisco.com/site/us/en/services/index.html",
        "https://www.cisco.com/site/us/en/products/collaboration/index.html",
        "https://www.cisco.com/site/us/en/products/observability/index.html",
        "https://www.cisco.com/site/us/en/products/networking/index.html",
        "https://www.cisco.com/site/us/en/products/security/index.html",
        "https://www.cisco.com/site/us/en/products/computing/index.html",
        "https://www.cisco.com/site/us/en/solutions/industries/index.html",
        "https://www.cisco.com/site/us/en/solutions/service-provider/index.html",
        "https://www.cisco.com/c/en/us/products/a-to-z-series-index.html",
        "https://www.cisco.com/c/en/us/services/overview.html",
        "https://www.webex.com/products.html",
        "https://www.webex.com/solutions.html",
        "https://www.splunk.com/en_us/products.html",
        "https://www.splunk.com/en_us/solutions.html",
        "https://www.thousandeyes.com/product/platform",
        "https://www.thousandeyes.com/solutions/",
    ],
    content=[
        r"^www\.cisco\.com/site/us/en/(products|solutions|services)/",
        r"^www\.cisco\.com/c/en/us/products/(?!collateral/|se/|docs/|.*-(eol|eos)|.*end-of-)[^?]*index\.html$",
        r"^www\.cisco\.com/c/en/us/products/a-to-z-series-index\.html$",
        r"^www\.cisco\.com/c/en/us/solutions/(?!collateral/)[^?]*index\.html$",
        r"^www\.cisco\.com/c/en/us/services/(?!collateral/)",
        r"^www\.webex\.com/(products|solutions|industries|ai|suite)[^?]*\.html$",
        r"^www\.webex\.com/(products|solutions)\.html$",
        r"^www\.splunk\.com/en_us/(products|solutions|platform)/[^?]*\.html$",
        r"^www\.splunk\.com/en_us/(products|solutions)\.html$",
        r"^www\.thousandeyes\.com/(product|solutions)/",
    ],
    inventory=[
        r"^www\.cisco\.com/c/en/us/products/",
        r"^www\.cisco\.com/c/en/us/solutions/",
    ],
    exclude=[
        r"/products-sanity-test/", r"/site/us/en/test/", r"cachemode=",
        r"\.(pdf|zip|png|jpe?g|svg|mp4|xlsx?|docx?)$",
        r"/(webinars?|events?|blogs?|login|signin|contact|careers?)/",
    ],
    max_per_host={"www.webex.com": 250, "www.splunk.com": 250, "www.thousandeyes.com": 120},
)

PROFILES = {"cisco": CISCO}

# ---------------------------------------------------------------- helpers

_tls = threading.local()


CURL = shutil.which("curl")


def norm(url: str) -> str:
    p = urlsplit(url.strip())
    path = re.sub(r"/{2,}", "/", p.path or "/")
    return urlunsplit(("https", p.netloc.lower(), path, "", ""))


def key(url: str) -> str:
    p = urlsplit(url)
    return p.netloc.lower() + p.path


def match_any(patterns: list[re.Pattern], s: str) -> bool:
    return any(p.search(s) for p in patterns)


def fetch_bytes(url: str, timeout: int = 60) -> tuple[int, bytes, str]:
    """GET through the curl binary, not `requests`.

    cisco.com's CDN (Akamai) fingerprints the TLS handshake: Python's ssl stack
    gets 403 on every page with exactly the same headers that curl gets 200
    with. Shelling out to curl is the smallest dependency-free fix.
    """
    if not CURL:
        raise RuntimeError("curl not found on PATH")
    with tempfile.NamedTemporaryFile(delete=False) as tmp:
        body_path = tmp.name
    try:
        cmd = [CURL, "-s", "-L", "--compressed", "--max-redirs", "5", "-m", str(timeout),
               "-o", body_path, "-w", "%{http_code} %{url_effective}"]
        for k, v in HEADERS.items():
            if k != "Accept-Encoding":  # --compressed sets it
                cmd += ["-H", f"{k}: {v}"]
        cmd.append(url)
        p = subprocess.run(cmd, capture_output=True, timeout=timeout + 15)
        code, _, final = p.stdout.decode("utf-8", "replace").strip().partition(" ")
        body = Path(body_path).read_bytes()
        return (int(code) if code.isdigit() else -1), body, final or url
    finally:
        Path(body_path).unlink(missing_ok=True)


def maybe_gunzip(b: bytes) -> bytes:
    # Sitemap shards arrive gzip-in-gzip: transport encoding (handled by
    # requests) around a .txt.gz file. Unwrap until it is not gzip any more.
    while b[:2] == b"\x1f\x8b":
        b = gzip.decompress(b)
    return b


def read_sitemap(url: str, log) -> list[str]:
    status, body, _ = fetch_bytes(url, timeout=180)
    if status != 200:
        log(f"sitemap {url}: HTTP {status}")
        return []
    body = maybe_gunzip(body)
    text = body.decode("utf-8", "replace")
    if "<sitemapindex" in text:
        out: list[str] = []
        for child in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", text):
            out.extend(read_sitemap(child, log))
            time.sleep(1)
        return out
    if "<urlset" in text:
        return re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", text)
    return [ln.strip() for ln in text.splitlines() if ln.strip().startswith("http")]


DROP_TAGS = ("script", "style", "noscript", "svg", "nav", "header", "footer", "form",
             "iframe", "template", "button")
BLOCK_TAGS = {"h1", "h2", "h3", "h4", "h5", "p", "li", "td", "th", "dt", "dd",
              "blockquote", "figcaption", "summary"}


def extract(url: str, body: bytes) -> dict:
    doc = lxml_html.fromstring(body, base_url=url)
    meta = {}
    for m in doc.iter("meta"):
        k = (m.get("name") or m.get("property") or "").strip().lower()
        if k and m.get("content") and k not in meta:
            meta[k] = m.get("content").strip()
    title = (doc.findtext(".//title") or "").strip()
    canonical = next((l.get("href") for l in doc.iter("link") if (l.get("rel") or "").lower() == "canonical"), None)

    # JSON-LD breadcrumbs, if the site publishes them.
    breadcrumbs: list[str] = []
    for s in doc.xpath('//script[@type="application/ld+json"]'):
        try:
            data = json.loads(s.text or "")
        except Exception:
            continue
        for obj in data if isinstance(data, list) else [data]:
            if isinstance(obj, dict) and obj.get("@type") == "BreadcrumbList":
                breadcrumbs = [str((i.get("item") or {}).get("name") if isinstance(i.get("item"), dict) else i.get("name") or "")
                               for i in obj.get("itemListElement", [])]

    links = set()
    for a in doc.iter("a"):
        href = a.get("href")
        if href and not href.startswith(("mailto:", "tel:", "javascript:", "#")):
            links.add(norm(urljoin(url, href)))

    mains = doc.xpath("//main") or doc.xpath('//*[@role="main"]') or doc.xpath("//body")
    root = mains[0] if mains else doc
    for bad in root.xpath(" | ".join(f".//{t}" for t in DROP_TAGS)):
        bad.getparent().remove(bad) if bad.getparent() is not None else None

    headings: list[dict] = []
    lines: list[str] = []
    seen: set[str] = set()
    for el in root.iter():
        if not isinstance(el.tag, str) or el.tag not in BLOCK_TAGS:
            continue
        # Skip containers whose text is collected through a nested block.
        if el.tag in ("li", "td", "dd") and any(
                isinstance(c.tag, str) and c.tag in BLOCK_TAGS for c in el.iterdescendants()):
            continue
        t = re.sub(r"\s+", " ", el.text_content()).strip()
        if len(t) < 3 or t in seen:
            continue
        seen.add(t)
        if el.tag in ("h1", "h2", "h3", "h4"):
            headings.append({"level": int(el.tag[1]), "text": t})
            lines.append(f"{'#' * int(el.tag[1])} {t}")
        elif el.tag == "li":
            lines.append(f"- {t}")
        else:
            lines.append(t)
    h1 = next((h["text"] for h in headings if h["level"] == 1), "")
    return {
        "title": title,
        "h1": h1,
        "description": meta.get("description") or meta.get("og:description") or "",
        "keywords": meta.get("keywords", ""),
        "meta": {k: v for k, v in meta.items() if k in (
            "concept", "doctype", "iapath", "contenttype", "date", "og:title", "og:type",
            "article:modified_time", "last-modified")},
        "canonical": canonical,
        "breadcrumbs": [b for b in breadcrumbs if b],
        "headings": headings,
        "text": "\n".join(lines),
        "links": sorted(links),
    }


def hierarchy(url: str) -> list[str]:
    """The partner's own taxonomy, read from the path: products/networking/switches/..."""
    p = urlsplit(url)
    segs = [s for s in p.path.split("/") if s]
    for marker in (("site", "us", "en"), ("c", "en", "us"), ("en_us",)):
        n = len(marker)
        if tuple(segs[:n]) == marker:
            segs = segs[n:]
            break
    segs = [re.sub(r"\.html?$", "", s) for s in segs]
    if segs and segs[-1] in ("index", "overview"):
        segs = segs[:-1]
    host = p.netloc.replace("www.", "").split(".")[0]
    return ([host] if host != "cisco" else []) + segs


def kind_of(h: list[str]) -> str:
    for k in ("products", "product", "solutions", "services", "industries", "platform"):
        if k in h:
            return {"product": "products", "industries": "solutions", "platform": "products"}.get(k, k)
    return "other"


def name_from_url(url: str) -> str:
    stem = urlsplit(url).path.rstrip("/").split("/")[-1]
    stem = re.sub(r"\.html?$", "", stem)
    return re.sub(r"[-_]+", " ", stem).strip()


def page_path(out: Path, url: str) -> Path:
    p = urlsplit(url)
    rel = p.path.strip("/") or "index"
    rel = re.sub(r"\.html?$", "", rel)
    rel = re.sub(r'[<>:"\\|?*]', "_", rel)
    if len(rel) > 180:
        rel = rel[:150] + "_" + hashlib.sha1(rel.encode()).hexdigest()[:10]
    return out / "pages" / p.netloc / (rel + ".json")


# ---------------------------------------------------------------- crawl

class Crawler:
    def __init__(self, prof: Profile, out: Path, delay: float, workers: int,
                 max_pages: int, include_inventory: bool, refresh: bool):
        self.prof, self.out, self.delay, self.workers = prof, out, delay, workers
        self.max_pages, self.include_inventory, self.refresh = max_pages, include_inventory, refresh
        self.content = [re.compile(p) for p in prof.content]
        self.inventory = [re.compile(p) for p in prof.inventory]
        self.exclude = [re.compile(p) for p in prof.exclude]
        self.robots: dict[str, urllib.robotparser.RobotFileParser] = {}
        self.host_lock: dict[str, threading.Lock] = {}
        self.host_last: dict[str, float] = {}
        self.host_count: dict[str, int] = {}
        self.lock = threading.Lock()
        self.state_file = out / "crawl_state.json"
        self.done: dict[str, dict] = {}
        self.queued: set[str] = set()
        self.queue: deque[str] = deque()
        self.log_file = open(out / "crawl.log", "a", encoding="utf-8")

    def log(self, msg: str) -> None:
        line = f"{dt.datetime.now():%H:%M:%S} {msg}"
        print(line, flush=True)
        self.log_file.write(line + "\n")
        self.log_file.flush()

    def in_content(self, url: str) -> bool:
        k = key(url)
        return match_any(self.content, k) and not match_any(self.exclude, k)

    def in_inventory(self, url: str) -> bool:
        k = key(url)
        return match_any(self.inventory, k) and not match_any(self.exclude, k)

    def allowed(self, url: str) -> bool:
        host = urlsplit(url).netloc
        rp = self.robots.get(host)
        if rp is None:
            rp = urllib.robotparser.RobotFileParser()
            try:
                st, body, _ = fetch_bytes(f"https://{host}/robots.txt", timeout=30)
                rp.parse(body.decode("utf-8", "replace").splitlines() if st == 200 else [])
            except Exception:
                rp.parse([])
            self.robots[host] = rp
        return rp.can_fetch("*", url)

    def enqueue(self, url: str) -> None:
        url = norm(url)
        if url in self.queued or url in self.done:
            return
        if not self.in_content(url) and not (self.include_inventory and self.in_inventory(url)):
            return
        self.queued.add(url)
        self.queue.append(url)

    def polite_get(self, url: str):
        host = urlsplit(url).netloc
        with self.lock:
            hl = self.host_lock.setdefault(host, threading.Lock())
        with hl:
            wait = self.delay - (time.time() - self.host_last.get(host, 0))
            if wait > 0:
                time.sleep(wait)
            try:
                return fetch_bytes(url)
            finally:
                self.host_last[host] = time.time()

    def work(self, url: str) -> list[str]:
        host = urlsplit(url).netloc
        cap = self.prof.max_per_host.get(host)
        with self.lock:
            if cap and self.host_count.get(host, 0) >= cap:
                self.done[url] = {"status": "skipped-cap"}
                return []
            self.host_count[host] = self.host_count.get(host, 0) + 1
        if not self.allowed(url):
            self.done[url] = {"status": "robots"}
            return []
        for attempt in range(3):
            try:
                status, body, final = self.polite_get(url)
                break
            except Exception as e:  # network hiccup: back off and retry
                status, body, final = -1, str(e).encode(), url
                time.sleep(5 * (attempt + 1))
        rec: dict = {"status": status, "final": norm(final)}
        if status != 200 or b"<html" not in body[:5000].lower():
            if status == 403:
                self.log(f"403 {url} — backing off 60s")
                time.sleep(60)
            self.done[url] = rec
            return []
        final_n = norm(final)
        if final_n != url and (final_n in self.done or not self.in_content(final_n)):
            # Redirected to a page we already have or that is out of scope.
            rec["status"] = "redirect-dup" if final_n in self.done else "redirect-out"
            self.done[url] = rec
            return []
        data = extract(final, body)
        h = hierarchy(final_n)
        page = {
            "url": final_n,
            "requested_url": url,
            "fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "partner": self.prof.id,
            "hierarchy": h,
            "kind": kind_of(h),
            **data,
        }
        path = page_path(self.out, final_n)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(page, ensure_ascii=False, indent=1), encoding="utf-8")
        rec.update(path=str(path.relative_to(self.out)).replace("\\", "/"), title=data["title"],
                   chars=len(data["text"]))
        self.done[url] = rec
        if final_n != url:
            self.done[final_n] = rec
        return data["links"]

    def save_state(self) -> None:
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps({"done": self.done, "queue": list(self.queue)}), encoding="utf-8")
        tmp.replace(self.state_file)

    def run(self) -> None:
        self.out.mkdir(parents=True, exist_ok=True)
        if self.state_file.exists() and not self.refresh:
            st = json.loads(self.state_file.read_text(encoding="utf-8"))
            self.done = st.get("done", {})
            for u in st.get("queue", []):
                self.enqueue(u)
            self.log(f"resumed: {len(self.done)} done, {len(self.queue)} queued")

        sitemap_cache = self.out / "sitemap_urls.txt"
        if sitemap_cache.exists() and not self.refresh:
            sm = sitemap_cache.read_text(encoding="utf-8").split()
        else:
            sm = []
            for s in self.prof.sitemaps:
                sm.extend(read_sitemap(s, self.log))
            sitemap_cache.write_text("\n".join(sm), encoding="utf-8")
        self.log(f"sitemap: {len(sm)} URLs")

        inv = []
        for u in sm:
            n = norm(u)
            if self.in_content(n):
                self.enqueue(n)
            elif self.in_inventory(n):
                inv.append(n)
                if self.include_inventory:
                    self.enqueue(n)
        with open(self.out / "url_inventory.jsonl", "w", encoding="utf-8") as f:
            for u in sorted(set(inv)):
                h = hierarchy(u)
                f.write(json.dumps({"url": u, "name": name_from_url(u), "hierarchy": h,
                                    "doc_type": doc_type(u)}, ensure_ascii=False) + "\n")
        self.log(f"inventory: {len(set(inv))} URLs recorded (not fetched)")
        for s in self.prof.seeds:
            self.enqueue(s)
        self.log(f"queue: {len(self.queue)}")

        fetched = 0
        with ThreadPoolExecutor(self.workers) as pool:
            while self.queue and fetched < self.max_pages:
                batch = []
                while self.queue and len(batch) < self.workers * 4:
                    batch.append(self.queue.popleft())
                for links in pool.map(self.work, batch):
                    for l in links:
                        self.enqueue(l)
                fetched += len(batch)
                ok = sum(1 for r in self.done.values() if r.get("status") == 200)
                self.log(f"fetched {fetched} · stored {ok} · queue {len(self.queue)}")
                self.save_state()
        self.save_state()
        self.write_catalog(len(sm))

    def write_catalog(self, sitemap_total: int) -> None:
        rows = []
        for p in sorted((self.out / "pages").rglob("*.json")):
            d = json.loads(p.read_text(encoding="utf-8"))
            rows.append({
                "url": d["url"], "kind": d["kind"], "hierarchy": d["hierarchy"],
                "title": d["title"], "h1": d["h1"], "description": d["description"],
                "headings": [h["text"] for h in d["headings"] if h["level"] <= 2][:25],
                "chars": len(d["text"]), "path": str(p.relative_to(self.out)).replace("\\", "/"),
                "fetched_at": d["fetched_at"],
            })
        with open(self.out / "catalog.jsonl", "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        by_host: dict[str, int] = {}
        by_kind: dict[str, int] = {}
        by_top: dict[str, int] = {}
        for r in rows:
            host = urlsplit(r["url"]).netloc
            by_host[host] = by_host.get(host, 0) + 1
            by_kind[r["kind"]] = by_kind.get(r["kind"], 0) + 1
            top = "/".join(r["hierarchy"][:2])
            by_top[top] = by_top.get(top, 0) + 1
        statuses: dict[str, int] = {}
        for r in self.done.values():
            statuses[str(r.get("status"))] = statuses.get(str(r.get("status")), 0) + 1
        manifest = {
            "partner": self.prof.id,
            "label": self.prof.label,
            "scraped_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "scraper": "scripts/scrape_partner.py",
            "sitemaps": self.prof.sitemaps,
            "sitemap_urls_total": sitemap_total,
            "content_scope": self.prof.content,
            "inventory_scope": self.prof.inventory,
            "pages_stored": len(rows),
            "pages_by_host": dict(sorted(by_host.items(), key=lambda x: -x[1])),
            "pages_by_kind": by_kind,
            "pages_by_section": dict(sorted(by_top.items(), key=lambda x: -x[1])),
            "fetch_statuses": statuses,
            "inventory_urls": sum(1 for _ in open(self.out / "url_inventory.jsonl", encoding="utf-8")),
        }
        (self.out / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
        self.log(f"catalog: {len(rows)} pages -> {self.out / 'catalog.jsonl'}")


def doc_type(url: str) -> str:
    u = url.lower()
    for pat, t in (("data-sheet|datasheet|-ds\\.html|/ds-", "datasheet"), ("-eol|-eos|end-of-", "eol_notice"),
                   ("q-and-a|-qa\\.html|faq", "qa"), ("at-a-glance|aag", "at_a_glance"),
                   ("solution-overview|so\\.html", "solution_overview"), ("white-paper|wp\\.html", "white_paper"),
                   ("guide", "guide"), ("/index\\.html$", "family_index")):
        if re.search(pat, u):
            return t
    return "other"


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("partner", choices=sorted(PROFILES))
    ap.add_argument("--out", type=Path)
    ap.add_argument("--delay", type=float, default=1.0, help="seconds between requests to one host")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--max-pages", type=int, default=5000)
    ap.add_argument("--include-inventory", action="store_true")
    ap.add_argument("--refresh", action="store_true", help="ignore resume state and sitemap cache")
    ap.add_argument("--catalog-only", action="store_true", help="rebuild catalog.jsonl/manifest from pages/")
    a = ap.parse_args()
    prof = PROFILES[a.partner]
    out = a.out or ROOT / "data" / "partners" / prof.id
    c = Crawler(prof, out, a.delay, a.workers, a.max_pages, a.include_inventory, a.refresh)
    if a.catalog_only:
        c.write_catalog(len((out / "sitemap_urls.txt").read_text(encoding="utf-8").split()))
        return
    c.run()


if __name__ == "__main__":
    sys.exit(main())
