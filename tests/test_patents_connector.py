"""EPO OPS patents connector (enabled 2026-11-30).

Pins what the live probe taught: `pa=orange` is a word match and must be
filtered to Orange itself, a "/" in a phrase breaks OPS, one invention is
published several times, and the CPC subsets come from the taxonomy.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from radar.config import get_config
from radar.connectors import REGISTRY
from radar.connectors.patents import phrase
from radar.pipeline.query_grid import build_cpc_groups, expand_source_params

REF = dt.date(2026, 11, 30)


def _doc(number: str, applicant: str, family: str, date: str = "20261105",
         title: str = "PRIVATE NETWORK SLICE ADMISSION") -> dict[str, Any]:
    return {"exchange-document": {
        "@family-id": family, "@country": "EP", "@doc-number": number, "@kind": "A1",
        "bibliographic-data": {
            "publication-reference": {"document-id": [
                {"@document-id-type": "docdb", "country": {"$": "EP"}, "doc-number": {"$": number},
                 "kind": {"$": "A1"}, "date": {"$": date}}]},
            "patent-classifications": {"patent-classification": [
                {"section": {"$": "H"}, "class": {"$": "04"}, "subclass": {"$": "W"},
                 "main-group": {"$": "84"}, "subgroup": {"$": "04"}}]},
            "parties": {"applicants": {"applicant": [
                {"@data-format": "epodoc", "applicant-name": {"name": {"$": applicant}}}]}},
            "invention-title": [{"$": "TITRE", "@lang": "fr"}, {"$": title, "@lang": "en"}],
        },
        "abstract": {"@lang": "en", "p": {"$": "A method for admitting devices to a private 5G slice."}},
    }}


def _payload(docs: list[dict[str, Any]]) -> dict[str, Any]:
    return {"ops:world-patent-data": {"ops:biblio-search": {
        "@total-result-count": str(len(docs)),
        "ops:search-result": {"exchange-documents": docs}}}}


class _Resp:
    def __init__(self, payload: Any, status_code: int = 200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload


class _Session:
    def __init__(self, responder):
        self.responder = responder
        self.queries: list[str] = []
        self.auth_calls = 0

    def post(self, url, min_interval=None, **kwargs):
        self.auth_calls += 1
        return _Resp({"access_token": "tok"})

    def get(self, url, min_interval=None, **kwargs):
        query = (kwargs.get("params") or {}).get("q", "")
        self.queries.append(query)
        answer = self.responder(query)
        return answer if isinstance(answer, _Resp) else _Resp(answer)


def _connector(session, **params):
    return REGISTRY["patents"]({"id": "patents", "params": params}, session)


def test_terms_become_phrases_ops_accepts():
    assert phrase("Private 5G / LTE") == "Private 5G"
    assert phrase('Agentic AI (autonomous agents)') == "Agentic AI"
    assert phrase('say "hi"') == "say hi"


def test_cpc_groups_come_from_the_technology_vocabulary_without_trailing_slash():
    groups = build_cpc_groups(get_config(), {})
    private_5g = next(g for g in groups if g["technology"] == "private_5g")
    assert private_5g["cpc"] == ["H04W16", "H04W84/04"]
    params = expand_source_params(get_config(), {"id": "p", "params": {"cpc_from_taxonomy": {}}})["params"]
    assert len(params["cpc_groups"]) == len(groups) > 30


def test_orange_pass_keeps_only_orange_and_tags_the_technology(monkeypatch):
    monkeypatch.setenv("EPO_OPS_KEY", "k")
    monkeypatch.setenv("EPO_OPS_SECRET", "s")
    docs = [_doc("1", "ORANGE [FR]", "f1"), _doc("2", "ORANGE ELECTRONIC CO LTD [TW]", "f2"),
            _doc("3", "TIANJIN CHENGBAO FRESH ORANGE JUICE CO LTD", "f3")]
    session = _Session(lambda q: _payload(docs))
    connector = _connector(session, since_days=365, orange_since_days=1095,
                           cpc_groups=[{"label": "private_5g", "technology": "private_5g",
                                        "cpc": ["H04W16", "H04W84/04"]}])
    items = list(connector.collect(REF, 365))

    assert session.queries == ["pa=orange and (cpc=H04W16 or cpc=H04W84/04) and pd>=20231201"]
    assert [i.attributes["publication"] for i in items] == ["EP1A1"]
    item = items[0]
    assert item.attributes["orange_applicant"] is True
    assert item.attributes["technology"] == "private_5g"
    assert item.attributes["cpc"] == ["H04W84/04"]
    assert item.title == "Patent EP1A1: Private network slice admission"
    assert item.geographies == ["FR"]
    assert item.signal_type_hint == "technology_maturity"
    assert item.url.endswith("pn%3DEP1A1")


def test_market_pass_searches_phrases_and_keeps_one_publication_per_family(monkeypatch):
    monkeypatch.setenv("EPO_OPS_KEY", "k")
    monkeypatch.setenv("EPO_OPS_SECRET", "s")
    docs = [_doc("10", "QUALCOMM INCORPORATED [US]", "fam"),
            _doc("11", "QUALCOMM INCORPORATED [US]", "fam"),     # same invention, WO/EP twin
            _doc("12", "NOKIA TECHNOLOGIES OY [FI]", "other", date="20240101")]  # outside the window
    session = _Session(lambda q: _payload(docs))
    items = list(_connector(session, queries=["Private 5G / LTE"], since_days=365).collect(REF, 365))

    assert session.queries == ['ta="Private 5G" and pd>=20251130']
    assert [i.attributes["publication"] for i in items] == ["EP10A1"]
    assert items[0].attributes["pass"] == "market"
    assert items[0].publisher == "Qualcomm Incorporated"
    assert session.auth_calls == 1


def test_without_credentials_the_source_skips_itself(monkeypatch):
    monkeypatch.delenv("EPO_OPS_KEY", raising=False)
    monkeypatch.delenv("EPO_OPS_SECRET", raising=False)
    session = _Session(lambda q: _payload([]))
    assert list(_connector(session, queries=["edge computing"]).collect(REF, 365)) == []
    assert session.queries == [] and session.auth_calls == 0


def test_each_item_stays_in_one_readable_language(monkeypatch):
    monkeypatch.setenv("EPO_OPS_KEY", "k")
    monkeypatch.setenv("EPO_OPS_SECRET", "s")
    french = _doc("20", "ORANGE [FR]", "fr")
    biblio = french["exchange-document"]["bibliographic-data"]
    biblio["invention-title"] = {"$": "Sélection de canal", "@lang": "fr"}
    french["exchange-document"]["abstract"] = {"@lang": "fr", "p": {"$": "Procédé de sélection."}}
    korean = _doc("21", "ETRI [KR]", "kr")
    korean["exchange-document"]["abstract"] = {"@lang": "ko", "p": {"$": "본 발명은"}}
    session = _Session(lambda q: _payload([french, korean]))
    items = {i.attributes["publication"]: i for i in
             _connector(session, queries=["network slicing"]).collect(REF, 365)}

    assert items["EP20A1"].language == "fr"
    assert items["EP20A1"].extract == "Applicant: ORANGE. Procédé de sélection."
    assert items["EP21A1"].language == "en"
    assert "본" not in items["EP21A1"].extract


def test_a_search_with_no_hits_is_an_answer_not_a_failure(monkeypatch):
    """OPS replies 404 to an empty search; the first live run tripped the breaker on it."""
    from radar.connectors.base import HttpSession

    class _Raw:
        def __init__(self, code):
            self.status_code, self.headers = code, {}

    session = HttpSession("test", min_interval=0, failure_budget=2)
    monkeypatch.setattr(session.session, "request", lambda *a, **k: _Raw(404))
    for _ in range(3):
        assert session.get("https://ops.epo.org/x", allow_status=(404,)).status_code == 404
    assert "ops.epo.org" not in session.tripped

    monkeypatch.setenv("EPO_OPS_KEY", "k")
    monkeypatch.setenv("EPO_OPS_SECRET", "s")
    answers = iter([_Resp({"fault": "not found"}, 404), _payload([_doc("30", "NOKIA [FI]", "n")])])
    fake = _Session(lambda q: next(answers))
    items = list(_connector(fake, queries=["quantum sensing", "network slicing"]).collect(REF, 365))
    assert len(fake.queries) == 2 and [i.attributes["publication"] for i in items] == ["EP30A1"]
