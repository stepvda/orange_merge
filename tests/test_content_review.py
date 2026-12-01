"""2026-12-01 content review: customer scope, plain-language titles,
EU-or-member-states geographies, the fictional customer story."""

from __future__ import annotations

import pytest

from radar import customer_scope, geography
from radar.config import get_config
from radar.db import Database
from radar.llm import LLMClient
from radar.pipeline import prompts, specificity
from radar.pipeline.describe import STORY_PREFIX, DescriptionGenerator
from radar.pipeline.synthesis import Candidate, SynthesisStats, Synthesiser


@pytest.fixture(scope="module")
def cfg():
    return get_config()


@pytest.fixture()
def db(tmp_path):
    database = Database(tmp_path / "t.db")
    database.init_schema()
    return database


# -- customer scope ------------------------------------------------------------

@pytest.mark.parametrize("buyer, statement, category", [
    ("Dutch municipalities", "Dutch municipalities migrating services to a sovereign cloud", "local_government"),
    ("Toulouse city hall", "Toulouse city hall hosting parking payments in the cloud", "local_government"),
    ("NHS trusts", "NHS trusts running clinical AI in confidential computing", "healthcare_provider"),
    ("regional hospital groups", "Regional hospital groups triaging alerts from wearables", "healthcare_provider"),
    ("mechanical manufacturing SMEs", "Mechanical manufacturing SMEs predicting downtime", "small_business"),
])
def test_out_of_scope_buyers_are_caught_by_the_rules(cfg, buyer, statement, category):
    verdict = customer_scope.rule_verdict(cfg, buyer, statement)
    assert verdict is not None and not verdict.in_scope and verdict.category == category


@pytest.mark.parametrize("buyer, statement", [
    ("motor insurers", "Motor insurers settling simple windscreen claims with an AI claims assistant"),
    ("shipping lines", "Shipping lines connecting vessels at sea with private 5G and satellite links"),
    ("car makers", "Car makers tracing parts across their supply chain with digital product passports"),
])
def test_multinational_buyers_pass_the_rules(cfg, buyer, statement):
    assert customer_scope.rule_verdict(cfg, buyer, statement) is None


def test_every_worked_example_is_in_scope(cfg):
    for e in prompts.POSITIVE_EXAMPLES:
        assert customer_scope.rule_verdict(cfg, e["buyer"], e["statement"]) is None, e["statement"]


def test_the_rule_is_in_the_generator_and_critic_prompts(cfg):
    assert "WHO ORANGE BUSINESS SELLS TO" in prompts.synthesis_system_prompt(cfg)
    assert "CUSTOMER SCOPE" in prompts.critic_system_prompt(cfg)


def test_synthesis_rejects_an_out_of_scope_candidate(cfg, db):
    synth = Synthesiser(cfg, db, LLMClient(provider="mock"), portfolio_overlap=None)
    candidate = Candidate(vertical=next(iter(cfg.verticals)).id, use_case=next(iter(cfg.use_cases)).id,
                          technology=next(iter(cfg.technologies)).id,
                          statement="Dutch municipalities cleaning shared-drive records with process mining",
                          buyer="Dutch municipalities",
                          why_hot=[{"claim": "Records rules tighten.", "signals": ["SIG-1"]}])
    stats = SynthesisStats()
    assert synth._validate(candidate, {"SIG-1"}, stats) is False
    assert stats.failed_customer_scope == 1


def _space(db, topic_id, statement, buyer, geos="[]", state="active"):
    with db.cursor() as cur:
        cur.execute(
            "INSERT INTO opportunity_spaces (id, vertical, use_case, technology, statement, buyer, state, "
            "why_hot, geographies, first_seen, last_refresh, pipeline_version) "
            "VALUES (?,?,?,?,?,?,?,'[]',?,'2026-11-01','2026-11-01','t')",
            (topic_id, "v", "u", topic_id, statement, buyer, state, geos))


