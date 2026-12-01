"""Capabilities: what Orange must be able to DO to deliver an offer or a space.

The portfolio catalogue says what Orange Business SELLS. An opportunity space
says what a buyer NEEDS. Neither says what it takes to deliver, and that is the
join this module adds: one closed vocabulary of capabilities
(``config/taxonomy/capabilities.yaml``), applied to both sides.

  offers -> capabilities   An LLM reads each offer's Expresso record (name,
                           headline, introduction, technical characteristics,
                           prerequisites) and picks the capabilities it relies
                           on. Written to ``data/offer_capabilities.json``,
                           incrementally: an offer whose text and the catalogue
                           version have not changed is not sent again.

  spaces -> capabilities   An LLM reads each space (statement, taxonomy triple,
                           buyer, outcome, cited claims) and picks the
                           capabilities a provider needs to deliver it, each
                           marked core or supporting, with a one-line reason.
                           Stored in ``topic_capabilities`` against the space's
                           version, so a space whose evidence moved is retagged.

Joining the two gives, per space and capability, the offers that already rely
on that capability (in the portfolio) or none (a gap). That coverage is computed
at read time from the two stored mappings, so remapping the offers updates every
space without retagging it.

The vocabulary is closed for the same reason the taxonomy is (§4.4.2): a model
allowed to invent capability names produces a different word for the same thing
on every call, and nothing can be joined.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

import yaml

from .config import PROJECT_ROOT, Config
from .db import Database, js, unjs
from .llm import LLMClient, LLMError

log = logging.getLogger(__name__)

CATALOGUE_PATH = PROJECT_ROOT / "config" / "taxonomy" / "capabilities.yaml"
OFFER_MAP_PATH = PROJECT_ROOT / "data" / "offer_capabilities.json"

ROLES = ("core", "supporting")
PROMPT_VERSION_OFFERS = "offer-capabilities-v1"
PROMPT_VERSION_SPACES = "space-capabilities-v1"

#: Bounds on what the model may return. An offer that "needs" twelve
#: capabilities has been described, not analysed; a space with one has not been
#: thought about.
MAX_PER_OFFER = 6
MIN_PER_SPACE, MAX_PER_SPACE = 3, 7

#: Offers per model call. Each digest is up to ~1,800 characters, so six keep a
#: call well inside the context and the JSON short enough to come back whole.
OFFER_BATCH = 6

#: The live states a space is tagged in. A rejected or merged space is not shown.
LIVE_STATES = ("active", "watchlist", "fading", "candidate")

ProgressFn = Callable[[str], None]


# ---------------------------------------------------------------------------
# Catalogue
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Capability:
    id: str
    label: str
    group: str
    definition: str
    technologies: tuple[str, ...] = ()
    #: Needed by nearly everything (integration, consulting, managed
    #: operation...). Shown, but never what makes a space adjacent.
    generic: bool = False


@dataclass
class Catalogue:
    version: str
    groups: dict[str, dict[str, Any]]
    items: list[Capability]
    by_id: dict[str, Capability] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.by_id = {c.id: c for c in self.items}

    def __contains__(self, cap_id: object) -> bool:
        return cap_id in self.by_id

    def label(self, cap_id: str) -> str:
        cap = self.by_id.get(cap_id)
        return cap.label if cap else cap_id

    def group_label(self, group_id: str) -> str:
        return str((self.groups.get(group_id) or {}).get("label") or group_id)

    def prompt_block(self) -> str:
        """The vocabulary as the model sees it: grouped, id first, one line each."""
        lines: list[str] = []
        for group_id, group in self.groups.items():
            members = [c for c in self.items if c.group == group_id]
            if not members:
                continue
            lines.append(f"{group.get('label', group_id)}:")
            lines += [f"  - {c.id}: {c.label} — {c.definition}" for c in members]
        return "\n".join(lines)

    def as_dicts(self) -> list[dict[str, Any]]:
        return [{"id": c.id, "label": c.label, "group": c.group,
                 "group_label": self.group_label(c.group), "definition": c.definition,
                 "technologies": list(c.technologies), "generic": c.generic} for c in self.items]

    def validate(self, cfg: Config) -> list[str]:
        """Problems that would make the vocabulary unusable; empty when sound."""
        problems: list[str] = []
        seen: set[str] = set()
        for cap in self.items:
            if cap.id in seen:
                problems.append(f"duplicate capability id {cap.id!r}")
            seen.add(cap.id)
            if cap.group not in self.groups:
                problems.append(f"{cap.id}: unknown group {cap.group!r}")
            for tech in cap.technologies:
                if tech not in cfg.technologies:
                    problems.append(f"{cap.id}: unknown technology {tech!r}")
        return problems


_catalogue_cache: dict[tuple[str, float], Catalogue] = {}
_catalogue_lock = threading.Lock()


def load_catalogue(path: Path = CATALOGUE_PATH) -> Catalogue:
    """The capability vocabulary, re-read when the file changes."""
    key = (str(path), path.stat().st_mtime)
    with _catalogue_lock:
        if key not in _catalogue_cache:
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            groups = {str(g["id"]): dict(g) for g in raw.get("groups") or []}
            items = [Capability(id=str(i["id"]), label=str(i["label"]), group=str(i["group"]),
                                definition=str(i.get("definition") or ""),
                                technologies=tuple(str(t) for t in i.get("technologies") or ()),
                                generic=bool(i.get("generic", False)))
                     for i in raw.get("items") or []]
            _catalogue_cache.clear()
            _catalogue_cache[key] = Catalogue(version=str(raw.get("version") or "?"),
                                              groups=groups, items=items)
        return _catalogue_cache[key]


def _clean_assignments(raw: Any, catalogue: Catalogue, limit: int,
                       rejected: list[str] | None = None) -> list[dict[str, str]]:
    """Validate a model's list of {id, role, why}: known ids only, one entry per
    id, a known role, the reason trimmed. Unknown ids are reported, not kept."""
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for entry in raw if isinstance(raw, list) else []:
        if not isinstance(entry, dict):
            continue
        cap_id = str(entry.get("id") or "").strip()
        if cap_id not in catalogue:
            if cap_id and rejected is not None:
                rejected.append(cap_id)
            continue
        if cap_id in seen:
            continue
        seen.add(cap_id)
        role = str(entry.get("role") or "").strip().lower()
        why = " ".join(str(entry.get("why") or "").split())
        out.append({"id": cap_id, "role": role if role in ROLES else "supporting",
                    "why": why[:240]})
    # Core first, so a cap never drops a core capability for a supporting one.
    out.sort(key=lambda e: ROLES.index(e["role"]))
    return out[:limit]


# ---------------------------------------------------------------------------
# Offers -> capabilities
# ---------------------------------------------------------------------------


def _widget_text(value: Any, limit: int) -> str:
    """Plain text from an Expresso rich field: a string of HTML, or a list of
    widgets carrying `html` / `introduction` / `text` strings."""
    parts: list[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, str):
            parts.append(node)
        elif isinstance(node, list):
            for child in node:
                walk(child)
        elif isinstance(node, dict):
            for key in ("html", "introduction", "text", "title", "name"):
                if isinstance(node.get(key), str):
                    parts.append(node[key])
            for key in ("content", "items"):
                if isinstance(node.get(key), (list, dict)):
                    walk(node[key])

    walk(value)
    import html as _html
    text = " ".join(parts)
    text = re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", text))).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def offer_digest(name: str, headline: str, content: dict[str, Any] | None) -> str:
    """What the model reads about one offer. The crawl record when there is one,
    else only the name and headline the portfolio snapshot keeps."""
    lines = [f"Name: {name}"]
    if headline:
        lines.append(f"Headline: {headline}")
    if content:
        families = [str(f).rsplit(".", 1)[-1].replace("-", " ")
                    for f in content.get("solutionFamily") or [] if isinstance(f, str)]
        if families:
            lines.append(f"Solution family: {', '.join(families)}")
        for key, label, limit in (("introduction", "Introduction", 500),
                                  ("technicalCharacteristics", "Technical characteristics", 800),
                                  ("prerequisites", "Prerequisites", 300),
                                  ("usages", "Usages", 250)):
            text = _widget_text(content.get(key), limit)
            if text:
                lines.append(f"{label}: {text}")
    return "\n".join(lines)


def portfolio_offer_texts(portfolio: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """{offer_id: {name, svps, text}} for every offer in a portfolio payload.

    The Expresso crawl, when present, supplies the long text; without it the
    snapshot's name and headline are what there is, and the mapping says so in
    its `source` field.
    """
    from .portfolio import CRAWL_API, _records, _richest

    records: dict[str, dict[str, Any]] = {}
    if CRAWL_API.is_dir():
        try:
            records = _richest(_records(CRAWL_API))
        except Exception as exc:  # noqa: BLE001 — degrade to the snapshot's text
            log.warning("Could not read the Expresso crawl (%s); using names and headlines only.", exc)
    out: dict[str, dict[str, Any]] = {}
    for oid, offer in (portfolio.get("offers") or {}).items():
        rec = records.get(oid)
        content = rec.get("contentElement") if rec else None
        out[oid] = {"name": offer.get("name") or oid, "svps": list(offer.get("svps") or []),
                    "headline": offer.get("headline") or "",
                    "text": offer_digest(offer.get("name") or oid, offer.get("headline") or "", content),
                    "source": "crawl" if content else "snapshot"}
    return out


def _text_hash(text: str, catalogue_version: str) -> str:
    return hashlib.sha256(f"{catalogue_version}\n{text}".encode()).hexdigest()[:16]


OFFER_SYSTEM = """MOCK_KIND=offer_capabilities
You map Orange Business offers to the capabilities Orange must hold to deliver them.

