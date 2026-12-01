# Proposal: a fourth way to generate — "From a partner" (first case: Cisco)

Status: proposal, 2026-12-01. Nothing below is built yet except the data in
[`data/partners/cisco/`](../data/partners/cisco/README.md).

## 1. The idea in one paragraph

The three existing Generate tabs start from **the radar grid** (where is the
radar thin?), from **a conversation**, and from **Orange's own capabilities**
(next to the portfolio). The fourth starts from **what a strategic partner
sells**. It looks for buyer needs that a partner product would serve, but only
when Orange adds a layer the buyer cannot get from the partner directly: the
managed run, the network, the SOC, the licence lifecycle, the migration, or
the multi-vendor integration. Orange has more than 20 offers built on Cisco
and about 290 Cisco deals. That record shows how Orange turns a Cisco product
into an Orange offer. The new mode does two things with it:

1. It applies those proven integration patterns to the parts of the Cisco
   catalogue Orange does not use yet.
2. It applies Cisco areas Orange already uses to sectors where Orange has no
   references with them.

## 2. What the research found

### 2.1 How Orange integrates Cisco: nine patterns

The counts come from 41 Cisco-based offers and 332 delivered reference
records, about 288 unique deals, found in the portfolio and the Espresso
mirror. Each pattern was then cross-checked against Orange's public material
(23 named cases). Records can carry more than one pattern, so the counts
overlap.

| # | Pattern | Deals | Typical Cisco areas | Proof points |
|---|---|---|---|---|
| P1 | **Orange-branded managed service on a Cisco platform** | 181 | Webex, Catalyst SD-WAN, Meraki, UCCE | Flexible SD-WAN Cisco (70+ customers, 15k devices), Workplace Together [Webex], Flexible SD-Branch; Siemens (1,168 sites), BNP Paribas (1,800 branches) |
| P2 | **Resale plus integration in bespoke projects** | 86 | Campus LAN, ISE, Nexus/ACI, UCS | CHU Réunion, CH Remiremont, Lactalis. Mostly French public sector, health and finance. |
| P8 | **Takeover, migration and adoption of an existing Cisco estate** | 84 | SD-WAN, Webex, UC | Orpea (Viptela takeover), Takeda (Webex customer success), Everise (Avaya → Cisco) |
| P5 | **Cisco as one option in a multi-vendor offer** | 59 | Webex + Teams, data center | GSK, Rio Tinto, ESA |
| P4 | **Cisco bundled with Orange connectivity** | 33 | SD-WAN on Internet Platinum, Meraki, LTE backup | Hydro, Hermès, Aramco Asia |
| P6 | **Cisco security inside an Orange Cyberdefense or SOC service** | 27 | Cyber Vision, ISE, Secure Firewall | ZEISS, PMI, SWIFT. Secure Industrial LAN. |
| P3 | **Licence brokerage, Enterprise Agreements and lifecycle** | 22 | EA 3.0 across portfolios | Stanley Black & Decker ($10.8M), Western Union, Mastercard, Crédit Agricole |
| P9 | **Joint go-to-market and co-innovation** | 20 | IoT routers, PQC WAN, sustainability | Enedis IR1101 (co-designed), post-quantum WAN on Cisco 8000 (2026), GHG MoU (2024) |
| P7 | **Observability on top of the Orange network** | 17 | Splunk, ThousandEyes, AppDynamics | Banque de France, Nagelmackers (DORA), "Power of 3" (2026) |

**What this says about the radar:** almost all of Orange's Cisco value comes
from P1, P4, P6 and P8. Each of these wraps the Cisco product in something
only an operator or integrator has: a run organisation, a global network, a
SOC, or the work of taking over an existing estate. Pure resale (P2, P3) is
large but has no moat. **A generated space that is "resell Cisco X" is
therefore not a space.**

### 2.2 Where the white space is

The table crosses Cisco's catalogue areas (from the sitemap tree) with
Orange's presence in each.

| Cisco area | Orange today | Read |
|---|---|---|
| SD-WAN, Meraki branch, Webex calling and meetings | Strong: offers plus 50–150 deals each | **Saturated.** Generate only for new verticals or regulatory triggers. |
| Campus LAN / Wi-Fi (Catalyst) | Projects (P2), but no managed Catalyst Wi-Fi offer outside Meraki | Productise P2 into P1 |
| Industrial IoT networking + Cyber Vision | Secure Industrial LAN, Enedis, a few manufacturers | **Adjacent**: utilities, ports, rail, water (NIS2) |
| **Security: Secure Access (SSE/SASE), XDR, Duo, Hypershield, AI Defense** | **No offer.** Orange's managed SASE is built on Palo Alto, Zscaler and Fortinet. | **Biggest gap.** Cisco is pushing an MSP package; NTT DATA and KDDI already sell managed Cisco SASE |
| **Observability: ThousandEyes, AppDynamics, Splunk** | CheckPulse no longer sold; Power of 3 is a joint value proposition with no offer page | **Gap with a ready story** (DORA, end-to-end experience over the Orange network) |
| **Data center / AI infrastructure: AI PODs, Hyperfabric, Intersight** | Bespoke ACI/UCS projects only; Orange's AI story is NVIDIA-based | Gap; needs a sovereign-cloud angle to be Orange's |
| Webex Contact Center, Webex AI agents | Authorised since 2019, but no named large-account customer; Genesys preferred | Gap, contested internally |
| Service provider / private 5G / mobile core, Webex Wholesale | Teaming Mobile only | Gap; partly a competitor play |
| Smart buildings / Cisco Spaces | Pilots (Vélodrome Wi-Fi energy, Meraki video) | Adjacent: sustainability MoU has no offer behind it |

