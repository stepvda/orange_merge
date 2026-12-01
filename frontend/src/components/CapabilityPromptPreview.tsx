import { useEffect, useRef, useState } from 'react'
import { api } from '../api'
import { useFocusTrap } from './Help'
import type { CapabilityPrompt } from '../types'

/** What the first round of a capability run sends. Evidence first: one call
 *  writes market search terms for the capabilities searched this round; what
 *  comes back is grouped, and each group is answered with the standard
 *  synthesis prompt (system prompt shown at the end) under a broad steer. */
export default function CapabilityPromptPreview({ capabilities, count, onClose }: {
  capabilities: string[]
  count: number
  onClose: () => void
}) {
  const ref = useRef<HTMLDivElement>(null)
  useFocusTrap(true, ref, onClose)
  const [data, setData] = useState<CapabilityPrompt | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [copied, setCopied] = useState(false)

  useEffect(() => {
    api.capabilityGenerationPrompt(capabilities, count)
      .then(setData).catch((e) => setError(String(e.message ?? e)))
  }, [capabilities, count])

  const full = data
    ? data.calls.map((c) => `### SEARCH TERMS — SYSTEM\n\n${c.system}\n\n### SEARCH TERMS — USER\n\n${c.user}`)
        .join('\n\n') + `\n\n### SYNTHESIS — SYSTEM (per evidence group)\n\n${data.synthesis_system}`
    : ''
  const copy = () => {
    navigator.clipboard?.writeText(full).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1500) })
  }

  return (
    <div className="help-backdrop" onClick={onClose} role="presentation">
      <div className="help-modal prompt-modal" role="dialog" aria-modal="true"
           aria-labelledby="cap-prompt-title" tabIndex={-1} ref={ref} onClick={(e) => e.stopPropagation()}>
        <div className="help-head">
          <h3 id="cap-prompt-title">Prompts sent to the LLM</h3>
          <span className="spacer" />
          {data && <button type="button" onClick={copy}>{copied ? 'Copied' : 'Copy'}</button>}
          <button type="button" onClick={onClose} aria-label="Close prompt">✕</button>
        </div>
        <div className="help-body">
          {error && <p className="error">{error}</p>}
          {!data && !error && <p>Building the prompts…</p>}
          {data && (
            <>
              <p>
                {data.model && <>Model <code>{data.model}</code> · </>}
                Evidence first. For {data.count} space{data.count === 1 ? '' : 's'}, the first round asks
                for market search terms for {data.calls[0]?.capabilities ?? 0} capabilities (temperature{' '}
                {data.terms_temperature}) and searches {data.scout_sources.length} sources
                ({data.scout_sources.join(', ')}). Everything capability search has collected is then
                grouped, groups already backing live spaces are skipped, and the {data.groups} strongest are
                answered {data.parallel_briefs} at a time: {data.passes_per_need} synthesis
                call{data.passes_per_need === 1 ? '' : 's'} per group (one per lens) at temperature {data.synthesis_temperature},
                then the critic and the evidence checks. Candidates restating an offer, or less similar
                than {data.adjacency_floor ?? '—'} to every offer, are rejected. If the run falls short it
                searches the next capabilities and goes round again, up to {data.max_rounds} rounds.
              </p>
              {data.calls.map((c, i) => (
                <section key={i}>
                  <h4>Search terms — {c.capabilities} capabilit{c.capabilities === 1 ? 'y' : 'ies'} this round</h4>
                  <p className="gen-quiet">{c.labels.join(', ')}</p>
                  <h5>System prompt</h5>
                  <pre className="prompt-text">{c.system}</pre>
                  <h5>User prompt</h5>
                  <pre className="prompt-text">{c.user}</pre>
                </section>
              ))}
              <h4>Then, for each evidence group: synthesis system prompt</h4>
              <p>
                Each group is generated exactly like one of the radar's own theme clusters: its evidence
                (up to 14 signals: the group's own, then the nearest tenders, regulations and market
                moves from the whole corpus) goes into the user prompt, with a different lens on each
                pass and no written steer. The buyer, the use case and the technology come from the
                evidence. The best candidate per group that passes the critic (score 2 or more) and the
                evidence checks is kept.
              </p>
              <pre className="prompt-text">{data.synthesis_system}</pre>
            </>
          )}
        </div>
      </div>
    </div>
  )
}
