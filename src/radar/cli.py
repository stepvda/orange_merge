"""Command-line interface.

    radar init                  create the database schema
    radar check                 validate config and report vocabulary sizes
    radar refresh               run the pipeline (FR-19)
    radar replay --date ...     historical replay with leakage controls (FR-35)
    radar graph                 rebuild the Orange Business Graph (LK-01)
    radar topics                list topics (FR-13)
    radar show OS001            topic detail with full decomposition (NFR-01)
    radar coverage              language / geography / tier coverage (NFR-08)
    radar whitespace            high attractiveness, no portfolio path (FR-32)
    radar orphan-offers         offers with no live topic (FR-33)
    radar confirm-link          curator confirmation of a link pattern (LK-06)
    radar user                  accounts for the web interface
    radar delete-space OS001    remove a space and everything attached to it
    radar reference-data        fetch Eurostat sizing denominators (§4.3.4)
    radar size                  compute market size per opportunity space (§4.3.4)
    radar competition           assess competitive intensity per space (§4.3.3)
    radar describe              generate long-form descriptions (FR-14, FR-18)
    radar rewrite propose|apply sharpen existing titles, merge duplicates (review in Excel)
    radar brief OS001           render the sales/presales PDF brief (FR-18)
    radar serve                 run the read API for the React frontend
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import sys
from pathlib import Path

from .config import get_config
from .db import Database
from .embeddings import Embedder
from .graph import build_graph
from . import internal as internal_intake
from .internal import KINDS as INTERNAL_KINDS
from .llm import LLMClient
from .pipeline import STAGES, RefreshRunner
from .readmodel import ReadModel


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)-28s %(message)s",
        datefmt="%H:%M:%S",
    )
    for noisy in ("httpx", "httpcore", "urllib3", "openai", "sentence_transformers", "filelock"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="radar", description="Orange Business Innovation Radar")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="Create the database schema")
    sub.add_parser("check", help="Validate configuration and controlled vocabularies")
    sub.add_parser("graph", help="Rebuild the Orange Business Graph from config")
    sub.add_parser("coverage", help="Report language, geography and tier coverage (NFR-08)")
    sub.add_parser("orphan-offers", help="Offers with no live opportunity space (FR-33)")

    refresh = sub.add_parser("refresh", help="Run the pipeline")
    refresh.add_argument("--since-days", type=int, default=30)
    refresh.add_argument("--stages", default=",".join(STAGES),
                         help=f"Comma-separated subset of: {','.join(STAGES)}")
    refresh.add_argument("--sources", default=None, help="Comma-separated source ids")
    refresh.add_argument("--max-clusters", type=int, default=None)
    refresh.add_argument("--target-topics", type=int, default=None,
                         help="Loop synthesis until this many live topics exist (or the evidence runs out)")
    refresh.add_argument("--no-llm", action="store_true", help="Deterministic stages only")
    refresh.add_argument("--no-critic", action="store_true", help="Skip the adversarial critic pass")
    refresh.add_argument("--no-entailment", action="store_true", help="Skip the entailment check")
    refresh.add_argument("--provider", default=None, help="Override RADAR_LLM_PROVIDER (deepseek|openai|ollama|mock)")

    replay = sub.add_parser("replay", help="Historical replay as of a past date (FR-35)")
    replay.add_argument("--date", required=True, help="Reference date, YYYY-MM-DD")
    replay.add_argument("--since-days", type=int, default=90)
    replay.add_argument("--max-clusters", type=int, default=None)
    replay.add_argument("--provider", default=None)

    topics = sub.add_parser("topics", help="List topics")
    topics.add_argument("--vertical", default=None)
    topics.add_argument("--domain", default=None)
    topics.add_argument("--horizon", default=None)
    topics.add_argument("--competition", default=None,
                        help="Comma-separated levels: none,low,medium,high (§4.3.3)")
    topics.add_argument("--sort", default="attractiveness",
                        help="attractiveness | market_size | right_to_win | competition | "
                             "signals | recent")
    topics.add_argument("--limit", type=int, default=None)
    topics.add_argument("--json", action="store_true")

    show = sub.add_parser("show", help="Topic detail")
    show.add_argument("topic_id")
    show.add_argument("--json", action="store_true")

    white = sub.add_parser("whitespace", help="High attractiveness, no portfolio path (FR-32)")
    white.add_argument("--min-attractiveness", type=float, default=55.0)

    internal = sub.add_parser("internal", help="Internal signal intake — conversations, RFP themes, lost deals (§2.5)")
    internal_sub = internal.add_subparsers(dest="internal_command", required=True)
    add_int = internal_sub.add_parser("add", help="Record an internal signal (inert until moderated)")
    add_int.add_argument("--author", required=True)
    add_int.add_argument("--kind", required=True, choices=sorted(INTERNAL_KINDS))
    add_int.add_argument("--title", required=True)
    add_int.add_argument("--body", default="")
    add_int.add_argument("--vertical", default=None)
    add_int.add_argument("--geographies", default="", help="Comma-separated ISO codes")
    add_int.add_argument("--account-hint", default=None, help="Segment or industry — never a named contact (DR-09)")
    mod_int = internal_sub.add_parser("moderate", help="Approve a pending record so it can be promoted")
    mod_int.add_argument("internal_id")
    mod_int.add_argument("--reject", action="store_true")
    internal_sub.add_parser("pending", help="List records awaiting moderation")
    internal_sub.add_parser("promote", help="Move moderated records into the signal store")

    confirm = sub.add_parser("confirm-link", help="Curator decision on a link pattern (LK-06)")
    confirm.add_argument("pattern")
    confirm.add_argument("--decision", choices=["confirmed", "rejected"], required=True)
    confirm.add_argument("--curator", required=True)
    confirm.add_argument("--reason", default="")

    reference = sub.add_parser("reference-data", help="Fetch Eurostat reference data for sizing (§4.3.4)")
    reference.add_argument("--force", action="store_true", help="Refetch even if recently fetched")
    reference.add_argument("--series", default=None, help="Comma-separated series ids")

    size = sub.add_parser("size", help="Compute market size per opportunity space (§4.3.4)")
    size.add_argument("--topics", default=None, help="Comma-separated topic ids")

    competition = sub.add_parser("competition", help="Assess competitive intensity (§4.3.3)")
    competition.add_argument("--topics", default=None, help="Comma-separated topic ids")

    plan = sub.add_parser("plan", help="Build a five-year portfolio plan (the Planner)")
    plan.add_argument("--label", default="Untitled plan")
    plan.add_argument("--source", default="parameters", choices=["parameters", "workflow"],
                      help="Where the portfolio comes from. 'parameters' lets the optimiser "
                           "choose under the constraints below; 'workflow' takes every space the "
                           "stage gate has already committed and applies none of them")
    plan.add_argument("--from-stage", default="demand_tested",
                      choices=["demand_tested", "packaged", "live"],
                      help="With --source workflow: include this stage and everything after it")
    plan.add_argument("--objective", default="profit",
                      choices=["profit", "revenue", "npv", "strategic_coverage"])
    plan.add_argument("--years", type=int, default=5)
    plan.add_argument("--budget", type=float, default=None, help="Total entry effort, person-years")
    plan.add_argument("--slots", type=int, default=None, help="New spaces started per year")
    plan.add_argument("--availability", type=float, default=None,
                      help="Share of capability-pool headcount free for new work (0-1)")
    plan.add_argument("--min-confidence", default="partial",
                      choices=["observed", "partial", "modelled"])
    plan.add_argument("--max-distance", type=int, default=3)
    plan.add_argument("--prefer-verticals", default=None, help="Comma-separated")
    plan.add_argument("--exclude-verticals", default=None, help="Comma-separated")
    plan.add_argument("--geographies", default=None, help="Comma-separated ISO codes")
    plan.add_argument("--narrate", action="store_true", help="Also write the business plan")
    plan.add_argument("--pdf", action="store_true",
                      help="Also export the whole plan as a PDF (inputs, projection, spaces, "
                           "business plan, assumptions)")
    plan.add_argument("--json", action="store_true")
    plan.add_argument("--provider", default=None)

    plans = sub.add_parser("plans", help="List stored plans")
    plans.add_argument("--limit", type=int, default=20)

    cscrape = sub.add_parser("competitor-scrape",
                             help="Crawl competitor sites into the profiling corpus (robots-aware)")
    cscrape.add_argument("--competitors", default=None, help="Comma-separated register ids")
    cscrape.add_argument("--max-pages", type=int, default=None, help="Override pages per competitor")

    cprofile = sub.add_parser("competitor-profile",
                              help="Build a structured profile per competitor from the crawled corpus")
    cprofile.add_argument("--competitors", default=None, help="Comma-separated register ids")
    cprofile.add_argument("--force", action="store_true", help="Rebuild even when the corpus has not moved")
    cprofile.add_argument("--provider", default=None)

    canalyse = sub.add_parser("competitor-analysis",
                              help="Per-topic competitor analysis, with the differentiation angle per competitor")
    canalyse.add_argument("--topics", default=None, help="Comma-separated topic ids")
    canalyse.add_argument("--limit", type=int, default=None)
    canalyse.add_argument("--force", action="store_true", help="Regenerate even when current")
    canalyse.add_argument("--no-llm", action="store_true",
                          help="Structural join only — no written comparison")
    canalyse.add_argument("--provider", default=None)

    describe = sub.add_parser("describe", help="Generate long-form descriptions (FR-14, FR-18)")
    describe.add_argument("--topics", default=None, help="Comma-separated topic ids")
    describe.add_argument("--limit", type=int, default=None, help="Stop after this many topics")
    describe.add_argument("--force", action="store_true", help="Regenerate even if current")
    describe.add_argument("--provider", default=None)

    caps = sub.add_parser("capabilities", help="Capability vocabulary: map offers, tag spaces, "
                                                "capability-seeded search and generation")
    caps_sub = caps.add_subparsers(dest="caps_action", required=True)
    caps_sub.add_parser("check", help="Validate config/taxonomy/capabilities.yaml")
    c_map = caps_sub.add_parser("map-offers", help="Map every portfolio offer to the capabilities it relies on")
    c_map.add_argument("--force", action="store_true", help="Remap offers whose text has not changed")
    c_map.add_argument("--offers", default=None, help="Comma-separated offer ids")
    c_map.add_argument("--provider", default=None)
    c_tag = caps_sub.add_parser("tag-spaces", help="Tag live spaces with the capabilities they require")
    c_tag.add_argument("--force", action="store_true", help="Retag spaces whose tagging is current")
    c_tag.add_argument("--topics", default=None, help="Comma-separated topic ids")
    c_tag.add_argument("--limit", type=int, default=None)
    c_tag.add_argument("--provider", default=None)
    c_scout = caps_sub.add_parser("scout", help="Search market evidence by capability and list the evidence groups")
    c_scout.add_argument("--capability", default=None,
                         help="Comma-separated capability ids (default: all)")
    c_scout.add_argument("--needs", type=int, default=8, help="Capabilities to search (in rotation)")
    c_scout.add_argument("--no-search", action="store_true", help="Only propose the needs")
    c_scout.add_argument("--provider", default=None)
    c_gen = caps_sub.add_parser("generate", help="Generate spaces adjacent to the portfolio from capabilities")
    c_gen.add_argument("--capability", default=None,
                       help="Comma-separated capability ids (default: all)")
    c_gen.add_argument("--count", type=int, default=5, help="Spaces to create (1-25)")
    c_gen.add_argument("--no-search", action="store_true",
                       help="Answer the needs from the corpus without searching first")
    c_gen.add_argument("--provider", default=None)
    c_rep = caps_sub.add_parser("report", help="Measure capability-seeded search and portfolio adjacency")
    c_rep.add_argument("--json", action="store_true")

    rewrite = sub.add_parser("rewrite", help="Sharpen the titles of existing spaces and merge duplicates "
                                                "(propose to an Excel for review, then apply)")
    rewrite.add_argument("action", choices=["propose", "apply"])
    rewrite.add_argument("--file", default="data/rewrite_review.xlsx",
                         help="Review file written by propose and read by apply")
    rewrite.add_argument("--topics", default=None, help="Comma-separated topic ids (propose only)")
    rewrite.add_argument("--no-describe", action="store_true",
                         help="apply: do not write the descriptions afterwards")
    rewrite.add_argument("--provider", default=None)

    scope = sub.add_parser("scope", help="Find live spaces whose buyer Orange Business does not sell to "
                                         "(local government, hospitals, SMEs, single-country bodies)")
    scope.add_argument("action", choices=["review", "apply"],
                       help="review: list them; apply: move them to the 'rejected' state")
    scope.add_argument("--no-model", action="store_true",
                       help="Word rules only; skip the model judgement (catches no single-country buyers)")
    scope.add_argument("--provider", default=None)

    geos = sub.add_parser("tidy-geographies",
                          help="Drop EU member states from spaces that also list EU")
    geos.add_argument("--apply", action="store_true", help="Write the change (default: dry run)")

    images = sub.add_parser("images", help="Card pictures for the Cards view")
    images_sub = images.add_subparsers(dest="images_command", required=True)
    img_auto = images_sub.add_parser(
        "auto", help="Pick a fitting picture per space from its own sources, judged by a vision model")
    img_auto.add_argument("--apply", action="store_true", help="Store the choices (default: dry run)")
    img_auto.add_argument("--topics", default=None, help="Comma-separated space ids (default: every live space)")
    img_auto.add_argument("--limit", type=int, default=None)
    img_auto.add_argument("--force", action="store_true",
                          help="Judge again spaces that already have an automatic choice "
                               "(a person's choice is never replaced)")
    img_auto.add_argument("--min-fit", choices=("good", "acceptable"), default="good",
                          help="Lowest verdict a picture may have to be chosen (default: good)")
    img_auto.add_argument("--show-ratings", action="store_true", help="Print the verdict on every picture")

    brief = sub.add_parser("brief", help="Render the sales/presales PDF brief (FR-18)")
    brief.add_argument("topic_id", nargs="?", default=None)
    brief.add_argument("--all", action="store_true", help="Every topic that has a description")
    brief.add_argument("--open", action="store_true", help="Open the PDF when it is written")

    # Accounts. The web interface can change a password but not create the
    # second account, and it should not be able to: handing the running app the
    # power to mint logins turns any session hijack into a permanent one.
    user = sub.add_parser("user", help="Manage the accounts that can sign in to the web interface")
    user_sub = user.add_subparsers(dest="user_command", required=True)
    user_sub.add_parser("list", help="Accounts, when they last signed in, and which still hold the shipped password")
    user_add = user_sub.add_parser("add", help="Create an account")
    user_add.add_argument("username")
    user_add.add_argument("--password", default=None,
                          help="Omit to be prompted, which keeps it out of the shell history")
    user_add.add_argument("--name", default=None, help="Display name")
    user_add.add_argument("--admin", action="store_true",
                          help="Give the account the admin role (analysis and generation screens)")
    user_pw = user_sub.add_parser("passwd", help="Change an account's password (ends its sessions)")
    user_pw.add_argument("username")
    user_pw.add_argument("--password", default=None, help="Omit to be prompted")
    user_rm = user_sub.add_parser("remove", help="Delete an account and its sessions")
    user_rm.add_argument("username")
    user_out = user_sub.add_parser("signout", help="End every session an account holds")
    user_out.add_argument("username")

    delete_space = sub.add_parser(
        "delete-space", help="Remove an opportunity space and every row attached to it")
    delete_space.add_argument("topic_id")
    delete_space.add_argument("--yes", action="store_true",
                              help="Skip the confirmation prompt")

    serve = sub.add_parser("serve", help="Run the read API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--reload", action="store_true")

    args = parser.parse_args(argv)
    _setup_logging(args.verbose)
    cfg = get_config()
    db = Database(cfg.db_path)
    if args.command not in ("init", "check"):
        # Every model call a CLI run makes lands in the footprint ledger.
        from .footprint import Ledger
        LLMClient.usage_sink = Ledger(db).record

    if args.command == "init":
        db.init_schema()
        print(f"Schema created at {cfg.db_path}")
        return 0

    if args.command == "check":
        print(f"Config OK — weight set {cfg.weight_set}, pipeline {cfg.pipeline_version}")
        print(f"  verticals        {len(cfg.verticals):>3}")
        print(f"  use cases        {len(cfg.use_cases):>3}  (§3.3 target 40-60)")
        print(f"  technologies     {len(cfg.technologies):>3}  (§3.3 target 25-40)")
        print(f"  domains          {len(cfg.domains):>3}")
        print(f"  personas         {len(cfg.personas):>3}")
        print(f"  signal types     {len(cfg.signal_types):>3}")
        lex = cfg.lexicon_terms()
        print(f"  lexicon terms    {len(lex):>3}  across {', '.join(cfg.lexicon_languages)} "
              f"(FR-28 relevance gate)")
        print(f"  offers           {len(cfg.offers['offers']):>3}")
        print(f"  named references {len(cfg.references['named']):>3}")
        print(f"  partners         {len(cfg.assets['partners']):>3}")
        print(f"  crosswalk rows   {len(cfg.cpv_to_vertical.rows) + len(cfg.cpv_to_use_case.rows):>3}")
        nace_rows = sum(len(v) for v in cfg.vertical_to_nace.values())
        print(f"  sizing crosswalk {nace_rows:>3} NACE rows over {len(cfg.vertical_to_nace)} verticals, "
              f"{len(cfg.technology_to_adoption)} technology adoption rows  (sizing {cfg.sizing_version})")
        print(f"  competitors      {len(cfg.competitors_raw['competitors']):>3}  ({cfg.competitor_version})")
        enabled = [s["id"] for s in cfg.enabled_sources()]
        catalogued = len(cfg.sources["sources"])
        print(f"  sources          {len(enabled):>3} enabled of {catalogued} catalogued: {', '.join(enabled)}")
        pending = [s["id"] for s in cfg.enabled_sources() if s.get("terms_checked") == "pending"]
        if pending:
            print(f"\n  NFR-07 WARNING: terms of use unconfirmed for: {', '.join(pending)}")
            print("  These must be cleared in Sprint 0 before non-prototype use.")

        # §4.12 names silent coverage loss as a real risk, and `ncsc_uk` proved
        # it: enabled for the whole build, never returned a single item, and
        # said nothing — because graceful degradation makes a dead source cost
        # nothing, and a source that returns zero looks exactly like a source
        # with no news. A catalogue entry that has never produced evidence is a
        # configuration error until someone says otherwise.
        if db.path.exists():
            db.init_schema()
            counted = {r["source_id"]: r["n"] for r in db.query(
                "SELECT source_id, COUNT(*) AS n FROM signals GROUP BY source_id")}
            silent = [s["id"] for s in cfg.enabled_sources() if not counted.get(s["id"])]
            if silent:
                print(f"\n  ZERO-YIELD WARNING: enabled but no signal has ever been stored for: "
                      f"{', '.join(silent)}")
                print("  Either the source has not run yet, or it is failing silently — check "
                      "`collect.errors` in the last refresh before assuming the former.")
        return 0

    if args.command == "internal":
        db.init_schema()
        if args.internal_command == "add":
            geographies = [g.strip() for g in (args.geographies or "").split(",") if g.strip()]
            internal_id = internal_intake.record(
                db, author=args.author, kind=args.kind, title=args.title, body=args.body,
                vertical=args.vertical, geographies=geographies, account_hint=args.account_hint,
            )
            print(f"Recorded {internal_id} — pending moderation. "
                  f"Approve with: radar internal moderate {internal_id}")
            return 0
        if args.internal_command == "moderate":
            found = internal_intake.moderate(db, args.internal_id, approved=not args.reject)
            if not found:
                print(f"No internal signal with id {args.internal_id!r}", file=sys.stderr)
                return 2
            print(f"{args.internal_id} {'rejected' if args.reject else 'approved'}")
            return 0
        if args.internal_command == "pending":
            rows = internal_intake.pending(db)
            if not rows:
                print("Nothing awaiting moderation.")
                return 0
            for row in rows:
                print(f"{row['id']}  {row['created_at'][:10]}  {row['kind']:<22}  "
                      f"{row['author']:<18}  {row['title'][:60]}")
            return 0
        if args.internal_command == "promote":
            print(json.dumps(internal_intake.promote(cfg, db), indent=2))
            return 0

    if args.command == "graph":
        db.init_schema()
        print(json.dumps(build_graph(cfg, db), indent=2))
        return 0

    if args.command in ("refresh", "replay"):
        if getattr(args, "provider", None):
            import os
            os.environ["RADAR_LLM_PROVIDER"] = args.provider
        use_llm = not getattr(args, "no_llm", False)
        llm = LLMClient(max_retries=cfg.settings["llm"]["max_retries"]) if use_llm else None
        runner = RefreshRunner(cfg, db, llm, Embedder())
        if args.command == "replay":
            reference_date = dt.date.fromisoformat(args.date)
            if reference_date >= dt.date.today():
                print("Replay requires a past date.", file=sys.stderr)
                return 2
            stats = runner.run(reference_date, args.since_days, max_clusters=args.max_clusters)
        else:
            stages = tuple(s.strip() for s in args.stages.split(",") if s.strip())
            unknown = [s for s in stages if s not in STAGES]
            if unknown:
                print(f"Unknown stage(s): {unknown}. Known: {list(STAGES)}", file=sys.stderr)
                return 2
            stats = runner.run(
                since_days=args.since_days,
                stages=stages,
                source_ids=[s.strip() for s in args.sources.split(",")] if args.sources else None,
                max_clusters=args.max_clusters,
                target_topics=args.target_topics,
                use_llm=use_llm,
                run_critic=not args.no_critic,
                run_entailment=not args.no_entailment,
            )
        print(json.dumps(stats, indent=2, default=str))
        return 0

    if args.command == "reference-data":
        from .reference import ReferenceDataFetcher, reference_status
        stats = ReferenceDataFetcher(cfg, db).run(
            series_ids=[s.strip() for s in args.series.split(",")] if args.series else None,
            force=args.force,
        )
        print(json.dumps(stats, indent=2))
        print(json.dumps(reference_status(db), indent=2, default=str))
        return 0

    if args.command == "size":
        from .sizing import MarketSizer
        stats = MarketSizer(cfg, db).run(
            topic_ids=[t.strip() for t in args.topics.split(",")] if args.topics else None
        )
        print(json.dumps(stats, indent=2))
        if stats.get("no_estimate"):
            print(f"\n{len(stats['no_estimate'])} topic(s) could not be sized. §4.3.4 prefers a "
                  f"missing number to a manufactured one; run `radar reference-data` if the "
                  f"reference store is empty.")
        return 0

    if args.command == "competition":
        from .competition import CompetitionAnalyser
        stats = CompetitionAnalyser(cfg, db).run(
            topic_ids=[t.strip() for t in args.topics.split(",")] if args.topics else None
        )
        print(json.dumps(stats, indent=2))
        return 0

    if args.command == "plans":
        from .planner import list_plans
        for row in list_plans(db, args.limit):
            pr = row["projection"] or {}
            print(f"{row['id']}  {row['created_at'][:16]}  {row['selected_count']:>3} spaces  "
                  f"profit EUR{(pr.get('profit_total') or 0)/1e6:>8,.0f}m  {row['label']}")
        return 0

    if args.command == "plan":
        if getattr(args, "provider", None):
            import os
            os.environ["RADAR_LLM_PROVIDER"] = args.provider
        from .planner import Planner, PlanInputs

        def split(v):
            return tuple(x.strip() for x in v.split(",")) if v else ()

        inputs = PlanInputs(
            label=args.label, objective=args.objective, plan_years=args.years,
            source=args.source, from_stage=args.from_stage,
            budget_person_years=args.budget, entry_slots_per_year=args.slots,
            pool_availability=args.availability, min_confidence=args.min_confidence,
            max_portfolio_distance=args.max_distance,
            prefer_verticals=split(args.prefer_verticals),
            exclude_verticals=split(args.exclude_verticals),
            geographies=split(args.geographies),
        )
        planner = Planner(cfg, db)
        result = planner.plan(inputs)
        if args.narrate:
            result = planner.narrate(result["id"])
        report = None
        if args.pdf:
            from .plan_report import PlanReportBuilder
            # After the narrative, never before: the document is a snapshot, and
            # one taken first would be missing the business plan.
            report = PlanReportBuilder(cfg, db).build(planner.get(result["id"]))
            result["report"] = report
        if args.json:
            print(json.dumps(result, indent=2, default=str))
            return 0
        pr = result["projection"]
        print(f"\n{result['id']}  —  {result['label']}")
        print(f"{result['selected_count']} spaces selected from {result['considered_count']} candidates\n")
        print(f"{'year':>6}{'revenue':>14}{'profit':>12}")
        for i, (rev, prof) in enumerate(zip(pr["revenue_by_year"], pr["profit_by_year"]), 1):
            print(f"{i:>6}{rev/1e6:>13,.1f}m{prof/1e6:>11,.1f}m")
        print(f"{'total':>6}{pr['revenue_total']/1e6:>13,.1f}m{pr['profit_total']/1e6:>11,.1f}m")
        print(f"\nprofit band  EUR{pr['profit_total_low']/1e6:,.0f}m - EUR{pr['profit_total_high']/1e6:,.0f}m")
        print(f"NPV @ {pr['discount_rate']:.1%}  EUR{pr['npv_profit']/1e6:,.0f}m")
        print(f"year-{pr['years']} revenue is {pr['year5_share_of_segment']:.1%} of the filed segment")
        binding = (result.get("capacity_usage") or {}).get("binding") or []
        if binding:
            print("\nwhat bound this plan:")
            for b in binding:
                print(f"  - {b}")
        for f in result.get("flags") or []:
            print(f"\n[{f['severity'].upper()}] {f['message']}")
        if result.get("narrative"):
            print(f"\n{result['narrative'].get('headline','')}")
        if report:
            print(f"\nPDF  {report['path']}  ({report['bytes']:,} bytes)")
        return 0

    if args.command == "competitor-scrape":
        from .competitor_intel import CompetitorCrawler
        crawler = CompetitorCrawler(cfg, db)
        if args.max_pages:
            crawler.max_pages = args.max_pages
        stats = crawler.run(
            only=[c.strip() for c in args.competitors.split(",")] if args.competitors else None
        )
        print(json.dumps(stats, indent=2))
        return 0

    if args.command == "competitor-profile":
        if getattr(args, "provider", None):
            import os
            os.environ["RADAR_LLM_PROVIDER"] = args.provider
        from .competitor_intel import ProfileBuilder
        stats = ProfileBuilder(cfg, db).run(
            only=[c.strip() for c in args.competitors.split(",")] if args.competitors else None,
            force=args.force,
        )
        print(json.dumps(stats, indent=2))
        return 0

    if args.command == "competitor-analysis":
        if getattr(args, "provider", None):
            import os
            os.environ["RADAR_LLM_PROVIDER"] = args.provider
        from .competitor_analysis import CompetitorAnalyst
        stats = CompetitorAnalyst(cfg, db).run(
            topic_ids=[t.strip() for t in args.topics.split(",")] if args.topics else None,
            limit=args.limit, force=args.force, use_llm=not args.no_llm,
        )
        print(json.dumps(stats, indent=2))
        return 0

    if args.command == "describe":
        if getattr(args, "provider", None):
            import os
            os.environ["RADAR_LLM_PROVIDER"] = args.provider
        from .pipeline.describe import DescriptionGenerator
        generator = DescriptionGenerator(cfg, db, LLMClient(max_retries=cfg.settings["llm"]["max_retries"]))
        stats = generator.run(
            topic_ids=[t.strip() for t in args.topics.split(",")] if args.topics else None,
            limit=args.limit, force=args.force,
        )
        print(json.dumps(stats, indent=2))
        return 0

    if args.command == "capabilities":
        return _capabilities_command(args, cfg, db)

    if args.command == "rewrite":
        if getattr(args, "provider", None):
            import os
            os.environ["RADAR_LLM_PROVIDER"] = args.provider
        from .pipeline.rewrite import StatementRewriter
        rewriter = StatementRewriter(cfg, db, LLMClient(max_retries=cfg.settings["llm"]["max_retries"]))
        if args.action == "propose":
            result = rewriter.propose(
                topic_ids=[t.strip() for t in args.topics.split(",")] if args.topics else None)
            path = rewriter.write_review(result, Path(args.file))
            counts: dict[str, int] = {}
            for r in result["rewrites"]:
                counts[r["status"]] = counts.get(r["status"], 0) + 1
            print(json.dumps({"review_file": str(path), "spaces": len(result["rewrites"]),
                              "by_status": counts, "merge_suggestions": len(result["merges"])}, indent=2))
            return 0
        print(json.dumps(rewriter.apply(Path(args.file), describe=not args.no_describe), indent=2))
        return 0

    if args.command == "scope":
        if getattr(args, "provider", None):
            import os
            os.environ["RADAR_LLM_PROVIDER"] = args.provider
        from .customer_scope import ScopeReview
        llm = None if args.no_model else LLMClient(max_retries=cfg.settings["llm"]["max_retries"])
        result = ScopeReview(cfg, db, llm).review(apply=args.action == "apply")
        for r in result["results"]:
            if not r["in_scope"]:
                print(f"{r['id']}  [{r['category']}, {r['source']}]  {r['statement']}\n"
                      f"        buyer: {r['buyer']} — {r['reason']}")
        print(json.dumps({k: result[k] for k in ("considered", "out_of_scope", "applied")}, indent=2))
        if args.action == "review" and result["out_of_scope"]:
            print("Nothing changed. Run `radar scope apply` to move these to the 'rejected' state.")
        return 0

    if args.command == "images":
        import os
        from .cover_images import CoverImages, auto_choose
        # The picture tables post-date most databases, and the CLI may run
        # before the server has ever created them. Idempotent.
        db.init_schema()
        service = CoverImages(db, Path(os.getenv("RADAR_IMAGE_DIR") or (Path(cfg.db_path).parent / "images")),
                              cfg.user_agent)
        llm = LLMClient(max_retries=cfg.settings["llm"]["max_retries"])
        if args.topics:
            ids = [t.strip() for t in args.topics.split(",") if t.strip()]
        else:
            ids = [r["id"] for r in db.query(
                "SELECT id FROM opportunity_spaces WHERE merged_into IS NULL "
                "AND state IN ('active','watchlist','fading') ORDER BY id")]
        if args.limit:
            ids = ids[: args.limit]
        counts: dict[str, int] = {}
        for n, topic_id in enumerate(ids, 1):
            try:
                result = auto_choose(service, llm, topic_id, apply=args.apply, force=args.force,
                                     min_fit=args.min_fit)
            except Exception as exc:  # noqa: BLE001 — one space failing must not stop the run
                result = {"topic_id": topic_id, "outcome": "error", "reason": str(exc)[:200]}
            counts[result["outcome"]] = counts.get(result["outcome"], 0) + 1
            pick = (f" -> {result['signal_id']} ({result.get('fit')})" if result.get("signal_id") else "")
            print(f"[{n}/{len(ids)}] {topic_id}: {result['outcome']}{pick} - {result.get('reason', '')}",
                  flush=True)
            if args.show_ratings:
                for r in result.get("ratings", []):
                    print(f"      {r.get('fit', '?'):>10}  {r.get('kind') or '':<12} {r.get('signal_id')}  {r.get('why')}")
        print(json.dumps(counts), "" if args.apply else "(dry run; add --apply to store the choices)")
        return 0

    if args.command == "tidy-geographies":
        from . import geography
        from .db import js, unjs
        changed = []
        for row in db.query("SELECT id, geographies FROM opportunity_spaces WHERE merged_into IS NULL"):
            before = unjs(row["geographies"], []) or []
            after = geography.normalise(before)
            if after != before:
                changed.append((row["id"], before, after))
        for topic_id, before, after in changed:
            print(f"{topic_id}: {before} -> {after}")
        if args.apply and changed:
            with db.cursor() as cur:
                for topic_id, _, after in changed:
                    cur.execute("UPDATE opportunity_spaces SET geographies = ? WHERE id = ?",
                                (js(after), topic_id))
        print(f"{len(changed)} space(s) {'updated' if args.apply else 'would change (dry run; add --apply)'}")
        return 0

    if args.command == "brief":
        from .brief import BriefBuilder
        builder = BriefBuilder(cfg, db)
        if args.all:
            rows = db.query(
                "SELECT opportunity_id FROM topic_descriptions ORDER BY opportunity_id"
            )
            targets = [r["opportunity_id"] for r in rows]
            if not targets:
                print("No descriptions generated yet — run `radar describe` first.", file=sys.stderr)
                return 1
        elif args.topic_id:
            targets = [args.topic_id]
        else:
            print("Give a topic id or --all.", file=sys.stderr)
            return 2
        for topic_id in targets:
            try:
                meta = builder.build(topic_id)
            except KeyError as exc:
                print(exc, file=sys.stderr)
                return 1
            print(f"{topic_id}  {meta['bytes']:>7} bytes  {meta['filename']}")
        if args.open and len(targets) == 1:
            import subprocess
            from .brief import brief_path
            path = brief_path(db, targets[0])
            if path:
                if sys.platform == "win32":
                    os.startfile(str(path))
                else:
                    opener = "open" if sys.platform == "darwin" else "xdg-open"
                    subprocess.run([opener, str(path)], check=False)
        return 0

    read = ReadModel(cfg, db)

    if args.command == "topics":
        from .readmodel import SORTS
        if args.sort not in SORTS:
            print(f"Unknown sort {args.sort!r}. Known: {list(SORTS)}", file=sys.stderr)
            return 2
        filters = {}
        for key, value in (("vertical", args.vertical), ("domain", args.domain),
                           ("horizon", args.horizon), ("competition", args.competition)):
            if value:
                filters[key] = [v.strip() for v in value.split(",")]
        view = read.view(filters, args.limit, sort=args.sort)
        if args.json:
            print(json.dumps(view, indent=2, default=str))
            return 0
        from .readmodel import SORTS as _SORTS
        print(f"\n{view['total_matching']} matching, showing {len(view['topics'])} "
              f"(weight set {view['weight_set']}, order: {_SORTS[view['sort']].lower()})")
        if view["last_refresh"]:
            print(f"Last refresh: {view['last_refresh'].get('finished_at') or view['last_refresh']['started_at']}")
        print()
        for i, topic in enumerate(view["topics"], 1):
            att = (topic.get("attractiveness") or {}).get("score", 0)
            rtw = (topic.get("right_to_win") or {}).get("score", 0)
            gap = "  [EVIDENCE GAP]" if topic["evidence_gap_warning"] else ""
            from .sizing import format_eur
            size = (topic.get("market_size_summary") or {}).get("sam_base")
            level = (topic.get("competition") or {}).get("level") or "-"
            print(f"{i:2}. {topic['id']}  A={att:5.1f}  RtW={rtw:5.1f}  "
                  f"L{topic['portfolio_distance']}  {topic['horizon'] or '?':5}  {topic['state']:9}"
                  f"  SAM {format_eur(size):>8}  competition {level:6}{gap}")
            print(f"    {topic['statement']}")
            print(f"    {topic['labels']['vertical']} x {topic['labels']['use_case']} x "
                  f"{topic['labels']['technology']}  ({topic['signal_count']} signals)")
            if topic.get("next_action"):
                print(f"    -> {topic['next_action']}")
            print()
        return 0

    if args.command == "show":
        topic = read.topic(args.topic_id)
        if topic is None:
            print(f"No such topic: {args.topic_id}", file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps(topic, indent=2, default=str))
            return 0
        _print_topic(topic)
        return 0

    if args.command == "whitespace":
        rows = read.white_space(args.min_attractiveness)
        print(f"\nWhite space — high attractiveness, no path from the portfolio ({len(rows)} topics)\n")
        for topic in rows:
            att = (topic.get("attractiveness") or {}).get("score", 0)
            print(f"  {topic['id']}  A={att:5.1f}  L{topic['portfolio_distance']}  {topic['statement']}")
        return 0

    if args.command == "orphan-offers":
        from .graph import Linker
        rows = Linker(cfg, db).offers_without_topics()
        print(f"\nOffers with no live opportunity space attached ({len(rows)}) — portfolio-decay signal (§4.5.5)\n")
        for row in rows:
            print(f"  {row['id']:45} {row['label']}")
        return 0

    if args.command == "coverage":
        print(json.dumps(read.coverage(), indent=2))
        return 0

    if args.command == "confirm-link":
        now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        with db.cursor() as cur:
            cur.execute(
                "INSERT OR REPLACE INTO link_pattern_decisions (pattern, decision, curator, reason, decided_at) "
                "VALUES (?,?,?,?,?)",
                (args.pattern, args.decision, args.curator, args.reason, now),
            )
        print(f"Recorded: {args.pattern} -> {args.decision} by {args.curator}")
        print("Re-run `radar refresh --stages link` to apply it to existing topics.")
        return 0

    if args.command == "user":
        from . import auth as auth_mod
        db.init_schema()
        service = auth_mod.AuthService(db)
        service.ensure_seed_user()

        def _ask(prompt: str) -> str:
            import getpass
            first = getpass.getpass(f"{prompt}: ")
            if first != getpass.getpass("Repeat: "):
                raise auth_mod.AuthError("The two entries do not match.")
            return first

        try:
            if args.user_command == "list":
                rows = service.list_users()
                print(f"{'USERNAME':<20} {'LAST SIGN-IN':<22} {'PASSWORD CHANGED':<22} NOTE")
                for row in rows:
                    note = "SHIPPED DEFAULT — change it" if row["must_change_password"] else ""
                    print(f"{row['username']:<20} {(row['last_login_at'] or 'never'):<22} "
                          f"{row['password_changed_at']:<22} {note}")
                print(f"\n{len(rows)} account(s)")
                return 0

            if args.user_command == "add":
                password = args.password or _ask(f"Password for {args.username}")
                created = service.create_user(args.username, password, display_name=args.name,
                                              role="admin" if args.admin else "user")
                print(f"Created {created['username']}")
                return 0

            if args.user_command == "passwd":
                password = args.password or _ask(f"New password for {args.username}")
                service.set_password(args.username, password)
                print(f"Password changed for {args.username}; its sessions have been ended.")
                return 0

            if args.user_command == "remove":
                if service.delete_user(args.username):
                    print(f"Removed {args.username}")
                    return 0
                print(f"No account called {args.username}")
                return 1

            if args.user_command == "signout":
                ended = service.logout_everywhere(args.username)
                print(f"Ended {ended} session(s) for {args.username}")
                return 0
        except auth_mod.AuthError as exc:
            print(f"Refused: {exc}")
            return 1
        return 1

    if args.command == "delete-space":
        from . import deletion
        try:
            impact = deletion.deletion_impact(db, args.topic_id)
        except deletion.TopicNotFound:
            print(f"No such opportunity space: {args.topic_id}")
            return 1

        print(f"\n{args.topic_id}  {impact['statement']}")
        print(f"  {impact['triple']['vertical']} x {impact['triple']['use_case']} x "
              f"{impact['triple']['technology']}  [{impact['state']}]")
        for entry in impact["removes"]:
            print(f"  - {entry['count']:>4} {entry['label']}")
        if impact["merged_duplicates"]:
            print(f"  - also the duplicates folded into it: "
                  f"{', '.join(impact['merged_duplicates'])}")
        for plan in {p["id"]: p for p in impact["plans"]}.values():
            print(f"  ! plan {plan['id']} ({plan['label'] or 'unlabelled'}) selected this space; "
                  f"its stored projection will no longer add up")
        print(f"  = {impact['signals_kept']} signals stay — evidence is shared, "
              f"only the attachment goes")

        if not args.yes:
            if input("\nDelete it? [y/N] ").strip().lower() not in {"y", "yes"}:
                print("Left alone.")
                return 1
        report = deletion.delete_topic(db, args.topic_id)
        print(f"Deleted {args.topic_id} ({report['brief_files_removed']} brief file(s) removed).")
        print("Note: identity is the taxonomy triple (DR-03), so a later refresh that finds the "
              "same triple in the evidence will synthesise this space again.")
        return 0

    if args.command == "serve":
        import uvicorn
        uvicorn.run("radar.api:app", host=args.host, port=args.port, reload=args.reload)
        return 0

    return 1


def _print_topic(topic: dict) -> None:
    print(f"\n{'=' * 78}\n{topic['id']}  v{topic['version']}   {topic['statement']}\n{'=' * 78}")
    print(f"Triple      : {topic['triple']['vertical']} x {topic['triple']['use_case']} x "
          f"{topic['triple']['technology']}")
    print(f"State       : {topic['state']} — {topic['state_reason']}")
    print(f"Horizon     : {topic['horizon']} (basis: {topic['horizon_basis']})")
    print(f"Distance    : L{topic['portfolio_distance']}  link types {topic['link_types']}")
    print(f"Refreshed   : {topic['last_refresh']}  (first seen {topic['first_seen']})")

    for kind in ("attractiveness", "right_to_win"):
        score = topic.get(kind)
        if not score:
            continue
        print(f"\n{kind.upper()}: {score['score']}   [weight set {score['weight_set']}]")
        for name, value in sorted(score["components"].items(), key=lambda kv: -kv[1]):
            bar = "#" * int(value / 4)
            print(f"    {name:26} {value:6.2f}  {bar}")

    if topic["evidence_gap_warning"]:
        density = topic.get("reference_density", {})
        print(f"\n!! EVIDENCE GAP (SC-13): {density.get('published_story_count')} published references in "
              f"{density.get('vertical')}, threshold {density.get('threshold')}")

    print("\nWHY HOT (every claim evidence-bound, FR-14):")
    for claim in topic["why_hot"]:
        print(f"  - {claim['claim']}")
        print(f"    signals: {', '.join(claim['signals'])}")

    print("\nCAN WE PLAY / CAN WE WIN (named, individually inspectable — LK-08):")
    for link in sorted(topic["links"], key=lambda l: l["link_type"]):
        curator = f" confirmed by {link['confirmed_by']}" if link["confirmed_by"] else " UNCONFIRMED"
        print(f"  [{link['link_type']}] {link['label']:42} conf={link['confidence']:.2f}{curator}")
        print(f"        {link['evidence'].get('rule', '')}")

    print("\nNEXT ACTION (FR-17):")
    print(f"  {topic.get('next_action') or '(none yet)'}")

    if topic.get("signals"):
        print(f"\nSOURCES ({len(topic['signals'])}) — NFR-02 lineage:")
        for signal in topic["signals"][:12]:
            print(f"  [{signal['id']}] t{signal['tier']} {signal['published_at']} "
                  f"{signal['publisher'][:28]:28} {signal['title'][:52]}")
            print(f"        {signal['url']}")

    print(f"\nPROVENANCE (DR-10): {topic['provenance']}")



def _capabilities_command(args, cfg, db) -> int:
    """`radar capabilities ...` (radar.capabilities, radar.capability_search)."""
    from . import capability_search
    from .capabilities import (OfferCapabilityMapper, SpaceCapabilityTagger, load_catalogue,
                               load_offer_map)

    if getattr(args, "provider", None):
        os.environ["RADAR_LLM_PROVIDER"] = args.provider
    catalogue = load_catalogue()
    action = args.caps_action

    def ids(text):
        return [t.strip() for t in (text or "").split(",") if t.strip()]

    if action == "check":
        problems = catalogue.validate(cfg)
        print(f"Capability catalogue {catalogue.version}: {len(catalogue.items)} capabilities "
              f"in {len(catalogue.groups)} groups")
        mapped = load_offer_map().get("offers") or {}
        print(f"  offers mapped    {len(mapped):>3}")
        for problem in problems:
            print(f"  ERROR: {problem}")
        return 1 if problems else 0

    if action == "report":
        data = capability_search.report(cfg, db)
        print(capability_search.dump(data) if args.json else capability_search.format_report(data))
        return 0

    llm = LLMClient(max_retries=cfg.settings["llm"]["max_retries"])
    if action == "map-offers":
        from .portfolio import PortfolioStore
        stats = OfferCapabilityMapper(llm, catalogue).run(
            PortfolioStore().get(), force=args.force, offer_ids=ids(args.offers) or None,
            progress=lambda m: print(m, file=sys.stderr))
        print(json.dumps(stats, indent=2))
        return 0 if not stats["failed"] else 1

    if action == "tag-spaces":
        conf = cfg.settings.get("capabilities") or {}
        stats = SpaceCapabilityTagger(cfg, db, llm, catalogue).run(
            topic_ids=ids(args.topics) or None, force=args.force, limit=args.limit,
            max_workers=int(conf.get("max_parallel", 4)),
            progress=lambda m: print(m, file=sys.stderr))
        print(json.dumps(stats, indent=2))
        return 0 if not stats["failed"] else 1

    chosen = ids(args.capability)
    unknown = [c for c in chosen if c not in catalogue]
    if unknown:
        print(f"Unknown capability id(s): {unknown}. Known: {[c.id for c in catalogue.items]}",
              file=sys.stderr)
        return 2

    if action == "scout":
        db.init_schema()
        refresh_id = f"CS-{dt.datetime.now().strftime('%Y%m%d-%H%M%S')}"
        embedder = None if args.no_search else Embedder()
        selected = chosen or [c.id for c in catalogue.items]
        batch = capability_search.search_rotation(db, selected, args.needs, catalogue)
        units = capability_search.capability_terms(llm, batch, catalogue)
        for unit in units:
            print(f"- {catalogue.label(unit.capability)}: {'; '.join(unit.terms)}")
        if not args.no_search and units:
            for found in capability_search.scout_needs(cfg, db, llm, units, refresh_id,
                                                       embedder=embedder, classify=True):
                print(f"{found['need']['capability']}: stored {found['stored']} new item(s): "
                      f"{found['by_source']}")
        groups = capability_search.evidence_groups(cfg, db, embedder or Embedder(), selected)
        print(f"\n{len(groups)} evidence group(s) not yet covered by the radar:")
        for group in groups[:20]:
            print(f"  {group.score:5.1f}  [{' + '.join(group.capabilities)}] {group.label} "
                  f"({len(group.signal_ids)} signals, {group.publishers} publishers)")
        return 0

    if action == "generate":
        import time
        from .generation import GenerationService
        service = GenerationService(cfg, db)
        job = service.start_from_capabilities(chosen or None, args.count,
                                              research=not args.no_search)
        printed = 0
        while job.status in ("queued", "running"):
            time.sleep(2)
            lines = job.log
            for entry in lines[printed:]:
                print(entry["message"])
            printed = len(lines)
        for entry in job.log[printed:]:
            print(entry["message"])
        print(json.dumps({"status": job.status, "created": job.created_ids,
                          "updated": job.updated_ids, "error": job.error}, indent=2))
        return 0 if job.status == "done" else 1

    return 2

if __name__ == "__main__":
    sys.exit(main())