## 3. The proposed tab

### 3.1 What the user sees

```
┌ Generate ───────────────────────────────────────────────────────────────────┐
│ [On the grid] [In conversation] [From capabilities] [From a partner]       │
│                                                     filters a partner's     │
│                                                     catalogue through how   │
│                                                     Orange builds on it     │
├─────────────────────────────────────────────────────────────────────────────┤
│ Partner  [ Cisco ▾ ]  Global Gold · 41 Orange offers · ~288 deals            │
│                                                                             │
│ Cisco areas           Orange today          spaces on radar   select        │
│ ▸ Security · Secure Access (SSE/SASE)  ○ none          0        [x]         │
│ ▸ Observability · ThousandEyes         ◔ dormant       1        [x]         │
│ ▸ Industrial IoT · Cyber Vision        ◑ adjacent      2        [x]         │
│ ▸ Networking · SD-WAN                  ● strong        9        [ ]         │
│ ...                                  [Select white space] [Select all]      │
│                                                                             │
│ How Orange adds value (integration patterns)                                │
│ [x] Managed service on the platform (P1)   [x] Bundled with connectivity(P4)│
│ [x] Inside Orange Cyberdefense / SOC (P6)  [x] Estate takeover (P8)          │
│ [ ] Multi-vendor option (P5)  [ ] Licence/EA lifecycle (P3)  [ ] Resale (P2) │
│                                                                             │
│ Direction  (•) White space — Cisco areas Orange does not productise yet      │
│            ( ) New verticals — proven Cisco offers in sectors with no refs  │
│                                                                             │
│ Spaces [ 5 ]   [x] Research outside the corpus   [Show prompt]  [Generate]  │
└─────────────────────────────────────────────────────────────────────────────┘
```

- The **"Orange today"** column is computed from the offer and reference
  tagging in `research/orange_internal_cisco_integration.json`, so the user
  can see why something counts as white space.
- **Patterns** are a closed vocabulary (P1–P9), as capabilities are.
  Resale-only (P2, P3) is off by default and can never be the only pattern on
  a space (see 3.3).
- The two **Directions** are the only two answers to "where is the
  opportunity in a partner we already sell?". White space means a new Cisco
  area on a proven pattern. New verticals means a proven Cisco area in a
  sector with no references.

### 3.2 Pipeline: mostly reuse of the capability path

| Step | What happens | Reuses | New |
|---|---|---|---|
| 0. Partner model (offline, per partner) | Map each Cisco catalogue area to (a) the capability vocabulary, (b) the Orange offers and references that embed it, with pattern tags, and (c) aliases for evidence matching | `OfferCapabilityMapper` (run on partner catalogue pages instead of offers) | `config/partners/cisco.yaml` (areas, aliases, patterns) and `data/partners/cisco/area_map.json` |
| 1. Search terms | Per selected area × pattern, the model writes buyer-side market terms. Example: "NIS2 managed SSE for mid-size manufacturers", not "Cisco Secure Access". It also writes **one** brand term per area for the market-action feeds (Cisco launches and partner deals are real signals here). | `capability_terms` and its prompt shape | The prompt is given the pattern definitions and Orange's existing offers on that area |
| 2. Scout | Same trusted connectors, same gate. Items are tagged `attributes.scout='partner'`, `partner='cisco'`, `partner_area=...` | `scout_needs`, `render_queries` | `partner_scouts` table (as `capability_scouts`) |
| 3. Evidence groups | Cluster the partner-scouted evidence, then skip groups already covered by live spaces | `evidence_groups` (filter on `scout='partner'`) | — |
| 4. Synthesis | `run_from_brief` with a partner brief: the Cisco area, the chosen pattern, and the Orange assets that pattern rests on. The space statement must name the Orange layer. | Synthesiser + critic + entailment | Brief template; space fields `partner`, `partner_areas`, `integration_pattern` |
| 5. Curation gates | See 3.3 | `portfolio_overlap` | Three partner gates |
| 6. Finish | Score, size, competitors, description, capabilities | Everything | Partner badge in TopicDetail; filter in Explore |

