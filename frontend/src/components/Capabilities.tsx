import { useEffect, useState } from 'react'
import { api } from '../api'
import { useAnnounce } from './Announcer'
import type { TopicCapabilities } from '../types'

/** What delivering a space takes (radar.capabilities).
 *
 * Each capability the space requires is shown with the offers that already
 * rely on it, or as a gap. The vocabulary is the one the portfolio browser
 * shows under each offer, so "in the portfolio" here means exactly the same
 * thing there. The headline is the adjacency reading: a space one of whose
 * CORE capabilities is the core of some offer sits next to what Orange sells.
 */
export default function CapabilitiesPanel({ topicId, capabilities }: {
  topicId: string
  capabilities: TopicCapabilities | null
}) {
  const [data, setData] = useState<TopicCapabilities | null>(capabilities)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const announce = useAnnounce()

  useEffect(() => { setData(capabilities); setError(null) }, [topicId, capabilities])

  const generate = (force: boolean) => {
    setBusy(true)
    setError(null)
    announce('Mapping the capabilities this space requires.')
    api.generateCapabilities(topicId, force)
      .then((result) => {
        setData(result)
        announce(`Capabilities mapped for ${topicId}.`)
      })
      .catch((e) => {
        setError(String(e.message ?? e))
        announce(`Capability mapping failed: ${String(e.message ?? e)}`)
      })
      .finally(() => setBusy(false))
  }

  if (!data) {
    return (
      <div>
        <p className="cap-note">
          Not mapped yet. The capabilities are chosen from the same vocabulary the portfolio
          browser uses for offers, so each one can be matched to the offers that already rely on it.
        </p>
        <button onClick={() => generate(false)} disabled={busy}>
          {busy ? 'Mapping…' : 'Map capabilities'}
        </button>
        {error && <p className="cap-error">{error}</p>}
      </div>
    )
  }

  const core = data.items.filter((c) => c.role === 'core')
  const supporting = data.items.filter((c) => c.role !== 'core')
  return (
    <div>
      <p className="cap-summary">
        <b>{data.covered} of {data.total}</b> required capabilities are already in the portfolio
        {data.core_gaps.length > 0 && <>; <b>{data.core_gaps.length}</b> core {data.core_gaps.length === 1 ? 'capability is a gap' : 'capabilities are gaps'}</>}.
        {' '}
        <span className={`cap-adjacency ${data.adjacent ? 'is-adjacent' : 'is-distant'}`}
              title={data.adjacent
                ? 'At least one core capability of this space is the core of an existing offer.'
                : 'No core capability of this space (other than generic delivery skills) is the core of an offer.'}>
          {data.adjacent ? 'Adjacent to the portfolio' : 'No core capability shared with an offer'}
        </span>
        {data.adjacent && data.adjacent_via?.length > 0 && (
          <span className="cap-via">
            {' '}via {data.adjacent_via.map((id) => data.items.find((i) => i.id === id)?.label ?? id).join(', ')}
          </span>
        )}
      </p>
      {!data.offers_mapped && (
        <p className="cap-note">
          Offers have not been mapped to capabilities yet, so every capability shows as a gap.
          Run <code>radar capabilities map-offers</code>.
        </p>
      )}
      {data.stale && (
        <p className="cap-note">
          The space has taken new evidence since this was mapped.{' '}
          <button className="link-button" onClick={() => generate(true)} disabled={busy}>
            {busy ? 'Remapping…' : 'Remap'}
          </button>
        </p>
      )}
      {[['Core', core], ['Supporting', supporting]].map(([label, rows]) => (
        (rows as TopicCapabilities['items']).length > 0 && (
          <div key={label as string} className="cap-group">
            <div className="cap-group-label">{label as string}</div>
            {(rows as TopicCapabilities['items']).map((c) => (
              <div key={c.id} className="cap-row">
                <div className="cap-head">
                  <span className="cap-name" title={c.definition}>{c.label}</span>
                  <span className="cap-family">{c.group_label}{c.generic ? ' · generic' : ''}</span>
                  <span className={`cap-state is-${c.portfolio_strength}`}>
                    {c.portfolio_strength === 'core' ? 'In portfolio'
                      : c.portfolio_strength === 'supporting' ? 'Partly in portfolio' : 'Gap'}
                  </span>
                </div>
                {c.why && <div className="cap-why">{c.why}</div>}
                <div className="cap-offers">
                  {c.offers.length === 0
                    ? 'No offer relies on this capability.'
                    : <>Held by {c.offers.map((o) => o.name + (o.role === 'core' ? '' : ' (supporting)')).join(', ')}
                        {c.offer_count > c.offers.length && ` and ${c.offer_count - c.offers.length} more`}</>}
                </div>
              </div>
            ))}
          </div>
        )
      ))}
      <p className="cap-note">
        Mapped {data.generated_at.slice(0, 10)} · vocabulary {data.catalogue_version}.{' '}
        <button className="link-button" onClick={() => generate(true)} disabled={busy}>
          {busy ? 'Remapping…' : 'Remap'}
        </button>
      </p>
      {error && <p className="cap-error">{error}</p>}
    </div>
  )
}
