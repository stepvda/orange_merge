# Changelog

Notable changes to the Innovation Radar, most recent first. Defects are recorded
alongside features, because several of the defects are more instructive than the
features that exposed them.

---

## Content review: customer scope, plain titles, fictional story, EU geographies

**Changed (2026-12-01).** Five findings from a review of the spaces' content.

* **Customer scope.** Orange Business does not sell to small, single-country
  or local-government organisations. `radar.customer_scope` states the rule in
  the shared Orange context block (generator, description, rewrite), adds test
  J to the critic (out of scope scores 1), and rejects new candidates whose
  buyer or title matches the word rules in `curation.customer_scope`
  (municipalities, hospitals, SMEs …) before the critic is called. The worked
  examples now all name multinational buyers; "French ministries" is gone.
  `radar scope review` lists live spaces that are out of scope (word rules,
  then a model judgement that also recognises single-country buyers);
  `radar scope apply` moves them to `rejected` with the reason. Nothing is
  deleted, and `rejected` is sticky. The word rules alone find 25 of the 97
  live spaces.
* **Plain-language titles.** Title rules and the critic (test K) ask for words a
  non-specialist manager understands. A new deterministic lint rejects acronyms
  and protocol codes that are not in `specificity.plain_acronyms` ("ML-KEM",
  "MCPTT", "RWZIs"). The "In one paragraph" summary asks for the same. Existing
  titles: `radar rewrite propose` (prompt rewrite-v3) now also simplifies them.
* **Description first.** The detailed description is the first section of the
  side pane and the full-screen view, and first in the jump bar.
* **"Who buys and why now" → a fictional customer story.** Always "customer X
  has problem Y, Orange offers Z", ending well, opening with "Fictional
  example:" (added by the validator if the model leaves it out), the customer
  never named. Section key unchanged (`who_buys_and_why`) so the brief and
  presales still find it. Prompt describe-v2; a description written by an older
  prompt now counts as stale, so the next `radar describe` rewrites them all.
* **EU or member states, never both.** `radar.geography.normalise` drops EU
  member states when EU is listed (non-EU countries stay); applied on write and
  read. The geography filter expands EU to its member states, so an EU space
  still appears under France. `radar tidy-geographies --apply` cleans the 11
  stored spaces affected. Side effect: a space that was EU + FR is now
  attributed to no single market cluster, and sizing reads it as EU-wide.

## Critic pass mark recalibrated for gpt-5.4; capability groups on the cluster path

**Changed (2026-12-01).** An investigation of why evidence-led runs created
almost nothing found the critic, not synthesis, was the wall — and for the
whole radar, not only capability runs. All experiments ran on a copy of the
database; harness and results were kept outside the repository.

* **The pass mark was set for another model.** `critic_min_score: 4` dates
  from when the critic ran on deepseek-chat. Only 13 of the 97 live spaces ever
  reached it, all from the DeepSeek era; the other 84 came from the
  title-rewrite tool on openai/gpt-5.4 (which does not gate on the critic) and
  hold an average stored score of 2.0. The API key serves only gpt-5.4.
* **On gpt-5.4 the critic still ranks, one notch lower.** Six deliberately
  generic controls ("Organisations adopting AI to improve operational
  efficiency") scored 1; 17 of 20 live spaces scored 2 (3 scored 1); 81 of 83
  evidence-led candidates scored 2. It never answered "revise" in ~150
  verdicts, so the revise-and-rejudge path never ran.
* **What did not help:** a recalibrated critic prompt (hard gates kept, sector
  swap clarified, score computed from per-test verdicts) still failed all 20
  live spaces; buyer segments extracted from the evidence raised brief-path
  candidates from 4 to 11 but all scored 2; a repair step (critic issues back
  to the generator, re-judged once) found 35 of 41 candidates unfixable from
  their evidence and the 6 repaired still scored 2.
* **Decision:** `critic_min_score: 2`. A 1 (generic) is still rejected; the
  deterministic defences are unchanged. Restore 4 if the critic returns to
  deepseek-chat.
* **Capability groups use the cluster path** (`prepare_brief(...,
  cluster_path=True)`): lensed passes, several candidates each, no brief block.
  Brief path on 12 groups: 7 empty, 12 candidates; cluster path: 0 empty, 83.
  One space per group is kept: approved candidates are ranked by critic score,
  then cited claims, and entailment runs down that order until one holds
  (rather than on every approved candidate).
* Also found: 12 of 20 live spaces carry a why-now the evidence does not
  contain (e.g. a "NetSoft 2026" demo) — mostly titles from the rewrite tool,
  which bypasses the critic.
* **Test run** (3 asked, isolated copy): round 1 created 6 spaces from 6
  groups (43 candidates; 8 below the adjacency floor, 6 scored 1, 1 failed
  entailment). Quality is mixed: e.g. *National rail infrastructure managers
  forecasting passenger demand and crowding with a cloud data platform* (why-now:
  a Network Rail tender) beside spaces whose why-now is a research preprint.
* Fixed from that run: a round could create more than asked (its groups are
  generated in parallel); `_run_briefs(limit=…)` now stops writing at the
  number still missing and cancels briefs not yet started. And a model call
  hung for eight minutes on the proxy: `LLMClient` now sets a 180 s request
  timeout (`RADAR_LLM_TIMEOUT`; the SDK default was 600 s), so a hang falls
  into the retry loop.

---

## Capability generation, evidence first

**Changed (2026-12-01).** Capability runs no longer plan buyer needs and then
look for evidence on them: across three test runs, 28 planned needs gave 0
spaces, because a need specific enough to pass the critic was more specific
than anything the sources returned, and the model rightly declined to build
on it. Each round now:

1. **Searches by capability.** The next selected capabilities in rotation
   (non-generic, held by an offer, least recently searched; at least
   `capabilities.search_per_round`, 8) get model-written market search terms
   (`capability_search.capability_terms`, one call) and run through the
   capability search sources. Items are tagged with their capability.
2. **Groups.** All capability-searched evidence for the selection — this
   run's and earlier runs' — is clustered with the theme stage's own algorithm
   and thresholds (`capability_search.evidence_groups`). A group needs three
   signals from two publishers; it is skipped when most of its evidence
   already backs live spaces, or when its themes and lead titles already look
   like an offer (`group_offer_threshold`, 0.65) or a live space
   (`group_space_threshold`, 0.70).
3. **Generates from the strongest groups**, ~1.5× as many as spaces still
   missing, in parallel. The group's evidence is the payload
   (`Synthesiser.prepare_brief(payload=…)`) under a broad steer: a space for the
   buyer and need the evidence shows, delivered with the group's capabilities,
   with the critic's tests spelled out (budget-holding buyer, technology
   narrower than the capability, why-now from a dated event).

