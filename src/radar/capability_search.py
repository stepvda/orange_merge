"""Capability-seeded search: look for needs the portfolio's capabilities could
serve, outside what Orange already sells.

WHY. Collection is driven by the taxonomy grid, and the portfolio is used only
to REJECT candidates that restate an offer. Nothing points collection at the
neighbourhood of the portfolio — the needs a capability Orange already holds
could serve in a sector or use case no current offer addresses. This module
does that, in three steps:

  1. NEEDS    For one capability, the model is shown the offers already built
              on it (so it does not describe them again), the spaces already
              requiring it, and the taxonomy. It proposes adjacent needs, each
              a buyer problem in a named vertical and use case, with a few
              plain search terms. Brand names and "Orange" are stripped from
              the terms: searching for the offer finds the offer.
  2. SEARCH   The terms run through the connectors already trusted — each term
              rendered through the source's OWN query template (GDELT's
              qualifier, the market-action feeds' funding/M&A/partnership/
              launch templates, arXiv's field syntax); TED is searched by the
              CPV codes of the need's use case; EPO by text. Everything goes
              through the ordinary gate: dated, tiered, relevance-scored,
              typed. Each stored item carries `attributes.capability`.
  3. RECORD   Each need, its queries and its yield go to `capability_scouts`,
              so the approach can be measured (`radar capabilities report`).

Generation from a need is the existing brief path (Synthesiser.run_from_brief)
with an adjacency floor: the need is a search brief, never evidence.

Open web search (SearXNG, Tavily) was considered and rejected again here, for
the reasons recorded in config/sources.yaml (web_search): undated, untiered
pages that ingestion would drop.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

from .capabilities import Catalogue, load_catalogue, load_offer_map, offers_by_capability
from .config import Config
from .connectors import build_connector
from .db import Database, js, unjs
from .llm import LLMClient, LLMError
from .pipeline.ingest import IngestStats, Ingestor
from .pipeline.query_grid import _normalise_cpv, expand_source_params

log = logging.getLogger(__name__)

ProgressFn = Callable[[str], None]

#: Search terms the model may propose per need.
MAX_TERMS = 4
#: Bounds on the written need (a buyer problem, one sentence).
MIN_NEED_CHARS, MAX_NEED_CHARS = 40, 260
#: Words that make a term search for Orange's own material rather than the need.
_BRAND_RE = re.compile(r"\borange\b|\bOBS\b|\bOrange Business\b", re.IGNORECASE)


@dataclass
class Need:
    """One search unit: a capability and the terms it is searched with.

    (The name predates evidence-first generation, when a need was a planned
    buyer problem; now it is only what the search runs on.)
    """
    capability: str
    vertical: str = ""
    use_case: str = ""
    need: str = ""
    terms: list[str] = field(default_factory=list)
    brief: str = ""
    capabilities: list[str] = field(default_factory=list)

    @property
    def label(self) -> str:
        return f"{self.vertical}/{self.use_case}" if self.vertical else f"capability/{self.capability}"

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


TERMS_SYSTEM = """MOCK_KIND=capability_terms
You write search phrases that find MARKET EVIDENCE for capabilities Orange
Business already holds: buyers deploying, tendering for, or being forced (by a
regulation, an incident, a deadline, a cost) to acquire what the capability
delivers — and research on it. Aim at sectors and uses BEYOND the offers listed
for each capability; that is where new opportunity spaces are.

For each capability give {k} phrases of 2 to 4 words: the words a news
headline, a tender title or a paper title would actually contain (they are
searched as exact phrases). Vary the sector or use across one capability's
phrases. Plain words: no quotes, no boolean operators, no brand, vendor or
product names, never "Orange".

