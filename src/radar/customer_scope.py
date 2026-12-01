"""Who Orange Business sells to (2026-12-01 content review).

Orange Business sells to large organisations that operate across several
countries. It does not sell to small businesses, to organisations that operate
in a single country, or to local government — and a hospital or a council is
not a buyer a multinational account team will ever open a meeting with. The
first content review found a fifth of the radar aimed at exactly those buyers
(Dutch municipalities, NHS trusts, a Slovak town), so this module keeps them
out in three places:

  1. The PROMPTS state the rule (`prompts.customer_scope_block`), for the
     generator, the critic and the rewrite pass.
  2. `rule_verdict` is a deterministic catch on the buyer and the title, applied
     to every new candidate in `Synthesiser._validate`. It knows words
     ("municipal", "hospital", "SME"), so it cannot recognise "single country";
     the critic's scope test does that.
  3. `ScopeReview` judges the spaces already on the radar — words first, the
     model for everything the words did not settle — and, when asked to apply,
     moves the out-of-scope ones to the `rejected` state with the reason. That
     state is sticky (scoring.next_state never revives it) and nothing is
     deleted, so a wrong call is undone by setting the state back.

Which categories are excluded is configuration (`curation.customer_scope` in
settings.yaml, NFR-11): dropping `single_country` from `exclude` lets national
bodies such as central banks back in without touching code.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from .config import Config
from .db import Database

log = logging.getLogger(__name__)

PROMPT_VERSION_SCOPE = "customer-scope-v1"

CATEGORIES = {
    "local_government": "local or regional government: municipalities, cities, provinces, regions, "
                        "counties, water boards and other local public bodies",
    "healthcare_provider": "hospitals and care providers: hospitals, hospital groups, trusts, clinics, "
                           "care teams, ambulance services",
    "small_business": "small and mid-sized businesses (SMEs) and start-ups",
    "single_country": "an organisation that operates in one country only: a national ministry, agency, "
                      "regulator, police or fire service, a domestic-only utility or company",
}

LIVE_STATES = ("active", "watchlist", "fading", "candidate")


@dataclass
class ScopeVerdict:
    in_scope: bool
    category: str = "in_scope"
    reason: str = ""
    source: str = "rule"  # "rule" | "model"


def settings(cfg: Config) -> dict[str, Any]:
    return (cfg.settings.get("curation") or {}).get("customer_scope") or {}


def enabled(cfg: Config) -> bool:
    return bool(settings(cfg).get("enabled", False))


def excluded(cfg: Config) -> list[str]:
    return [c for c in settings(cfg).get("exclude") or [] if c in CATEGORIES]


def rule_verdict(cfg: Config, buyer: str, statement: str) -> ScopeVerdict | None:
    """The deterministic catch: a verdict when a pattern fires, else None.

    None means "the words do not settle it", not "in scope".
    """
    if not enabled(cfg):
        return None
    text = f"{buyer or ''} || {statement or ''}".lower()
    patterns = settings(cfg).get("patterns") or {}
    for category in excluded(cfg):
        for pattern in patterns.get(category) or []:
            if m := re.search(pattern, text, re.I):
                return ScopeVerdict(False, category,
                                    f"buyer is {category.replace('_', ' ')} ('{m.group(0).strip()}')")
    return None


def customer_scope_block(cfg: Config) -> str:
    """The rule as the prompts state it. Empty when the filter is off."""
    if not enabled(cfg):
        return ""
    lines = "\n".join(f"  - {CATEGORIES[c]}" for c in excluded(cfg))
    return f"""WHO ORANGE BUSINESS SELLS TO — a hard rule