**Groups carry dated events.** Capability evidence was 81% research
(technology-maturity items; Crossref alone 2,393), so the critic kept
rejecting a trend offered as a why-now. Each group's payload now ends with up
to six of the corpus's nearest buying signals, regulations, market moves and
proof points (similarity ≥ 0.45), and groups with events rank higher.
Crossref left the capability search; OpenAlex and arXiv take one term each.
Spelling the critic's tests out in the steer was tried and reverted: the model
returned empty lists instead.

Test runs, 3 spaces asked, isolated copy of the database:

| Design | Raw candidates | Created |
|---|---|---|
| Needs first (3 runs) | 0–7 per run | 0 |
| Evidence first, groups of research only | 29 (20 critic, 9 offer) | 0 |
| + steer with critic tests | 3 | 0 |
| + dated events in each group | 24 (20 critic, 3 offer) | **1** |

The space: *Dutch public health services monitoring vaccine fridges with
cloud-connected temperature sensors under the RIVM medicine-fridge guideline*,
why-now "RIVM medicine-fridge guideline cited in GGD Brabant-Zuidoost tender",
five required capabilities all held by offers.

`radar capabilities scout` now searches the next capabilities in rotation and
lists the evidence groups. The refresh stage searches only. TED is not used
by capability search any more (it needs a use case to pick CPV codes).

---

## Capability generator redesign, parallel synthesis, ETA

**Changed (2026-12-01).**

* **From capabilities** now asks for a number of spaces, not needs per
  capability. Every capability is selected by default (with *Select all*,
  *Clear*, a per-group toggle and *Only what the radar barely covers*). One
  planning call — split into concurrent calls of at most ten needs, each with
  its own share of the capabilities — plans ~1.5× as many needs as spaces
  still missing; each need combines 1–3 selected capabilities, at least one
  not `generic`. Unknown ids, generic-only needs, repeated vertical × use case
  and branded terms are dropped. If curation leaves the run short it plans
  again, telling the model what it already tried (`capabilities.max_rounds`,
  default 3). The per-capability mode is gone, from the API and the CLI
  (`radar capabilities generate --count N [--capability a,b]`).
* **Parallel synthesis.** `Synthesiser.run_from_brief` is split into
  `prepare_brief` (retrieval, passes, critic, entailment — safe to run
  concurrently) and `commit_brief` (match against the radar, persist — one
  thread only, because DR-03 is a read then a write). Brief runs and
  capability runs prepare `generation.parallel_briefs` (4) briefs at once and
  commit each on the run's own thread as it finishes.
* **Faster search.** All (need, source) searches of a round run in one pool
  (`capabilities.scout.max_parallel`, 8) over one shared HTTP session, so pacing
  holds and an open circuit breaker stays open for the rest of the run;
  classification and embedding run once. GDELT and Semantic Scholar are out of
  the capability search (rate-limited on every need, ~4 of 6 minutes a need).
* **ETA on every generation run** (grid, written brief, capabilities): "About
  N min left · done around HH:MM", then "Took N min". A prior from the size of
  the request, blended into the observed pace as progress accumulates. The
  progress bar no longer moves backwards (a second capability round restarts
  its searches), and capability runs count searches done, then briefs answered.
* **Test run** (3 spaces, all 48 capabilities, isolated copy of the database):
  three rounds, 16 needs, 150 searches, 17 minutes, **0 spaces**. 12 of 15
  briefs got an empty candidate list from the model (the retrieved evidence
  did not support the need); of 7 candidates, 4 failed the critic and 3 fell
  below the adjacency floor. Search per round took ~4 minutes, its tail set by
  EPO hitting the 180 s deadline, so EPO is out of the capability search; the
  market-action feed is down to one term per need after it and Google News
  together tripped news.google.com's rate limit.
* Fixed while here: an unknown `/api/...` path returned the app shell with a
  200, which browsers cached; after a server upgrade the cached shell kept
  answering a route that now existed. It now returns a JSON 404, the shell is
  served `no-cache`, and API reads are fetched with `cache: no-store`.

---

## Capabilities: offers, spaces, and generation next to the portfolio

**Added (2026-11-30).** A closed capability vocabulary,
`config/taxonomy/capabilities.yaml` (48 capabilities in 7 groups, each linked
to the technology taxonomy), applied to both sides of the radar:

* **Offers → capabilities.** `radar capabilities map-offers` reads each offer's
  Expresso record (name, headline, introduction, technical characteristics,
  prerequisites) and picks 1–6 capabilities, each core or supporting, with a
  short reason. Written to `data/offer_capabilities.json` (now committed, like
  `data/portfolio.json`); incremental on a hash of the offer text and the
  vocabulary version. All 344 offers mapped, none failed, no invented ids.
  The portfolio browser lists them under the selected offer.
* **Spaces → capabilities.** New table `topic_capabilities`, written by a new
  `capabilities` refresh stage (after `describe`), by every generation run, by
  `radar capabilities tag-spaces`, and by a Remap button. 3–7 capabilities per
  space, core or supporting, with a reason. Joined at read time to the offers
  that rely on each capability, so remapping offers never requires retagging
  spaces. New detail section **Capabilities it requires**: per capability "In
  portfolio" (an offer is built on it), "Partly" (an offer touches it) or
  "Gap", the offers that hold it, and an adjacency reading. All 97 live spaces
  tagged.
* **Adjacency** = a core capability of the space is the core of some offer,
  ignoring six capabilities marked `generic` (integration, consulting, managed
  operation, project delivery, field engineering, compliance), which nearly
  every offer and space shares. Before that exclusion every space read as
  adjacent. With it, every space still is: across the 97, the only core
  capability no offer is built on is *encryption, key management and
  post-quantum readiness* (required as core by 14 spaces). The radar today sits
  inside the portfolio's capability footprint, which is the gap
  capability-seeded generation is meant to work.

**Capability-seeded generation** (`radar capabilities generate`, Generate
screen > *From capabilities*, `POST /api/generate/capabilities`):

1. For each chosen capability the model sees the offers built on it and the
   spaces already requiring it, and proposes adjacent needs: a buyer problem
   in a named vertical and use case that neither covers, plus 2–4 plain search
   terms. Brand names and "Orange" are stripped from the terms; searching for
   the offer finds the offer.
2. Each need is searched across twelve trusted sources, each term rendered
   through the source's **own** query template: Google News, Bing, GDELT, the
   new market-action feed (funding / M&A / partnership / launch templates),
   OpenAlex, arXiv, Semantic Scholar, Crossref, TED (by the need's use-case CPV
   codes), and three of the sources added this morning — Adzuna jobs, GitHub
   and EPO patents (market pass only). Items go through the ordinary gate and
   carry `attributes.capability`. Configured in `capabilities.scout`.
3. Each need is answered as a written brief (`run_from_brief`) with a new
   **adjacency floor**: a candidate whose statement is less than 0.40 similar
   to every offer is rejected (`failed_adjacency`), beside the existing 0.70
   rejection of restatements. 0.40 is calibrated on the 97 live spaces
   (closest-offer similarity 0.35–0.71, median 0.50).
