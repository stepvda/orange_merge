"""Capabilities: the closed vocabulary, the offer and space mappings, and the
capability-seeded search (radar.capabilities, radar.capability_search).

The model is scripted throughout: these tests hold the line on what the code
does with an answer — keeps only vocabulary ids, orders core first, joins a
space's capabilities to the offers that hold them, renders search terms through
each source's own template, and keeps brand names out of the queries.
"""

from __future__ import annotations

import json

import pytest

from radar import capabilities as caps
from radar import capability_search as cs
from radar.config import get_config
from radar.db import Database, js
from radar.llm import LLMClient
from radar.pipeline.synthesis import Candidate, SynthesisStats, Synthesiser
from radar.portfolio_overlap import OfferMatch


@pytest.fixture(scope="module")
def cfg():
    return get_config()


@pytest.fixture()
def db(tmp_path):
    database = Database(tmp_path / "test.db")
    database.init_schema()
    return database


class ScriptedLLM(LLMClient):
    def __init__(self, payload):
        super().__init__(provider="mock")
        self.payload = payload
        self.cheap_model = "scripted-cheap"
        self.calls_seen: list[tuple[str, str]] = []

    def complete_json(self, system, user, **kwargs):  # noqa: D102
        self.calls_seen.append((system, user))
        return self.payload(system, user) if callable(self.payload) else self.payload


def _space(db, topic_id="OS900", version=1):
    with db.cursor() as cur:
        cur.execute(
            "INSERT INTO opportunity_spaces (id, version, vertical, use_case, technology, statement, "
            "state, first_seen, last_refresh, pipeline_version) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (topic_id, version, "manufacturing", "predictive_maintenance", "edge_computing",
             "Plant operators predicting machine failures on brownfield lines with edge analytics",
             "active", "2026-11-01", "R-1", "0.1.0"))


# --------------------------------------------------------------- vocabulary


def test_the_shipped_catalogue_is_valid(cfg):
    catalogue = caps.load_catalogue()
    assert catalogue.validate(cfg) == []
    assert len(catalogue.items) >= 30
    assert "wan_networking" in catalogue


def test_assignments_keep_known_ids_once_and_put_core_first():
    catalogue = caps.load_catalogue()
    rejected: list[str] = []
    out = caps._clean_assignments([
        {"id": "network_operations", "role": "supporting", "why": "runs it"},
        {"id": "invented_capability", "role": "core"},
        {"id": "wan_networking", "role": "CORE", "why": "  the  network "},
        {"id": "wan_networking", "role": "supporting"},
        {"id": "field_engineering", "role": "unclear"},
    ], catalogue, limit=5, rejected=rejected)
    assert [e["id"] for e in out] == ["wan_networking", "network_operations", "field_engineering"]
    assert out[0] == {"id": "wan_networking", "role": "core", "why": "the network"}
    assert out[2]["role"] == "supporting"          # unknown role defaults, never invents
    assert rejected == ["invented_capability"]


# ------------------------------------------------------------------- offers


def test_widget_text_reads_expresso_rich_fields():
    value = [{"html": "<p>Managed <b>SD-WAN</b> &amp; security</p>"},
             {"content": [{"introduction": "Over 100 countries"}]}]
    assert caps._widget_text(value, 200) == "Managed SD-WAN & security Over 100 countries"


def test_offer_mapping_is_written_and_skipped_when_unchanged(tmp_path, monkeypatch):
    portfolio = {"offers": {
        "o1": {"name": "Flexible SD-WAN", "headline": "Managed SD-WAN", "svps": ["DI"]},
        "o2": {"name": "Business Talk", "headline": "IP telephony", "svps": ["DW"]},
    }}
    monkeypatch.setattr(caps, "portfolio_offer_texts", lambda p: {
        oid: {"name": o["name"], "svps": o["svps"], "headline": o["headline"],
              "text": f"Name: {o['name']}", "source": "snapshot"} for oid, o in p["offers"].items()})

    def answer(system, user):
        assert "MOCK_KIND=offer_capabilities" in system
        return {"offers": [
            {"id": "o1", "capabilities": [{"id": "wan_networking", "role": "core", "why": "is SD-WAN"}]},
            {"id": "o2", "capabilities": [{"id": "unified_communications_cap", "role": "core"}]},
        ]}

    llm = ScriptedLLM(answer)
    path = tmp_path / "offer_capabilities.json"
    stats = caps.OfferCapabilityMapper(llm, path=path).run(portfolio)
    assert stats["mapped"] == 2 and stats["failed"] == 0
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored["offers"]["o1"]["capabilities"][0]["id"] == "wan_networking"
    assert stored["offers"]["o1"]["headline"] == "Managed SD-WAN"

    again = caps.OfferCapabilityMapper(llm, path=path).run(portfolio)
    assert again["pending"] == 0 and len(llm.calls_seen) == 1


