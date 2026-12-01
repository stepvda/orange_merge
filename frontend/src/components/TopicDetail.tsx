import { useEffect, useState } from 'react'
import { LabelChips, TopicSubtitle } from './TopicSubtitle'
import { api } from '../api'
import ConfirmDelete from './ConfirmDelete'
import type { Meta, Topic } from '../types'
import ScoreBreakdown from './ScoreBreakdown'
import { EvidenceTimeline } from './Charts'
import { AssessmentWidget, ConvictionPanel, StageControl, type WorkflowMeta } from './Workflow'
import { HelpButton } from './Help'
import {
  IconBoard, IconChat, IconClock, IconCube, IconDoc, IconFlame, IconGauge, IconLink, IconMoney, IconPeople, IconPuzzle, IconTarget, IconThumb, IconTrend, IconVenn, IconVoices,
  SECTION_ICONS,
} from './Icons'
import { rtwColor } from './RadarChart'
import { useIsAdmin } from '../admin'
import MarketSizePanel, { formatEur } from './MarketSize'
import CompetitionPanel from './Competition'
import DescriptionPanel from './Description'
import SvpBadge from './SvpBadge'
import CapabilitiesPanel from './Capabilities'

/** §4.9 Topic detail — "one page, in the order the user's questions arrive":
 *   the opportunity statement;
 *   why it is hot now, with each claim linked to its dated source;
 *   where it can deliver value and for whom;
 *   can we play and can we win, itemised against named Orange assets;
 *   proof points;
 *   the score breakdown, expanded rather than hidden behind a tooltip;
 *   the recommended next action.
 */

interface Props {
  topicId: string | null
  /** Set when the brief tab is open, so the pane can offer to jump to it. */
  onOpenBrief?: (topicId: string) => void
  meta: Meta
  rank?: number
  workflowMeta?: WorkflowMeta | null
  onChanged?: () => void
  refreshKey?: number
  onHelp?: (topic: string) => void
  onExplain?: (topic: Topic) => void
  /** Set by the surfaces that can survive the space disappearing — they have to
   *  clear the selection and re-read the view. Omitted, the remove control does
   *  not render at all: a delete button whose caller cannot handle the delete
   *  leaves the reader looking at a space that is no longer there. */
  onDeleted?: (topicId: string) => void
}

/** The pane answers the user's questions in the order §4.9 puts them, which is
 *  correct and long. These jump to a section rather than reordering it: a
 *  presales engineer wants the assets, a strategist wants the sizing, and both
 *  should still meet the evidence on the way past. */
/** Claims shown before the fold. Four is what fits above the market figures. */
const CLAIM_PREVIEW = 4

/** The nearest ancestor that actually scrolls, or null for the document.
 *
 * Asking the DOM beats naming the container: which element scrolls depends on
 * which surface this pane is rendered into, and a name that is right in one
 * place fails silently in the others.
 */
function scrollParent(element: HTMLElement): HTMLElement | null {
  let node = element.parentElement
  while (node && node !== document.body) {
    const overflow = window.getComputedStyle(node).overflowY
    if ((overflow === 'auto' || overflow === 'scroll') && node.scrollHeight > node.clientHeight) {
      return node
    }
    node = node.parentElement
  }
  return null
}

/** Collapse near-identical claims, keeping every citation.
 *
 * Two claims that differ only in wording are one fact to a reader and two rows
 * on screen. The comparison is deliberately crude — lower-cased, punctuation
 * stripped, first eight words — because what it fixes is near-verbatim
 * repetition from multi-pass synthesis, not paraphrase, and a cleverer rule
 * would start merging things that are genuinely different.
 */
function dedupeClaims(claims: { claim: string; signals: string[] }[]) {
  const byKey = new Map<string, { claim: string; signals: string[] }>()
  for (const entry of claims) {
    const key = entry.claim.toLowerCase().replace(/[^a-z0-9 ]/g, '').split(/\s+/).slice(0, 8).join(' ')
    const existing = byKey.get(key)
    if (existing) {
      existing.signals = [...new Set([...existing.signals, ...entry.signals])]
      if (entry.claim.length > existing.claim.length) existing.claim = entry.claim
    } else {
      byKey.set(key, { claim: entry.claim, signals: [...entry.signals] })
    }
  }
  return [...byKey.values()]
}