4. Every need, its queries, yield and resulting spaces are recorded in the new
   `capability_scouts` table; `radar capabilities report` measures offers,
   spaces, needs, items stored and items clearing the 0.3 clustering bar per
   capability.

A refresh also scouts: new stage `capability_scout` (after `collect`) takes
the three least recently scouted capabilities held by an offer, two needs each
(`capabilities.refresh_scout`). It stores without classifying, so the items
are gated and clustered with the rest of the refresh's intake.

SearXNG / open web search was not used, for the reasons already recorded on
`web_search` in `config/sources.yaml`.

**Pilot (2026-11-30 / 12-01): business messaging and contact centre, two needs
each. Zero spaces created, twice.**

* Run 1: needs were generic ("hospital discharge teams… automated
  messaging"). Search stored 1,552 items, 877 of them TED notices from
  twelve months of broad use-case CPV codes; EPO dropped connections and held
  the run overnight. Five candidates, all rejected by the critic for an
  unbounded buyer and a generic technology.
* Fixes: the needs prompt now applies the critic's tests (budget-holding
  buyer segment and signer, a technology narrower than the capability, a
  reason to act now) and returns a taxonomy technology; terms are 2–4 words
  because the feeds search them as exact phrases; TED limited to 90 days at
  10 notices a slice; a 180 s wall-clock deadline per source.