def test_attach_overlays_capabilities_without_mutating_the_payload(tmp_path):
    path = tmp_path / "offer_capabilities.json"
    path.write_text(json.dumps({"offers": {"o1": {"name": "X", "capabilities": [
        {"id": "wan_networking", "role": "core", "why": ""}]}}}), encoding="utf-8")
    portfolio = {"offers": {"o1": {"name": "X"}, "o2": {"name": "Y"}}}
    out = caps.attach_to_portfolio(portfolio, path)
    assert out["offers"]["o1"]["capabilities"][0]["id"] == "wan_networking"
    assert "capabilities" not in out["offers"]["o2"]
    assert "capabilities" not in portfolio["offers"]["o1"]
    assert out["capabilities"]["mapped_offers"] == 1


# ------------------------------------------------------------------- spaces


def test_a_space_is_tagged_joined_to_offers_and_marked_adjacent(cfg, db, tmp_path, monkeypatch):
    _space(db)
    llm = ScriptedLLM({"capabilities": [
        {"id": "edge_infrastructure", "role": "core", "why": "analytics run on site"},
        {"id": "machine_learning_analytics", "role": "core", "why": "failure models"},
        {"id": "field_engineering", "role": "supporting", "why": "sensors installed"},
    ]})
    stats = caps.SpaceCapabilityTagger(cfg, db, llm).run()
    assert stats["tagged"] == 1

    offer_map = {"offers": {
        "o1": {"name": "Edge Box", "capabilities": [{"id": "edge_infrastructure", "role": "core"}]},
        "o2": {"name": "Field Ops", "capabilities": [{"id": "field_engineering", "role": "supporting"}]},
    }}
    monkeypatch.setattr(caps, "load_offer_map", lambda *a, **k: offer_map)
    result = caps.capabilities_for_topic(db, "OS900", version=1)
    by_id = {i["id"]: i for i in result["items"]}
    assert by_id["edge_infrastructure"]["portfolio_strength"] == "core"
    assert by_id["field_engineering"]["portfolio_strength"] == "supporting"
    assert by_id["machine_learning_analytics"]["in_portfolio"] is False
    assert result["covered"] == 2 and result["total"] == 3
    assert result["core_gaps"] == ["machine_learning_analytics"]
    assert result["adjacent"] is True
    assert result["stale"] is False
    assert caps.capabilities_for_topic(db, "OS900", version=2)["stale"] is True


def test_tagging_is_skipped_when_current_and_redone_when_the_space_moves(cfg, db):
    _space(db)
    llm = ScriptedLLM({"capabilities": [{"id": "edge_infrastructure", "role": "core", "why": "x"}]})
    tagger = caps.SpaceCapabilityTagger(cfg, db, llm)
    tagger.run()
    assert tagger.run()["skipped_current"] == 1
    with db.cursor() as cur:
        cur.execute("UPDATE opportunity_spaces SET version = 2 WHERE id = 'OS900'")
    assert tagger.run()["tagged"] == 1


def test_an_answer_with_no_valid_capability_is_a_failure_not_an_empty_row(cfg, db):
    _space(db)
    llm = ScriptedLLM({"capabilities": [{"id": "made_up", "role": "core"}]})
    stats = caps.SpaceCapabilityTagger(cfg, db, llm).run()
    assert stats["failed"] == 1
    assert caps.capabilities_for_topic(db, "OS900") is None


# ------------------------------------------------------------ search & needs