Return JSON: {{"terms": {{"<capability id>": ["...", "..."]}}}}"""

#: Offers named per capability in the terms prompt: enough to say what is
#: already sold, so the phrases can aim beyond it.
OFFERS_PER_CAPABILITY = 5
#: Search phrases per capability.
TERMS_PER_CAPABILITY = 3
TERMS_TEMPERATURE = 0.5


def _clean_terms(raw: Any, limit: int = MAX_TERMS) -> list[str]:
    out: list[str] = []
    for term in raw if isinstance(raw, list) else []:
        text = " ".join(re.sub(r'["“”()]|\b(AND|OR|NOT)\b', " ", str(term)).split())
        if not text or _BRAND_RE.search(text) or len(text) < 4 or len(text.split()) > 5:
            continue
        if text.lower() not in {t.lower() for t in out}:
            out.append(text)
    return out[:limit]


def terms_prompt(capability_ids: list[str], catalogue: Catalogue | None = None,
                 offer_map: dict[str, Any] | None = None,
                 k: int = TERMS_PER_CAPABILITY) -> tuple[str, str]:
    """(system, user) for the search-terms call; also what "Show prompt" shows."""
    catalogue = catalogue or load_catalogue()
    offer_map = offer_map if offer_map is not None else load_offer_map()
    holders = offers_by_capability(offer_map)
    lines = ["CAPABILITIES (id — label: definition | offers already built on it):"]
    for cap_id in capability_ids:
        cap = catalogue.by_id[cap_id]
        names = [h["name"] for h in holders.get(cap_id, [])[:OFFERS_PER_CAPABILITY]]
        lines.append(f"- {cap.id} — {cap.label}: {cap.definition} | offers: {', '.join(names) or 'none'}")
    return TERMS_SYSTEM.format(k=k), "\n".join(lines)


def capability_terms(llm: LLMClient, capability_ids: list[str], catalogue: Catalogue | None = None,
                     offer_map: dict[str, Any] | None = None) -> list[Need]:
    """One search unit per capability, with model-written market terms.

    A capability the model leaves out, or whose phrases are all rejected, falls
    back to its own label, so it is still searched.
    """
    catalogue = catalogue or load_catalogue()
    system, user = terms_prompt(capability_ids, catalogue, offer_map)
    try:
        raw = llm.complete_json(system, user, strong=True, temperature=TERMS_TEMPERATURE,
                                max_tokens=min(6000, 60 * len(capability_ids) + 400))
    except (LLMError, ValueError) as exc:
        log.warning("Search-terms call failed (%s); searching on capability labels.", exc)
        raw = {}
    by_cap = (raw or {}).get("terms") or {}
    out: list[Need] = []
    for cap_id in capability_ids:
        terms = _clean_terms(by_cap.get(cap_id) if isinstance(by_cap, dict) else None,
                             TERMS_PER_CAPABILITY) or [catalogue.label(cap_id)]
        out.append(Need(capability=cap_id, capabilities=[cap_id], terms=terms,
                        need=f"Market evidence for {catalogue.label(cap_id)}"))
    return out


# ---------------------------------------------------------------------------
# Evidence groups
# ---------------------------------------------------------------------------


@dataclass
class EvidenceGroup:
    """A cluster of capability-searched evidence, the unit a space is generated from."""
    key: str
    label: str
    keyphrases: list[str]
    capabilities: list[str]
    signal_ids: list[str]
    publishers: int
    covered: float
    score: float
    payload: dict[str, Any] = field(default_factory=dict, repr=False)
    #: Dated market events from the wider corpus added to the evidence.
    events: int = 0

    def summary(self) -> dict[str, Any]:
        return {"key": self.key, "label": self.label, "keyphrases": self.keyphrases[:6],
                "capabilities": self.capabilities, "signals": len(self.signal_ids),
                "events": self.events, "publishers": self.publishers,
                "covered": round(self.covered, 2)}


#: Signals per group handed to synthesis, as for a theme cluster: up to
#: GROUP_SIGNALS - EVENT_SIGNALS from the group itself, then the nearest
#: dated market events from the whole corpus.
GROUP_SIGNALS = 14
#: Capability search returns mostly research (81% technology-maturity items in
#: the 2026-12-01 test runs), and the critic rejects a why-now that is a trend
#: rather than a dated event. So each group is topped up with the corpus's
#: nearest buying signals, regulations, market moves and proof points.
EVENT_SIGNALS = 6
EVENT_TYPES = ("buying_signal", "regulation", "market_move", "proof_signal")
#: Similarity an event must reach to join a group: the brief-retrieval floor.
EVENT_FLOOR = 0.45
#: A group whose evidence is already mostly attached to live spaces is the
#: radar's existing ground, not a new space.
MAX_COVERED = 0.5


def evidence_groups(cfg: Config, db: Database, embedder, capability_ids: list[str],
                    since_days: int = 365, exclude: set[str] | None = None,
                    overlap=None, offer_threshold: float | None = None,
                    space_threshold: float | None = None) -> list[EvidenceGroup]:
    """Cluster the capability-searched evidence for the selected capabilities.

    Pool: signals stored by capability search (`attributes.scout`) for any of
    the selected capabilities, relevant, embedded, published in the window —
    including what earlier runs fetched, so evidence accumulates. Clustered
    with the theme stage's own algorithm and thresholds. A group needs three
    signals from at least two publishers, and is skipped when most of its
    evidence already backs live spaces. Ranked by publisher spread, then tier
    and recency.
    """
    import hashlib

    import numpy as np

    from .embeddings import Embedder
    from .pipeline.themes import ThemeExtractor

    selected = set(capability_ids)
    cutoff = (dt.date.today() - dt.timedelta(days=since_days)).isoformat()
    rows = db.query(
        "SELECT id, title, extract, publisher, published_at, signal_type, tier, geographies, url, "
        "embedding, attributes FROM signals WHERE json_extract(attributes, '$.scout') = 'capability' "
        "AND relevance >= 0.3 AND embedding IS NOT NULL AND published_at >= ?", (cutoff,))
    pool = []
    for row in rows:
        attrs = unjs(row["attributes"], {}) or {}
        caps = [c for c in (attrs.get("capabilities") or [attrs.get("capability")]) if c in selected]
        if caps:
            pool.append((row, caps))
    extractor = ThemeExtractor(cfg, db, embedder)
    if len(pool) < extractor.min_cluster_size:
        return []
    matrix = np.vstack([Embedder.from_blob(r["embedding"]) for r, _ in pool]).astype(np.float32)
    matrix /= np.maximum(np.linalg.norm(matrix, axis=1, keepdims=True), 1e-12)
    labels = extractor._cluster(matrix)

    # Dated market events from the whole corpus, to give each group a why-now.
    event_rows = db.query(
        "SELECT id, title, extract, publisher, published_at, signal_type, tier, geographies, url, "
        f"embedding FROM signals WHERE relevance >= 0.3 AND embedding IS NOT NULL AND published_at >= ? "
        f"AND signal_type IN ({','.join('?' * len(EVENT_TYPES))})", (cutoff, *EVENT_TYPES))
    if event_rows:
        events = np.vstack([Embedder.from_blob(r["embedding"]) for r in event_rows]).astype(np.float32)
        events /= np.maximum(np.linalg.norm(events, axis=1, keepdims=True), 1e-12)
    else:
        events = np.zeros((0, matrix.shape[1]), dtype=np.float32)

    attached = {r["signal_id"] for r in db.query(
        "SELECT os.signal_id FROM opportunity_signals os JOIN opportunity_spaces o "
        "ON o.id = os.opportunity_id WHERE o.merged_into IS NULL "
        "AND o.state IN ('active','watchlist','fading','candidate')")}
    groups: list[EvidenceGroup] = []
    for label in sorted({int(l) for l in labels if l >= 0}):
        index = [i for i, l in enumerate(labels) if l == label]
        members = [pool[i][0] for i in index]
        publishers = {m["publisher"] for m in members}
        if len(members) < extractor.min_cluster_size or len(publishers) < 2:
            continue
        covered = sum(1 for m in members if m["id"] in attached) / len(members)
        if covered > MAX_COVERED:
            continue
        key = hashlib.sha1(",".join(sorted(m["id"] for m in members)).encode()).hexdigest()[:12]
        if exclude and key in exclude:
            continue
        counts: dict[str, int] = {}
        for i in index:
            for cap in pool[i][1]:
                counts[cap] = counts.get(cap, 0) + 1
        caps = [c for c, _ in sorted(counts.items(), key=lambda kv: -kv[1])][:3]
        centroid = matrix[index].mean(axis=0)
        centroid /= max(float(np.linalg.norm(centroid)), 1e-12)
        sims = matrix[index] @ centroid
        member_ids = {pool[i][0]["id"] for i in index}
        near: list[tuple[int, float]] = []
        if len(events):
            event_sims = events @ centroid
            for j in np.argsort(-event_sims)[: EVENT_SIGNALS * 3]:
                if float(event_sims[j]) < EVENT_FLOOR or len(near) >= EVENT_SIGNALS:
                    break
                if event_rows[int(j)]["id"] not in member_ids:
                    near.append((int(j), float(event_sims[j])))
        ordered = sorted(zip(index, sims), key=lambda t: (int(pool[t[0]][0]["tier"] or 4),
                                                          -float(t[1])))[:GROUP_SIGNALS - len(near)]
        signals, similarities = [], []
        for i, sim in ordered:
            row = dict(pool[i][0])
            row.pop("embedding", None)
            row.pop("attributes", None)
            signals.append(row)
            similarities.append(round(float(sim), 3))
        for j, sim in near:
            row = dict(event_rows[j])
            row.pop("embedding", None)
            signals.append(row)
            similarities.append(round(sim, 3))
        keyphrases = extractor._keyphrases(members)
        newest = max(str(m["published_at"] or "") for m in members)
        good_tier = sum(1 for m in members if int(m["tier"] or 4) <= 2) / len(members)
        recency = 1.0 if newest >= (dt.date.today() - dt.timedelta(days=90)).isoformat() else 0.6
        # A group with dated events nearby can carry a why-now; one without
        # is research only, and the critic rejects a trend as a trigger.
        event_factor = 0.5 + 0.5 * min(len(near), 3) / 3
        score = min(len(publishers), 8) * (0.5 + good_tier) * recency * event_factor
        groups.append(EvidenceGroup(
            key=key, label=", ".join(keyphrases[:4]) or members[0]["title"][:80],
            keyphrases=keyphrases, capabilities=caps, signal_ids=[m["id"] for m in members],
            publishers=len(publishers), covered=covered, score=score,
            payload={"cluster_id": f"capability-group-{key}", "label": ", ".join(keyphrases[:4]),
                     "keyphrases": js(keyphrases), "signals": signals,
                     "similarities": similarities},
            events=len(near)))
    groups.sort(key=lambda g: (-g.score, -len(g.signal_ids)))
    if groups and (overlap is not None or space_threshold is not None):
        groups = _drop_known_ground(db, embedder, groups, overlap, offer_threshold, space_threshold)
    return groups


def _group_text(group: EvidenceGroup) -> str:
    titles = [str(s.get("title") or "") for s in group.payload.get("signals", [])[:3]]
    return f"{', '.join(group.keyphrases[:6])}. " + " ".join(titles)


def _drop_known_ground(db: Database, embedder, groups: list[EvidenceGroup], overlap,
                       offer_threshold: float | None,
                       space_threshold: float | None) -> list[EvidenceGroup]:
    """Skip groups that already look like an offer or a live space.

    In the first evidence-first test run, 9 of 29 candidates came from three
    drone-detection groups and were rejected for restating Orange Drone 360:
    a model call each to learn what the group's own words already said. The
    group's themes and lead titles are compared with the offers
    (`offer_threshold`) and with the statements of live spaces
    (`space_threshold`); a group that matches either is not generated. Group
    text (keyphrases and news titles) scores lower against an offer than a
    candidate statement does, so its threshold is lower than the 0.70 the
    statements are held to (see settings: capabilities.group_offer_threshold).
    """
    import numpy as np

    texts = [_group_text(g) for g in groups]
    vectors = np.asarray(embedder.encode(texts), dtype=np.float32)
    vectors /= np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-12)
    space_vecs = None
    if space_threshold is not None:
        statements = [r["statement"] for r in db.query(
            "SELECT statement FROM opportunity_spaces WHERE merged_into IS NULL "
            "AND state IN ('active','watchlist','fading','candidate')")]
        if statements:
            space_vecs = np.asarray(embedder.encode(statements), dtype=np.float32)
            space_vecs /= np.maximum(np.linalg.norm(space_vecs, axis=1, keepdims=True), 1e-12)
    kept: list[EvidenceGroup] = []
    for group, vector in zip(groups, vectors):
        if overlap is not None and getattr(overlap, "vectors", None) is not None and len(overlap.offers):
            sims = overlap.vectors @ vector
            best = int(np.argmax(sims))
            if float(sims[best]) >= (offer_threshold or overlap.threshold):
                log.info("Group %r skipped: looks like offer %r (%.2f)", group.label,
                         overlap.offers[best].get("name"), float(sims[best]))
                continue
        if space_vecs is not None and float(np.max(space_vecs @ vector)) >= space_threshold:
            log.info("Group %r skipped: a live space already covers it", group.label)
            continue
        kept.append(group)
    return kept


def group_brief(catalogue: Catalogue, group: EvidenceGroup, max_chars: int = 600) -> str:
    """The steer a group is generated under. Broad on purpose: the buyer, the
    use case and the technology are for the evidence to supply."""
    labels = [catalogue.label(c).lower() for c in group.capabilities]
    joined = labels[0] if len(labels) == 1 else ", ".join(labels[:-1]) + " and " + labels[-1]
    text = (f"An opportunity space for the buyer and the need this evidence shows, delivered with "
            f"{joined} — capabilities Orange Business already holds. Take the buyer segment, the "
            f"concrete technology and what forces the buyer to act now from the evidence itself. "
            f"Evidence themes: {', '.join(group.keyphrases[:6])}.")
    text = " ".join(text.split())
    return text if len(text) <= max_chars else text[: max_chars - 1].rstrip() + "…"


def search_rotation(db: Database, capability_ids: list[str], count: int,
                    catalogue: Catalogue | None = None) -> list[str]:
    """Which selected capabilities to search next: non-generic, held by an
    offer, least recently searched first, then the least covered by spaces."""
    catalogue = catalogue or load_catalogue()
    holders = offers_by_capability()
    last = {r["capability_id"]: r["last"] for r in db.query(
        "SELECT capability_id, MAX(run_at) AS last FROM capability_scouts "
        "WHERE json_array_length(json_extract(need, '$.terms')) > 0 GROUP BY capability_id")}
    candidates = [c for c in capability_ids
                  if c in catalogue and not catalogue.by_id[c].generic and holders.get(c)]
    candidates.sort(key=lambda c: (last.get(c) or "", len(holders.get(c, []))))
    return candidates[:count]


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------


def render_queries(source: dict[str, Any], terms: list[str]) -> tuple[list[str], dict[str, str]]:
    """Terms through the source's own taxonomy template(s): (queries, tags).

    A source with `templates` (the market-action feeds) yields one query per
    term and template, tagged with the template's name so items carry
    `event_kind` exactly as on a refresh. A source with no template searches the
    plain term.
    """
    spec = ((source.get("params") or {}).get("queries_from_taxonomy")) or {}
    if not isinstance(spec, dict):
        spec = {}
    queries: list[str] = []
    tags: dict[str, str] = {}
    if spec.get("templates"):
        for term in terms:
            for tag, template in dict(spec["templates"]).items():
                query = str(template).format(term=term)
                queries.append(query)
                tags[query] = str(tag)
    else:
        template = str(spec.get("template") or "{term}")
        queries = [template.format(term=term) for term in terms]
    return queries, tags


def _source_params(cfg: Config, source: dict[str, Any], need: Need,
                   terms: list[str]) -> dict[str, Any] | None:
    """The params one source is called with for one need, or None to skip it."""
    params = dict(source.get("params") or {})
    connector = source.get("connector")
    if connector == "ted":
        item = next((u for u in cfg.use_cases if u.id == need.use_case), None)
        hints = (item.get("cpv") or []) if item is not None else []
        codes = list(dict.fromkeys(c for c in (_normalise_cpv(x) for x in hints) if c))
        if not codes:
            return None
        params["cpv_groups"] = [{"label": need.use_case, "cpv": codes, "use_case": need.use_case}]
        return params
    if connector == "patents":
        # The market pass only: Orange's own filings are not adjacency evidence.
        params["cpc_groups"] = []
        params["queries"] = list(terms)
        return params
    queries, tags = render_queries(source, terms)
    params["queries"] = queries
    params.pop("query_tags", None)
    if tags:
        params["query_tags"] = tags
    return params


def scout_need(cfg: Config, db: Database, llm: LLMClient, need: Need, refresh_id: str,
               job_id: str | None = None, embedder=None, classify: bool = True,
               progress: ProgressFn | None = None) -> dict[str, Any]:
    """One need through `scout_needs`."""
    return scout_needs(cfg, db, llm, [need], refresh_id, job_id=job_id, embedder=embedder,
                       classify=classify, progress=progress)[0]


def scout_needs(cfg: Config, db: Database, llm: LLMClient, needs: list[Need], refresh_id: str,
                job_id: str | None = None, embedder=None, classify: bool = True,
                progress: ProgressFn | None = None,
                on_search: Callable[[int, int], None] | None = None) -> list[dict[str, Any]]:
    """Run every need's terms through the configured sources, concurrently.

    Every (need, source) pair is one job in a thread pool, the way a refresh
    collects (Ingestor.collect): the calls are network-bound and independent,
    so run one after another a run takes the SUM of their latencies, which in
    the 2026-12-01 run was about six minutes a need. One HttpSession is shared
    by all of them, so per-host pacing still holds across needs and a host
    whose circuit breaker opens stays closed for the rest of the run instead of
    being retried need after need.

    Database writes stay on this thread, in completion order: SQLite takes one
    writer and dedup is a read-modify-write. Classification and embedding run
    once, after everything is stored. A refresh passes `classify=False` and
    lets its own classify and themes stages do that.

    Returns one result per need, in the order given.
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed

    def say(message: str) -> None:
        log.info(message)
        if progress:
            progress(message)

    conf = (cfg.settings.get("capabilities") or {}).get("scout") or {}
    source_ids = list(conf.get("sources") or [])
    default_terms = int(conf.get("max_terms_per_source", 3))
    per_source = dict(conf.get("max_terms_by_source") or {})
    since_days = int(conf.get("since_days", 365))
    since_by_source = dict(conf.get("since_days_by_source") or {})
    params_by_source = dict(conf.get("params_by_source") or {})
    deadline = float(conf.get("source_timeout_seconds", 180))
    workers = int(conf.get("max_parallel", 8))
    enabled = {s["id"]: s for s in cfg.enabled_sources()}

    ingestor = Ingestor(cfg, db, llm)
    reference_date = dt.date.today()
    state = [{"stats": IngestStats(), "by_source": {}, "queries": {}, "pending": 0}
             for _ in needs]

    jobs: list[tuple[int, dict[str, Any], Any, int]] = []
    for index, need in enumerate(needs):
        for source_id in source_ids:
            base = enabled.get(source_id)
            if base is None:
                continue  # disabled or unknown: the refresh would not use it either
            terms = need.terms[: int(per_source.get(source_id, default_terms))]
            source = expand_source_params(cfg, dict(base))
            params = _source_params(cfg, source, need, terms)
            if params is None:
                continue
            params.update(params_by_source.get(source_id) or {})
            source = {**source, "params": params}
            connector = build_connector(source, ingestor.session, ingestor.max_extract)
            if connector is None:
                continue
            state[index]["queries"][source_id] = list(params.get("queries") or []) or \
                [f"CPV {','.join(g['cpv'])}" for g in params.get("cpv_groups") or []]
            state[index]["pending"] += 1
            jobs.append((index, source, connector, int(since_by_source.get(source_id, since_days))))

    def fetch(job):
        index, source, connector, window = job
        try:
            return index, source, _collect_with_deadline(connector, reference_date, window, deadline), None
        except Exception as exc:  # noqa: BLE001 — one dead source must not stop the search
            return index, source, [], f"{type(exc).__name__}"

    say(f"Searching {len(jobs)} source quer{'y' if len(jobs) == 1 else 'ies'} for "
        f"{len(needs)} need(s), {min(workers, max(1, len(jobs)))} at a time…")
    finished = 0
    if on_search:
        on_search(0, len(jobs))
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(jobs) or 1)),
                            thread_name_prefix="capability-scout") as pool:
        futures = [pool.submit(fetch, job) for job in jobs]
        for future in as_completed(futures):
            finished += 1
            if on_search:
                on_search(finished, len(jobs))
            index, source, items, error = future.result()
            need, entry = needs[index], state[index]
            if items is None:
                say(f"  {source['id']}: no answer within {deadline:.0f}s for {need.label}, skipped")
            elif error:
                say(f"  {source['id']}: unavailable ({error})")
            else:
                tag = {"capability": need.capability, "capabilities": list(need.capabilities),
                       "scout": "capability", "scout_need": need.label}
                for item in items:
                    item.attributes = {**(item.attributes or {}), **tag}
                before = entry["stats"].new_signals
                # Serial write, on this thread only.
                ingestor._store(items, source, refresh_id, entry["stats"])
                entry["by_source"][source["id"]] = entry["stats"].new_signals - before
            entry["pending"] -= 1
            if entry["pending"] == 0:
                say(f"  {need.label}: {entry['stats'].new_signals} new item(s) "
                    f"from {sum(1 for v in entry['by_source'].values() if v)} source(s)")

    total = sum(e["stats"].new_signals for e in state)
    extra: dict[str, Any] = {}
    if classify and total:
        say(f"{total} new item(s) stored. Gating, classifying and embedding them…")
        extra["classified"] = ingestor.classify(refresh_id)
        if embedder is not None:
            from .scouting import _embed_new
            extra["embedded"] = _embed_new(db, embedder)

    results: list[dict[str, Any]] = []
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    with db.cursor() as cur:
        for need, entry in zip(needs, state):
            stats = entry["stats"]
            cur.execute(
                "INSERT INTO capability_scouts (capability_id, run_at, refresh_id, job_id, need, queries, "
                "by_source, stored) VALUES (?,?,?,?,?,?,?,?)",
                (need.capability, now, refresh_id, job_id, js(need.as_dict()), js(entry["queries"]),
                 js(entry["by_source"]), stats.new_signals))
            results.append({"need": need.as_dict(), "stored": stats.new_signals,
                            "fetched": stats.fetched, "duplicates": stats.duplicates,
                            "by_source": entry["by_source"], "queries": entry["queries"],
                            "scout_id": cur.lastrowid, **extra})
    return results