/** Sections shown only to admins: the scores, the market figures, and the
 *  internal working (assets, next action, workflow). Buyers is for everyone. */
const ADMIN_SECTIONS = new Set(['market', 'competition', 'score', 'assets', 'action', 'workflow'])

const SECTIONS: { id: string; label: string }[] = [
  { id: 'description', label: 'Description' },
  { id: 'why-hot', label: 'Why now' },
  { id: 'market', label: 'Market' },
  { id: 'competition', label: 'Competition' },
  { id: 'questions', label: 'Ask & answer' },
  { id: 'value', label: 'Buyers' },
  { id: 'capabilities', label: 'Capabilities' },
  { id: 'assets', label: 'Assets' },
  { id: 'score', label: 'Score' },
  { id: 'action', label: 'Next action' },
  { id: 'workflow', label: 'Workflow' },
  { id: 'timeline', label: 'Momentum' },
  { id: 'sources', label: 'Sources' },
]

export default function TopicDetail({ topicId, meta, rank, workflowMeta, onChanged, refreshKey, onHelp, onExplain, onOpenBrief, onDeleted }: Props) {
  const isAdmin = useIsAdmin()
  const [topic, setTopic] = useState<Topic | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [rated, setRated] = useState<string | null>(null)
  const [timeline, setTimeline] = useState<{ month: string; n: number }[]>([])
  const [localKey, setLocalKey] = useState(0)
  const [showAllClaims, setShowAllClaims] = useState(false)
  const [confirmingDelete, setConfirmingDelete] = useState(false)

  useEffect(() => {
    setTopic(null)
    setError(null)
    setRated(null)
    setTimeline([])
    setConfirmingDelete(false)
    if (!topicId) return
    api.topic(topicId).then(setTopic).catch((e) => setError(String(e)))
    fetch(`/api/topics/${topicId}/evidence-timeline`)
      .then((r) => r.json())
      .then((d) => setTimeline(d.months ?? []))
      .catch(() => {})
  }, [topicId, refreshKey, localKey])

  const reload = () => { setLocalKey((k) => k + 1); onChanged?.() }

  /** Scroll the pane to a section, and take the reading cursor with it.
   *
   * Two bugs lived in the original four lines. `offsetTop` is measured from the
   * nearest positioned ancestor, which in the side pane IS the pane, so
   * subtracting the pane's own offset overshot every jump by the height of the
   * header. And scrolling alone leaves a keyboard or screen-reader user exactly
   * where they were: the jump has to move focus, or it only works for people
   * who can see the page move.
   *
   * The container is FOUND rather than named. This component now renders on
   * three surfaces — the side pane, the narrow-window detail tab, and full
   * screen — and each scrolls a different element; hardcoding `.detail-pane`
   * meant the jump bar silently did nothing on the other two.
   */
  const jumpTo = (sectionId: string) => {
    const target = document.getElementById(`section-${sectionId}`)
    if (!target) return
    // A collapsed section has nothing to land on: open it before measuring.
    if (target instanceof HTMLDetailsElement) target.open = true
    const pane = scrollParent(target)
    // The jump bar is sticky, so the target has to clear it or the heading lands
    // underneath the thing that sent you there.
    const nav = (pane ?? document).querySelector('.detail-nav') as HTMLElement | null
    const clearance = (nav?.offsetHeight ?? 0) + 10
    if (pane) {
      pane.scrollTop += target.getBoundingClientRect().top - pane.getBoundingClientRect().top - clearance
    } else {
      window.scrollBy({ top: target.getBoundingClientRect().top - clearance })
    }
    const heading = target.querySelector('h4')
    if (heading) {
      heading.setAttribute('tabindex', '-1')
      ;(heading as HTMLElement).focus({ preventScroll: true })
    }
  }

  if (!topicId) return <div className="empty">Select a topic on the radar or in the list.</div>
  if (error) return <div className="empty">Could not load {topicId}: {error}</div>
  if (!topic) return <div className="empty">Loading {topicId}…</div>

  // §4.3.4 publishes two methods; the bottom-up estimate is the one the
  // requirements ask for, so it is the one the headline carries.
  const headlineSize = (topic.market_size ?? []).find((m) => m.method === 'bottom_up_adoption')
    ?? (topic.market_size ?? [])[0]
  const signalById = new Map((topic.signals ?? []).map((s) => [s.id, s]))
  const mergedClaims = dedupeClaims(topic.why_hot)
  const visibleClaims = showAllClaims ? mergedClaims : mergedClaims.slice(0, CLAIM_PREVIEW)
  const byType = (types: string[]) => topic.links.filter((l) => types.includes(l.node_type))

  const rate = (verdict: 'useful' | 'not_useful' | 'wrong') => {
    setRated(verdict)
    // DR-15: exposure context travels with the event so engagement can be
    // inverse-propensity weighted against exposure bias (§4.7.6).
    api.feedback({
      kind: 'rating',
      opportunity_id: topic.id,
      verdict,
      exposure_context: {
        view: 'topic_detail',
        rank_shown: rank ?? null,
        weight_set: topic.attractiveness?.weight_set ?? null,
      },
    }).catch(() => setRated(null))
  }

  return (
    <div>
      <div style={{ display: 'flex', gap: 8, alignItems: 'baseline', marginBottom: 8, flexWrap: 'wrap' }}>
        <SvpBadge topic={topic} detailed />
        <span className="badge">{topic.id}</span>
        {isAdmin && <span className="badge">{topic.state}</span>}
        {isAdmin && onHelp && <HelpButton topic="lifecycle" onOpen={onHelp} />}
        {topic.horizon && <span className={`badge ${topic.horizon === 'now' ? 'now' : ''}`}>{topic.horizon.toUpperCase()}</span>}
        {isAdmin && <span className="badge" title="Portfolio distance — shortest path to a deliverable configuration (§4.5.3)">
          L{topic.portfolio_distance}
        </span>}
        {isAdmin && onHelp && <HelpButton topic="portfolio_distance" onOpen={onHelp} />}
      </div>

      <p className="detail-statement">{topic.statement}</p>
      <TopicSubtitle topic={topic} />
      <div className="topic-triple">
        <LabelChips labels={topic.labels} />
      </div>
      {(topic.buyer || topic.outcome || topic.orange_angle) && (
        <dl className="title-parts">
          {topic.buyer && <><dt>Buyer</dt><dd>{topic.buyer}</dd></>}
          {topic.outcome && <><dt>Outcome</dt><dd>{topic.outcome}</dd></>}
          {topic.orange_angle && <><dt>Orange's angle</dt><dd>{topic.orange_angle}</dd></>}
        </dl>
      )}

      {/* The four quantities, above the fold.
          §4.9 asks the pane to answer questions in the order they arrive, and it
          does — but the answers to "how big", "can we win" and "who else is
          here" were at screens 4, 6 and 5 of 10. This is a summary, not a
          substitute: every figure links to the section that derives it, and
          SC-12 still holds — four numbers side by side, never combined. */}
      {isAdmin && <dl className="headline-strip">
        <div>
          <dt>Attractiveness</dt>
          <dd><button className="headline-link" onClick={() => jumpTo('score')}>
            {topic.attractiveness?.score?.toFixed(0) ?? '—'}
          </button></dd>
          <dd className="headline-sub">is the world moving</dd>
        </div>
        <div>
          <dt>Right to win</dt>
          <dd><button className="headline-link" onClick={() => jumpTo('assets')}
                      style={{ color: rtwColor(topic.right_to_win?.score) }}>
            {topic.right_to_win?.score?.toFixed(0) ?? '—'}
          </button></dd>
          <dd className="headline-sub">{topic.links.length} named asset{topic.links.length === 1 ? '' : 's'}</dd>
        </div>
        <div>
          <dt>Serviceable market</dt>
          <dd><button className="headline-link" onClick={() => jumpTo('market')}>
            {headlineSize ? formatEur(headlineSize.sam.base) : '—'}
          </button></dd>
          <dd className="headline-sub">
            {headlineSize ? `per year · ${headlineSize.confidence} evidence` : 'not sized'}
          </dd>
        </div>
        <div>
          <dt>Competition</dt>
          <dd>
            <button className="headline-link intensity" data-level={topic.competition?.level ?? 'none'}
                    onClick={() => jumpTo('competition')}>
              {topic.competition?.level_label?.toUpperCase() ?? '—'}
            </button>
          </dd>
          <dd className="headline-sub">
            {topic.competition
              ? `${topic.competition.counts.evidenced} of ${topic.competition.counts.listed} seen in evidence`
              : 'not assessed'}
          </dd>
        </div>
      </dl>}

      {isAdmin && topic.next_action && (
        <div className="action-card action-lead">
          <div className="action-role">Do this next</div>
          {topic.next_action}
        </div>
      )}

      <nav className="detail-nav" aria-label="Jump to a section">
        {/* The same mark on the jump entry and on the heading it lands on. A
            jump bar whose entries look nothing like their destinations is a
            second vocabulary to learn. */}
        {SECTIONS.filter((section) => isAdmin || !ADMIN_SECTIONS.has(section.id)).map((section) => {
          const Icon = SECTION_ICONS[section.id]
          return (
            <button key={section.id} onClick={() => jumpTo(section.id)}>
              {Icon && <Icon className="nav-icon" />}{section.label}
            </button>
          )
        })}
      </nav>

      {topic.evidence_gap_warning && (
        <div className="note-box">
          <span aria-hidden>ⓘ</span>
          <span>
            <b>Only {topic.reference_density?.published_story_count ?? 0} evidence found.</b>
            {onHelp && <HelpButton topic="evidence_gap" onOpen={onHelp} />}{' '}
            {topic.reference_density?.published_story_count ?? 0} published reference
            {topic.reference_density?.published_story_count === 1 ? '' : 's'} in{' '}
            {topic.labels.vertical}, where {topic.reference_density?.threshold ?? '?'} would give a
            customer conversation a proof point to lean on.
          </span>
        </div>
      )}

      {/* --- the generated long-form description (FR-14, FR-18) ---
          First since the 2026-12-01 content review: it is what a reader opens
          the space for, and everything below backs it up. */}
      <div className="detail-section" id="section-description">
        <h4><IconDoc />Detailed description{onHelp && <HelpButton topic="description" onOpen={onHelp} />}</h4>
        <DescriptionPanel topicId={topic.id} description={topic.description}
                          signals={topic.signals} onHelp={onHelp}
                          onRegenerated={reload} />
        {onOpenBrief && (
          <button style={{ marginTop: 8, width: '100%' }} onClick={() => onOpenBrief(topic.id)}>
            {topic.brief?.exists
              ? (topic.brief.stale ? 'Open the PDF brief — out of date' : 'Open the PDF brief')
              : 'Build the PDF brief'}
          </button>
        )}
      </div>

      {/* --- why hot: every claim traceable to a signal (FR-14, AC-01) --- */}
      <div className="detail-section" id="section-why-hot">
        <h4><IconFlame />Why it is hot now{onHelp && <HelpButton topic="why_hot" onOpen={onHelp} />}</h4>
        {topic.why_hot.length === 0 && <div style={{ color: 'var(--text-muted)' }}>No evidence-bound claims.</div>}
        {/* Synthesis passes over each cluster several times, so near-identical
            sentences accumulate on a topic and filled the pane's best screenful
            with one fact three times. Merged for display only: the stored claims
            and every citation stay exactly as the pipeline wrote them. */}
        {visibleClaims.map((claim, i) => (
          <div className="claim" key={i}>
            <div>{claim.claim}</div>
            <div className="claim-signals">
              {claim.signals.map((sid) => {
                const signal = signalById.get(sid)
                return (
                  <a className="sig-chip" key={sid} href={signal?.url ?? '#'}
                     target="_blank" rel="noreferrer"
                     title={signal ? `${signal.title}\nTier ${signal.tier} · ${signal.id}` : sid}>
                    {signal
                      ? <>{signal.publisher.replace(/^www\./, '').slice(0, 22)}
                          <span className="sig-date"> {signal.published_at.slice(0, 7)}</span>
                          <span className="sig-tier" data-tier={signal.tier}>t{signal.tier}</span></>
                      : sid}
                  </a>
                )
              })}
            </div>
          </div>
        ))}
        {mergedClaims.length > CLAIM_PREVIEW && (
          <button className="link-button" onClick={() => setShowAllClaims((v) => !v)}>
            {showAllClaims
              ? 'Show fewer'
              : `Show ${mergedClaims.length - CLAIM_PREVIEW} more claim${
                  mergedClaims.length - CLAIM_PREVIEW === 1 ? '' : 's'}`}
          </button>
        )}
      </div>

      {/* --- market size (§4.3.4): the working, not just the number --- */}
      {isAdmin && <>
      <div className="detail-section" id="section-market">
        <h4><IconMoney />Market opportunity{onHelp && <HelpButton topic="market_size" onOpen={onHelp} />}</h4>
        <MarketSizePanel sizes={topic.market_size ?? []} onHelp={onHelp} />
      </div>

      {/* --- competitive landscape (§4.3.3) --- */}
      <div className="detail-section" id="section-competition">
        <h4><IconVenn />Competition{onHelp && <HelpButton topic="competition" onOpen={onHelp} />}</h4>
        <CompetitionPanel competition={topic.competition} onHelp={onHelp} />
      </div>
      </>}

      {/* --- what to ask, and what you will be asked back (FR-17, AC-03) ---
              Generated with the description, surfaced separately: a question you
              can ask on Thursday is a different artefact from a page you read. */}
      {(topic.description?.qualifying_questions?.length || topic.description?.objection_handling?.length) ? (
        <details className="detail-section collapsible-section" id="section-questions">
          <summary><h4><IconChat />Questions to ask, objections to expect</h4></summary>
          {topic.description?.qualifying_questions?.length ? (
            <ol className="qa-list">
              {topic.description.qualifying_questions.map((question, index) => (
                <li key={index}>{question}</li>
              ))}
            </ol>
          ) : null}
          {topic.description?.objection_handling?.map((entry, index) => (
            <div key={index} style={{ marginTop: 6 }}>
              <div style={{ fontSize: 12.5, fontWeight: 550 }}>“{entry.objection}”</div>
              <div style={{ fontSize: 12.3, color: 'var(--text-secondary)' }}>{entry.response}</div>
            </div>
          ))}
        </details>
      ) : null}

      {/* --- where it delivers value and for whom --- */}
      <div className="detail-section" id="section-value">
        <h4><IconPeople />Where it delivers value, and for whom</h4>
        {/* Three different dimensions were rendered as one undifferentiated
            strip of pills: a reader could not tell a business domain from a
            buyer from a country code. */}
        {([
          ['Portfolio SVP', topic.svp_label
            ? [topic.svp_label + (topic.svp_value_proposition ? ` — ${topic.svp_value_proposition}` : '')]
            : []],
          ['Business domain', topic.domain_labels],
          ['Who signs', topic.persona_labels],
          /* The cluster sits above the country codes because it is the unit the
             business plans in, and because it is derived from them: showing the
             reading before the raw codes lets a reader check one against the
             other. Empty for a topic whose only evidence is EU-wide — that is
             not the same as "nowhere", so it says so rather than showing a
             cluster the evidence does not support. */
          ['Market cluster', topic.market_cluster_labels],
          ['Where', topic.geographies],
        ] as [string, string[]][]).map(([label, values]) => (
          <div className="labelled-badges" key={label}>
            <span className="labelled-badges-key">{label}</span>
            <span className="labelled-badges-values">
              {values.length === 0
                ? <span style={{ color: 'var(--text-muted)', fontSize: 11.5 }}>none recorded</span>
                : values.map((value) => <span className="badge" key={value}>{value}</span>)}
            </span>
          </div>
        ))}
      </div>

      {/* --- what delivering it takes (radar.capabilities) --- */}
      <div className="detail-section" id="section-capabilities">
        <h4><IconPuzzle />Capabilities it requires</h4>
        <CapabilitiesPanel topicId={topic.id} capabilities={topic.capabilities ?? null} />
      </div>

      {/* --- can we play / can we win (FR-15, FR-29, LK-08) --- */}
      {isAdmin && <div className="detail-section" id="section-assets">
        <h4><IconCube />Can we play, can we win{onHelp && <HelpButton topic="links" onOpen={onHelp} />}</h4>
        {topic.links.length === 0 && (
          <div style={{ color: 'var(--text-muted)' }}>No linked assets — white space.</div>
        )}
        {['offer', 'partner', 'certification', 'analyst_position', 'capability_pool', 'technology', 'reference']
          .map((type) => {
            const all = byType([type])
            // Ten near-identical "published reference in this vertical, different
            // use case" rows pushed the partners and certifications off screen.
            // The PDF already caps them; the pane now agrees.
            const rows = type === 'reference' ? all.slice(0, 4) : all
            if (all.length === 0) {
              // An absent OFFER group used to render as nothing at all, so
              // "Orange has no offer here" and "we did not check" looked the same.
              return type === 'offer' ? (
                <div key={type} style={{ marginBottom: 10, fontSize: 11.5, color: 'var(--text-muted)' }}>
                  <b>No Orange offer is linked to this space.</b> Whatever is sold here has to be
                  assembled from partners and capability, or built.
                </div>
              ) : null
            }
            return (
              <div key={type} style={{ marginBottom: 10 }}>
                <div style={{ fontSize: 10.5, textTransform: 'uppercase', letterSpacing: '.06em', color: 'var(--text-muted)', marginBottom: 3 }}>
                  {type.replace('_', ' ')}
                </div>
                {rows.map((link) => (
                  <div className="link-row" key={link.node_id}>
                    <span className="link-type" title={`${link.link_meaning} — owner: ${link.owner}`}>{link.link_type}</span>
                    <span>
                      {link.label}
                      {!link.confirmed_by && (
                        <span className="unconfirmed"
                              title="LK-06: a named curator has not yet adjudicated this link pattern. That is true of every link today — it is the review queue, not a fault in this one.">
                          {' '}· awaiting curator
                        </span>
                      )}
                      {/* This sentence is what decides whether a reference is a
                          proof point or a coincidence — "same vertical, different
                          use case" is not something to skim past. */}
                      <div className="link-rule">{link.evidence?.rule}</div>
                    </span>
                  </div>
                ))}
                {all.length > rows.length && (
                  <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>
                    + {all.length - rows.length} more published reference
                    {all.length - rows.length === 1 ? '' : 's'} in this vertical, listed in the brief.
                  </div>
                )}
              </div>
            )
          })}
      </div>}

      {/* --- score breakdown, expanded (NFR-01, §4.9) --- */}
      {isAdmin && <div className="detail-section" id="section-score">
        <h4><IconGauge />Score breakdown{onHelp && <HelpButton topic="attractiveness" onOpen={onHelp} />}</h4>
        <ScoreBreakdown title="Attractiveness" block={topic.attractiveness} weights={meta.attractiveness_weights} />
        <ScoreBreakdown title="Right to win" block={topic.right_to_win} weights={meta.right_to_win_weights} />
        {onExplain && (
          <button style={{ marginTop: 10, width: '100%' }} onClick={() => onExplain(topic)}>
            How was this calculated?
          </button>
        )}
        <div style={{ fontSize: 11, color: 'var(--text-muted)', marginTop: 8 }}>
          Attractiveness and right to win answer different questions, so they are never combined
          into a single number.
        </div>
      </div>}

      {/* --- horizon derivation (FR-08) --- */}
      <div className="detail-section">
        <h4><IconClock />Time horizon{onHelp && <HelpButton topic="horizon" onOpen={onHelp} />}</h4>
        <div style={{ fontSize: 12.5 }}>
          <b>{topic.horizon?.toUpperCase() ?? '—'}</b>{' '}
          <span style={{ color: 'var(--text-muted)' }}>derived, not judged — basis: {topic.horizon_basis}</span>
        </div>
        {isAdmin && <div style={{ fontSize: 11.5, color: 'var(--text-muted)', marginTop: 4 }}>
          Lifecycle: {topic.state} — {topic.state_reason}
        </div>}
      </div>

      {/* --- next action (FR-17, AC-03) --- */}
      {isAdmin && <div className="detail-section" id="section-action">
        <h4><IconTarget />Next action</h4>
        {topic.next_action
          ? <div className="action-card own">{topic.next_action}</div>
          : <div style={{ color: 'var(--text-muted)' }}>No next action generated yet.</div>}
      </div>}

      {/* --- collaboration workflow (FR-25, §4.10) --- */}
      {workflowMeta && (
        <>
          {isAdmin && <div className="detail-section" id="section-workflow">
            <h4><IconBoard />Workflow{onHelp && <HelpButton topic="workflow" onOpen={onHelp} />}</h4>
            <StageControl topic={topic} meta={workflowMeta} onMoved={reload} />
          </div>}

          {isAdmin && <div className="detail-section">
            <h4><IconVoices />Team conviction{onHelp && <HelpButton topic="conviction" onOpen={onHelp} />}</h4>
            <ConvictionPanel topic={topic} />
            <div style={{ marginTop: 10 }}>
              <AssessmentWidget topic={topic} meta={workflowMeta} onSubmitted={reload} onHelp={onHelp} />
            </div>
          </div>}
        </>
      )}

      {/* --- momentum made visible (§4.6, §4.4.5) --- */}
      <div className="detail-section" id="section-timeline">
        <h4><IconTrend />Evidence over time{onHelp && <HelpButton topic="evidence_timeline" onOpen={onHelp} />}</h4>
        <EvidenceTimeline months={timeline} />
        <div style={{ fontSize: 11, color: 'var(--text-muted)', marginTop: 6 }}>
          Momentum is the slope of this series, so the shape is what the number was computed from.
        </div>
      </div>

      {/* --- feedback (FR-23) --- */}
      <div className="detail-section">
        <h4><IconThumb />Is this useful?</h4>
        <div style={{ display: 'flex', gap: 6 }}>
          {(['useful', 'not_useful', 'wrong'] as const).map((verdict) => (
            <button key={verdict} aria-pressed={rated === verdict} onClick={() => rate(verdict)}>
              {verdict.replace('_', ' ')}
            </button>
          ))}
        </div>
        {rated && <div style={{ fontSize: 11.5, color: 'var(--text-muted)', marginTop: 6 }}>Recorded — thank you.</div>}
      </div>

      {/* --- sources (NFR-02 lineage) --- */}
      <div className="detail-section" id="section-sources">
        <h4><IconLink />Sources ({topic.signals?.length ?? 0}){onHelp && <HelpButton topic="source_tier" onOpen={onHelp} />}</h4>
        <div className="scroll-x">
          <table className="data">
            <thead>
              <tr><th>Signal</th><th>Publisher</th><th>Date</th><th>Type</th><th className="num">Tier</th></tr>
            </thead>
            <tbody>
              {(topic.signals ?? []).slice(0, 25).map((signal) => (
                <tr key={signal.id}>
                  <td><a href={signal.url} target="_blank" rel="noreferrer" title={signal.title}>{signal.title.slice(0, 46)}…</a></td>
                  <td>{signal.publisher}</td>
                  <td style={{ fontFamily: 'var(--mono)', fontSize: 11 }}>{signal.published_at}</td>
                  <td style={{ fontSize: 11 }}>{signal.signal_type ?? '—'}</td>
                  <td className="num">{signal.tier}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div style={{ fontSize: 10.5, color: 'var(--text-muted)', fontFamily: 'var(--mono)', marginTop: 14 }}>
        v{topic.version} · first seen {topic.first_seen} · refreshed {topic.last_refresh}<br />
        pipeline {topic.provenance.pipeline_version} · prompt {topic.provenance.prompt_version} · model {topic.provenance.model_version}
      </div>

      {/* --- removing the space ---
          Last, and behind its own rule. Every other control on this pane is
          reversible — regenerate a description, move a stage, rate a topic — and
          this one is not, so it does not sit among them where a mis-click lands
          on it. The dialog behind the button is where the consequence is
          actually spelled out. */}
      {onDeleted && (
        <div className="danger-zone">
          <div>
            <h4>Remove this space</h4>
            <p>
              Deletes {topic.id} and everything attached to it — evidence links, scores, asset
              links, assessments, stage history, sizing, the description and the brief. The
              signals themselves are shared, and stay. You will be shown the full list before
              anything happens.
            </p>
          </div>
          <button className="danger-btn" onClick={() => setConfirmingDelete(true)}>
            Delete space…
          </button>
        </div>
      )}

      {confirmingDelete && onDeleted && (
        <ConfirmDelete
          topicId={topic.id}
          statement={topic.statement}
          onCancel={() => setConfirmingDelete(false)}
          onDeleted={(id) => { setConfirmingDelete(false); onDeleted(id) }} />
      )}
    </div>
  )
}