* Run 2 (27 minutes): needs were sharp ("NHS acute trusts running virtual
  wards… SMS and RCS two-way symptom reporting… signed by the Chief Nursing
  Information Officer"). Search stored 674 items, TED down to 45. The model
  returned an empty candidate list for all four: the retrieved evidence was
  mostly research on remote monitoring in general, not on the specific need.
  That is the "return nothing if the evidence does not support it" guard
  working as designed.
* Yield across both runs: OpenAlex 542 (89% clear the 0.3 bar), Crossref 503
  (59%), Google News 139 (66%), Semantic Scholar 68, Adzuna 31, Bing 11,
  market-action feed 6, arXiv 3, EPO 1, GitHub 0, GDELT 0 (timed out).

The open problem is the ordering: a need specific enough to pass the critic
is too specific for the evidence the sources return, and one general enough
to find evidence fails the critic. See the next step proposed in the session.

---

## Patents: EPO Open Patent Services

**Added (2026-11-30).** The `patents` source, catalogued since the first
release and blocked on EPO registration, is live with `EPO_OPS_KEY` and
`EPO_OPS_SECRET` in `.env` (OAuth client credentials, free fair-use tier).
New connector `src/radar/connectors/patents.py`, two passes per refresh:

* **Orange pass.** `pa=orange` restricted to each technology's curated CPC
  subset from `config/taxonomy/technologies.yaml` (new `cpc_from_taxonomy`
  expansion, 44 groups), three-year window. Items carry
  `attributes.orange_applicant: true` and the technology id. This is the input
  the `technology_ownership` right-to-win weight (0.08) was designed for; it is
  **not yet wired into scoring**, which still uses the `orange_asset` prior.
* **Market pass.** Taxonomy technology terms and synonyms as title/abstract
  phrases (`ta="…"`), one-year window, 40 searches: who is filing on each
  technology now. Typed `technology_maturity`, tier 1.

Found while probing, and handled in the connector:

* `pa=orange` is a word match. Of 100 hits since 2025, 65 were Orange [FR]; the
  rest were orange-juice, "Orange Electronic" and "Woodward L'Orange". Only the
  applicant names in `orange_applicants` count.
* A "/" inside a phrase ("Private 5G / LTE") makes OPS return HTTP 500, so terms
  are cut at the slash.
* **OPS answers an empty search with HTTP 404.** The session counted it as a
  failure, and the first live refresh would have tripped the circuit breaker
  on its second empty search and lost the rest of the source.
  `HttpSession.request` now takes `allow_status`, codes that are answers rather
  than failures.
* One invention is published as WO, EP, US…; one publication per family is kept.
* Each item stays in one language: Orange's FR filings are stored as French,
  and a non-European abstract under an English title is dropped.
* The search quota is five a minute, so the source is paced at 12.5 s: about
  18 minutes of collection per refresh.

Live smoke test (two CPC groups, two terms): 71 Orange filings and 35 market
patents, from Cisco, HPE and ETRI among others.

---

## Market-action sources: what the market does, not only what it says

**Added (2026-11-30).** Zane's review of market pull pointed out that the news
feeds count how much a topic is *talked about*, not what the market is *doing*.
Four sources now collect supply-side action: funding rounds, M&A, partnerships
and pilots, and product launches.

* **`google_news_actions` (EN, FR, DE).** The same taxonomy terms, searched
  once per kind of action through a new `templates` form of
  `queries_from_taxonomy`. Each query is tagged, and every item it returns
  carries `attributes.event_kind` (`funding`, `m_and_a`, `partnership`,
  `launch`). The tag records why an item was collected and is not checked
  against the item's text. The signal type is still assigned by the classifier.
* **SEC EDGAR, merger pass.** A second search over forms 425, S-4 and DEFM14A,
  plus the 8-K item numbers on every filing. Item 2.01 (completed acquisition)
  and the merger forms set `event_kind: m_and_a`. SC 13D (stakes above 5%) was
  probed and returned nothing for taxonomy terms, so it is not queried.
* **`pr_newswire`.** Seven industry feeds from PR Newswire's published list, at
  tier 4: a company announcing its own deal is an interested party. GlobeNewswire
  (HTTP 403 to automated clients) and Business Wire (empty feed) are not used.

* **`adzuna_jobs` enabled** with credentials in `.env`. Two connector fixes:
  postings were typed `buying_signal`, which the horizon rule reads as a tender
  and would have made a space "Now" on one job ad. They are now `market_move`
  with `event_kind: hiring`. Postings were also all stamped English; the
  language now follows the market (GB en, FR fr, DE de, NL nl, ES es). 70
  requests per refresh, paced at 2.6 s for the free tier's 25/min. Live test:
  557 postings from 328 employers, 482 past the relevance gate.

* **`github_repos` enabled** with `GITHUB_TOKEN` in `.env`. Search is now
  sorted by stars rather than last update, and multi-word terms are quoted.
  Technology synonyms are searched as well as labels, because labels alone
  ("Private 5G / LTE") matched nothing for 21 of 38 technologies. Live test:
  615 repositories, 527 past the relevance gate, 31 of 44 technologies covered.
  Large general-purpose projects (TensorFlow, OpenCV) come in too; they enter
  once, because of URL dedup.

**Live test, 2026-11-30, scratch database:**

| Source | Collected | Passed relevance gate | New to the corpus and relevant |
|---|---:|---:|---:|
| google_news_actions (EN) | 132 | 66 | 64 |
| google_news_actions_fr | 37 | 7 | 7 |
| google_news_actions_de | 19 | 7 | 5 |
| sec_edgar (incl. merger pass) | 132 | 132 | 41, of which 38 tagged M&A |
| pr_newswire | 96 | 52 | 52 |

**Watch on the first refresh.** The action queries share `news.google.com` with
the nine existing editions, and Google answered 429 during testing. The circuit
breaker gives up a host for the refresh after two exhausted requests, so the
action feeds are capped at 72 requests and paced at 2 s. Check `collect.errors`
after the next refresh. `cadence_days` is not enforced by the refresh, so these
sources run every time.

---

## Market clusters: the radar groups countries the way Orange sells them

**Added.** Orange Business supplied its cluster grouping (Karol Fic, 25 Aug 2026)
— Benelux, Germany, Southern Europe, DACH, UK & Ireland, Nordics and Eastern
Europe — and the rest of the world is Africa, Americas, Asia and Oceania. Twelve
clusters with France. The radar now carries them as a first-class dimension: a
filter above Country, a line on every card, a row in the detail pane, a bar
chart, a column in Coverage, and a scope control on Generate.

* **Ticking a cluster ticks its countries.** The Country group fills in to
  match, so the rail says what "Nordics" stands for instead of leaving the
  reader to work it out, and a cluster filters to exactly what its countries
  filter to. Unticking releases them, except any a second selected cluster still
  claims.
* **The names are spelled out where they are offered.** "DACH" and "Benelux"
  name nothing to a reader who does not already know them, so each cluster row
  carries its membership on a second line, with the full list on the tooltip.
  Country names come from the platform's own CLDR data rather than a table we
  would have to keep current.
* **DACH is Switzerland and Austria; Germany is its own cluster.** That is what
  Orange supplied, and it departs from the usual reading of the acronym, so it
  is pinned by a test — a later editor "restoring" Germany to DACH would be
  correcting the client rather than fixing a typo.

**Fixed.** Two defects in the first cut of the rail, both found from a
screenshot rather than from the tests:

* **Half the clusters were missing.** The rail listed only clusters present in
  the *capped* result page, so Benelux, DACH, Nordics, Eastern Europe and Africa
  were simply absent. Every other dimension passes its full vocabulary through
  and lets the component grey out the zeroes; this one second-guessed it. A
  control that disappears cannot be used to look for what is missing.
* **A selected country could vanish from the rail.** The country list was built
  from the visible topics only, so narrowing until nothing carried a selected
  code left it filtering invisibly, with no row to untick. The list now includes
  whatever is selected, which also lets a cascaded tick be seen.

* **Derived, never stored.** A cluster is a reading of the ISO codes a signal
  already carries (§2.6). No column, no migration, no re-scoring — re-grouping a
  country is one line in `config/taxonomy/clusters.yaml` and takes effect on the
  next request. Scores are untouched: clustering is a lens, not an input.
* **Attribution and reach are separated**, and the difference is load-bearing. A
  third of the corpus is tagged `EU` and nothing else. Those topics belong to no
  single cluster, so they show no cluster — calling an EU directive "about
  France" overclaims. They still *match* every European cluster when filtered,
  because the evidence genuinely bears on all of them. The first implementation
  filtered on attribution, and because an empty set matches everything, EU-wide
  evidence surfaced under **Asia** and **Oceania**; caught by asserting that a
  cluster filter equals a filter over that cluster's member countries.
* **France is a cluster by decision, not by quotation.** It was not in the
  supplied grouping — seven clusters, no France — and it is the third-largest
  source of evidence in the corpus and Orange's home market, so leaving it to
  fall into "Europe (other)" would have been visibly wrong. Raised as an open
  question and settled by the project owner on 25 Aug 2026: France is its own
  cluster, modelled on the Germany entry. It is recorded as `source: confirmed`
  rather than `email`, because the decision is right and it still did not come
  from the client's own mail. The UI's asterisk marks only what remains our own
  reading — the continents, and the membership behind "Eastern European markets".

**Fixed / found.** Two data defects the new dimension exposed rather than caused:

* **`NO` is not Norway in YAML.** YAML 1.1 reads a bare `NO` as boolean false,
  which silently dropped Norway from the Nordics. Caught at load by the
  ISO-shape check rather than in a chart three screens away — the same trap
  `sizing.yaml` already quotes around.
* **`AF` means Africa in this corpus, and Afghanistan in ISO 3166-1.** Every one
  of the six topics carrying it means Africa (OS348 "rural Africa"; OS195
  alongside NG, ZA, TN). Resolving it either way files real topics under a
  continent nobody wrote down, so it maps to nothing and is counted under
  "outside the cluster map". The fix belongs upstream, in whatever emitted a
  continent where an ISO code was asked for. `APAC`, which has one reading, is
  resolved instead of reported.

---

## The documentation set catches up with the product

**Changed.** Four features had shipped without reaching the design documents at
all: the Planner, pre-sales collateral, the scoping conversation and sign-in.
The Functional Design Document and the Technical Architecture had **zero**
mentions of any of them, and the Technical Architecture still opened its security
section with a callout headed *"the deployed demonstration is public and
unauthenticated"* — which had stopped being true.

* **Six new figures**, drawn to the same 0..100 canvas convention as the other
  twenty-three. Functional: the Planner's two sources over one arithmetic;
  twelve pre-sales pieces from one snapshot; the two routes into a new space and
  the gate they share. Technical: the mixed-integer program and its fallback;
  the collateral build path; access control beside the deletion cascade.
* **The FDD gains four sections** — creating a space on demand (10b), the
  Planner (11b), pre-sales collateral (12b), and signing in and deletion (13.5,
  13.6) — plus six rows in the conceptual data model.
* **The Technical Architecture gains two** — the Planner's optimiser (9c) and
  the collateral renderer (9d) — and its security section is rewritten around
  what `auth.py` actually does, including the three things that are still
  absent: per-role authorisation, rate limiting on the endpoints that spend
  model budget, and an audit log.
* **`build_reference.py` learned to carry prose.** A page of hand-written
  material about the pre-sales endpoints had been pasted into `API.md` after
  generation, and the next regeneration silently deleted it. Route-group notes
  now live in the generator, where they survive.
* **Nine decisions recorded** (D-14 to D-22), each with the thing it costs:
  why selection is an optimiser rather than a model, why a committed set is
  scheduled rather than re-selected, why SOM is discounted before it is summed,
  why a collateral piece with missing inputs still builds, why the format is the
  reader's choice, why the corpus enables the Generate button, why the gate
  judges a sentence rather than a label, why a session lives in the database,
  and why a delete names the plans it breaks instead of refusing.
* **The runbook gains the four things it could not tell you**: how to build a
  plan from either source and what its two failure messages mean, how collateral
  is built and why there is no CLI command for it, how to manage accounts, and
  how to delete a space.

---

## Two decks, two films, and a demo that scrolls

**Added.** `Orange_Innovation_Radar_Walkthrough.pptx` and
`Orange_Innovation_Radar_Demo.mp4` — a deck and a narrated film that show how to
USE the product, in seven chapters, against the running instance. The existing
deck and film argue why it is built the way it is, which is a different talk for
a different room.

* **The chapter cards are the deck's own slides, rendered.** The film does not
  redraw them, so the two cannot drift.
* **The browser is headed, not headless.** Three of the seven chapters are
  largely a PDF on the page — the sales brief, a built pre-sales piece, the plan
  document — and headless Chromium draws a grey rectangle in place of all three.
* **It scrolls.** Every long pane is scrolled through rather than shown from the
  top: the detail pane, the score breakdown, the twelve pre-sales pieces, the
  analytics charts, the plan. A frame of the first thousand pixels of a screen
  is not a demonstration of that screen.
* **One browser context per chapter**, because Playwright finalises a recording
  when its context closes — which is what makes it possible to cut a chapter
  card in between. The signed-in session is carried across the seven as saved
  storage state rather than by signing in seven times on camera.
* **`build_shots.py` captures the screenshots both decks use**, from the real
  application at 1920x1080. A deck that illustrates a screen with a drawing of
  that screen is a deck that drifts.
* The main deck gains six slides and its figures are re-read from the database;
  the speaker notes are renumbered to match, and now say which pages to cut
  first when the room is a sales audience rather than a strategy one.

---

## The Planner will plan the business you have already committed to

**Added.** A second source for a plan. The Planner asked for parameters and
chose a portfolio under them; it now also takes the portfolio as given —
*Workflow selected* builds the plan from every opportunity space the
collaboration board has moved to **Demand-tested or beyond**, and computes the
rest.

* **The stage gate outranks every constraint, and none of them is applied.** A
  space at Demand-tested has a salesperson's judgement behind it. Dropping it
  for resting on a modelled size, or for sitting one level too far out on
  portfolio distance, answers a decision with an assumption band. So under this
  source there is no evidence floor, no distance cap, no concentration limit and
  no objective — because there is nothing to optimise. `selected_count` equals
  `considered_count`, and a test asserts it.
* **Horizon spreads the set across time.** Each space enters when its horizon
  says the market arrives — `now` may start in year one, `later` not before year
  three — and a cohort larger than a year's entry slots cascades into the next
  year rather than pretending the capacity exists. Within a cohort the earlier
  slots go to the largest commitments, so an over-subscribed year defers the
  smallest rather than an arbitrary set.
* **A Live space starts in year one whatever its horizon says.** The horizon
  describes when the market arrives, which is a question already answered for
  something that is already selling. Scheduling it into year three would be
  projecting a start date for something that has started. The stage pulls entry
  forward; it never pushes it back.
* **Over-commitment is the finding, not a reason to edit the portfolio.** Under
  the optimiser a capability pool cannot be over-committed — it would not have
  selected past one. Here the business already has, so nothing is dropped to
  make the numbers work: the pool that peaks above its available share is
  flagged with the size of the gap, and the plan names what closes it — hiring,
  partnering, raising the share available for new work, or moving a space back
  down the gate.
* **A committed space with no market size is declared rather than dropped.** It
  is in the plan as far as the business is concerned and absent from every
  figure on the page. Left silent it understates a portfolio the reader believes
  is complete, so it is listed by id, flagged, and the totals are described as a
  floor.
* **What is *not* in the plan says whose decision that was.** The exclusions
  list under this source names a stage rather than a constraint: still at
  Shortlisted, stopped on the board, or unsized. Nothing there was excluded by
  the Planner, and the document says so.
* **The prose knows which question it is answering.** A narrative written for a
  committed set may not describe alternatives being weighed, because none were.
  The system prompt splits on the source (`plan-v2`), the evidence block states
  where the set came from, and the exported PDF opens with *this plan did not
  select anything* — before the first figure, because everything below it reads
  differently once the reader knows that.
* **Two sources, two plans.** The source is part of the plan's fingerprint, so a
  committed plan can never quietly overwrite the parameter plan it was built to
  be compared against.
* **Failure speaks in the terms of the mode that was used.** An empty board
  sends the reader to the workflow board and says how many spaces are waiting a
  stage earlier. Telling them to loosen a confidence floor would send them to a
  control that is not on their screen.

Reachable from the Planner sidebar, from `POST /api/planner/plans` with
`source: "workflow"`, and from `radar plan --source workflow --from-stage
demand_tested`.

---

## Pre-sales collateral: twelve documents per space, in the format you work in

**Added.** A fourth tab on the full-screen view of an opportunity space. The
brief is one document for one conversation; this is what the team needs between
that conversation and a proposal — a discovery and qualification pack, an
outreach sequence, a first-meeting deck, a value hypothesis, a reference pack,
competitor battlecards, a solution outline, a PoC scoping sheet, a partner
brief, commercial model options, tender response blocks and a bid risk register.

* **One snapshot, twelve documents.** `presales.context.load` reads the space
  once and every renderer works from that. Two documents in the same pack
  quoting different SAM figures — because one was built before a sizing run and
  one after — is the failure this makes impossible rather than unlikely.
* **The format is the reader's choice, per piece.** Documents emit as PDF, Word
  or OpenDocument; decks as PowerPoint, OpenDocument or PDF. The default is the
  format the artefact wants to be: a battlecard is a PDF because it is read on a
  phone and must not have been edited since it was approved; tender blocks are
  Word because a PDF of paste-fodder is obstructive. Formats coexist — asking
  for Word after you have the PDF gives you both, because that is obviously what
  was meant. A deck is never offered as Word: one idea per page is the only
  property that made it a deck.
* **A document is described once and emitted many times.** Seven documents by
  three formats plus four decks by three is thirty-three places for the same
  battlecard to say something slightly different, and within a month two of them
  disagree. So `documents.py` and `decks.py` describe blocks, and `emitters.py`
  puts a block on a page. Adding a format is one emitter.
* **Charts are vector where it matters.** Eleven chart types drawn with exact
  geometry: a TAM/SAM/SOM funnel, a value waterfall, a payback curve, a
  competitive field map, a risk matrix, a buying-centre map, a component
  ownership map, a portfolio path, a phase timeline, a scope boundary and
  coverage bars. In PowerPoint they are NATIVE SHAPES, so an architect moves a
  box rather than redrawing the slide; in PDF they are reportlab geometry. Word
  and ODF get the same picture rasterised, because neither has a drawing model
  this code can target — the trade is deliberate and the right way round, since
  the formats people send and edit both get true vector output.
* **The palette was validated, not chosen.** Each colour does exactly one job —
  identity, order, magnitude, polarity or state — and the ordinal and
  categorical sets were run through a contrast and colour-vision check rather
  than eyeballed. The brand rule the brief established is kept: orange means
  Orange, or it means emphasis. It is never slot four of a competitor palette,
  which is why the field map names competitors instead of colouring them.
* **It looks at the public record before writing.** The corpus is refreshed on a
  cadence and a battlecard is written the morning of a meeting; a regulator's
  deadline or a competitor's announcement lives in that gap. `research.py` runs
  targeted queries through the connectors the pipeline already trusts — same
  `HttpSession`, same throttling, same robots discipline, content by reference
  only (DR-08). Anything drawn from a retrieved item must name its publisher
  inline, and every item the writer saw is listed at the back so the citation
  can be followed. Those items have not been through the radar's evidence
  validation and the document says so.
* **Stricter about numbers than the pipeline is, on purpose.** `_NUMERIC_CLAIM_RE`
  lets bare counts through, because inside the pipeline a number is about to
  meet the entailment check. Nothing here meets one — it goes to a customer. So
  "1,200 plants in scope" is stripped too: it is a claim about the customer's
  own estate, it reads as researched, and it is invented.
* **A piece whose inputs are missing still builds**, with a banner naming the
  gap. An outline saying "built without the written description" is more use
  than an error: it still carries the component map and the portfolio path.

**Fixed.** Every generated `.pptx` opened with PowerPoint's *"needs repair"*
dialog. Killing the theme's drop shadow by removing `<a:effectRef>` from
`<p:style>` breaks `CT_ShapeStyle`, which requires all four of `lnRef`,
`fillRef`, `effectRef` and `fontRef` in that order. The reference now points at
`idx="0"` — the schema's own way of saying "no effect" — so the element stays
and the shadow still goes. A file users have to click through a repair prompt
to open is worse than a drop shadow, and nothing in a rendered slide shows it:
the test asserts on the XML.

**Fixed.** Slide bullets printed on top of each other. They were advanced by a
fixed 0.5in step, which assumes one line each; the prompts ask for twelve-word
bullets and the model routinely returns paragraphs, so four bullets wrapping to
three lines apiece overprinted into an unreadable block that still looked like a
slide. Bullets are now measured and advanced by their real height, and the type
steps down when the block would not otherwise fit. The regression test asserts
on the space RESERVED against the text in it — a box-overlap test passes
trivially while the bug is present, because the boxes stay one line tall and it
is the text that spills out of them.

**Fixed.** Diagrams ran off the bottom of the slide. Layer bands and component
boxes used constant heights chosen for a slide with nothing above them; a
five-layer solution diagram ran an inch past the edge, losing the physical
layer — the row describing the customer's own estate. Bands and boxes are now
sized to the space actually left, every chart clamps its height to the room
below it, and the legend is dropped rather than the last layer.

**Fixed.** `ThreadPoolExecutor.map(timeout=)` bounds only the iteration — the
executor's `__exit__` then joins every outstanding thread, so a nominal
25-second research budget took 58 real seconds against a throttled source.
Futures, an explicit deadline and `shutdown(wait=False, cancel_futures=True)`
is what actually bounds it.

**Fixed.** `reportlab` was declared only in `requirements-azure.txt`, so a fresh
local install could not build a brief at all.

**Note.** `topic_collateral` is keyed on (space, kind, format). A database that
saw the intermediate single-format schema is rebuilt on startup — the table
holds only pointers to derived files, every row is reproducible by pressing
Generate, and left in place every request 500s on the missing column. The
generated files are left on disk.


## A sign-in in front of the whole app

**Changed.** Every `/api` path now requires a session. Until this, the deployed
radar answered every request it received: competitive analysis of named
companies, Orange's own asset graph, market estimates with the workings
attached, brief PDFs stamped *Internal*, and the stage-gate opinions of people
who work here — served to whoever found the hostname. The README named this as
the thing to fix before the app went anywhere real. This is that fix.

* **One account exists on a fresh database: `orange` / `orange`.** It is created
  only when the user table is EMPTY, which is the difference between a
  convenience and a back door — an operator who deletes it and creates their own
  must not find it resurrected by the next restart. It is flagged
  `must_change_password`, and the interface carries a banner on every screen and
  a mark beside the account name until that flag clears. A default credential
  nobody is reminded about is a permanent one.
* **The guard is an application-level dependency, not a decorator per route.**
  The failure mode of a per-route guard is the route somebody forgot, so there
  is no route-level opt-in to forget: a handler added next month inherits it.
  The test walks the router rather than naming endpoints, for the same reason.
  Being a dependency rather than middleware also puts it inside FastAPI's
  exception handling and inside CORS, so a refusal is an ordinary `detail` the
  frontend already knows how to read.
* **Nothing replayable is stored.** Passwords are PBKDF2-HMAC-SHA256 verifiers
  at OWASP's current iteration count, salted per password, with the count
  stamped into the hash so raising it re-hashes each password on its next
  sign-in rather than forcing a reset. The session cookie is stored only as its
  SHA-256. A copy of the database file is therefore neither a set of passwords
  nor a set of live logins — which matters disproportionately here, where the
  database *is* a file on an SMB share.
* **The refusal says nothing.** An unknown account and a wrong password produce
  the same message, and an unknown account still pays for a hash so a miss costs
  the same as a hit. Identical wording with a 5 ms answer for "no such user" is
  an enumeration oracle wearing a disguise.
* **Sessions in the table, not signed and stateless.** A JWT cannot be revoked
  without server state, which puts the state back anyway — and the thing an
  operator actually wants ("sign that account out everywhere, now") is one
  `DELETE` here and impossible there. Expiry is rolling with an absolute
  ceiling, and checked on read, so a session stops working the moment it expires
  rather than the next time somebody else signs in.
* **Five failed sign-ins close an account for five minutes**, including against
  the right password — a throttle that steps aside for a correct guess is not a
  throttle.
* **Accounts are managed from the command line**, `radar user add|passwd|list|
  remove|signout`. The web interface can change its own password and nothing
  else: handing the running app the power to mint logins would turn a session
  hijack into a permanent one. Changing a password ends every other session for
  the account and reissues the one that did it.
* **The bundle and `/healthz` stay open.** The login screen is part of the
  bundle, so a guard in front of it locks the door from the inside; and a
  liveness probe answering `401` makes every deployment look unhealthy, which on
  this plan means restarts until the quota runs out.

**Defect found while building it.** `:root[data-theme="dark"]` never carried the
`--status-*` group, so a reader who chose dark on a light-preference machine got
the *light* danger colour — `#b3261e` on `#1a1a19`, 2.6:1 — for the evidence-gap
badge and the warning box. Adding a delete button to the same token is what made
it worth finding. The group is now declared in both dark blocks, and text on a
danger fill uses a new `--status-serious-ink` that flips with it: the dark
palette lightens the fill to `#ff9c78`, and white on that is 2.1:1.

---

## Deleting an opportunity space

**Added.** A space can be removed, from the bottom of the detail pane and from
`radar delete-space`. It could not be before — the only way to retract a
synthesis result was to edit the database by hand, which meant nobody did, and
spaces that were wrong stayed on the radar being counted.

The `DELETE` was never the hard part; thirteen tables point at a space and the
foreign keys already cascade. What needed deciding was what a delete is allowed
to take with it, and how much of that a person is told before they agree to it.

* **The dialog reads the consequence out first.** It asks the server what would
  go — 51 evidence attachments, 11 asset links, 6 stored scores, an assessment, a
  stage-gate position, two market estimates, the description, the competitive
  read, the brief — and shows the list before it shows the button. "Are you
  sure?" over a number nobody was shown is not a confirmation. The id has to be
  typed to enable the button: this control sits near "Regenerate description",
  both are one click, and only one of them is irreversible.
* **The signals stay, and the dialog says so as loudly as it says the rest.**
  Only the attachment rows go. A signal is a reading of the world that several
  spaces may cite, kept for replay under DR-14, and a reader who believes 47
  sources are about to be destroyed will not press the button — and would be
  right not to.
* **Duplicates folded into the space go with it.** A row with `merged_into` set
  says "this triple is the same topic as that one". Clearing the pointer instead
  would resurrect duplicates against the identity rule, and `idx_os_triple`
  would refuse them anyway.
* **A space inside a portfolio plan is reported, not refused.** `plan_selections`
  cascades, so the plan loses a row while its stored projection and space count —
  computed once and immutable by design — still include it. Refusing would make
  any space that ever entered a plan permanent; silently breaking the plan would
  be worse. So the dialog names the plans, before and after.
* **Deleting is not suppression, and the dialog says that too.** Identity is the
  vertical × use case × technology triple (DR-03), so a later refresh that meets
  the same triple in the evidence will synthesise the space again, with a new id
  and none of the history removed. Removing a space is a statement about the
  corpus as it stands, not a permanent veto.

---

## A scoping assistant on the Generate screen

**Changed.** The free-text box at the bottom of the Generate screen ("Or
describe one opportunity space") is now a conversation, selected from a tab
beside the grid form. The box asked for one thing and gave one piece of
feedback — a character count, which is the only failure that did not matter. An
opportunity space is a vertical × use case × technology plus a buyer's problem
and a place, and somebody who knows their market but not the taxonomy
under-specified two of those every time. They found out minutes later, from a
run that created nothing.

* **The assistant reads the corpus while you talk.** Every turn re-retrieves
  from the whole transcript against the same signal vectors the run will read,
  at the same similarity floor, and what came back is shown beside the
  conversation with publisher, date and cosine. It is also given the
  theme-cluster map, the geography and signal-type distribution, and the
  taxonomy cells already occupied — so it asks about the geography the evidence
  is actually in rather than asking which geography.
* **It interviews in a fixed order.** The three slots that *are* the space
  first, then the buyer's problem, geography, buyer and deal shape — ranked by
  how much each changes retrieval. The questions are configuration
  (`prompts.SCOPING_SLOTS`), reviewable as a set the way the vocabularies are.
* **The button is enabled by the corpus, not by the model.** Every brief the
  assistant proposes is put back through the retrieval the job will perform. One
  that returns nothing above the floor is shown with the reason and cannot be
  selected. Asked whether it has enough, a model says yes; where the two
  disagree the screen says so.
* **Similarity is not support.** Retrieval clearing the floor only means the
  corpus contains text that READS like the brief. A brief for municipal digital
  signage retrieved French public-sector IT tenders at 0.64 cosine — the same
  closest score as a well-evidenced brief about turbine gearboxes — and
  synthesis then produced two candidates whose every claim the critic correctly
  rejected, for citing tenders that were about employment services. So a brief
  must also be SUPPORTED: at least three retrieved signals about its use case or
  its technology, not merely its sector. The test is the one
  `config/settings.yaml` already prescribes for enrichment
  (`require_taxonomy_corroboration`), reused rather than reinvented, with the
  vertical deliberately excluded — it is the axis that corroborates every brief
  ever written about a well-covered sector.
* **Two stages, cheapest first.** The vocabulary test is free and precise but
  has poor recall: a report on a utility's compromised RTUs is unmistakably
  about threat detection for energy operators and will never contain the string
  "SIEM and SOAR". Where it comes up short, one cheap model call is spent on the
  same retrieved documents — the same trade §4.4.4 makes for the entailment
  check. A provider failure keeps the vocabulary answer rather than turning
  every brief into a refusal.
* **Neither the assistant's own hedge nor the user's "yes" is permission.** If
  the assistant writes "the evidence is thin", it must set `ready` false and
  propose nothing; saying it is thin and proposing it anyway reads as a warning
  and behaves as a recommendation. It may not resolve thin evidence by asking
  "shall I proceed?" — the person cannot see the corpus and it can.
* **Closed vocabularies, in both directions.** What someone says is resolved
  through the vocabulary's own synonyms — "banking" becomes
  `financial_services` — and what cannot be resolved is dropped and named rather
  than carried through to fail validation three stages later.
* **DR-03 is said before the run.** A brief landing on an occupied triple names
  the space it would refresh, while there is still a choice about it.
* **One conversation can produce several spaces.** Distinct triples become
  distinct briefs and distinct synthesis passes inside a single run
  (`POST /api/generate/briefs`), because synthesis holds the only write lock on
  that identity. The briefs are editable before they run, and the run re-checks
  whatever is actually submitted.
* Stateless: the transcript lives in the browser and is posted whole each turn.
  No session table, nothing to expire. The opening turn is written rather than
  generated, so it costs no model call.

---

## The Planner

**Added.** A portfolio planner: stated constraints in, a selected set of
opportunity spaces out, with five years of revenue and profit and a written
business plan explaining them. Assumptions in `config/economics.yaml`, versioned
as `economics_version` and carried on every plan.

* **Selection is an optimisation, not a ranking.** A mixed-integer program
  (scipy `optimize.milp`, HiGHS) maximises the objective subject to entry slots
  per year, capability-pool headcount, concentration caps per vertical and
  technology, and a target now/next/later mix. Greedy fallback when HiGHS is
  unavailable.
* **Capability is a real constraint.** Entry effort is charged against
  capability pools at a stated availability, so a pool at its ceiling is the
  reason a plan is the size it is — and the plan says which constraint bound it.
* **Obtainable share is not additive.** Spaces in the same vertical compete for
  one buying centre, so the aggregate is discounted before it is summed. Naive
  sums implied 42–90% of segment revenue; the discounted plan lands at 6–9%.
* **The money comes from Orange's own filings.** Margin (7.9% segment EBITDAaL)
  and discount rate (7.3% post-tax) are quoted from the 2025 Universal
  Registration Document. Nothing in the projection is a chosen number.
* **A plausibility check that fires.** Year-5 revenue above a stated share of
  filed segment revenue is flagged on the plan rather than left for the reader.
* **The narrative may not state a figure.** Every number is the optimiser's;
  sections that introduce one are stripped and listed.
* **Export to PDF** — inputs (with the effective value of anything unstated and
  where it came from), the projection with charts, every selected space with the
  one-paragraph summary from its own long-form description, the business plan,
  and the assumptions with their owner and versions. Read inside the browser on
  a Document tab; downloadable from there.
* Two new tables (`plans`, `plan_selections`) and five columns recording the
  export, added through the additive migration list.
* Two new CLI commands: `plan` (with `--narrate` and `--pdf`) and `plans`.
* A full-screen Planner module with six hand-drawn SVG charts.

**Fixed — an unstated input read as an absent one.** The export listed only the
parameters a user had set, which misrepresented what the optimiser actually ran
with: an unset parameter falls back to the economics default and the plan is
built against *that*. Every row now carries its effective value and its source.

**Fixed — a concentration cap could make every plan infeasible.** With one
group, `count ≤ cap × total` implies `total ≤ 0`, so the optimiser returned
nothing at all. The cap is now skipped where there is only one group, and an
infeasible problem raises naming the binding constraints instead of returning an
empty portfolio.

---

## Competitor intelligence

**Added.** A subsystem that reads what each competitor publishes about itself and
turns it into per-topic competitive analysis. Full detail in
[COMPETITOR_INTELLIGENCE.md](COMPETITOR_INTELLIGENCE.md).

* `competitor_intel.py` — robots-aware, sitemap-guided crawler and profile
  builder. **1,745 pages across 53 of 65 competitors**; the other 12 recorded
  with a reason.
* `competitor_analysis.py` — the per-topic join (arithmetic, always present) and
  the written comparison (one model call, absent until asked for).
* **A differentiation paragraph per competitor** — how Orange differentiates
  against *that* company for *this* opportunity, anchored on an Orange asset
  actually linked to the topic, with a concession of what they do better.
* Three new tables: `competitor_pages`, `competitor_profiles`,
  `topic_competitor_analysis`.
* Three new CLI commands: `competitor-scrape`, `competitor-profile`,
  `competitor-analysis`.
* Three new endpoints: `/api/competitors`, `/api/competitors/{id}`,
  `/api/topics/{id}/competitor-analysis` (GET and POST).
* A third tab on the full-screen space view, between the space and the brief.
* A **competitor analysis section in the PDF brief**, per competitor.
* A **competitive picture** section in the Coverage view: three progress bars and
  the unread competitors named individually.
* A fifth synthesis lens — *competitor movement* — plus cell targeting: where two
  or more profiled competitors sell into a taxonomy cell the radar has no topic
  for, that cell is promoted to the front of the target list.

**Register.** All 65 competitors gained a `website` and a `scrape` status.

**Schema.** `topic_briefs.brief_schema`, applied by the first additive migration
(`db.MIGRATIONS`) so an existing database — including the deployed one — gains
the column without being recreated.

### Defects found and fixed

| Defect | Consequence | Fix |
|---|---|---|
| **Model echoed the vocabulary list.** Asked for OVHcloud's technologies it returned the first eight ids *in vocabulary order* — every one valid, so closed-vocabulary validation passed all eight. OVHcloud's pages mention 5G zero times. | Wrong tags fed topic seeding and the per-topic join. | Vocabulary tags now require corroboration in the source text, word-boundary matched, minimum four characters. All 53 profiles rebuilt. |
| **A citation proved a page was read, not that it said this.** "Accenture LED Flashlight" arrived as a named offer with a page id attached. | Fabricated product names in a competitive briefing. | Offer names must also appear in the corpus. |
| **Lens rotation never reached the last lens.** `index % len(LENSES)` with 3 passes over 4 lenses meant the cross-vertical lens **never fired, for the life of the pipeline** — and the new competitor lens would have been dead on arrival. | A quarter of the designed generation diversity was unreachable. | The lens window is offset per cluster. |
| **A failed crawl recorded no status.** Eight competitors looked identical to never-attempted. | Coverage counted a refusal as a pending gap. | Every failed crawl records why; the eight were re-run patiently and four recovered. |
| **A failed request rendered as a finding.** The competitor pane checked `!data \|\| entries.length === 0` before checking `error`, so a request that never completed printed *"No competitor from the register is matched to this space"*. | The product's core failure mode, reproduced in its own interface. | Error state renders first, with the message; "not assessed yet" is distinguished from "assessed, matched nobody". |
| **Truncated JSON lost whole artefacts.** Large inputs hit the completion budget mid-string. Two profiles and 23 analyses failed. | The whole artefact was lost rather than its tail. | `max_tokens` raised on both call sites (6000 / 8000); all failures re-run. |
| **Locale detection was too eager.** Any two-letter path segment was treated as a locale, so `/ai/platform` collapsed to `/platform`. | Two genuinely different pages merged into one. | An allowlist of unambiguous language codes; `ai`, `it`, `id`, `is`, `no` are deliberately excluded. |

**Tests.** `tests/test_competitor_intel.py` — 23 tests, including a regression
for each defect above.

---

## Documentation

**Added.** [`API.md`](API.md), [`DATA_MODEL.md`](DATA_MODEL.md),
[`OPERATIONS.md`](OPERATIONS.md), [`DECISIONS.md`](DECISIONS.md),
[`COMPETITOR_INTELLIGENCE.md`](COMPETITOR_INTELLIGENCE.md), this changelog, and a
[docs index](DOCUMENTATION.md).

`API.md` and `DATA_MODEL.md` are generated from the running application and the
live schema, so they cannot drift from the code.

**Updated.** The Functional Design Document and the Technical Architecture, both
regenerated with the competitor subsystem, the new tables and current figures.
The README.

---

## Earlier

### Documentation set

The Functional Design Document and Technical Architecture were written as Word
documents with 21 programmatically generated diagrams, including a full
crow's-foot ERD across four subject areas. Speaker notes for the deck were
produced from the recorded walkthrough.

### Sources and generation

* Source catalogue grew to **42 catalogued, 33 enabled**, across 17 connector
  types.
* `pipeline/query_grid.py` — collection queries are now derived from the
  taxonomy rather than hand-written literals. `config/sources.yaml` had claimed
  this was already true; it was not, and the first corpus showed it: whole
  branches of a 59-use-case vocabulary had no query at all.
* `connectors/demand.py` — SEC EDGAR full-text search and Adzuna job postings.
  Demand-side leading indicators that precede a tender rather than report it.
* `generation.py` and the Generate screen — on-demand, constrained synthesis
  bounded to a slice of the taxonomy, scoped so that serving five new spaces does
  not re-score the whole radar.
* `internal.py` — internal signal intake with a moderation gate, entering at
  tier 3.

### Serving and deployment

* `bootstrap.py` — a serving instance that cannot open its database now starts,
  says so, and keeps answering. A readable 503 is worth more than an invisible
  restart loop, and on a Free plan a crash loop destroys the evidence of its own
  first failure.
* The read model was rewritten to fetch each table once for the whole set:
  `/api/view` went from **1.69 s and ~1,670 queries to 0.05 s and 11**.

### Interface

Seven independent adversarial reviewers, 82 findings, each handed to a separate
reviewer to refute against the code. Confirmed findings fixed — keyboard
reachability of the primary browsing surface, contrast measured rather than
eyeballed across 10,056 rendered text elements in both themes, server-computed
facet counts, and both radar encodings rescaled to the band the data actually
occupies.
