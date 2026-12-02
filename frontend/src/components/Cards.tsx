import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../api'
import type { CardContent, CardImage, ImageCandidates, Topic } from '../types'
import { formatEur } from './MarketSize'
import '../cards.css'

/** The radar's spaces as article previews: the third rendering of one view.
 *
 * The radar answers "where is everything" and the list answers "what is first".
 * Neither makes anybody WANT to read a space, and the full-screen reader is
 * where the value is. This view is built to get people there, and every choice
 * in the card is aimed at that one click:
 *
 * - **A picture anchors the eye** (picture-superiority effect). It is small —
 *   never more than a fifth of the card — and the text wraps around it, so it
 *   pulls the eye in without turning the card into a thumbnail gallery. It comes
 *   from the space's own evidence, so it is never decoration pretending to be
 *   content. A space with no picture gets a cover drawn from its vertical, so
 *   spaces in one market share a colour (similarity groups them at a glance).
 * - **A story beats a statement** (narrative transportation). The fictional
 *   customer story is set as a pull quote, and cut off mid-flow. An unfinished
 *   story is the strongest reason to click there is (the curiosity gap), so the
 *   call to action says "Finish the story", not "Open".
 * - **The cost is named** — "2 min" — because a known small commitment is
 *   easier to start than an unknown one.
 * - **At most three chips** (Hick's law; chunking): timing, evidence weight,
 *   market size. "Backed by 412 signals" is the authority cue; "Act now" is the
 *   urgency cue. The rest is in full screen.
 * - **"New" is rationed** (isolation effect): it only shows when few spaces
 *   qualify, because a label on every card marks none of them.
 * - **Progress is visible** (goal-gradient, Zeigarnik): the header counts how
 *   many of these spaces you have opened, and opened cards say so. An almost
 *   finished set is one people come back to finish.
 * - **Every card answers the pointer**: it lifts, the picture eases in, the
 *   arrow moves. That is the affordance — this is a thing to open.
 */

const READ_KEY = 'radar.cards.read.v1'
/** Below this share of spaces, "New" is information. Above it, it is noise. */
const NEW_SHARE_MAX = 0.3
const NEW_DAYS = 14

/** Orange's secondary palette, one pair per colour: the cover's gradient. */
const COVERS: readonly [string, string][] = [
  ['#ff7900', '#a63f00'], ['#4bb4e6', '#1d5f85'], ['#50be87', '#1f6b47'],
  ['#a885d8', '#4f3487'], ['#ffd200', '#b37a00'], ['#ffb4e6', '#b04889'],
]

function hash(text: string): number {
  let h = 2166136261
  for (let i = 0; i < text.length; i += 1) { h ^= text.charCodeAt(i); h = Math.imul(h, 16777619) }
  return h >>> 0
}

function loadRead(): Set<string> {
  try { return new Set(JSON.parse(window.localStorage.getItem(READ_KEY) ?? '[]') as string[]) } catch { return new Set() }
}

function saveRead(read: Set<string>) {
  try { window.localStorage.setItem(READ_KEY, JSON.stringify([...read])) } catch { /* private mode */ }
}

/** A cover for a space without a picture: radar rings on its vertical's colour.
 *  The colour follows the vertical; the rings' centre follows the space. */
function Cover({ topic }: { topic: Topic }) {
  const [from, to] = COVERS[hash(topic.triple.vertical) % COVERS.length]
  const h = hash(topic.id)
  const cx = 20 + (h % 60)
  const cy = 20 + ((h >> 8) % 50)
  const angle = (h >> 16) % 360
  const id = `cv-${topic.id}`
  return (
    <svg className="sc-cover" viewBox="0 0 100 75" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
      <defs>
        <linearGradient id={id} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor={from} /><stop offset="1" stopColor={to} />
        </linearGradient>
      </defs>
      <rect width="100" height="75" fill={`url(#${id})`} />
      <g fill="none" stroke="#fff" strokeOpacity=".35" strokeWidth=".7">
        {[10, 20, 31, 43, 56].map((r) => <circle key={r} cx={cx} cy={cy} r={r} />)}
      </g>
      <path d={`M${cx} ${cy} L${cx + 60 * Math.cos(angle * Math.PI / 180)} ${cy + 60 * Math.sin(angle * Math.PI / 180)}`}
            stroke="#fff" strokeOpacity=".55" strokeWidth=".9" />
      <circle cx={cx + 20 * Math.cos((angle + 25) * Math.PI / 180)}
              cy={cy + 20 * Math.sin((angle + 25) * Math.PI / 180)} r="2.2" fill="#fff" />
    </svg>
  )
}

