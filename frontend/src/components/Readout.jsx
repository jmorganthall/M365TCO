import React, { useEffect, useState } from 'react'
import { api, usd, useDataVersion, useResult } from '../api'
import { PricingBadge } from './PricingBanner.jsx'
import {
  Assumptions, BottomLine, Group, Mdr, NextSteps, Outcomes, Services, TableSection,
} from './ReadoutSections.jsx'
import TracePanel from './TracePanel.jsx'

// The Readout screen: first what the customer PDF says, in its order, words and
// figures (`result.views.readout`), then the working detail only the team needs.
export default function Readout({ engagement }) {
  const eid = engagement.id
  const { result, err: resultErr, asOf } = useResult(eid)
  const version = useDataVersion()
  const [snapshots, setSnapshots] = useState([])
  const [actionErr, setErr] = useState('')
  const err = actionErr || resultErr
  const [aiEnabled, setAiEnabled] = useState(false)
  const [narrating, setNarrating] = useState(false)
  const [narratives, setNarratives] = useState(null)
  const [narrativesAt, setNarrativesAt] = useState(null)
  const [outcomes, setOutcomes] = useState([])
  const [tracePersona, setTracePersona] = useState(null)   // the persona whose numbers are traced
  const outcomeName = (id) => outcomes.find((o) => o.id === id)?.name || id

  useEffect(() => {
    api.get(`/api/engagements/${eid}/snapshots`).then(setSnapshots).catch(() => {})
  }, [eid, version])
  useEffect(() => {
    setErr('')
    // Narratives are ENGAGEMENT-LEVEL data — load the stored set (survives
    // navigation); the Business narratives button regenerates and replaces it.
    setNarratives(null); setNarrativesAt(null)
    api.get(`/api/engagements/${eid}/narrative`).then((r) => {
      if (r.narratives?.length) { setNarratives(r.narratives); setNarrativesAt(r.generated_at) }
    }).catch(() => {})
    api.get('/api/admin/ai/status').then((s) => setAiEnabled(s.enabled)).catch(() => {})
    api.get(`/api/engagements/${eid}/outcomes`).then(setOutcomes).catch(() => setOutcomes([]))
  }, [eid])

  async function runNarrative() {
    setNarrating(true); setErr('')
    try {
      const r = await api.post(`/api/engagements/${eid}/narrative`)
      setNarratives(r.narratives); setNarrativesAt(r.generated_at)
    } catch (e) { setErr(e.message) } finally { setNarrating(false) }
  }

  async function snapshot() {
    const label = prompt('Snapshot label?', new Date().toISOString().slice(0, 10))
    if (label === null) return
    try { await api.post(`/api/engagements/${eid}/snapshots?label=${encodeURIComponent(label)}`) }
    catch (e) { setErr(e.message) }
  }

  if (err) return <div className="card"><div className="err">{err}</div></div>
  if (!result) return <div className="card"><p className="muted">Computing…</p></div>

  const r = result.rollup
  const doc = result.views.readout
  const saving = r.net_tco_delta_annual < 0   // the spend bridge is cost-positive
  // The per-persona columns of the spend bridge — their per-scenario numbers sum
  // exactly to the rollup totals (the engine builds the rollup from these values).
  const inScope = result.scenarios.filter((s) => s.in_scope)
  const limits = result.license_limits || []
  const overLimit = limits.some((l) => l.violated)
  const nothingNew = (result.new_outcomes || []).filter((n) => !n.outcomes.length)
  const dispositions = (result.views.dispositions_shown || [])
    .map((id) => result.dispositions.find((d) => d.third_party_product_id === id)).filter(Boolean)
  // A narrative shows with its group; one whose group has no plan now is kept below.
  const shown = new Set(doc.groups.map((g) => g.persona_id))
  const narrative = (n, named = false) => (
    <NarrativeBlock named={named} key={n.id || n.persona} n={n} eid={eid}
      onSaved={(saved) => { setNarratives(saved.narratives); setNarrativesAt(saved.generated_at) }}
      onError={setErr} />
  )
  const otherNarratives = (narratives || []).filter((n) => !shown.has(n.persona_id))

  return (
    <>
      {tracePersona && (
        <TracePanel engagement={engagement} personaId={tracePersona} onClose={() => setTracePersona(null)} />
      )}
      <div className="card ro">
        <div className="readout-toolbar">
          {aiEnabled && (
            <button className="ghost sm" onClick={runNarrative} disabled={narrating}
              title="Draft the per-persona business narrative (today / what's new / value)">
              {narrating ? 'Writing…' : '✨ Business narratives'}</button>
          )}
          <a href={`/api/engagements/${eid}/readout.html`} target="_blank" rel="noreferrer">
            <button className="ghost sm">Open HTML readout</button></a>
          <a href={`/api/engagements/${eid}/readout.xlsx`}>
            <button className="ghost sm">Export .xlsx</button></a>
          <button className="ghost sm" onClick={snapshot}>Snapshot</button>
          {asOf && (
            <span className="muted" style={{ fontSize: '.75rem', marginLeft: 'auto' }}
              title="The numbers are worked out from the entries each time they are shown; there is nothing to recompute.">
              Includes every edit as of {asOf.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}</span>
          )}
        </div>
        <BottomLine c={doc.bottom_line}><PricingBadge /></BottomLine>
        {!inScope.length && (
          <p className="muted">No group has a plan yet. <a href={`#/e/${eid}/future`}>Pick plans on Future state</a>.</p>
        )}
      </div>

      <Outcomes c={doc.outcomes} />
      <TableSection c={doc.tools} />
      <TableSection c={doc.today} />
      {narratives && inScope.length > 0 && (
        <p className="hint ro-narrative-note">Each group's narrative prints in the PDF as it reads here. Review AI drafts
          before you present
          {narrativesAt ? ` · generated ${new Date(narrativesAt + 'Z').toLocaleString()}` : ''}.</p>
      )}
      {doc.groups.map((g) => (
        <Group key={g.persona_id} g={g} action={(
          <button className="ghost sm" onClick={() => setTracePersona(g.persona_id)}>How these numbers were built</button>
        )}>
          {(narratives || []).filter((n) => n.persona_id === g.persona_id).map((n) => narrative(n))}
        </Group>
      ))}
      <TableSection c={doc.seats} />
      <Services c={doc.sections} />
      <Mdr c={doc.mdr} />
      <Assumptions c={doc.assumptions} />
      <NextSteps c={doc.next_steps} />

      <h2 className="ro-working">Working detail</h2>
      <p className="hint">For the team. These are on this screen only, not in the customer PDF.</p>

      {otherNarratives.length > 0 && (
        <details className="card more">
          <summary>Narratives for groups with no plan</summary>
          {otherNarratives.map((n) => narrative(n, true))}
        </details>
      )}

      <RenewalItems h={r.headline} />

      {r.quick_wins && r.quick_wins.length > 0 && (
        <details className="card more">
          <summary>Tools today's licences already cover: {usd(r.quick_win_savings_annual)} a year</summary>
          <p className="hint">These third-party tools deliver outcomes the <b>current</b> Microsoft
            licensing already provides. They can be retired without any move to a new plan.</p>
          <table>
            <thead><tr>
              <th>Tool</th><th>Duplicated capability (already in current licensing)</th>
              <th className="num">Covered</th><th className="num">Redundant today</th><th className="num">Savings/yr</th>
            </tr></thead>
            <tbody>
              {r.quick_wins.map((q) => (
                <React.Fragment key={q.third_party_product_id}>
                  <tr className={q.covered_by?.length ? 'qw-main' : ''}>
                    <td>{q.third_party_product_name}</td>
                    <td>{q.duplicated_outcome_ids.map(outcomeName).join(', ')}</td>
                    <td className="num">{q.covered_count}</td>
                    <td className="num">{q.displaced_today}{q.residual_today ? ` (${q.residual_today} left)` : ''}</td>
                    <td className="num pos">{usd(q.credited_annual)}</td>
                  </tr>
                  {q.covered_by?.length > 0 && (
                    <tr className="qw-who"><td></td><td colSpan={4}>
                      <div className="muted">Already covered for</div>
                      {(result.views.quick_win_who[q.third_party_product_id] || []).map((w) => (
                        <div key={w.persona_name}><b>{w.persona_name}</b> · {w.seats} seats{' '}
                          <span className="muted">via {w.licences.length === 1
                            ? (w.licences[0].sku_reference || 'a current licence')
                            : w.licences.map((c) => `${c.sku_reference || 'a current licence'} (${c.seats})`).join(', ')}</span></div>
                      ))}
                    </td></tr>
                  )}
                </React.Fragment>
              ))}
            </tbody>
          </table>
        </details>
      )}

      {nothingNew.length > 0 && (
        <details className="card more">
          <summary>Groups that gain no new capability, and why</summary>
          {nothingNew.map((n) => (
            /* Nothing new is a finding with three very different causes: a data gap
               (unmapped target, untagged licensing) is flagged, not just stated. */
            <p key={n.persona_id} className={n.empty_reason === 'covered_today' ? 'muted' : 'warn'}>
              <b>{n.persona_name}</b>: {n.empty_reason_text}</p>
          ))}
        </details>
      )}

      <details className="card more">
        <summary>The change in spend, line by line</summary>
        <p className="hint">The new target Microsoft licensing, less the existing spend it
          retires (current Microsoft plus the third-party tooling those users stop paying
          for), building to the net change — each line broken down per persona.</p>
        {(() => {
          const freed = r.freed_third_party || []
          // The third-party groups, their products and every amount per persona —
          // summed once in the backend (results.views.bridge); nothing is added here.
          const groups = Object.fromEntries(result.views.bridge.map((g) => [g.key, g]))
          // One column per in-scope persona plus Total. With a single persona the
          // total IS that persona, so columns only appear at two or more.
          const cols = inScope.length > 1 ? inScope : []
          const fmt = (v, negate) => (negate ? (v ? `−${usd(v)}` : usd(0)) : usd(v))
          const cells = (values, total, { negate = false, cls = '' } = {}) => (
            <>
              {cols.map((s, i) => (
                <td key={s.scenario_id} className={`num ${cls}`}>{fmt(values[i], negate)}</td>
              ))}
              <td className={`num ${cls}`}>{fmt(total, negate)}</td>
            </>
          )
          // A bridge group: products contributing via `field`. GUI keeps the
          // operator hint for $0-credited tools (covered population not set);
          // the customer HTML drops those rows entirely.
          const block = (label, sub, key) => {
            const g = groups[key]
            const items = g.items
            if (!items.length) return null
            return (
              <React.Fragment key={label}>
                <tr>
                  <td>Less: {label} <small className="muted">{sub}</small></td>
                  {cells(cols.map((s) => g.by_scenario[s.scenario_id]), g.total, { negate: true, cls: 'pos' })}
                </tr>
                {items.map((f) => (
                  <tr key={f.third_party_product_id} className="bridge-sub">
                    <td>↳ {f.third_party_product_name}{f.zero_credit
                      ? <span className="muted"> — $0 credited (set its covered population to count its spend)</span>
                      : null}</td>
                    {cells(cols.map((s) => f.by_scenario[s.scenario_id]), f.total, { negate: true, cls: 'pos' })}
                  </tr>
                ))}
              </React.Fragment>
            )
          }
          return (
            <div className="bridge-scroll"><table className="bridge">
              {cols.length > 0 && (
                <thead>
                  <tr>
                    <th></th>
                    {cols.map((s) => (
                      <th key={s.scenario_id} className="num">
                        <button className="ghost sm" title="How these numbers were built"
                          onClick={() => setTracePersona(s.persona_id)}>🔎 {s.persona_name}</button>
                        <small className="muted bridge-plan">→ {s.target_label || s.target_sku_reference}</small></th>
                    ))}
                    <th className="num">Total</th>
                  </tr>
                </thead>
              )}
              <tbody>
                <tr>
                  <td>Target Microsoft licensing <small className="muted">(new per-persona bundles)</small></td>
                  {cells(cols.map((s) => s.target_spend_annual), r.target_microsoft_annual)}
                </tr>
                <tr>
                  <td>Less: existing Microsoft licensing retired <small className="muted">(current assigned)</small></td>
                  {cells(cols.map((s) => s.current_microsoft_annual), r.existing_microsoft_annual, { negate: true, cls: 'pos' })}
                </tr>
                {freed.length === 0
                  ? (
                    <tr>
                      <td>Less: existing third-party tooling freed up <small className="muted">(none)</small></td>
                      {cells(cols.map(() => 0), 0, { negate: true, cls: 'pos' })}
                    </tr>
                  )
                  : <>
                    {block('third-party redundant today', '(the quick wins — no licensing change required)', 'already_today')}
                    {block('further seats on those tools retired by the move', '(covered only once the target lands)', 'already_rest')}
                    {block('third-party newly retired by the move', '(capability arrives with the target)', 'replaced')}
                  </>}
                <tr className="bridge-total">
                  <td><b>Net change in run-rate</b> <small className="muted">{saving ? '(saved each year)' : r.net_tco_delta_annual > 0 ? '(added each year)' : '(no net change)'}</small></td>
                  {cols.map((s) => (
                    <td key={s.scenario_id} className={`num ${s.delta_annual < 0 ? 'pos' : ''}`}><b>{usd(s.delta_annual)}</b></td>
                  ))}
                  <td className={`num ${saving ? 'pos' : ''}`}><b>{usd(r.net_tco_delta_annual)}</b></td>
                </tr>
              </tbody>
            </table></div>
          )
        })()}
      </details>

      {limits.length > 0 && (
        <details className="card more" open={overLimit}>
          <summary className={overLimit ? 'warn' : undefined}>
            {overLimit ? '⚠ License limits: over the cap' : 'License limits'}</summary>
          <p className="hint">Microsoft licensing caps evaluated tenant-wide — current state (existing
            licenses) and future state (in-scope scenarios) summed across all personas.</p>
          <table>
            <thead><tr><th>Limit</th><th>Applies to</th><th className="num">Cap</th>
              <th className="num">Current</th><th className="num">Target (in-scope)</th><th>Status</th></tr></thead>
            <tbody>
              {limits.map((l) => (
                <tr key={l.id}>
                  <td>{l.name}</td>
                  <td className="muted" style={{ fontSize: '.8rem' }}>{l.member_bundle_names.join(', ')}</td>
                  <td className="num">{l.max_quantity}</td>
                  <td className={`num ${l.current_over_by > 0 ? 'warn' : ''}`}>{l.current_seats}</td>
                  <td className={`num ${l.target_over_by > 0 ? 'warn' : ''}`}>{l.target_seats}</td>
                  <td>{l.violated
                    ? <span className="badge warn">Over by {l.over_by}</span>
                    : <span className="badge pos">Within cap</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      )}

      <details className="card more">
        <summary>What happens to each tool</summary>
        <table>
          <thead><tr><th>Product</th><th>Disposition</th><th className="num">Displaced/Covered</th>
            <th className="num">Residual</th><th className="num">Residual $/yr</th></tr></thead>
          <tbody>
            {dispositions.map((d) => (
              <tr key={d.third_party_product_id}>
                <td>{d.third_party_product_id.startsWith('managed-share:')
                  ? <span style={{ paddingLeft: 16 }} title="The managed part of the tool above, which only a managed security service replaces">↳ managed part</span>
                  : d.third_party_product_name}</td>
                <td>
                  <span className={`badge ${d.disposition === 'FullyEliminated' ? 'pos' : d.disposition === 'PartiallyReduced' ? 'warn' : 'muted'}`}>
                    {d.disposition}
                  </span>
                  {d.covered_count === 0 && (
                    <span className="badge warn" style={{ marginLeft: 4 }}
                      title="Covered population not set — seats and savings stay 0 until you set covers (or a covered-count override) on the Third-party tab">
                      covers not set</span>
                  )}
                </td>
                <td className="num">{d.displaced_users} / {d.covered_count}</td>
                <td className="num">{d.residual_count}</td>
                <td className="num">{usd(d.residual_annual_cost)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <div className="grid c2">
          <div>
            <b>Fully eliminated tools</b>
            <ul>{r.fully_eliminated_tools.length ? r.fully_eliminated_tools.map((t) => <li key={t}>{t}</li>) : <li className="muted">None</li>}</ul>
          </div>
          <div>
            <b>Eliminated renewal cycles</b> <small className="muted">(gated on full elimination)</small>
            <ul>{r.eliminated_renewal_cycles.length
              ? r.eliminated_renewal_cycles.map((c) => <li key={c.third_party_product_id}>{c.third_party_product_name}{c.renewal_date ? ` — renews ${c.renewal_date}` : ''}</li>)
              : <li className="muted">None</li>}</ul>
          </div>
        </div>
        <p><b>Residual third-party cost:</b> {usd(r.residual_third_party_cost_annual)}</p>
        <p className="muted">
          In-scope headcount {r.population_check.in_scope_persona_headcount} · third-party tool seats{' '}
          {r.population_check.third_party_covered_population} (summed across tools: one person may hold several).</p>
      </details>

      {snapshots.length > 0 && (
        <div className="card">
          <h2>Snapshots</h2>
          <table><thead><tr><th>Label</th><th>Created</th><th>Catalog</th></tr></thead>
            <tbody>{snapshots.map((s) => (
              <tr key={s.id}><td>{s.label}</td><td className="muted">{s.created_at.slice(0, 19).replace('T', ' ')}</td><td className="muted">{s.catalog_version || '—'}</td></tr>
            ))}</tbody></table>
        </div>
      )}
    </>
  )
}

// A stored narrative block: read view with a ✎ control that opens the three
// fields (today / what's new / value) for hand-editing. The AI output is a
// draft; the SA's reviewed wording is the record — saving re-tags the row
// Estimate (human-asserted), shown as an "edited" badge instead of "AI draft".
function NarrativeBlock({ n, named, eid, onSaved, onError }) {
  const [editing, setEditing] = useState(false)
  const [f, setF] = useState({ today: n.today, whats_new: n.whats_new, value: n.value })
  useEffect(() => setF({ today: n.today, whats_new: n.whats_new, value: n.value }), [n.id, n.today, n.whats_new, n.value])
  const aiDraft = n.source_tag === 'AISuggestedUnconfirmed'
  async function save() {
    try {
      const r = await api.patch(`/api/engagements/${eid}/narrative/${n.id}`, f)
      setEditing(false)
      onSaved(r)
    } catch (e) { onError(e.message) }
  }
  return (
    <div className="popcheck" style={{ marginTop: '.5rem' }}>
      <div className="flex-between">
        <span>{named && <><b>{n.persona}</b>{' '}</>}
          <span className={`badge ${aiDraft ? 'muted' : 'pos'}`}>{aiDraft ? 'AI draft' : 'edited'}</span></span>
        {!editing && n.id && (
          <button className="ghost sm" title="Edit this narrative by hand"
            onClick={() => setEditing(true)}>✎ Edit</button>
        )}
      </div>
      {!editing ? (
        <>
          {n.today && <p><b>Today.</b> {n.today}</p>}
          {n.whats_new && <p><b>What's new.</b> {n.whats_new}</p>}
          {n.value && <p><b>Value.</b> {n.value}</p>}
        </>
      ) : (
        <div style={{ marginTop: '.4rem' }}>
          <label>Today</label>
          <textarea rows={2} value={f.today} onChange={(e) => setF({ ...f, today: e.target.value })} />
          <label>What's new</label>
          <textarea rows={2} value={f.whats_new} onChange={(e) => setF({ ...f, whats_new: e.target.value })} />
          <label>Value</label>
          <textarea rows={2} value={f.value} onChange={(e) => setF({ ...f, value: e.target.value })} />
          <div className="toolbar" style={{ marginTop: '.4rem' }}>
            <button className="sm" onClick={save}>Save</button>
            <button className="ghost sm" onClick={() => { setEditing(false); setF({ today: n.today, whats_new: n.whats_new, value: n.value }) }}>Cancel</button>
          </div>
        </div>
      )}
    </div>
  )
}

// Every timed amount behind the ramp — the engine's own items, displayed as-is.
const KIND_WORD = {
  quick_win: 'duplicate tool retired at its renewal',
  tool_credit: 'tool retired at its renewal',
  microsoft_increase: 'Microsoft increase, from the first tool only the move retires',
  microsoft_reduction: 'Microsoft reduction, at the Microsoft renewal',
  unused_seats: 'unused licences dropped at the Microsoft renewal',
}
function RenewalItems({ h }) {
  if (!h || !(h.items || []).length) return null
  return (
    <details className="card more">
      <summary>Each amount and its renewal</summary>
      <p className="hint">Each counts from its renewal to the end of the {h.horizon_months}-month horizon.</p>
      <table>
        <thead><tr><th>Item</th><th>Starts</th><th className="num">Months</th>
          <th className="num">Per year</th><th className="num">Over the horizon</th></tr></thead>
        <tbody>
          {h.items.map((i) => (
            <tr key={i.item_key}>
              <td>{i.label}<div className="muted" style={{ fontSize: '.78rem' }}>{KIND_WORD[i.kind]}</div></td>
              <td>{i.date_missing
                ? <span title="No renewal date was given, so it is treated as month-to-month: it counts from today">
                    no date <span className="muted">— counted from today</span></span>
                : (i.timed_by || '—')}</td>
              <td className="num">{i.months_counted}</td>
              <td className={`num ${Number(i.annual_amount) > 0 ? 'pos' : ''}`}>{usd(i.annual_amount)}</td>
              <td className={`num ${Number(i.amount) > 0 ? 'pos' : ''}`}>{usd(i.amount)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <small className="src">Savings positive, added costs negative. No renewal date means month-to-month
        with no lock-in, so it counts from today — enter a date on the licence line, the agreement, or the
        tool to time it.</small>
    </details>
  )
}