def test_search_terms_are_cleaned_and_a_silent_capability_falls_back_to_its_label(monkeypatch):
    monkeypatch.setattr(cs, "load_offer_map", lambda *a, **k: {"offers": {}})
    llm = ScriptedLLM({"terms": {
        "wan_networking": ['"clinic network" AND imaging', "Orange SD-WAN", "pharmacy chain connectivity"],
    }})
    units = cs.capability_terms(llm, ["wan_networking", "lan_wifi"])
    assert units[0].terms == ["clinic network imaging", "pharmacy chain connectivity"]
    assert units[1].terms == ["LAN and Wi-Fi"]                      # left out by the model
    assert units[0].label == "capability/wan_networking"
    system, user = llm.calls_seen[0]
    assert "MOCK_KIND=capability_terms" in system and "- lan_wifi — LAN and Wi-Fi" in user


def _signal(db, sid, title, vector, publisher, caps, tier=2, days_old=10):
    import datetime as dt
    import numpy as np
    from radar.embeddings import Embedder
    with db.cursor() as cur:
        cur.execute(
            "INSERT INTO signals (id, source_id, publisher, title, url, published_at, ingested_at, "
            "language, geographies, signal_type, tier, extract, attributes, relevance, embedding, "
            "pipeline_version) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (sid, "google_news", publisher, title, f"https://x.test/{sid}",
             (dt.date.today() - dt.timedelta(days=days_old)).isoformat(), "2026-12-01", "en", "[]",
             "trend", tier, f"{title} extract",
             js({"scout": "capability", "capability": caps[0], "capabilities": caps}),
             0.8, Embedder.to_blob(np.asarray(vector, dtype=np.float32)), "0.1.0"))


def test_evidence_groups_cluster_capability_evidence_and_skip_covered_ground(cfg, db):
    import numpy as np
    rng = np.random.default_rng(0)
    a, b = np.zeros(16), np.zeros(16)
    a[0], b[1] = 1.0, 1.0
    for i in range(5):     # group A: five publishers, nothing attached to a space
        _signal(db, f"SIG-a{i}", f"cold chain sms alerts {i}", a + rng.normal(0, .01, 16),
                f"pub{i}", ["business_messaging"])
    for i in range(4):     # group B: its evidence already backs a live space
        _signal(db, f"SIG-b{i}", f"rail incident hotline {i}", b + rng.normal(0, .01, 16),
                f"pub{i}", ["contact_centre"])
    _space(db, "OS901")
    with db.cursor() as cur:
        for i in range(4):
            cur.execute("INSERT INTO opportunity_signals (opportunity_id, signal_id, attached_at, refresh_id) "
                        "VALUES ('OS901', ?, '2026-12-01', 'R')", (f"SIG-b{i}",))

    class NoEmbed:
        def encode(self, texts):
            raise AssertionError("groups must reuse the stored embeddings")

    groups = cs.evidence_groups(cfg, db, NoEmbed(), ["business_messaging", "contact_centre"])
    assert len(groups) == 1
    group = groups[0]
    assert group.capabilities == ["business_messaging"] and group.publishers == 5
    assert {s["id"] for s in group.payload["signals"]} == {f"SIG-a{i}" for i in range(5)}
    assert cs.evidence_groups(cfg, db, NoEmbed(), ["contact_centre"]) == []   # selection filters
    assert cs.evidence_groups(cfg, db, NoEmbed(), ["business_messaging"], exclude={group.key}) == []

    brief = cs.group_brief(caps.load_catalogue(), group)
    assert brief.startswith("An opportunity space for the buyer and the need this evidence shows")
    assert "business messaging and cpaas" in brief