Estimated work: **3–5 days.** That assumes the Cisco page text, or a GPL
extract, is available for step 0. Without it, step 0 runs on URL-derived
names and hierarchy, which is enough for the area picker but thin for
mapping.

### 3.3 Partner-specific gates (the part that makes it trustworthy)

1. **An Orange layer is mandatory.** The critic rejects a candidate whose
   value proposition holds when you remove Orange. The test is: "could the
   buyer get this by buying from Cisco or any Cisco reseller?" Patterns P2 and
   P3 must not be a space's only pattern.
2. **No restating an existing Orange Cisco offer.** The current
   `portfolio_overlap` similarity check applies, plus a stricter check
   against the 41 Cisco-based offers, so Flexible SD-WAN Cisco does not come
   back as a "new" space.
3. **Channel conflict is stated, not hidden.** `competitors.yaml` already
   marks Cisco as `relationship: both`. For every partner space, competitor
   analysis must include Cisco direct (or Cisco-as-a-Service) and the other
   Cisco Gold integrators who appear in the evidence (NTT DATA, Kyndryl, BT,
   Computacenter…). Each gets the usual differentiation line.
4. **Partner dependence shows in Right to Win.** `partner_coverage` already
   lifts Right to Win for a Global Gold partner. For partner-seeded spaces,
   also show "Orange references with this area" (0 for white space) next to
   it. That way a high Right to Win built on the partner's tier alone is
   visible as such. Do not hide the white-space risk in the score.

### 3.4 What it would plausibly produce

These are hypotheses to test the mode against, not output. They are built
only from the gaps in 2.2 and the patterns in 2.1.

| Cisco area | Pattern | Candidate space (to be evidenced) |
|---|---|---|
| Secure Access (SSE) + Duo | P1 + P4 + P6 | Managed SSE bundled with Flexible SD-WAN Cisco for NIS2 "important entities" already running Cisco branches. It upsells Orange's ~70 SD-WAN Cisco customers. |
| ThousandEyes + Splunk | P7 + P4 | DORA ICT third-party monitoring for EU banks: digital experience assurance end to end, across the Orange network and SaaS. Turns Power of 3 into an offer. |
| Cyber Vision + industrial IoT routers | P6 + P9 | OT segmentation and monitoring for water utilities and rail infrastructure managers under NIS2, extending Secure Industrial LAN beyond manufacturing. |
| AI PODs / Hyperfabric | P1 + sovereign cloud | Sovereign on-premise AI inference stacks for regulated public bodies, run by Orange. Needs a test of whether Orange can win against the NVIDIA-direct story. |
| Cisco Spaces + Meraki | P1 + P9 | Building-energy evidence for CSRD reporting in multi-site retail, giving the 2024 sustainability MoU an offer to sit behind. |

## 4. Generalising beyond Cisco

Nothing in 3.1–3.3 is Cisco-specific except `config/partners/<id>.yaml` and
`data/partners/<id>/`. `assets.yaml` lists the next partners: Microsoft, AWS,
Google, Palo Alto, Fortinet, Zscaler. The patterns P1–P9 are written
generically, and they would need to be validated against each partner's
references in the same way as for Cisco. Microsoft (Teams, Azure) is the
obvious second case, and the one where channel conflict is largest.

## 5. Decisions needed

1. **Source of Cisco's catalogue text.** cisco.com blocks automated access
   (see the data README). Recommended: the Global Price List or Cisco
   Commerce extract, through the partner team. Alternatives: Cisco's written
   permission to crawl, or a manual export of about 200 family pages.
2. **Is Cisco-as-competitor in scope?** Should the mode also generate spaces
   where Cisco sells directly against Orange, such as Cisco-managed SD-WAN?
   Recommended: no. Keep this mode for partner-led growth and let the
   competitor view show the conflict.
3. **Pattern vocabulary.** Adopt P1–P9 as a closed list in
   `config/taxonomy/integration_patterns.yaml`, or let it grow per partner.
   Recommended: closed, as with capabilities.
4. **Which Orange assets count as "the Orange layer"** for gate 3.3.1.
   Proposed: global network/Internet Platinum, Evolution Platform, Orange
   Cyberdefense SOC, Orange cloud, Orange mobile core, and the run
   organisation. This should come from `assets.yaml`.

## 6. Sources

- `data/partners/cisco/catalog_urls.jsonl`, `catalog_tree.json`, `url_inventory.jsonl`: Cisco catalogue structure
- `data/partners/cisco/research/orange_internal_cisco_integration.json`: offers, references, patterns, gaps (portfolio + Espresso)
- `data/partners/cisco/research/orange_public_cisco_cases.md`: public cases and partnership facts, with URLs
- `src/radar/capability_search.py`, `generation.py` (`start_from_capabilities`): the path this mode reuses
