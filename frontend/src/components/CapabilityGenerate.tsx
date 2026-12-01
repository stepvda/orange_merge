import { useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../api'
import type { CapabilityCatalogue, CapabilityCatalogueItem } from '../types'
import CapabilityPromptPreview from './CapabilityPromptPreview'

/** A capability the radar barely covers: held by offers, required by few spaces. */
const BARELY_COVERED = 2

/** Generate > From capabilities.
 *
 * Starts from what the portfolio can already DO rather than from the taxonomy
 * grid. Every capability is selected by default; you choose how many spaces
 * you want. The model plans needs that each combine one to three of the
 * selected capabilities (never generic ones alone), each need is searched for
 * across the trusted sources and answered as a written brief, and the run goes
 * round again if curation leaves it short. A candidate that restates an offer
 * is rejected, and so is one too far from anything Orange sells.
 */
export default function CapabilityGenerate({ active, starting, blocked, onStart }: {
  active: boolean
  starting: boolean
  blocked: boolean
  onStart: (capabilities: string[], count: number, research: boolean) => void
}) {
  const [catalogue, setCatalogue] = useState<CapabilityCatalogue | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [chosen, setChosen] = useState<string[]>([])
  const [count, setCount] = useState(5)
  const [research, setResearch] = useState(true)
  const [showPrompt, setShowPrompt] = useState(false)
  const initialised = useRef(false)

  useEffect(() => {
    api.capabilityCatalogue()
      .then((data) => {
        setCatalogue(data)
        // Everything selected the first time the list arrives; a later refresh
        // (after a run) keeps whatever the person has chosen since.
        if (!initialised.current) {
          initialised.current = true
          setChosen(data.items.map((c) => c.id))
        }
      })
      .catch((e) => setError(String(e.message ?? e)))
  }, [active])

  const groups = useMemo(() => {
    const out = new Map<string, { label: string; items: CapabilityCatalogueItem[] }>()
    for (const item of catalogue?.items ?? []) {
      const group = out.get(item.group) ?? { label: item.group_label, items: [] }
      group.items.push(item)
      out.set(item.group, group)
    }
    return [...out.values()]
  }, [catalogue])

  const items = catalogue?.items ?? []
  const maxCount = catalogue?.max_per_run ?? 25
  const specificChosen = items.filter((c) => chosen.includes(c.id) && !c.generic).length
  const toggle = (id: string) =>
    setChosen((c) => (c.includes(id) ? c.filter((x) => x !== id) : [...c, id]))
  const toggleGroup = (members: CapabilityCatalogueItem[], on: boolean) =>
    setChosen((c) => {
      const ids = members.map((m) => m.id)
      return on ? [...new Set([...c, ...ids])] : c.filter((x) => !ids.includes(x))
    })
  const barelyCovered = () =>
    setChosen(items.filter((c) => c.generic || (c.offers > 0 && c.spaces <= BARELY_COVERED)).map((c) => c.id))

  return (
    <section className="gen-panel gen-form" id="gen-panel-capabilities"
             role="tabpanel" aria-labelledby="gen-tab-capabilities">
      <h3>Generate next to the portfolio</h3>
      <p className="gen-note gen-note-lead">
        Evidence first. The trusted sources are searched for market evidence on the selected
        capabilities (generic ones — consulting, integration, managed operation… — are never
        searched on their own), what comes back is grouped, groups already backing spaces on the
        radar are skipped, and a space is generated from each of the strongest groups: the buyer,
        the use case and the technology come from the evidence. A candidate that restates an offer
        is rejected, and so is one less similar than {catalogue?.adjacency_floor ?? 0.4} to every
        offer: the aim is adjacent, not new to Orange. If curation leaves the run short, it searches
        the next capabilities and goes round again.
      </p>
      {error && <p className="gen-error">{error}</p>}
      {catalogue && catalogue.offers_mapped === 0 && (
        <p className="gen-blocked">
          Offers have not been mapped to capabilities yet, so no capability is known to be held.
          Run <code>radar capabilities map-offers</code> first.
        </p>
      )}

      <div className="gen-count">
        <label htmlFor="capgen-count">How many new spaces</label>
        <input id="capgen-count" type="number" min={1} max={maxCount} value={count}
               onChange={(e) => {
                 const next = Number(e.target.value)
                 if (Number.isFinite(next)) setCount(Math.max(1, Math.min(maxCount, Math.round(next))))
               }} />
        <span className="gen-quiet">
          Up to {maxCount} per run. Counts spaces the run <b>creates</b>; a need that lands on a
          taxonomy triple the radar already holds refreshes that space instead.
        </span>
      </div>

      <div className="capgen-controls">
        <label>
          <input type="checkbox" checked={research} onChange={(e) => setResearch(e.target.checked)} />
          {' '}Search for new evidence first
        </label>
        <span className="gen-quiet">{chosen.length} of {items.length} capabilities selected</span>
        <button type="button" className="gen-clear" onClick={() => setChosen(items.map((c) => c.id))}>
          Select all
        </button>
        <button type="button" className="gen-clear" onClick={() => setChosen([])}>Clear</button>
        <button type="button" className="gen-clear" onClick={barelyCovered}
                title={`Capabilities held by at least one offer but required by ${BARELY_COVERED} spaces or fewer, plus the generic ones`}>
          Only what the radar barely covers
        </button>
      </div>

      <div className="capgen-groups">
        {groups.map((group) => {
          const allOn = group.items.every((i) => chosen.includes(i.id))
          return (
            <div key={group.label} className="capgen-group">
              <h5>
                <label>
                  <input type="checkbox" checked={allOn}
                         onChange={() => toggleGroup(group.items, !allOn)}
                         aria-label={`Select all of ${group.label}`} />
                  {' '}{group.label}
                </label>
              </h5>
              {group.items.map((item) => (
                <label key={item.id} className={`capgen-item${item.offers === 0 ? ' is-unheld' : ''}`}
                       title={`${item.definition}${item.offer_names.length ? `\nHeld by: ${item.offer_names.join(', ')}` : ''}`}>
                  <input type="checkbox" checked={chosen.includes(item.id)} onChange={() => toggle(item.id)} />
                  <span>
                    {item.label}
                    {item.generic && <span className="capgen-generic"> generic</span>}
                    <span className="capgen-meta">
                      {' '}· {item.offers} offer{item.offers === 1 ? '' : 's'}
                      {' '}· {item.spaces} space{item.spaces === 1 ? '' : 's'}
                    </span>
                  </span>
                </label>
              ))}
            </div>
          )
        })}
      </div>

      <div className="gen-actions">
        <button className="gen-go" disabled={active || starting || blocked || specificChosen === 0}
                onClick={() => onStart(chosen, count, research)}>
          {active ? <><span className="spinner" /> Generating…</>
            : starting ? 'Starting…'
            : `Generate ${count} space${count === 1 ? '' : 's'}`}
        </button>
        <button type="button" onClick={() => setShowPrompt(true)} disabled={specificChosen === 0}
                title={specificChosen === 0
                  ? 'Select at least one capability that is not generic.'
                  : 'Show the prompts these settings send to the LLM. Nothing is sent.'}>
          Show prompt
        </button>
        {showPrompt && (
          <CapabilityPromptPreview capabilities={chosen} count={count} onClose={() => setShowPrompt(false)} />
        )}
        {specificChosen === 0 && chosen.length > 0 && (
          <span className="gen-quiet">
            Generic capabilities only ever accompany another — select at least one that is not generic.
          </span>
        )}
      </div>
    </section>
  )
}
