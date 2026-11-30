"""Market-action sources (2026-11-30, from Zane's review of market pull).

The news feeds measure how much a topic is talked about; these sources look for
what the market is doing: funding rounds, acquisitions, partnerships, launches.
The tests pin the three mechanisms the sources depend on: tagged query
templates, the tag surviving onto each collected item, and EDGAR's merger pass.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from radar.config import get_config
from radar.connectors import REGISTRY
from radar.pipeline.query_grid import build_queries, build_tagged_queries, expand_source_params

REF = dt.date(2026, 11, 30)

TEMPLATES = {
    "funding": '"{term}" (raises OR "funding round")',
    "m_and_a": '"{term}" (acquires OR acquisition)',
}


# ---------------------------------------------------------------------------
# Query grid: one template per kind of action
# ---------------------------------------------------------------------------

def test_every_kind_of_action_covers_the_same_terms():
    """`max_queries` caps terms per template, so no kind is starved by the cap."""
    cfg = get_config()
    tagged = build_tagged_queries(cfg, {"vocabularies": ["technologies"],
                                        "templates": TEMPLATES, "max_queries": 3})
    assert len(tagged) == 6
    by_kind: dict[str, list[str]] = {}
    for query, kind in tagged:
        by_kind.setdefault(kind, []).append(query.split('"')[1])
    assert set(by_kind) == {"funding", "m_and_a"}
    assert by_kind["funding"] == by_kind["m_and_a"]


def test_a_single_template_still_builds_untagged_queries():
    cfg = get_config()
    tagged = build_tagged_queries(cfg, {"vocabularies": ["technologies"],
                                        "template": "{term}", "max_queries": 2})
    assert [tag for _, tag in tagged] == [None, None]
    assert build_queries(cfg, {"vocabularies": ["technologies"],
                               "template": "{term}", "max_queries": 2}) == [q for q, _ in tagged]


def test_expansion_publishes_the_tag_of_every_generated_query():
    cfg = get_config()
    source = {"id": "t", "params": {"queries_from_taxonomy": {
        "vocabularies": ["technologies"], "templates": TEMPLATES, "max_queries": 2}}}
    params = expand_source_params(cfg, source)["params"]
    assert len(params["queries"]) == 4
    assert set(params["query_tags"]) == set(params["queries"])
    assert set(params["query_tags"].values()) == {"funding", "m_and_a"}


def test_untagged_sources_get_no_query_tags():
    cfg = get_config()
    source = {"id": "t", "params": {"queries_from_taxonomy": {
        "vocabularies": ["technologies"], "max_queries": 2}}}
    assert "query_tags" not in expand_source_params(cfg, source)["params"]


def test_the_configured_action_sources_expand_with_tags():
    """The French template contains an escaped apostrophe; a format error there
    would take the whole source down at refresh time."""
    cfg = get_config()
    for sid in ("google_news_actions", "google_news_actions_fr", "google_news_actions_de"):
        source = next(s for s in cfg.sources["sources"] if s["id"] == sid)
        params = expand_source_params(cfg, source)["params"]
        assert params["queries"], sid
        assert set(params["query_tags"].values()) == {"funding", "m_and_a", "partnership", "launch"}, sid


# ---------------------------------------------------------------------------
# The tag travels onto each collected item
# ---------------------------------------------------------------------------

RSS = b"""<?xml version="1.0"?><rss><channel>
<item><title>Acme raises 10M for private 5G</title><link>https://example.com/a</link>
<pubDate>Mon, 23 Nov 2026 09:00:00 GMT</pubDate><source url="https://example.com">Example</source></item>
</channel></rss>"""


class _Resp:
    def __init__(self, content: bytes = b"", payload: Any = None):
        self.content = content
        self._payload = payload

    def json(self):
        return self._payload


class _Session:
    def __init__(self, responder):
        self.responder = responder
        self.calls: list[dict[str, Any]] = []

    def get(self, url, min_interval=None, **kwargs):
        self.calls.append(kwargs.get("params") or {})
        return self.responder(url, kwargs.get("params") or {})


def test_news_items_carry_the_kind_of_action_they_were_found_for():
    q_funding, q_plain = '"private 5G" (raises)', "private 5G"
    source = {"id": "t", "params": {"queries": [q_funding, q_plain],
                                    "query_tags": {q_funding: "funding"}}}
    connector = REGISTRY["rss_search"](source, _Session(lambda u, p: _Resp(RSS)))
    items = list(connector.collect(REF, 30))
    assert [i.attributes.get("event_kind") for i in items] == ["funding", None]
    assert items[0].attributes["query"] == q_funding


# ---------------------------------------------------------------------------
# EDGAR: merger filings and 8-K items
# ---------------------------------------------------------------------------

def _hit(form: str, items: list[str] | None = None) -> dict[str, Any]:
    return {"_id": "0001-26-000001:doc.htm", "_source": {
        "file_date": "2026-11-02", "form": form, "items": items or [],
        "display_names": ["Acme Corp  (ACME)  (CIK 0000000001)"],
        "adsh": "0001-26-000001", "ciks": ["0000000001"]}}


def test_edgar_runs_a_separate_merger_pass_and_tags_its_filings():
    def respond(url, params):
        if params["forms"] == "425,S-4,DEFM14A":
            return _Resp(payload={"hits": {"hits": [_hit("S-4")]}})
        return _Resp(payload={"hits": {"hits": [_hit("10-K")]}})

    session = _Session(respond)
    source = {"id": "sec_edgar", "params": {"queries": ["edge computing"],
                                            "deal_forms": "425,S-4,DEFM14A"}}
    items = list(REGISTRY["sec_edgar"](source, session).collect(REF, 180))
    assert [c["forms"] for c in session.calls] == ["8-K,10-K,10-Q", "425,S-4,DEFM14A"]
    assert "event_kind" not in items[0].attributes
    assert items[1].attributes["event_kind"] == "m_and_a"
    assert "merger" in items[1].extract


def test_a_completed_acquisition_8k_is_an_m_and_a_event_and_says_so():
    source = {"id": "sec_edgar", "params": {"queries": ["edge computing"]}}
    session = _Session(lambda u, p: _Resp(payload={"hits": {"hits": [
        _hit("8-K", ["1.01", "2.01", "9.01"]), _hit("8-K", ["7.01", "9.01"])]}}))
    deal, routine = REGISTRY["sec_edgar"](source, session).collect(REF, 180)
    assert deal.attributes["event_kind"] == "m_and_a"
    assert deal.attributes["items"] == ["1.01", "2.01", "9.01"]
    assert "completed acquisition" in deal.title
    assert "event_kind" not in routine.attributes
    assert "(" not in routine.title.split("—")[1].split("filing")[0]


def test_without_deal_forms_edgar_makes_one_request_per_query():
    session = _Session(lambda u, p: _Resp(payload={"hits": {"hits": []}}))
    source = {"id": "sec_edgar", "params": {"queries": ["a phrase", "another"]}}
    list(REGISTRY["sec_edgar"](source, session).collect(REF, 180))
    assert len(session.calls) == 2


# ---------------------------------------------------------------------------
# Adzuna: hiring is a market action, not a tender
# ---------------------------------------------------------------------------

def _job(title: str = "OT Security Engineer") -> dict[str, Any]:
    return {"id": "1", "created": "2026-11-20T09:00:00Z", "title": title,
            "company": {"display_name": "Acme Industrie"}, "location": {"display_name": "Lyon"},
            "description": "Secure the plant network.", "redirect_url": "https://www.adzuna.fr/details/1",
            "category": {"label": "IT Jobs"}}


def test_a_job_posting_is_a_hiring_market_move_in_its_markets_language(monkeypatch):
    """A buying_signal would make the space "Now" through the horizon rule;
    a job ad is not a tender."""
    monkeypatch.setenv("ADZUNA_APP_ID", "id")
    monkeypatch.setenv("ADZUNA_APP_KEY", "key")
    session = _Session(lambda u, p: _Resp(payload={"results": [_job()]}))
    source = {"id": "adzuna_jobs", "params": {"countries": ["fr", "gb"], "queries": ["OT security"]}}
    fr, gb = REGISTRY["adzuna_jobs"](source, session).collect(REF, 30)
    assert fr.signal_type_hint == "market_move"
    assert fr.attributes["event_kind"] == "hiring"
    assert (fr.language, gb.language) == ("fr", "en")
    assert fr.geographies == ["FR"]
    assert fr.publisher == "Acme Industrie"
    assert session.calls[0]["sort_by"] == "date"


def test_adzuna_without_credentials_makes_no_request(monkeypatch):
    monkeypatch.delenv("ADZUNA_APP_ID", raising=False)
    monkeypatch.delenv("ADZUNA_APP_KEY", raising=False)
    session = _Session(lambda u, p: _Resp(payload={"results": [_job()]}))
    source = {"id": "adzuna_jobs", "params": {"countries": ["gb"], "queries": ["x"]}}
    assert list(REGISTRY["adzuna_jobs"](source, session).collect(REF, 30)) == []
    assert session.calls == []


# ---------------------------------------------------------------------------
# GitHub: phrase queries, sorted by stars
# ---------------------------------------------------------------------------

def test_github_searches_phrases_by_stars_and_dates_by_last_push(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    repo = {"full_name": "eclipse-ditto/ditto", "description": "Digital Twin framework",
            "pushed_at": "2026-11-20T10:00:00Z", "html_url": "https://github.com/eclipse-ditto/ditto",
            "owner": {"login": "eclipse-ditto"}, "stargazers_count": 956}
    session = _Session(lambda u, p: _Resp(payload={"items": [repo]}))
    source = {"id": "github_repos", "params": {"queries": ["digital twin", "SD-WAN"], "since_days": 180}}
    items = list(REGISTRY["github_repos"](source, session).collect(REF, 180))
    assert session.calls[0]["q"].startswith('"digital twin" pushed:>')
    assert session.calls[1]["q"].startswith("SD-WAN pushed:>")
    assert session.calls[0]["sort"] == "stars"
    assert items[0].published_at == dt.date(2026, 11, 20)
    assert items[0].attributes["stars"] == 956