def _collect_with_deadline(connector, reference_date: dt.date, since_days: int,
                           deadline: float) -> list | None:
    """Run one connector with a wall-clock limit; None when it overran.

    A connector retries with backoff on its own, which is right for a refresh
    and wrong for a run somebody is watching: during the first pilot EPO
    dropped connections and one source held the run for hours. The worker is a
    daemon thread, so an overrun is abandoned rather than waited for; nothing it
    fetches afterwards is stored, because storing happens here, after the join.
    """
    import threading

    box: dict[str, Any] = {}

    def work() -> None:
        try:
            box["items"] = list(connector.collect(reference_date, since_days))
        except Exception as exc:  # noqa: BLE001 — re-raised in the caller's thread
            box["error"] = exc

    thread = threading.Thread(target=work, name="capability-scout-source", daemon=True)
    thread.start()
    thread.join(deadline)
    if thread.is_alive():
        return None
    if "error" in box:
        raise box["error"]
    return box.get("items", [])


def record_outcome(db: Database, scout_id: int | None, created: list[str], updated: list[str]) -> None:
    """What generation made of one need — the second half of the measurement."""
    if not scout_id:
        return
    with db.cursor() as cur:
        cur.execute("UPDATE capability_scouts SET created_ids = ?, updated_ids = ? WHERE id = ?",
                    (js(list(created)), js(list(updated)), scout_id))