def test_search_rotation_takes_held_specific_capabilities_least_recently_searched(cfg, db, monkeypatch):
    monkeypatch.setattr(cs, "offers_by_capability", lambda *a, **k: {
        "wan_networking": [{"id": "o1", "name": "A", "role": "core"}],
        "lan_wifi": [{"id": "o2", "name": "B", "role": "core"}],
        "consulting_solution_design": [{"id": "o3", "name": "C", "role": "core"}]})
    with db.cursor() as cur:
        cur.execute("INSERT INTO capability_scouts (capability_id, run_at, need) VALUES (?,?,?)",
                    ("wan_networking", "2026-11-30T10:00:00+00:00", js({"terms": ["x"]})))
        # A group record (no terms) is not a search and must not count as one.
        cur.execute("INSERT INTO capability_scouts (capability_id, run_at, need) VALUES (?,?,?)",
                    ("lan_wifi", "2026-12-01T10:00:00+00:00", js({"label": "g"})))
    order = cs.search_rotation(db, ["wan_networking", "lan_wifi", "consulting_solution_design",
                                    "drone_airspace"], 5)
    assert order == ["lan_wifi", "wan_networking"]


def test_terms_are_rendered_through_each_sources_own_template():
    gdelt = {"params": {"queries_from_taxonomy": {"template": '"{term}" AND (enterprise OR deployment)'}}}
    queries, tags = cs.render_queries(gdelt, ["private 5G port"])
    assert queries == ['"private 5G port" AND (enterprise OR deployment)'] and tags == {}

    actions = {"params": {"queries_from_taxonomy": {"templates": {
        "funding": '"{term}" raises', "launch": '"{term}" launches'}}}}
    queries, tags = cs.render_queries(actions, ["port automation"])
    assert queries == ['"port automation" raises', '"port automation" launches']
    assert tags['"port automation" launches'] == "launch"

    assert cs.render_queries({"params": {}}, ["plain"]) == (["plain"], {})


def test_ted_is_searched_by_the_needs_use_case_cpv_codes(cfg):
    with_cpv = next(u for u in cfg.use_cases if u.get("cpv"))
    need = cs.Need(capability="wan_networking", vertical="public_sector", use_case=with_cpv.id,
                   need="n" * 50, terms=["x"])
    params = cs._source_params(cfg, {"connector": "ted", "params": {"cpv_groups": [{"label": "old"}]}},
                               need, ["x"])
    assert params["cpv_groups"][0]["use_case"] == with_cpv.id
    assert all(len(code) == 8 for code in params["cpv_groups"][0]["cpv"])

    patents = cs._source_params(cfg, {"connector": "patents", "params": {"cpc_groups": [1]}}, need, ["t"])
    assert patents["cpc_groups"] == [] and patents["queries"] == ["t"]


# ------------------------------------------------------------- adjacency


class _Overlap:
    def __init__(self, score):
        self.score = score

    def match(self, statement):
        return None

    def closest(self, statement):
        return OfferMatch("o1", "Some Offer", self.score)


def _candidate():
    return Candidate(vertical="manufacturing", use_case="predictive_maintenance",
                     technology="edge_computing",
                     statement="Plant operators predicting failures on brownfield lines with edge analytics",
                     why_hot=[{"claim": "c", "signals": ["SIG-1"]}])


@pytest.mark.parametrize("score,floor,kept", [(0.30, 0.40, False), (0.45, 0.40, True), (0.30, None, True)])
def test_the_adjacency_floor_rejects_strangers_only_when_set(cfg, db, score, floor, kept):
    synth = Synthesiser(cfg, db, LLMClient(provider="mock"), embedder=object(),
                        portfolio_overlap=_Overlap(score), adjacency_floor=floor)
    stats = SynthesisStats()
    assert synth._validate(_candidate(), {"SIG-1"}, stats) is kept
    assert stats.failed_adjacency == (0 if kept else 1)


def test_a_source_that_overruns_its_deadline_is_skipped_not_waited_for():
    import datetime as dt
    import threading
    release = threading.Event()

    class Slow:
        def collect(self, reference_date, since_days):
            release.wait(5)
            return iter([])

    class Fast:
        def collect(self, reference_date, since_days):
            return iter(["item"])

    assert cs._collect_with_deadline(Slow(), dt.date.today(), 30, 0.2) is None
    release.set()
    assert cs._collect_with_deadline(Fast(), dt.date.today(), 30, 2) == ["item"]