Orange Business sells to LARGE organisations that operate across SEVERAL
countries: multinational enterprises and groups, pan-European operators, and
EU-level or international institutions. The buyer of every opportunity space
must be one of these. NEVER target:
{lines}
Name the buyer as a multinational segment ("European retail banking groups",
"multinational food manufacturers"), not as a national or local one ("Dutch
municipalities", "a regional hospital group"). If the evidence is about such a
buyer, use it only where the same need clearly exists for large multinational
organisations; otherwise produce nothing from it."""


# ---------------------------------------------------------------------------
# Judging the spaces already on the radar
# ---------------------------------------------------------------------------

def scope_system_prompt(cfg: Config) -> str:
    cats = "\n".join(f"  - {k}: {v}" for k, v in CATEGORIES.items())
    return f"""MOCK_KIND=customer_scope
You decide whether an opportunity space targets a buyer Orange Business sells to.

Orange Business sells to large organisations that operate across several
countries: multinational enterprises and groups, pan-European operators, and
EU-level or international institutions.

Out-of-scope categories:
{cats}

Judge the BUYER as the title and buyer field describe it. A segment of
organisations that are typically multinational (car makers, insurers, shipping
lines, chemicals groups) is in scope even if the title does not say
"multinational". A segment named by one country ("Dutch", "French", "Irish")
or by a national public role (central banks, national statistics offices,
national ID agencies, police services) is single_country unless the title
makes clear it is a cross-border body. When unsure, answer in_scope.

Return JSON: {{"category": "in_scope" | {" | ".join(f'"{k}"' for k in CATEGORIES)},
               "reason": "<one short sentence>"}}"""


class ScopeReview:
    """Judge every live space; optionally move the out-of-scope ones aside."""

    def __init__(self, cfg: Config, db: Database, llm=None):
        self.cfg = cfg
        self.db = db
        self.llm = llm

    def judge(self, row: dict[str, Any]) -> ScopeVerdict:
        if (v := rule_verdict(self.cfg, row.get("buyer") or "", row.get("statement") or "")) is not None:
            return v
        if self.llm is None:
            return ScopeVerdict(True, "in_scope", "no rule fired and no model was used", "rule")
        user = json.dumps({"title": row.get("statement"), "buyer": row.get("buyer"),
                           "geographies": json.loads(row.get("geographies") or "[]")},
                          ensure_ascii=False)
        try:
            out = self.llm.complete_json(scope_system_prompt(self.cfg), user,
                                         strong=False, temperature=0, max_tokens=200) or {}
        except Exception as exc:  # noqa: BLE001 — an unjudged space stays where it is
            log.warning("Scope judgement failed for %s: %s", row.get("id"), exc)
            return ScopeVerdict(True, "in_scope", f"model call failed: {exc}", "model")
        category = str(out.get("category") or "in_scope").strip()
        reason = str(out.get("reason") or "").strip()
        if category in excluded(self.cfg):
            return ScopeVerdict(False, category, reason, "model")
        return ScopeVerdict(True, "in_scope" if category not in CATEGORIES else category, reason, "model")

    def review(self, apply: bool = False, max_workers: int = 4) -> dict[str, Any]:
        self.db.init_schema()
        marks = ",".join("?" * len(LIVE_STATES))
        rows = [dict(r) for r in self.db.query(
            f"SELECT id, state, statement, buyer, geographies FROM opportunity_spaces "
            f"WHERE merged_into IS NULL AND state IN ({marks}) ORDER BY id", LIVE_STATES)]
        with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="scope") as pool:
            verdicts = list(pool.map(self.judge, rows))
        results = [{"id": r["id"], "state": r["state"], "statement": r["statement"], "buyer": r["buyer"],
                    "in_scope": v.in_scope, "category": v.category, "reason": v.reason, "source": v.source}
                   for r, v in zip(rows, verdicts)]
        out_of_scope = [r for r in results if not r["in_scope"]]
        if apply and out_of_scope:
            today = dt.date.today().isoformat()
            with self.db.cursor() as cur:
                for r in out_of_scope:
                    cur.execute(
                        "UPDATE opportunity_spaces SET state = 'rejected', state_reason = ?, "
                        "state_changed_at = ? WHERE id = ? AND merged_into IS NULL",
                        (f"out of customer scope ({r['category'].replace('_', ' ')}): {r['reason']}",
                         today, r["id"]))
        return {"considered": len(rows), "out_of_scope": len(out_of_scope), "applied": bool(apply),
                "results": results}


__all__ = ["ScopeVerdict", "ScopeReview", "rule_verdict", "customer_scope_block", "enabled",
           "CATEGORIES", "PROMPT_VERSION_SCOPE"]