def refresh_scout(cfg: Config, db: Database, llm: LLMClient, refresh_id: str) -> dict[str, Any]:
    """The `capability_scout` refresh stage: a few capabilities per run, in rotation.

    Searches only; the refresh's own classify and themes stages gate, embed and
    cluster what it stores, and capability runs on the Generate screen group it.
    """
    conf = (cfg.settings.get("capabilities") or {}).get("refresh_scout") or {}
    if not conf.get("enabled", False):
        return {"skipped": "disabled in settings (capabilities.refresh_scout.enabled)"}
    if not load_offer_map().get("offers"):
        return {"skipped": "no offer capability mapping — run `radar capabilities map-offers`"}
    db.init_schema()
    catalogue = load_catalogue()
    chosen = search_rotation(db, [c.id for c in catalogue.items],
                             int(conf.get("capabilities_per_run", 3)), catalogue)
    if not chosen:
        return {"capabilities": [], "searched": 0, "stored": 0}
    units = capability_terms(llm, chosen, catalogue)
    found = scout_needs(cfg, db, llm, units, refresh_id, classify=False)
    return {"capabilities": chosen, "searched": len(found),
            "stored": sum(f["stored"] for f in found)}


# ---------------------------------------------------------------------------
# Measurement
# ---------------------------------------------------------------------------