def test_needs_are_searched_concurrently_and_items_stay_with_their_need(cfg, db, monkeypatch):
    import datetime as dt
    import threading
    import time
    from radar.connectors.base import CollectedItem

    active, peak, lock = [0], [0], threading.Lock()

    class Fake:
        def __init__(self, source):
            self.source = source

        def collect(self, reference_date, since_days):
            with lock:
                active[0] += 1
                peak[0] = max(peak[0], active[0])
            time.sleep(0.2)
            with lock:
                active[0] -= 1
            q = (self.source["params"].get("queries") or ["cpv"])[0]
            return iter([CollectedItem(source_id=self.source["id"], url=f"https://x.test/{self.source['id']}/{q}",
                                       title=f"{q} item from {self.source['id']}", published_at=dt.date.today(),
                                       extract=f"About {q}.")])

    monkeypatch.setattr(cs, "build_connector", lambda source, session, max_extract: Fake(source))
    sources = ["google_news", "openalex", "arxiv"]
    monkeypatch.setitem(cfg.settings, "capabilities", {"scout": {"sources": sources, "max_parallel": 6}})
    needs = [cs.Need(capability="wan_networking", vertical="healthcare", use_case=cfg.use_cases.ids[0],
                     need="n" * 50, terms=["alpha term"]),
             cs.Need(capability="lan_wifi", vertical="retail", use_case=cfg.use_cases.ids[1],
                     need="n" * 50, terms=["beta term"])]
    results = cs.scout_needs(cfg, db, LLMClient(provider="mock"), needs, "R-test", classify=False)

    assert peak[0] > 1, "sources and needs must overlap in time"
    assert [r["need"]["capability"] for r in results] == ["wan_networking", "lan_wifi"]
    assert all(r["stored"] == len(sources) for r in results)
    rows = db.query("SELECT json_extract(attributes, '$.capability') AS cap, title FROM signals")
    for row in rows:
        assert ("alpha" in row["title"]) == (row["cap"] == "wan_networking")
    assert len(db.query("SELECT id FROM capability_scouts")) == 2


# ------------------------------------------------------- parallel briefs, ETA


def test_briefs_are_prepared_together_but_committed_on_one_thread(cfg, db):
    import threading
    import time
    from radar.generation import GenerationJob, GenerationService
    from radar.pipeline.synthesis import GenerationConstraints

    active, peak, committed_on, lock = [0], [0], [], threading.Lock()

    class FakeSynth:
        def prepare_brief(self, brief, run_critic, run_entailment, progress=None, cancelled=None,
                          payload=None, cluster_path=False):
            with lock:
                active[0] += 1
                peak[0] = max(peak[0], active[0])
            time.sleep(0.15)
            with lock:
                active[0] -= 1
            return SynthesisStats(), [brief]

        def commit_brief(self, survivors, refresh_id, stats):
            committed_on.append(threading.current_thread().name)
            stats.created_ids.append(f"OS-{survivors[0]}")

    service = GenerationService(cfg, db)
    job = GenerationJob(id="G-t", requested=4, constraints=GenerationConstraints(), kind="brief")
    stats = service._run_briefs(job, FakeSynth(), True, True, ["a", "b", "c", "d"])
    assert peak[0] > 1
    assert set(committed_on) == {threading.current_thread().name}
    assert sorted(stats.created_ids) == ["OS-a", "OS-b", "OS-c", "OS-d"]
    assert job.units_done == 4 and len(job.created_ids) == 4


def test_progress_never_goes_backwards_across_rounds(cfg, db):
    from radar.generation import GenerationJob
    from radar.pipeline.synthesis import GenerationConstraints, SynthesisProgress

    job = GenerationJob(id="G-p", requested=4, constraints=GenerationConstraints(), kind="capability",
                        research=True)
    job.status = "running"
    job.research_done, job.research_total = 10, 10
    job.observe(SynthesisProgress(round=1, units_total=4, units_done=4, created=()))
    high = job.progress
    job.research_done, job.research_total = 0, 10          # round two starts searching again
    job.observe(SynthesisProgress(round=2, units_total=4, units_done=0, created=()))
    assert job.progress >= high > 0