A capability is what the provider has to be able to DO — build, operate, certify,
staff — not a feature the customer sees. Use ONLY ids from this vocabulary:

{vocabulary}

For each offer, pick between 1 and {max_per_offer} capabilities:
- "core": the offer cannot be delivered without it.
- "supporting": needed around the offer (operations, integration, compliance),
  but not what the offer is.
Prefer fewer, accurate capabilities over many loose ones. Do not pick a
capability because a word in the offer text resembles its name; pick it because
delivering the offer requires it. "why" is one short phrase (under 15 words)
specific to this offer.

Return JSON: {{"offers": [{{"id": "<offer id>", "capabilities": [{{"id": "<capability id>", "role": "core|supporting", "why": "..."}}]}}]}}
Every offer id given to you must appear exactly once."""


class OfferCapabilityMapper:
    """Writes data/offer_capabilities.json from the portfolio catalogue."""

    def __init__(self, llm: LLMClient, catalogue: Catalogue | None = None,
                 path: Path = OFFER_MAP_PATH):
        self.llm = llm
        self.catalogue = catalogue or load_catalogue()
        self.path = path

    def run(self, portfolio: dict[str, Any], force: bool = False,
            offer_ids: Iterable[str] | None = None, max_workers: int = 4,
            progress: ProgressFn | None = None) -> dict[str, Any]:
        texts = portfolio_offer_texts(portfolio)
        if offer_ids:
            wanted = set(offer_ids)
            texts = {k: v for k, v in texts.items() if k in wanted}
        existing = load_offer_map(self.path, fresh=True)
        mapped: dict[str, Any] = dict(existing.get("offers") or {})
        # Offers that left the catalogue leave the mapping too.
        for gone in [oid for oid in mapped if oid not in (portfolio.get("offers") or {})]:
            mapped.pop(gone, None)

        pending = []
        for oid, info in texts.items():
            digest = _text_hash(info["text"], self.catalogue.version)
            if not force and (mapped.get(oid) or {}).get("hash") == digest:
                continue
            pending.append((oid, info, digest))
        stats = {"offers": len(texts), "pending": len(pending), "mapped": 0, "failed": 0,
                 "unknown_ids": 0, "skipped_current": len(texts) - len(pending)}
        if not pending:
            self._write(mapped)
            return stats

        lock = threading.Lock()
        batches = [pending[i:i + OFFER_BATCH] for i in range(0, len(pending), OFFER_BATCH)]
        done = [0]

        def work(batch: list[tuple[str, dict[str, Any], str]]) -> None:
            rejected: list[str] = []
            try:
                result = self._map_batch(batch, rejected)
            except (LLMError, ValueError, AttributeError) as exc:
                log.warning("Offer capability batch failed: %s", exc)
                with lock:
                    stats["failed"] += len(batch)
                return
            now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
            with lock:
                for oid, info, digest in batch:
                    caps = result.get(oid)
                    if not caps:
                        stats["failed"] += 1
                        continue
                    mapped[oid] = {"name": info["name"], "svps": info["svps"],
                                   "headline": info["headline"][:280], "hash": digest,
                                   "source": info["source"], "mapped_at": now,
                                   "capabilities": caps}
                    stats["mapped"] += 1
                stats["unknown_ids"] += len(rejected)
                done[0] += 1
                if progress:
                    progress(f"Offer batches: {done[0]}/{len(batches)}")
                # Checkpoint, so an interrupted run keeps what it paid for.
                self._write(mapped)

        with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="offer-caps") as pool:
            list(pool.map(work, batches))
        self._write(mapped)
        return stats

    def _map_batch(self, batch: list[tuple[str, dict[str, Any], str]],
                   rejected: list[str]) -> dict[str, list[dict[str, str]]]:
        system = OFFER_SYSTEM.format(vocabulary=self.catalogue.prompt_block(),
                                     max_per_offer=MAX_PER_OFFER)
        user = "\n\n".join(f"OFFER id={oid}\n{info['text']}" for oid, info, _ in batch)
        raw = self.llm.complete_json(system, user, temperature=0.1, max_tokens=2500,
                                     apply_no_numbers_rule=False)
        out: dict[str, list[dict[str, str]]] = {}
        for entry in (raw or {}).get("offers") or []:
            if isinstance(entry, dict) and str(entry.get("id")) in {b[0] for b in batch}:
                out[str(entry["id"])] = _clean_assignments(entry.get("capabilities"), self.catalogue,
                                                           MAX_PER_OFFER, rejected)
        return out

    def _write(self, mapped: dict[str, Any]) -> None:
        payload = {"catalogue_version": self.catalogue.version,
                   "prompt_version": PROMPT_VERSION_OFFERS,
                   "model": getattr(self.llm, "cheap_model", ""),
                   "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                   "offers": mapped}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)


_offer_map_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_offer_map_lock = threading.Lock()


def load_offer_map(path: Path = OFFER_MAP_PATH, fresh: bool = False) -> dict[str, Any]:
    """The stored offer mapping, or an empty one. Re-read when the file changes."""
    if not path.is_file():
        return {"offers": {}}
    mtime = path.stat().st_mtime
    with _offer_map_lock:
        cached = _offer_map_cache.get(str(path))
        if fresh or not cached or cached[0] != mtime:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                log.warning("Could not read %s: %s", path, exc)
                data = {"offers": {}}
            _offer_map_cache[str(path)] = (mtime, data)
            cached = _offer_map_cache[str(path)]
        return cached[1]


def offers_by_capability(offer_map: dict[str, Any] | None = None) -> dict[str, list[dict[str, str]]]:
    """{capability id: [{id, name, role}]}, core holders first."""
    offer_map = offer_map if offer_map is not None else load_offer_map()
    index: dict[str, list[dict[str, str]]] = {}
    for oid, entry in (offer_map.get("offers") or {}).items():
        for cap in entry.get("capabilities") or []:
            index.setdefault(cap["id"], []).append(
                {"id": oid, "name": entry.get("name") or oid, "role": cap.get("role", "supporting")})
    for holders in index.values():
        holders.sort(key=lambda h: (ROLES.index(h["role"]) if h["role"] in ROLES else 9,
                                    h["name"].lower()))
    return index


def attach_to_portfolio(portfolio: dict[str, Any], path: Path = OFFER_MAP_PATH) -> dict[str, Any]:
    """The portfolio payload with each offer's capabilities and the vocabulary.

    Returns a shallow copy with copied offer dicts, so the cached payload the
    store holds is never mutated by a later remap.
    """
    catalogue = load_catalogue()
    offer_map = load_offer_map(path)
    mapped = offer_map.get("offers") or {}
    offers = {}
    for oid, offer in (portfolio.get("offers") or {}).items():
        entry = mapped.get(oid)
        offers[oid] = dict(offer) | (
            {"capabilities": entry.get("capabilities") or []} if entry else {})
    return dict(portfolio) | {
        "offers": offers,
        "capabilities": {
            "version": catalogue.version,
            "items": catalogue.as_dicts(),
            "mapped_offers": sum(1 for oid in offers if oid in mapped),
            "mapped_at": offer_map.get("generated_at"),
        },
    }


# ---------------------------------------------------------------------------
# Spaces -> capabilities
# ---------------------------------------------------------------------------


SPACE_SYSTEM = """MOCK_KIND=space_capabilities
You decide which capabilities a provider must hold to deliver an opportunity
space — a specific need of a specific buyer. Use ONLY ids from this vocabulary:

{vocabulary}

Pick between {min_caps} and {max_caps} capabilities:
- "core": without it the solution cannot be delivered at all.
- "supporting": required around the solution (operations, integration,
  compliance, field work) but not what the buyer is paying for.
Choose what DELIVERY requires, not what the buyer's industry does. Prefer the
most specific capability over a generic one (do not pick "Managed service
operation" when a specialised operating capability fits). "why" is one sentence
(under 25 words) specific to this space: what in the space makes the capability
necessary.

Return JSON: {{"capabilities": [{{"id": "<capability id>", "role": "core|supporting", "why": "..."}}]}}"""


def _space_brief(cfg: Config, topic: dict[str, Any]) -> str:
    why_hot = unjs(topic.get("why_hot"), []) or []
    lines = [
        f"Statement: {topic.get('statement')}",
        f"Vertical: {cfg.verticals.label(topic['vertical'])}",
        f"Use case: {cfg.use_cases.label(topic['use_case'])}",
        f"Technology: {cfg.technologies.label(topic['technology'])}",
    ]
    for key, label in (("buyer", "Buyer"), ("outcome", "Outcome"), ("why_now", "Why now"),
                       ("orange_angle", "Orange angle"), ("who_signs", "Who signs")):
        if topic.get(key):
            lines.append(f"{label}: {topic[key]}")
    claims = [str(c.get("claim") or "") for c in why_hot if isinstance(c, dict)][:5]
    if claims:
        lines.append("Evidence claims:")
        lines += [f"- {c}" for c in claims if c]
    return "\n".join(lines)


class SpaceCapabilityTagger:
    """The `capabilities` stage: tag each live space with what delivering it takes."""

    def __init__(self, cfg: Config, db: Database, llm: LLMClient,
                 catalogue: Catalogue | None = None):
        self.cfg = cfg
        self.db = db
        self.llm = llm
        self.catalogue = catalogue or load_catalogue()

    def run(self, topic_ids: list[str] | None = None, states: tuple[str, ...] = LIVE_STATES,
            force: bool = False, limit: int | None = None, max_workers: int = 4,
            progress: ProgressFn | None = None) -> dict[str, Any]:
        self.db.init_schema()
        if topic_ids:
            marks = ",".join("?" * len(topic_ids))
            rows = self.db.query(f"SELECT * FROM opportunity_spaces WHERE id IN ({marks}) "
                                 f"AND merged_into IS NULL", tuple(topic_ids))
        else:
            marks = ",".join("?" * len(states))
            rows = self.db.query(f"SELECT * FROM opportunity_spaces WHERE merged_into IS NULL "
                                 f"AND state IN ({marks}) ORDER BY id", tuple(states))
        stale = [dict(r) for r in rows if force or self._is_stale(r["id"], r["version"])]
        pending = stale[:limit] if limit else stale
        stats = {"considered": len(rows), "tagged": 0, "failed": 0, "unknown_ids": 0,
                 "skipped_current": len(rows) - len(stale), "deferred_by_cap": len(stale) - len(pending)}
        if stats["deferred_by_cap"]:
            log.warning("%d space(s) still need capabilities and were left for the next run (cap %d).",
                        stats["deferred_by_cap"], limit)
        lock = threading.Lock()

        def work(topic: dict[str, Any]) -> None:
            try:
                rejected = self.tag(topic)
            except (LLMError, ValueError, AttributeError) as exc:
                log.warning("Capability tagging failed for %s: %s", topic["id"], exc)
                with lock:
                    stats["failed"] += 1
                return
            with lock:
                stats["tagged"] += 1
                stats["unknown_ids"] += len(rejected)
                if progress and stats["tagged"] % 10 == 0:
                    progress(f"Capabilities: {stats['tagged']}/{len(pending)} space(s) tagged")

        with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="space-caps") as pool:
            list(pool.map(work, pending))
        return stats

    def _is_stale(self, topic_id: str, version: int) -> bool:
        row = self.db.query_one("SELECT topic_version, catalogue_version FROM topic_capabilities "
                                "WHERE opportunity_id = ?", (topic_id,))
        return (row is None or row["topic_version"] != version
                or row["catalogue_version"] != self.catalogue.version)

    def tag(self, topic: dict[str, Any]) -> list[str]:
        """Tag one space and store the result. Returns the ids the model invented."""
        system = SPACE_SYSTEM.format(vocabulary=self.catalogue.prompt_block(),
                                     min_caps=MIN_PER_SPACE, max_caps=MAX_PER_SPACE)
        raw = self.llm.complete_json(system, _space_brief(self.cfg, topic),
                                     temperature=0.1, max_tokens=1200)
        rejected: list[str] = []
        caps = _clean_assignments((raw or {}).get("capabilities"), self.catalogue,
                                  MAX_PER_SPACE, rejected)
        if not caps:
            raise ValueError("no valid capability returned")
        with self.db.cursor() as cur:
            cur.execute(
                "INSERT OR REPLACE INTO topic_capabilities (opportunity_id, generated_at, topic_version, "
                "catalogue_version, capabilities, prompt_version, model_version, pipeline_version) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (topic["id"], dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                 topic["version"], self.catalogue.version, js(caps), PROMPT_VERSION_SPACES,
                 self.llm.cheap_model, self.cfg.pipeline_version))
        return rejected


def capabilities_for_topic(db: Database, topic_id: str,
                           version: int | None = None) -> dict[str, Any] | None:
    """A space's required capabilities joined to the offers that hold them.

    None when the space has not been tagged. `stale` says the space's version
    has moved on since tagging (the list may no longer match the evidence).
    """
    row = db.query_one("SELECT * FROM topic_capabilities WHERE opportunity_id = ?", (topic_id,))
    if row is None:
        return None
    catalogue = load_catalogue()
    holders = offers_by_capability()
    items = []
    for entry in unjs(row["capabilities"], []) or []:
        cap = catalogue.by_id.get(entry.get("id"))
        if cap is None:
            continue
        offers = holders.get(cap.id, [])
        items.append({
            "id": cap.id, "label": cap.label, "group": cap.group,
            "group_label": catalogue.group_label(cap.group), "definition": cap.definition,
            "role": entry.get("role", "supporting"), "why": entry.get("why", ""),
            "generic": cap.generic,
            "offers": offers[:8], "offer_count": len(offers),
            # Some offer relies on it. `portfolio_strength` says how: "core"
            # means Orange sells something BUILT on it, "supporting" only that
            # an offer touches it.
            "in_portfolio": bool(offers),
            "portfolio_strength": ("core" if any(o["role"] == "core" for o in offers)
                                   else "supporting" if offers else "none"),
        })
    core = [i for i in items if i["role"] == "core"]
    return {
        "generated_at": row["generated_at"],
        "stale": version is not None and row["topic_version"] != version,
        "catalogue_version": row["catalogue_version"],
        "items": items,
        "covered": sum(1 for i in items if i["in_portfolio"]),
        "total": len(items),
        "core_gaps": [i["id"] for i in core if not i["in_portfolio"]],
        # The adjacency reading: at least one CORE, non-generic capability of
        # the space is the core of some offer. Generic delivery capabilities
        # (consulting, integration...) are shared with almost every offer and
        # would make every space "adjacent".
        "adjacent": any(i["portfolio_strength"] == "core" and not i["generic"] for i in core),
        "adjacent_via": [i["id"] for i in core
                         if i["portfolio_strength"] == "core" and not i["generic"]],
        "offers_mapped": bool(holders),
    }