def report(cfg: Config, db: Database) -> dict[str, Any]:
    """Is capability-seeded search producing evidence, and spaces near the portfolio?

    Per capability: offers built on it, live spaces requiring it, needs scouted,
    items stored, how many cleared the relevance bar the theme stage clusters
    on, and spaces created. Overall: how many tagged spaces are ADJACENT (one
    of their core capabilities is the core of some offer).
    """
    from .capabilities import capabilities_for_topic

    db.init_schema()
    catalogue = load_catalogue()
    holders = offers_by_capability()
    # The bar ThemeExtractor.run clusters on (its `min_relevance` default).
    floor = 0.3

    signal_rows = db.query(
        "SELECT json_extract(attributes, '$.capability') AS cap, COUNT(*) AS n, "
        "SUM(CASE WHEN relevance >= ? THEN 1 ELSE 0 END) AS kept FROM signals "
        "WHERE json_extract(attributes, '$.scout') = 'capability' GROUP BY cap", (floor,))
    signals = {r["cap"]: (r["n"], r["kept"] or 0) for r in signal_rows}
    scouts = db.query("SELECT capability_id, need, stored, created_ids FROM capability_scouts")
    per_scout: dict[str, dict[str, Any]] = {}
    for r in scouts:
        entry = per_scout.setdefault(r["capability_id"], {"needs": 0, "created": []})
        entry["needs"] += 1
        entry["created"] += unjs(r["created_ids"], []) or []

    spaces = db.query("SELECT id, version FROM opportunity_spaces WHERE merged_into IS NULL "
                      "AND state IN ('active','watchlist','fading','candidate')")
    required: dict[str, int] = {}
    tagged = adjacent = 0
    for row in spaces:
        caps = capabilities_for_topic(db, row["id"], row["version"])
        if not caps:
            continue
        tagged += 1
        adjacent += 1 if caps["adjacent"] else 0
        for item in caps["items"]:
            required[item["id"]] = required.get(item["id"], 0) + 1

    rows = []
    for cap in catalogue.items:
        n, kept = signals.get(cap.id, (0, 0))
        scout = per_scout.get(cap.id, {"needs": 0, "created": []})
        rows.append({"id": cap.id, "label": cap.label, "group": catalogue.group_label(cap.group),
                     "offers": len(holders.get(cap.id, [])),
                     "core_offers": sum(1 for h in holders.get(cap.id, []) if h["role"] == "core"),
                     "spaces_requiring": required.get(cap.id, 0),
                     "needs_scouted": scout["needs"], "signals_stored": n, "signals_relevant": kept,
                     "spaces_created": len(set(scout["created"]))})
    return {
        "catalogue_version": catalogue.version,
        "offers_mapped": len((load_offer_map().get("offers") or {})),
        "spaces_live": len(spaces), "spaces_tagged": tagged, "spaces_adjacent": adjacent,
        "relevance_floor": floor,
        "capabilities": rows,
    }


def format_report(data: dict[str, Any]) -> str:
    lines = [
        f"Capability catalogue {data['catalogue_version']}: {data['offers_mapped']} offer(s) mapped; "
        f"{data['spaces_tagged']}/{data['spaces_live']} live space(s) tagged, "
        f"{data['spaces_adjacent']} adjacent to the portfolio (a core capability is the core of some offer).",
        "",
        f"{'capability':44} {'offers':>6} {'core':>5} {'spaces':>6} {'needs':>5} {'stored':>6} "
        f"{'relev.':>6} {'new sp.':>7}",
    ]
    for r in data["capabilities"]:
        lines.append(f"{r['label'][:44]:44} {r['offers']:>6} {r['core_offers']:>5} {r['spaces_requiring']:>6} "
                     f"{r['needs_scouted']:>5} {r['signals_stored']:>6} {r['signals_relevant']:>6} "
                     f"{r['spaces_created']:>7}")
    lines.append("")
    lines.append(f"relev. = stored items with relevance >= {data['relevance_floor']} "
                 f"(what the theme stage clusters).")
    return "\n".join(lines)


def dump(data: Any) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False)