def test_scope_review_lists_then_applies(cfg, db):
    _space(db, "OS001", "Dutch municipalities migrating services to the cloud", "Dutch municipalities")
    _space(db, "OS002", "Motor insurers settling windscreen claims with an AI assistant", "motor insurers")
    review = customer_scope.ScopeReview(cfg, db, llm=None)
    result = review.review(apply=False)
    assert result["out_of_scope"] == 1
    assert db.query_one("SELECT state FROM opportunity_spaces WHERE id='OS001'")["state"] == "active"
    review.review(apply=True)
    row = db.query_one("SELECT state, state_reason FROM opportunity_spaces WHERE id='OS001'")
    assert row["state"] == "rejected" and "customer scope" in row["state_reason"]
    assert db.query_one("SELECT state FROM opportunity_spaces WHERE id='OS002'")["state"] == "active"


# -- plain language --------------------------------------------------------------

def test_specialist_codes_are_flagged_and_known_acronyms_are_not(cfg):
    plain = cfg.settings["curation"]["specificity"]["plain_acronyms"]
    assert specificity.jargon_terms("Deployed forces running MCPTT over private 5G NTN", plain) == ["MCPTT", "NTN"]
    assert specificity.jargon_terms("Retail banking groups spotting attacks with SD-WAN monitoring and AI",
                                    plain) == []
    assert specificity.jargon_terms("Manufacturers patching Siemens Industrial Edge", plain) == []


def test_every_worked_example_is_plain(cfg):
    plain = cfg.settings["curation"]["specificity"]["plain_acronyms"]
    for e in prompts.POSITIVE_EXAMPLES:
        assert specificity.jargon_terms(e["statement"], plain) == [], e["statement"]


def test_a_jargon_title_fails_the_lint():
    issues = specificity.lint("Hospital EHR platforms preserving key release with ML-KEM encryption",
                              buyer="hospital EHR platforms", why_now="x", who_signs="CIO",
                              settings={"max_jargon_terms": 0, "plain_acronyms": ["AI"]}).issues
    assert any("specialist terms" in i for i in issues)


# -- geographies -------------------------------------------------------------------

def test_eu_drops_member_states_but_keeps_other_countries():
    assert geography.normalise(["FR", "NL", "EU"]) == ["EU"]
    assert geography.normalise(["EU", "FR", "GB", "NL"]) == ["EU", "GB"]
    assert geography.normalise(["fr", "DE"]) == ["FR", "DE"]
    assert geography.normalise(["EU", "CH", "NO"]) == ["EU", "CH", "NO"]


def test_an_eu_space_still_matches_a_member_state_filter():
    from radar.readmodel import _matches
    topic = {"triple": {"vertical": "v"}, "domains": [], "personas": [], "geographies": ["EU"],
             "horizon": None, "state": "active"}
    assert _matches(topic, {"geography": ["FR"]})
    assert not _matches(topic | {"geographies": ["US"]}, {"geography": ["FR"]})


# -- the fictional story -------------------------------------------------------------

def test_the_story_is_always_marked_fictional(cfg, db):
    gen = DescriptionGenerator(cfg, db, LLMClient(provider="mock"))
    text = ("A European food group with plants across Europe struggles to prove its cold chain; Orange "
            "connects its trucks and warehouses and the audits pass without a hitch.")
    out, _ = gen._validate_sections({"sections": {"who_buys_and_why": {"text": text, "signals": []}}}, set(), [])
    assert out["who_buys_and_why"]["text"].startswith(STORY_PREFIX)
    already = f"Fictional example: {text}"
    out, _ = gen._validate_sections({"sections": {"who_buys_and_why": {"text": already, "signals": []}}},
                                    set(), [])
    assert out["who_buys_and_why"]["text"] == already


def test_a_description_from_an_older_prompt_is_stale(cfg, db):
    _space(db, "OS001", "Motor insurers settling windscreen claims with an AI assistant", "motor insurers")
    version = db.query_one("SELECT version FROM opportunity_spaces WHERE id='OS001'")["version"]
    with db.cursor() as cur:
        cur.execute("INSERT INTO topic_descriptions (opportunity_id, generated_at, topic_version, sections, "
                    "stripped, prompt_version, model_version, pipeline_version) "
                    "VALUES ('OS001','2026-11-01',?,'{}','[]','describe-v1','m','t')", (version,))
    gen = DescriptionGenerator(cfg, db, LLMClient(provider="mock"))
    assert gen._is_stale("OS001", version)
    with db.cursor() as cur:
        cur.execute("UPDATE topic_descriptions SET prompt_version = ?", (prompts.PROMPT_VERSION_DESCRIPTION,))
    assert not gen._is_stale("OS001", version)