interface CardProps {
  topic: Topic
  content: CardContent | undefined
  isNew: boolean
  read: boolean
  selected: boolean
  index: number
  onOpen: (id: string) => void
  onPickImage: (topic: Topic) => void
}

function Card({ topic, content, isNew, read, selected, index, onOpen, onPickImage }: CardProps) {
  const [broken, setBroken] = useState(false)
  const image = content?.image && !broken ? content.image : null
  useEffect(() => setBroken(false), [content?.image?.src])

  const story = content?.story
  const summary = content?.summary ?? topic.why_now ?? null
  const minutes = content?.reading_minutes
  const size = topic.market_size_summary?.sam_base

  const open = (event: React.MouseEvent<HTMLAnchorElement>) => {
    // A real link, so a middle-click or ctrl-click still opens a new tab.
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return
    event.preventDefault()
    onOpen(topic.id)
  }

  return (
    <article className="sc-card" data-selected={selected || undefined} data-read={read || undefined}
             style={{ ['--i' as any]: Math.min(index, 8) }}>
      <div className="sc-flow">
        <div className="sc-head">
        <figure className="sc-media">
          {image
            ? <img src={image.src} alt="" loading="lazy" decoding="async" onError={() => setBroken(true)} />
            : <Cover topic={topic} />}
          {image?.publisher && <figcaption className="sc-credit">{image.publisher}</figcaption>}
          <button type="button" className="sc-pick"
                  onClick={() => onPickImage(topic)}
                  aria-label={`Choose the picture for ${topic.id} from its sources`}
                  title="Choose a picture from this space's sources">
            <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false" fill="none" stroke="currentColor"
                 strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
              <rect x="3.5" y="5" width="17" height="14" rx="2" /><circle cx="9" cy="10" r="1.6" />
              <path d="m20.5 16-4.5-4.5L7 19" />
            </svg>
          </button>
        </figure>

        <p className="sc-kicker">
          <span>{topic.labels.vertical}</span>
          {isNew && <span className="sc-new">New</span>}
          {/* The cost, named up front: a known two minutes is easier to start
              than an unknown amount of reading. */}
          {minutes ? <span className="sc-min">{minutes} min read</span> : null}
          {read && <span className="sc-read" title="You have opened this space">✓ Read</span>}
        </p>

        <h3 className="sc-title">
          <a href={`?topic=${encodeURIComponent(topic.id)}&view=full`} className="sc-link" onClick={open}>
            {topic.statement}
          </a>
        </h3>

        {summary && <p className="sc-summary">{summary}</p>}
        </div>

        {story && (
          <blockquote className="sc-story">
            <span className="sc-story-label">A customer story <i>· fictional</i></span>
            <p>{story}</p>
          </blockquote>
        )}
      </div>

      <footer className="sc-foot">
        <span className="sc-chips">
          {topic.horizon && (
            <span className={`sc-chip${topic.horizon === 'now' ? ' sc-chip-now' : ''}`}
                  title={topic.horizon_basis ?? 'When this space is expected to be actionable'}>
              {topic.horizon === 'now' ? 'Act now' : `Horizon: ${topic.horizon}`}
            </span>
          )}
          <span className="sc-chip" title="Independent sources behind this space">
            Backed by <b>{topic.signal_count}</b> signal{topic.signal_count === 1 ? '' : 's'}
          </span>
          {size != null && (
            <span className="sc-chip" title={topic.market_size_summary?.method === 'bottom_up_adoption'
              ? 'Serviceable market per year (bottom-up estimate)'
              : 'Observed public tenders per year — a floor, not a market estimate'}>
              <b>{formatEur(size)}</b>/yr
            </span>
          )}
        </span>
        <span className="sc-cta" aria-hidden="true">
          {story ? 'Finish the story' : 'Read the space'}
          <span className="sc-arrow">→</span>
        </span>
      </footer>
    </article>
  )
}