def test_the_eta_starts_from_the_prior_and_moves_to_the_observed_pace(cfg, db):
    import time
    from radar.generation import GenerationJob
    from radar.pipeline.synthesis import GenerationConstraints, SynthesisProgress

    job = GenerationJob(id="G-e", requested=2, constraints=GenerationConstraints(), kind="brief")
    job.status = "running"
    job.started()
    job.prior_seconds = 600
    assert 580 <= job.eta_seconds <= 600
    job._started = time.monotonic() - 100                   # 100 s in, half way
    job.observe(SynthesisProgress(round=1, units_total=2, units_done=1, created=("OS1",)))
    eta = job.eta_seconds
    assert 15 <= eta < 500                                  # pace says ~100 s more, not 500
    job.status = "done"
    assert job.eta_seconds is None


def test_groups_that_look_like_an_offer_or_a_live_space_are_not_generated_from(cfg, db):
    import numpy as np

    def vec(i):
        v = np.zeros(8, dtype=np.float32)
        v[i] = 1.0
        return v

    class KeywordEmbedder:
        def encode(self, texts):
            return np.vstack([vec(0) if "drone" in t else vec(1) if "rail" in t else vec(2) for t in texts])

    class Overlap:
        offers = [{"name": "Drone 360"}]
        vectors = np.vstack([vec(0)])
        threshold = 0.70

    _space(db, "OS902")
    with db.cursor() as cur:
        cur.execute("UPDATE opportunity_spaces SET statement = 'rail operators hotline' WHERE id = 'OS902'")

    def group(key, label):
        return cs.EvidenceGroup(key=key, label=label, keyphrases=[label], capabilities=["drone_airspace"],
                                signal_ids=["s"], publishers=3, covered=0, score=1,
                                payload={"signals": [{"title": label}]})

    groups = [group("a", "drone detection"), group("b", "rail incident"), group("c", "cold chain")]
    kept = cs._drop_known_ground(db, KeywordEmbedder(), groups, Overlap(), 0.65, 0.70)
    assert [g.key for g in kept] == ["c"]


def test_the_cluster_path_generates_without_a_brief_and_entails_only_until_one_holds(cfg, db):
    synth = Synthesiser(cfg, db, LLMClient(provider="mock"), embedder=object(), portfolio_overlap=None)
    seen_brief, entailed = [], []

    def cand(i, score):
        c = _candidate()
        c.statement = f"candidate {i}"
        c.critic_score = score
        return c

    def generate(payload, target_cells, brief=None, avoid=None):
        seen_brief.append(brief)
        return [cand(1, 2), cand(2, 3), cand(3, 2)]

    def entail(candidate, payload, stats, lock=None):
        entailed.append(candidate.statement)
        if candidate.statement == "candidate 2":
            candidate.why_hot = []            # the best-scored one loses every claim

    synth._generate = generate
    synth._sharpen = lambda c, p, s: True
    synth._validate = lambda c, v, s: True
    synth._criticise = lambda c, p, a, s, lock=None: True
    synth._entailment_check = entail
    payload = {"signals": [{"id": "SIG-1"}], "similarities": [0.9], "cluster_id": "g"}
    stats, kept = synth.prepare_brief("steer", payload=payload, cluster_path=True)
    assert seen_brief == [None]
    assert entailed == ["candidate 2", "candidate 1"]       # ranked, stops at the first that holds
    assert [c.statement for c in kept] == ["candidate 1"]
    assert stats.failed_evidence == 1


def test_a_round_stops_writing_once_it_has_what_was_asked_for(cfg, db):
    from radar.generation import GenerationJob, GenerationService
    from radar.pipeline.synthesis import GenerationConstraints

    class FakeSynth:
        def prepare_brief(self, brief, run_critic, run_entailment, progress=None, cancelled=None,
                          payload=None, cluster_path=False):
            return SynthesisStats(), [brief]

        def commit_brief(self, survivors, refresh_id, stats):
            stats.created_ids.append(f"OS-{survivors[0]}")

    service = GenerationService(cfg, db)
    job = GenerationJob(id="G-l", requested=2, constraints=GenerationConstraints(), kind="capability")
    stats = service._run_briefs(job, FakeSynth(), True, True, list("abcdef"), limit=2)
    assert len(stats.created_ids) == 2