/** Choose a card's picture from the pictures the space's own sources publish. */
function ImagePicker({ topic, onClose, onChosen }: {
  topic: Topic
  onClose: () => void
  onChosen: (image: CardImage | null) => void
}) {
  const [data, setData] = useState<ImageCandidates | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [hidden, setHidden] = useState<Set<string>>(new Set())
  const ref = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    ref.current?.focus()
    let live = true
    api.imageCandidates(topic.id)
      .then((d) => { if (live) setData(d) })
      .catch((e) => { if (live) setError(String(e.message ?? e)) })
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', onKey)
    return () => { live = false; window.removeEventListener('keydown', onKey) }
  }, [topic.id, onClose])

  const choose = (signalId: string) => {
    setBusy(signalId); setError(null)
    api.chooseImage(topic.id, signalId)
      .then((image) => onChosen(image))
      .catch((e) => { setError(String(e.message ?? e)); setBusy(null) })
  }
  const clear = () => {
    setBusy('none'); setError(null)
    api.clearImage(topic.id)
      .then(() => onChosen(null))
      .catch((e) => { setError(String(e.message ?? e)); setBusy(null) })
  }

  const shown = data?.candidates.filter((c) => !hidden.has(c.signal_id)) ?? []

  return (
    <div className="help-backdrop" onClick={(e) => { if (e.target === e.currentTarget) onClose() }}>
      <div className="help-modal sc-picker" role="dialog" aria-modal="true" aria-labelledby="sc-picker-title"
           tabIndex={-1} ref={ref}>
        <div className="help-head">
          <h3 id="sc-picker-title">Picture for {topic.id}</h3>
          <button onClick={onClose}>Close</button>
        </div>
        <div className="help-body">
          <p className="sc-picker-statement">{topic.statement}</p>
          {!data && !error && (
            <p aria-live="polite"><span className="spinner" /> Looking through this space's sources for
              pictures. The first look takes a few seconds; after that it is instant.</p>
          )}
          {error && <p className="sc-picker-error" role="alert">{error}</p>}
          {data && (
            <>
              <p className="sc-picker-note">
                {shown.length > 0
                  ? `${shown.length} picture${shown.length === 1 ? '' : 's'} from ${data.scanned} sources. `
                  : `None of the ${data.scanned} sources publishes a picture of its own. `}
                Site logos and pictures shared across pages are left out
                {data.skipped > 0 && `; ${data.skipped} sources cannot be read for pictures (news aggregators, tender portals)`}.
              </p>
              {data.chosen?.chosen_by === 'auto' && (
                <p className="sc-picker-note">
                  <b>Chosen automatically</b> after a model compared the pictures with this space
                  {data.chosen.reason ? `: ${data.chosen.reason}` : '.'} Pick another to override it.
                </p>
              )}
              <div className="sc-picker-grid">
                <button type="button" className="sc-option"
                        aria-pressed={!data.chosen} disabled={busy !== null} onClick={clear}>
                  <span className="sc-option-img"><Cover topic={topic} /></span>
                  <span className="sc-option-cap"><b>Radar cover</b>Drawn from the vertical</span>
                </button>
                {shown.map((c) => (
                  <button type="button" key={c.signal_id} className="sc-option"
                          aria-pressed={data.chosen?.signal_id === c.signal_id}
                          disabled={busy !== null} onClick={() => choose(c.signal_id)}
                          title={c.title ?? undefined}>
                    <span className="sc-option-img">
                      <img src={c.src} alt="" loading="lazy"
                           onError={() => setHidden((h) => new Set(h).add(c.signal_id))} />
                      {busy === c.signal_id && <span className="sc-option-busy"><span className="spinner" /></span>}
                    </span>
                    <span className="sc-option-cap"><b>{c.publisher ?? 'Source'}</b>{c.title}</span>
                  </button>
                ))}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  )
}

interface Props {
  topics: Topic[]
  selectedId: string | null
  refreshKey: number
  /** False while full screen covers the view: when it turns true again, focus
   *  goes back to the card that was opened. */
  active: boolean
  loading: boolean
  onOpen: (id: string) => void
}

export default function CardsView({ topics, selectedId, refreshKey, active, loading, onOpen }: Props) {
  const [content, setContent] = useState<Record<string, CardContent>>({})
  const [failed, setFailed] = useState(false)
  const [read, setRead] = useState<Set<string>>(loadRead)
  const [picking, setPicking] = useState<Topic | null>(null)
  const gridRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    let live = true
    api.cards().then((r) => { if (live) { setContent(r.cards); setFailed(false) } })
      .catch(() => { if (live) setFailed(true) })
    return () => { live = false }
  }, [refreshKey])

  // Back from full screen: put focus on the card that was opened, not <body>.
  useEffect(() => {
    if (!active || !selectedId) return
    const link = gridRef.current?.querySelector<HTMLAnchorElement>(
      `a.sc-link[href*="topic=${CSS.escape(encodeURIComponent(selectedId))}"]`)
    link?.focus({ preventScroll: false })
  }, [active, selectedId])

  const open = useCallback((id: string) => {
    setRead((current) => {
      if (current.has(id)) return current
      const next = new Set(current).add(id); saveRead(next); return next
    })
    onOpen(id)
  }, [onOpen])

  const newIds = useMemo(() => {
    const cutoff = Date.now() - NEW_DAYS * 86_400_000
    const fresh = topics.filter((t) => Date.parse(t.first_seen) >= cutoff).map((t) => t.id)
    return fresh.length > 0 && fresh.length <= topics.length * NEW_SHARE_MAX ? new Set(fresh) : new Set<string>()
  }, [topics])

  // Stable, because the picker's effect depends on it and refetches when it changes.
  const closePicker = useCallback(() => setPicking(null), [])

  const readCount = topics.reduce((n, t) => n + (read.has(t.id) ? 1 : 0), 0)
  const share = topics.length ? readCount / topics.length : 0

  const onChosen = (image: CardImage | null) => {
    if (!picking) return
    const id = picking.id
    setContent((c) => ({ ...c, [id]: { ...(c[id] ?? { summary: null, story: null, reading_minutes: null }), image } }))
    setPicking(null)
  }

  return (
    <>
    <div className="sc-wrap">
      {topics.length > 0 && (
        <div className="sc-progress" aria-live="polite">
          <span>
            {readCount === 0
              ? 'Pick a story to start with — each opens the full space.'
              : readCount === topics.length
                ? `You have explored all ${topics.length} spaces.`
                : <>You have explored <b>{readCount}</b> of {topics.length} spaces.</>}
          </span>
          <span className="sc-progress-bar" aria-hidden="true">
            <span style={{ width: `${Math.round(share * 100)}%` }} />
          </span>
        </div>
      )}
      {failed && (
        <p className="sc-warn">The summaries and stories could not be loaded; the cards show titles only.</p>
      )}
      {topics.length === 0 && (
        <div className="empty" aria-live="polite">{loading ? 'Loading…' : 'No topics match these filters.'}</div>
      )}
      <div className="sc-grid" ref={gridRef}>
        {topics.map((topic, i) => (
          <Card key={topic.id} topic={topic} content={content[topic.id]} index={i}
                isNew={newIds.has(topic.id)} read={read.has(topic.id)}
                selected={selectedId === topic.id}
                onOpen={open} onPickImage={setPicking} />
        ))}
      </div>
    </div>
    {/* Outside the wrapper: a query container contains layout, which would
        make it the box a fixed-position dialog is placed in. */}
    {picking && <ImagePicker topic={picking} onClose={closePicker} onChosen={onChosen} />}
    </>
  )
}
