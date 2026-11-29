import React, { useEffect, useMemo, useState } from 'react'
import { api, money, useDataVersion, useInterpreted, useResult, usd } from '../api'
import { EngagementBasisEditor, effectiveBasis } from './basis.jsx'
import SkuCombobox from './SkuCombobox.jsx'

// The persona-guided walkthrough (docs/GUIDED_PLAN.md §4): one question per screen,
// over the same data as the detail steps. Every number shown comes from the
// backend (useInterpreted / useResult); this file formats, never calculates.
export const GUIDE_STEPS = [
  ['customer', 'Customer'],
  ['groups', 'Groups'],
  ['microsoft', 'Microsoft today'],
  ['outcomes', 'How you work today'],
  ['tools', 'Price your tools'],
  ['review', 'Group by group'],
  ['today', 'Today'],
  ['check', 'Check the data'],
]

// A list endpoint, refetched after every write (like useResult).
function useList(path) {
  const version = useDataVersion()
  const [rows, setRows] = useState(null)
  useEffect(() => {
    let live = true
    api.get(path).then((r) => { if (live) setRows(r) }).catch(() => {})
    return () => { live = false }
  }, [path, version])
  return rows
}

export default function Guided({ engagement, meta, step, sub, onGo, onUpdate, onDetail }) {
  const eid = engagement.id
  const base = `/api/engagements/${eid}`
  const interp = useInterpreted(eid)
  const { result } = useResult(eid)
  const personas = useList(`${base}/personas`) || []
  const outcomes = useList(`${base}/outcomes`) || []
  const tools = useList(`${base}/third-party`) || []
  const contracts = useList(`${base}/contracts`) || []
  // What the pricing step walks: each standalone tool, then each contract (its
  // lines are priced on the contract's screen).
  const priceables = [
    ...tools.filter((t) => !t.contract_id).map((t) => ({ kind: 'tool', tool: t })),
    ...contracts.map((c) => ({ kind: 'contract', contract: c })),
  ]
  const [err, setErr] = useState('')
  const areas = useMemo(() => areaList(outcomes), [outcomes])

  const i = Math.max(0, GUIDE_STEPS.findIndex(([k]) => k === step))
  const subCount = step === 'outcomes' ? areas.length : step === 'tools' ? priceables.length : step === 'review' ? personas.length : 0
  const subIdx = Math.min(Number(sub) || 0, Math.max(subCount - 1, 0))
  function next() {
    setErr('')
    if (subCount && subIdx < subCount - 1) return onGo(step, subIdx + 1)
    const n = GUIDE_STEPS[i + 1]
    if (n) onGo(n[0], 0)
  }
  function back() {
    setErr('')
    if (subCount && subIdx > 0) return onGo(step, subIdx - 1)
    const p = GUIDE_STEPS[i - 1]
    if (!p) return
    const pc = p[0] === 'outcomes' ? areas.length : p[0] === 'tools' ? priceables.length : p[0] === 'review' ? personas.length : 0
    onGo(p[0], Math.max(pc - 1, 0))
  }
  async function call(fn) {
    setErr('')
    try { return await fn() } catch (e) { setErr(e.message) }
  }

  const ctx = { eid, base, engagement, meta, interp, result, personas, outcomes, tools, contracts, priceables, areas, call, onUpdate, onGo, onDetail }
  return (
    <div className="guide">
      <div className="guide-main">
        <div className="guide-progress">
          {GUIDE_STEPS.map(([k, label], n) => (
            <button key={k} className={`guide-dot ${n === i ? 'on' : n < i ? 'done' : ''}`} title={label}
              onClick={() => onGo(k, 0)}><span>{label}</span></button>
          ))}
        </div>
        <div className="guide-card">
          {step === 'customer' && <CustomerQ {...ctx} />}
          {step === 'groups' && <GroupsQ {...ctx} />}
          {step === 'microsoft' && <MicrosoftQ {...ctx} />}
          {step === 'outcomes' && <OutcomeWalk {...ctx} area={areas[subIdx]} n={subIdx} of={areas.length} />}
          {step === 'tools' && priceables[subIdx]?.kind === 'contract'
            ? <PriceContract {...ctx} contract={priceables[subIdx].contract} n={subIdx} of={priceables.length} />
            : step === 'tools' && <PriceTool {...ctx} tool={priceables[subIdx]?.tool} n={subIdx} of={priceables.length} />}
          {step === 'review' && <GroupReview {...ctx} persona={personas[subIdx]} n={subIdx} of={personas.length} />}
          {step === 'today' && <TodayQ {...ctx} />}
          {step === 'check' && <CheckQ {...ctx} />}
          {err && <div className="err" style={{ marginTop: '1rem' }}>{err}</div>}
          <div className="guide-nav">
            {i > 0 || subIdx > 0 ? <button className="ghost" onClick={back}>‹ Back</button> : <span />}
            {i < GUIDE_STEPS.length - 1 && <button onClick={next}>Continue ›</button>}
          </div>
        </div>
      </div>
      <Rail interp={interp} personas={personas} />
    </div>
  )
}

// Areas in library order; outcomes with no area last, as "Other".
function areaList(outcomes) {
  const seen = new Map()
  for (const o of outcomes) {
    const a = o.area || 'Other'
    if (!seen.has(a)) seen.set(a, [])
    seen.get(a).push(o)
  }
  const list = [...seen.entries()].map(([name, items]) => ({ name, items }))
  return [...list.filter((a) => a.name !== 'Other'), ...list.filter((a) => a.name === 'Other')]
}

// The side rail: each group, its people and its cost per user per month today.
function Rail({ interp, personas }) {
  const s = interp.data?.summary
  return (
    <aside className="guide-rail">
      <div className="guide-rail-title">Your groups</div>
      {personas.length === 0 && <div className="muted">None yet.</div>}
      {personas.map((p) => (
        <div key={p.id} className={`guide-rail-row${p.parent_persona_id ? ' is-child' : ''}`}>
          <div>{p.parent_persona_id && <span className="child-mark" aria-hidden="true">└ </span>}<b>{p.name}</b>
            <div className="muted">{p.headcount.toLocaleString()} people</div></div>
          <div className="num">{interp.baseline[p.id] ? usd(interp.baseline[p.id].per_user_monthly) : '…'}
            <div className="muted">per user / mo</div></div>
        </div>
      ))}
      {s && personas.length > 0 && (
        <div className="guide-rail-row total">
          <div><b>Everyone</b><div className="muted">{s.groups_headcount.toLocaleString()} people</div></div>
          <div className="num">{usd(s.baseline_per_user_monthly)}<div className="muted">{money(s.baseline_total_annual, 'yr')}</div></div>
        </div>
      )}
    </aside>
  )
}

function Ask({ title, why, children }) {
  return (
    <>
      <h1 className="guide-q">{title}</h1>
      {why && <p className="guide-why">{why}</p>}
      {children}
    </>
  )
}

// A field that saves on Enter or blur, never per keystroke.
function Field({ value, onSave, type = 'text', placeholder, big, style }) {
  const [v, setV] = useState(value ?? '')
  useEffect(() => { setV(value ?? '') }, [value])
  const save = () => { if (String(v) !== String(value ?? '')) onSave(v) }
  return (
    <input className={big ? 'guide-big' : ''} type={type} value={v} placeholder={placeholder} style={style}
      onChange={(e) => setV(e.target.value)} onBlur={save}
      onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur() }} />
  )
}

const num = (v) => (v === '' || v == null ? null : Math.max(0, Math.round(Number(v)) || 0))

function CustomerQ({ engagement, meta, base, call, onUpdate }) {
  const patch = (body) => call(async () => onUpdate(await api.patch(base, body)))
  const [err, setErr] = useState('')
  return (
    <Ask title="Who is the customer?">
      <Field big value={engagement.customer_name} placeholder="Customer name"
        onSave={(v) => patch({ customer_name: v })} />
      <label className="guide-label">Workshop date</label>
      <Field type="date" value={engagement.workshop_date || ''} onSave={(v) => patch({ workshop_date: v || null })} />
      {/* How they buy: the segment (commercial, nonprofit, …) and the default term and
          payment every plan is priced at. Options come from the loaded price list;
          "Default (…)" keeps the install setting from Settings (stored as not set). */}
      <label className="guide-label">How do they buy Microsoft 365?</label>
      <EngagementBasisEditor engagement={engagement} meta={meta} onUpdate={onUpdate} onError={setErr} />
      {err && <div className="err">{err}</div>}
    </Ask>
  )
}

// What a group needs whatever plan it's on (the persona's required outcomes): a full
// mailbox, full cloud storage, desktop Office. The recommender keeps them, so a
// group that needs desktop apps is never moved to a plan without them. Taken from
// the engagement's outcome library by key; a new group starts with all ticked.
const NEED_KEYS = ['mailbox-full', 'cloud-storage-full', 'desktop-software']

function Needs({ needs, selected, onToggle }) {
  if (!needs.length) return null
  return (
    <div className="needs" role="group" aria-label="Needs">
      {needs.map((o) => (
        <label key={o.id} className="check needs-item">
          <input type="checkbox" checked={selected.includes(o.id)} onChange={() => onToggle(o.id)} /> {o.name}
        </label>
      ))}
    </div>
  )
}

function GroupsQ({ engagement, base, personas, outcomes, interp, call }) {
  const [split, setSplit] = useState(personas.length > 1)
  const [name, setName] = useState('')
  const [size, setSize] = useState('')
  const needs = NEED_KEYS.map((k) => outcomes.find((o) => o.seed_key === k)).filter(Boolean)
  const [newNeeds, setNewNeeds] = useState(null)
  const fresh = newNeeds ?? needs.map((o) => o.id)
  const toggleNew = (id) => setNewNeeds(fresh.includes(id) ? fresh.filter((x) => x !== id) : [...fresh, id])
  const toggleFor = (p, id) => {
    const cur = p.required_outcome_ids || []
    const next = cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id]
    call(() => api.patch(`${base}/personas/${p.id}`, { required_outcome_ids: next }))
  }
  const s = interp.data?.summary
  const supported = engagement.supported_headcount
  // A sub-group (carve-out) sits under its parent; the list comes in that order.
  const parentOf = (p) => (p.parent_persona_id ? personas.find((x) => x.id === p.parent_persona_id) : null)
  const [oneGroup, setOneGroup] = useState(false)
  const [everyoneSize, setEveryoneSize] = useState('')
  async function everyone(size) {
    if (!size) return
    await call(() => api.post(`${base}/personas`, { name: 'Everyone', headcount: size, required_outcome_ids: fresh }))
  }
  async function add() {
    if (!name.trim()) return
    await call(() => api.post(`${base}/personas`, { name: name.trim(), headcount: num(size) || 0, required_outcome_ids: fresh }))
    setName(''); setSize(''); setNewNeeds(null)
  }
  if (personas.length === 0 && !split) {
    return (
      <Ask title="Does everyone get the same Microsoft licensing?"
        why="A group is a set of people who get the same Microsoft licences. Everything after this is answered group by group.">
        <div className="guide-choices">
          <button className="guide-choice" onClick={() => { setOneGroup(true); if (supported && !everyoneSize) setEveryoneSize(String(supported)) }}>Yes — one group
            <small>Everyone gets the same licences</small></button>
          <button className="guide-choice" onClick={() => setSplit(true)}>No — some get different licences
            <small>Name each group and its size</small></button>
        </div>
        {oneGroup && (
          <div className="guide-row" style={{ marginTop: '1rem' }}>
            <span>How many people are in it?</span>
            <input type="number" min="1" value={everyoneSize} style={{ width: 140 }} autoFocus
              onChange={(e) => setEveryoneSize(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && everyone(num(everyoneSize))} />
            <button disabled={!num(everyoneSize)} onClick={() => everyone(num(everyoneSize))}>Create the group</button>
          </div>
        )}
        {oneGroup && needs.length > 0 && (
          <div style={{ marginTop: 8 }}><span className="muted">They need:</span>
            <Needs needs={needs} selected={fresh} onToggle={toggleNew} /></div>
        )}
      </Ask>
    )
  }
  return (
    <Ask title="Who gets different licensing?"
      why="Name each group, how many people are in it, and what they need whatever plan they're on. Untick one only if that group really doesn't need it.">
      {/* The groups entered so far, one line each: name, people, then a checkbox per
          need in its own column (headed by the outcome's name), then remove. */}
      {personas.length > 0 && (
        <div className="groups-grid" style={{ '--needs': needs.length }} role="table" aria-label="Groups">
          <div className="groups-head" role="row">
            <span role="columnheader">Group</span><span role="columnheader" className="num">People</span>
            {needs.map((o) => <span key={o.id} role="columnheader" className="need-col">{o.name}</span>)}
            <span />
          </div>
          {personas.map((p) => {
            const sel = p.required_outcome_ids || []
            return (
              <div key={p.id} className={`groups-row${parentOf(p) ? ' is-child' : ''}`} role="row">
                <div className="group-name">
                  {parentOf(p) && <span className="child-mark" aria-hidden="true">└</span>}
                  <div className="group-name-field">
                    <Field value={p.name} onSave={(v) => v.trim() && call(() => api.patch(`${base}/personas/${p.id}`, { name: v.trim() }))} />
                  </div>
                </div>
                <Field type="number" value={p.headcount}
                  onSave={(v) => call(() => api.patch(`${base}/personas/${p.id}`, { headcount: num(v) || 0 }))} />
                {needs.map((o) => (
                  <span key={o.id} className="need-col">
                    <input type="checkbox" aria-label={`${p.name} needs ${o.name}`} checked={sel.includes(o.id)}
                      disabled={!!parentOf(p)} title={parentOf(p) ? `Set on ${parentOf(p).name}` : undefined}
                      onChange={() => toggleFor(p, o.id)} /></span>
                ))}
                <button className="ghost sm" aria-label={`Remove ${p.name}`} title="Remove this group"
                  onClick={() => confirm(`Remove ${p.name}?`) && call(() => api.del(`${base}/personas/${p.id}`))}>✕</button>
              </div>
            )
          })}
        </div>
      )}
      {/* Adding a group is its own panel, so it reads as an action, not another row.
          UI3: visible labels; placeholders are examples. MO4: a number pad for size. */}
      <div className="group-add">
        <div className="group-add-title">Add a group</div>
        <div className="guide-row" style={{ alignItems: 'flex-end', margin: 0 }}>
          <div className="guide-field"><label htmlFor="new-group-name">Group name</label>
            <input id="new-group-name" value={name} placeholder="e.g. Frontline" onChange={(e) => setName(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && add()} /></div>
          <div className="guide-field"><label htmlFor="new-group-size">People</label>
            <input id="new-group-size" type="number" inputMode="numeric" value={size} placeholder="e.g. 300" style={{ width: 120 }}
              onChange={(e) => setSize(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && add()} /></div>
          <button className="ghost" onClick={add}>Add group</button>
        </div>
        {needs.length > 0 && <div className="muted group-add-needs">They need:</div>}
        <Needs needs={needs} selected={fresh} onToggle={toggleNew} />
      </div>
      {s && personas.length > 0 && (
        <p className="guide-count">These groups add up to <b>{s.groups_headcount.toLocaleString()}</b> people.</p>
      )}
    </Ask>
  )
}

function MicrosoftQ({ engagement, base, personas, interp, call }) {
  const lines = useList(`${base}/current-licenses`) || []
  // The same searchable picker as the detail view: a catalog pick sends the SKU and
  // the server sets the name and its list price; a typed name is saved as typed and
  // priced from the catalog when it can be.
  async function pick(p, line, sku, title) {
    const name = (title || '').trim()
    if (!sku && !name) return
    await call(async () => {
      const body = sku ? { catalog_sku_id: sku.id } : { sku_reference: name }
      const row = line
        ? await api.patch(`${base}/current-licenses/${line.id}`, body)
        : await api.post(`${base}/current-licenses`, {
          ...body, quantity_assigned: p.headcount, quantity_purchased: p.headcount, persona_ids: [p.id] })
      if (!sku) await api.post(`${base}/current-licenses/${row.id}/list-price`)
    })
  }
  const remove = (line) => call(() => api.del(`${base}/current-licenses/${line.id}`))
  // "Set seats to N": the group's size changed after the seats were entered. The
  // number comes from the finding; nothing changes without the click.
  const seatsFix = (line) => interp.findings.find((f) => f.code === 'seats_vs_headcount' && f.licence_id === line.id)
  return (
    <Ask title="What Microsoft licensing does each group have today?"
      why="Each group's main plan, plus any add-ons they all have. Prices are list; negotiated prices go in the detail view.">
      {personas.map((p) => {
        // A line applies to this group when it's tagged to it, or untagged (Org-wide:
        // every group). One shared with other groups is shown, never rewritten from
        // this row: changing it here would change every group on it.
        // A one-off line (D31) is no group's: it is listed once, below the groups.
        const applies = (l) => !interp.licence[l.id]?.one_off
          && ((l.persona_ids || []).length === 0 || l.persona_ids.includes(p.id))
        const mine = lines.filter(applies)
        const shared = mine.filter((l) => interp.licence[l.id]?.applies_to?.length > 1)
        const own = mine.filter((l) => !shared.includes(l))
        const others = (l) => personas.filter((x) => x.id !== p.id && interp.licence[l.id]?.applies_to?.includes(x.id)).map((x) => x.name)
        return (
          <div key={p.id} className="lic-group">
            {/* DB1: the group's Microsoft cost per user is the number that matters. */}
            <div className="lic-head">
              <div><div className="lic-name">{p.name}</div>
                <div className="muted">{p.headcount.toLocaleString()} people · every licence covers all of them</div></div>
              {interp.baseline[p.id] && (own.length > 0 || shared.length > 0) && (
                <div className="lic-total"><div className="lic-total-n">{usd(interp.baseline[p.id].microsoft_per_user_monthly)}</div>
                  <div className="muted">per user / mo</div></div>
              )}
            </div>
            {shared.map((l) => (
              <div key={l.id} className="lic-row">
                <div><span className="lic-tag">Shared</span> {l.sku_reference || 'A licence'}
                  <div className="muted lic-note">Also on {others(l).join(', ') || 'every group'}; change it in the detail view so they change together.</div></div>
                <div className="num muted">{interp.licence[l.id] ? money(interp.licence[l.id].effective_price_annual, 'mo') : ''}</div>
                <div />
              </div>
            ))}
            {own.map((l, n) => (
              <LicenceLine key={l.id} l={l} il={interp.licence[l.id]} first={n === 0 && shared.length === 0}
                base={base} call={call} remove={remove} seatsFix={seatsFix(l)} />
            ))}
            <AddLicence p={p} first={own.length === 0 && shared.length === 0} engagement={engagement} pick={pick} />
          </div>
        )
      })}
      <OneOffLicences lines={lines.filter((l) => interp.licence[l.id]?.one_off)} interp={interp}
        base={base} call={call} />
    </Ask>
  )
}

// One Microsoft licence on the guided step: what it is, what it costs per person,
// and a way to remove it. The plan is shown as text, not an open box; to change it,
// remove it and add the right one.
function LicenceLine({ l, il, first, base, call, remove, seatsFix }) {
  return (
    <>
      <div className="lic-row">
        <div><span className="lic-tag">{first ? 'Main plan' : 'Add-on'}</span> {l.sku_reference}</div>
        <div className="num">{!il ? '…' : il.price_known && Number(il.effective_price_annual) === 0
          ? <span title="The price list prices this plan at $0">Free<span className="muted"> on the price list</span></span>
          : <>{money(il.effective_price_annual, 'mo')}<span className="muted"> per person</span></>}</div>
        <button className="ghost sm lic-x" aria-label={`Remove ${l.sku_reference}`} title="Remove" onClick={() => remove(l)}>✕</button>
      </div>
      {seatsFix && (
        <div className="err lic-note">{l.sku_reference} is entered for {seatsFix.facts.assigned.toLocaleString()} people, not the
          whole group ({seatsFix.facts.headcount.toLocaleString()}).{' '}
          <button className="ghost sm" onClick={() => call(() => api.patch(`${base}/current-licenses/${l.id}`, {
            quantity_assigned: seatsFix.facts.headcount, quantity_purchased: seatsFix.facts.headcount }))}>
            Make it the whole group</button> If only some of them have it, they are a group of their own.</div>
      )}
      {/* D31: seats beyond the group's people. Until answered they are one-off:
          carried forward at the same cost, outside the comparison. */}
      {il?.seats_question === 'extra' && !l.seats_answer && (
        <div className="err lic-note">{l.sku_reference} has {l.quantity_assigned.toLocaleString()} seats
          for {il.people.toLocaleString()} people. Do they hold all of it, or are the other{' '}
          {il.one_off_seats.toLocaleString()} one-off licences (shared mailboxes, service accounts)?{' '}
          <button className="ghost sm" onClick={() => call(() => api.patch(`${base}/current-licenses/${l.id}`,
            { seats_answer: 'HeldByPersonas' }))}>They hold all of it</button>{' '}
          <button className="ghost sm" onClick={() => call(() => api.patch(`${base}/current-licenses/${l.id}`,
            { seats_answer: 'OneOff' }))}>The extra seats are one-off</button></div>
      )}
      {il?.seats_question === 'extra' && l.seats_answer === 'OneOff' && (
        <div className="muted lic-note">{il.one_off_seats.toLocaleString()} one-off seats, carried forward
          at {money(il.one_off_annual, 'yr')} outside the comparison.</div>
      )}
      {il && !il.price_known && (
        <div className="err lic-note">No price found for {l.sku_reference}, so it counts as $0. Load the price list in Settings, or enter the price in the detail view.</div>
      )}
    </>
  )
}

// One-off licences (TARGET_SCHEMA D31): held outside any group, carried forward at
// the same cost before and after, so they never change the comparison. An untagged
// line with fewer seats than the people is asked who holds it, and is one-off
// until answered.
function OneOffLicences({ lines, interp, base, call }) {
  if (!lines.length) return null
  const answer = (l, seats_answer) => call(() => api.patch(`${base}/current-licenses/${l.id}`, { seats_answer }))
  return (
    <div className="lic-group">
      <div className="lic-head"><div><div className="lic-name">Not part of any group</div>
        <div className="muted">One-off licences: carried forward at the same cost, so they don't change the comparison.</div></div></div>
      {lines.map((l) => {
        const il = interp.licence[l.id]
        return (
          <React.Fragment key={l.id}>
            <div className="lic-row">
              <div>{l.sku_reference || 'A licence'} <span className="muted">· {l.quantity_assigned.toLocaleString()} seats</span></div>
              <div className="num">{money(il.one_off_annual, 'yr')}</div>
              <div />
            </div>
            {il.seats_question === 'holders' && !l.seats_answer && (
              <div className="err lic-note">{l.sku_reference} isn't given to any group and has fewer seats than the
                {' '}{il.people.toLocaleString()} people, so we can't tell who holds it. Give it to the groups that do in the
                {' '}detail view, or:{' '}
                <button className="ghost sm" onClick={() => answer(l, 'HeldByPersonas')}>Everyone holds it</button>{' '}
                <button className="ghost sm" onClick={() => answer(l, 'OneOff')}>It's one-off</button></div>
            )}
          </React.Fragment>
        )
      })}
    </div>
  )
}

// "+ Add a licence": a button until it's wanted, then the searchable plan picker.
// A group with nothing yet gets the picker straight away, for its main plan.
function AddLicence({ p, first, engagement, pick }) {
  const [open, setOpen] = useState(false)
  const b = effectiveBasis(null, engagement)
  if (!first && !open) {
    return <button className="ghost sm lic-add" onClick={() => setOpen(true)}>+ Add a licence</button>
  }
  return (
    <div className="lic-adding">
      <label>{first ? 'Main plan' : 'Add-on or product'}</label>
      <div className="guide-row" style={{ margin: 0 }}>
        <SkuCombobox key={`add-${p.id}`} value="" style={{ minWidth: 320 }}
          placeholder={first ? 'e.g. Office 365 E3 or Business Premium' : 'e.g. E5 Security, Teams Phone, Visio'}
          segment={b.segment} term={b.term} billing={b.billing}
          onChange={(v) => { pick(p, null, null, v); setOpen(false) }}
          onSelectSku={(sku, title) => { pick(p, null, sku, title); setOpen(false) }} />
        {!first && <button className="ghost sm" onClick={() => setOpen(false)}>Cancel</button>}
      </div>
    </div>
  )
}

function OutcomeWalk({ base, area, n, of, tools, interp, personas, call }) {
  const coverage = useList(`${base}/coverage`) || []
  const stored = useList(`${base}/coverage-gap-answers`) || []
  if (!area) return <Ask title="No capabilities in this engagement's library yet." />
  const delivered = new Set((interp.data?.today || []).filter((t) => t.delivered_today).map((t) => `${t.persona_id}|${t.outcome_id}`))
  const toolRows = coverage.filter((c) => c.product_kind === 'ThirdParty' && c.ratified)
  async function addTool(o, name) {
    if (!name.trim()) return
    await call(async () => {
      const t = await api.post(`${base}/third-party`, { name: name.trim(), raw_cost: 0 })
      await api.post(`${base}/coverage`, { outcome_id: o.id, product_kind: 'ThirdParty', third_party_product_id: t.id, ratified: true })
    })
  }
  const groups = personas.filter((p) => p.headcount > 0)
  return (
    <Ask title={`Let's talk about ${area.name.toLowerCase()}.`}
      why={`For each capability: on the left, the groups whose Microsoft licensing already includes it. On the right, any other tool you pay for that delivers it today — or say there isn't one. Which groups hold which tool is checked group by group later. (${n + 1} of ${of})`}>
      {area.items.map((o) => {
        const mine = toolRows.filter((c) => c.outcome_id === o.id)
        const msIds = new Set((interp.data?.today || []).filter((t) => t.outcome_id === o.id && t.by_microsoft).map((t) => t.persona_id))
        const ms = groups.filter((p) => msIds.has(p.id)).map((p) => p.name)
        const notMs = groups.filter((p) => !msIds.has(p.id)).map((p) => p.name)
        const others = tools.filter((t) => !mine.some((c) => c.third_party_product_id === t.id))
        // "Nothing else": every group nothing delivers this to is confirmed as not
        // having it (coverage_gap_answers NotDeliveredToday), so a plan that adds it
        // counts it as gained. The group-by-group review corrects any group that does.
        const lacking = groups.filter((p) => !delivered.has(`${p.id}|${o.id}`))
        const confirmed = stored.filter((a) => a.outcome_id === o.id && a.answer === 'NotDeliveredToday'
          && lacking.some((p) => p.id === a.persona_id))
        const dont = lacking.length > 0 && confirmed.length === lacking.length
        return <OutcomeRow key={o.id} o={o} mine={mine} ms={ms} notMs={notMs} total={groups.length}
          lacking={lacking.map((p) => p.name)} others={others} tools={tools}
          dont={dont} canSayDont={lacking.length > 0 && mine.length === 0}
          onDont={() => call(async () => { for (const p of lacking) await api.put(`${base}/coverage-gap-answers`, { persona_id: p.id, outcome_id: o.id, answer: 'NotDeliveredToday' }) })}
          onUndo={() => call(async () => { for (const a of confirmed) await api.del(`${base}/coverage-gap-answers/${a.id}`) })}
          onAdd={(tid) => call(() => api.post(`${base}/coverage`, { outcome_id: o.id, product_kind: 'ThirdParty', third_party_product_id: tid, ratified: true }))}
          onRemove={(cid) => call(() => api.del(`${base}/coverage/${cid}`))}
          onNew={(name) => addTool(o, name)} />
      })}
    </Ask>
  )
}

const groupsWord = (k) => `${k} group${k === 1 ? '' : 's'}`

// One capability as two side-by-side answers: what the Microsoft licensing entered
// already includes (read-only, from the interpreter), and what else is paid for
// today. "Nothing else" confirms the groups nothing delivers it to don't have it.
function OutcomeRow({ o, mine, ms, notMs, total, lacking, others, tools, dont, canSayDont, onDont, onUndo, onAdd, onRemove, onNew }) {
  const toolName = (id) => tools.find((t) => t.id === id)?.name || 'A tool'
  const everyone = total > 0 && ms.length === total
  // A tool named means there is one: the "no tool" answer shows only with none.
  const noTool = dont && mine.length === 0
  const noneLabel = ms.length ? 'No other tool' : 'Not delivered today'
  return (
    <div className="guide-block">
      <div className="guide-block-title">{o.name}</div>
      {o.description && <div className="muted guide-desc">{o.description}</div>}
      <div className="deliver-cols">
        <section className="deliver-col" aria-label={`${o.name}: Microsoft licensing`}>
          <div className="deliver-head">Microsoft licensing <span className="muted">· derived</span></div>
          {ms.length === 0
            ? <div className="muted">Not included in the licensing entered for any group.</div>
            : <>
                <div className="deliver-status pos">✓ Included for {everyone ? `all ${groupsWord(total)}` : `${ms.length} of ${groupsWord(total)}`}</div>
                <ul className="deliver-list">{ms.map((g) => <li key={g}>{g}</li>)}</ul>
                {notMs.length > 0 && <div className="muted deliver-note">Not included for: {notMs.join(', ')}</div>}
              </>}
        </section>
        <section className="deliver-col" aria-label={`${o.name}: other tools`}>
          <div className="deliver-head">{ms.length ? 'Anything else you pay for?' : 'How do you deliver it today?'}</div>
          {everyone && mine.length === 0 && (
            <div className="muted deliver-note">Every group has it through Microsoft. Add a tool only if you also pay for one.</div>
          )}
          <div className="guide-chips">
            {mine.map((c) => (
              <span key={c.id} className="badge">{toolName(c.third_party_product_id)}
                <button className="chip-x" title="Not used for this" aria-label={`Remove ${toolName(c.third_party_product_id)}`} onClick={() => onRemove(c.id)}>✕</button></span>
            ))}
            {noTool
              ? <span className="badge">✓ {noneLabel}
                  <button className="chip-x" title="Undo" aria-label={`Undo ${noneLabel.toLowerCase()}`} onClick={onUndo}>↺</button></span>
              : <>
                  <ToolPicker others={others} onAdd={onAdd} onNew={onNew} />
                  {canSayDont && <button className="ghost sm" onClick={onDont}>{noneLabel}</button>}
                </>}
          </div>
          {noTool && ms.length > 0 && (
            <div className="muted deliver-note">Not delivered today for: {lacking.join(', ')}</div>
          )}
        </section>
      </div>
    </div>
  )
}

// Group by group (G10): what this group doesn't get today, from its Microsoft
// licences and the tools it holds, with a way to correct each one: a tool it does
// have, something not paid for separately, or confirm it doesn't have it.
function GroupReview({ base, persona, n, of, tools, areas, interp, call }) {
  const coverage = useList(`${base}/coverage`) || []
  const stored = useList(`${base}/coverage-gap-answers`) || []
  if (!persona) return <Ask title="No groups yet." why="Add the groups first." />
  const rows = (interp.data?.today || []).filter((t) => t.persona_id === persona.id)
  // Delivered by a licence or a tool; an answer ("not paid separately") is listed below.
  const got = new Set(rows.filter((t) => t.by_microsoft || t.by_tool).map((t) => t.outcome_id))
  const answer = Object.fromEntries(stored.filter((a) => a.persona_id === persona.id).map((a) => [a.outcome_id, a]))
  // In walk order: area by area, as the outcome walk asked them.
  const missing = areas.flatMap((x) => x.items).filter((o) => !got.has(o.id))
  const open = missing.filter((o) => !answer[o.id])
  const confirmedNo = missing.filter((o) => answer[o.id]?.answer === 'NotDeliveredToday')
  const delivered = (o) => coverage.filter((c) => c.product_kind === 'ThirdParty' && c.ratified && c.outcome_id === o.id)
    .map((c) => c.third_party_product_id)
  const put = (o, a) => call(() => api.put(`${base}/coverage-gap-answers`, { persona_id: persona.id, outcome_id: o.id, answer: a }))
  // A tool this group has for it: give the group the tool (when it's given to
  // named groups), and tick the capability on the tool (when it isn't yet).
  async function haveTool(o, tid) {
    const t = tools.find((x) => x.id === tid)
    await call(async () => {
      if (t.persona_ids.length && !t.persona_ids.includes(persona.id)) {
        await api.patch(`${base}/third-party/${tid}`, { persona_ids: [...t.persona_ids, persona.id] })
      }
      if (!delivered(o).includes(tid)) {
        await api.post(`${base}/coverage`, { outcome_id: o.id, product_kind: 'ThirdParty', third_party_product_id: tid, ratified: true })
      }
    })
  }
  async function newTool(o, name) {
    if (!name.trim()) return
    await call(async () => {
      const t = await api.post(`${base}/third-party`, { name: name.trim(), raw_cost: 0, persona_ids: [persona.id] })
      await api.post(`${base}/coverage`, { outcome_id: o.id, product_kind: 'ThirdParty', third_party_product_id: t.id, ratified: true })
    })
  }
  const label = (o) => <><b>{o.name}</b> <span className="muted">· {o.area || 'Other'}</span></>
  return (
    <Ask title={open.length ? `${persona.name}: what's missing?` : `${persona.name}: everything is accounted for.`}
      why={open.length
        ? `Group ${n + 1} of ${of} · ${persona.headcount.toLocaleString()} people. Their Microsoft licences and tools don't cover these. If they use a tool for one, add it; otherwise mark it not delivered. New tools are priced under "Price your tools".`
        : `Group ${n + 1} of ${of} · ${persona.headcount.toLocaleString()} people.`}>
      {open.map((o) => (
        <div key={o.id} className="guide-block">
          <div>{label(o)}</div>
          <div className="guide-chips">
            <ToolPicker others={tools} onAdd={(tid) => haveTool(o, tid)} onNew={(name) => newTool(o, name)} />
            <button className="ghost sm" title="They have it some way this analysis doesn't cost"
              onClick={() => put(o, 'CoveredOutsideInventory')}>Covered outside of this analysis</button>
            <button className="ghost sm" onClick={() => put(o, 'NotDeliveredToday')}>Not currently delivered</button>
          </div>
        </div>
      ))}
      {[['Not currently delivered', confirmedNo],
        ['Covered outside of this analysis', missing.filter((o) => answer[o.id]?.answer === 'CoveredOutsideInventory')]]
        .filter(([, list]) => list.length).map(([title, list]) => (
          <details key={title} className="check-notes"><summary>{title} ({list.length})</summary>
            {list.map((o) => (
              <div key={o.id} className="check-row"><div>{label(o)}</div>
                <button className="ghost sm" onClick={() => call(() => api.del(`${base}/coverage-gap-answers/${answer[o.id].id}`))}>↺ Undo</button></div>
            ))}
          </details>
        ))}
    </Ask>
  )
}

// One box to add a tool to a capability: the tools already named for other
// capabilities are in its dropdown (filtered as you type), and anything else typed
// is added as a new tool. Only the tools picked for this capability are shown above.
function ToolPicker({ others, onAdd, onNew }) {
  const [text, setText] = useState('')
  const [open, setOpen] = useState(false)
  const [sel, setSel] = useState(0)
  const q = text.trim().toLowerCase()
  const matches = others.filter((t) => !q || t.name.toLowerCase().includes(q))
  const exact = others.find((t) => t.name.trim().toLowerCase() === q)
  const options = [...matches.map((t) => ({ kind: 'tool', t })),
    ...(q && !exact ? [{ kind: 'new', name: text.trim() }] : [])]
  function choose(opt) {
    if (!opt) return
    if (opt.kind === 'tool') onAdd(opt.t.id)
    else onNew(opt.name)
    setText(''); setSel(0); setOpen(false)
  }
  return (
    <div className="combo" style={{ width: 260 }}>
      <input value={text} placeholder="+ Add a tool" style={{ width: '100%' }}
        onFocus={() => setOpen(true)} onBlur={() => setTimeout(() => setOpen(false), 150)}
        onChange={(e) => { setText(e.target.value); setSel(0); setOpen(true) }}
        onKeyDown={(e) => {
          if (e.key === 'ArrowDown') { e.preventDefault(); setSel((n) => Math.min(n + 1, options.length - 1)) }
          else if (e.key === 'ArrowUp') { e.preventDefault(); setSel((n) => Math.max(n - 1, 0)) }
          else if (e.key === 'Enter') { e.preventDefault(); choose(exact ? { kind: 'tool', t: exact } : options[sel]) }
          else if (e.key === 'Escape') setOpen(false)
        }} />
      {open && options.length > 0 && (
        <div className="combo-list">
          {options.map((opt, n) => (
            <div key={opt.kind === 'tool' ? opt.t.id : 'new'} className={`combo-item ${n === sel ? 'sel' : ''}`}
              onMouseDown={(e) => { e.preventDefault(); choose(opt) }} onMouseEnter={() => setSel(n)}>
              {opt.kind === 'tool'
                ? <><div className="combo-id">{opt.t.name}</div><div className="combo-name">already named</div></>
                : <><div className="combo-id">Add “{opt.name}”</div><div className="combo-name">as a new tool</div></>}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

function PriceTool({ base, tool, n, of, interp, personas, outcomes, call, onGo }) {
  if (!tool) {
    return (
      <Ask title="No tools named yet."
        why="Tools are collected while walking through how you work today. Go back and name any tool you pay for, or continue.">
        <button className="ghost" onClick={() => onGo('outcomes', 0)}>‹ How you work today</button>
      </Ask>
    )
  }
  const it = interp.tool[tool.id]
  const patch = (body) => call(() => api.patch(`${base}/third-party/${tool.id}`, body))
  const all = (tool.persona_ids || []).length === 0
  const toggle = (pid) => {
    const ids = new Set(tool.persona_ids || [])
    ids.has(pid) ? ids.delete(pid) : ids.add(pid)
    patch({ persona_ids: [...ids] })
  }
  // A managed tool's 24x7 MDR sits on its managed part (G14): count both lines.
  const share = interp.tool[`managed-share:${tool.id}`]
  const delivered = new Set([...(it?.delivered_outcome_ids || []), ...(share?.delivered_outcome_ids || [])])
  const uses = [...delivered].map((id) => outcomes.find((o) => o.id === id)?.name).filter(Boolean)
  // What can be broken down is the tool's own line; its managed part is already apart.
  const ownUses = (it?.delivered_outcome_ids || []).length
  const mdr = outcomes.find((o) => o.seed_key === 'managed-detection-response')
  const askMdr = tool.is_managed && mdr && !delivered.has(mdr.id)
  const missing = interp.findings.find((f) => f.code === 'tool_incomplete' && f.tool_id === tool.id)?.facts.missing
  return (
    <Ask title={`What do you pay for ${tool.name}?`} why={`Tool ${n + 1} of ${of}. Used for: ${uses.join(', ') || 'nothing yet'}.`}>
      <div className="guide-row">
        <Field big type="number" value={Number(tool.raw_cost) || ''} placeholder="Cost" style={{ width: 220 }}
          onSave={(v) => patch({ raw_cost: Number(v) || 0 })} />
        <select value={tool.cost_period} onChange={(e) => patch({ cost_period: e.target.value })}>
          <option value="Annual">per year</option>
          <option value="Monthly">per month</option>
        </select>
      </div>
      <label className="guide-label">Who has it?</label>
      <div className="guide-chips">
        <button className={all ? '' : 'ghost'} onClick={() => patch({ persona_ids: [] })}>All groups</button>
        {personas.map((p) => (
          <button key={p.id} className={!all && tool.persona_ids.includes(p.id) ? '' : 'ghost'}
            onClick={() => toggle(p.id)}>{p.name}</button>
        ))}
      </div>
      <label className="guide-label">How many seats does it cover?</label>
      <div className="guide-row">
        <Field type="number" value={tool.covered_count_override ?? ''} style={{ width: 160 }}
          placeholder={it ? String(it.people_held) : ''}
          onSave={(v) => patch({ covered_count_override: num(v) })} />
        <span className="muted">Blank = the people in those groups{it ? ` (${it.people_held.toLocaleString()})` : ''}.</span>
      </div>
      {it && it.extra_seats > 0 && <div className="src">That's {it.extra_seats.toLocaleString()} more seats than people in those groups. We'll ask about them if a move replaces {tool.name}.</div>}
      <div className="guide-row" style={{ marginTop: '1rem', gap: '1.5rem' }}>
        <div><label className="guide-label">When does it renew?</label>
          <Field type="date" value={tool.renewal_date || ''} onSave={(v) => patch({ renewal_date: v || null })} /></div>
        <label style={{ display: 'flex', alignItems: 'center', gap: '.4rem', marginTop: '1.4rem' }}>
          <input type="checkbox" style={{ width: 'auto' }} checked={tool.is_managed}
            onChange={(e) => patch({ is_managed: e.target.checked })} /> Bought as a managed service</label>
      </div>
      {askMdr && (
        <div className="guide-block" style={{ marginTop: '1rem' }}>
          <div className="guide-block-title">Does the provider watch and respond around the clock?</div>
          <div className="muted guide-desc">If {tool.name} includes {mdr.name}, tick it. Microsoft 365 can replace the
            software; only a managed security service replaces the people who watch and respond, so the managed part
            of the price stays until one is proposed.</div>
          <button className="ghost" onClick={() => call(() => api.post(`${base}/coverage`, {
            outcome_id: mdr.id, product_kind: 'ThirdParty', third_party_product_id: tool.id, ratified: true }))}>
            Yes, it includes {mdr.name}</button>
        </div>
      )}
      {it && <p className="muted">Counted: {money(it.effective_annual_cost, 'yr')} · {money(it.cost_per_person, 'mo')} per person
        {share && <> (the software share), plus {money(share.effective_annual_cost, 'yr')} for the managed part</>}</p>}
      {missing && <div className="src warn">Left out of the numbers until it has: {missing.join(', ')}.</div>}
      {ownUses > 1 && (
        <div className="guide-block" style={{ marginTop: '1rem' }}>
          <div className="guide-block-title">Can that be broken down?</div>
          <div className="muted guide-desc">{tool.name} does {ownUses} things. Microsoft may replace some of them and
            not others; a saving shows only for a part that has its own cost. Breaking it down keeps the total
            and lets you put a cost against each part.</div>
          <button className="ghost" onClick={() => call(() => api.post(`${base}/third-party/${tool.id}/break-down`))}>
            Break this down</button>
        </div>
      )}
    </Ask>
  )
}

function PriceContract({ base, contract, n, of, tools, interp, outcomes, call }) {
  const ic = (interp.data?.contracts || []).find((c) => c.id === contract.id)
  const lines = tools.filter((t) => t.contract_id === contract.id)
  const patch = (body) => call(() => api.patch(`${base}/contracts/${contract.id}`, body))
  const uses = (t) => (interp.tool[t.id]?.delivered_outcome_ids || []).map((id) => outcomes.find((o) => o.id === id)?.name).filter(Boolean).join(', ')
  return (
    <Ask title={`What do you pay for ${contract.name}, and for each part?`}
      why={`Contract ${n + 1} of ${of}. Put a cost against each part you can; whatever is left stays until everything it does is replaced.`}>
      <div className="guide-row">
        <Field big type="number" value={Number(contract.total_cost) || ''} placeholder="Total" style={{ width: 220 }}
          onSave={(v) => patch({ total_cost: Number(v) || 0 })} />
        <select value={contract.cost_period} onChange={(e) => patch({ cost_period: e.target.value })}>
          <option value="Annual">per year</option>
          <option value="Monthly">per month</option>
        </select>
        <span className="muted">in total</span>
      </div>
      <label className="guide-label">When does it renew?</label>
      <Field type="date" value={contract.renewal_date || ''} onSave={(v) => patch({ renewal_date: v || null })} />
      <table className="guide-table" style={{ marginTop: '1rem' }}>
        <thead><tr><th>Part</th><th>Does</th><th className="num">Cost ({contract.cost_period === 'Monthly' ? 'per month' : 'per year'})</th></tr></thead>
        <tbody>
          {lines.map((t) => (
            <tr key={t.id}>
              <td><Field value={t.name} onSave={(v) => v.trim() && call(() => api.patch(`${base}/third-party/${t.id}`, { name: v.trim() }))} /></td>
              <td className="muted">{uses(t)}</td>
              <td className="num"><Field type="number" value={Number(t.raw_cost) || ''} placeholder="0" style={{ width: 130 }}
                onSave={(v) => call(() => api.patch(`${base}/third-party/${t.id}`, { raw_cost: Number(v) || 0, cost_period: contract.cost_period }))} /></td>
            </tr>
          ))}
        </tbody>
        {ic && <tfoot><tr><td>Not broken down</td><td className="muted">everything above</td>
          <td className="num">{money(ic.remainder_annual, 'yr')}</td></tr></tfoot>}
      </table>
      {interp.findings.filter((f) => f.code === 'contract_lines_exceed' && f.facts.name === contract.name).map((f, k) => (
        <div key={k} className="src warn">The parts add up to more than the contract's total. Check the amounts.</div>
      ))}
    </Ask>
  )
}

// What each group's new plan adds that nothing delivers today (asked after the
// recommendation, GUIDED_PLAN G10): the only time the answer changes a number,
// because a capability counts as gained once it's confirmed missing today. One
// block per group; one click confirms them all; an exception is one link.
function TodayQ({ personas, interp }) {
  const s = interp.data?.summary
  return (
    <Ask title="Here's what each person costs you today."
      why="Each group's share of its Microsoft licences and of every tool it has, per person per month.">
      <table className="guide-table">
        <thead><tr><th>Group</th><th className="num">People</th><th className="num">Microsoft</th>
          <th className="num">Other tools</th><th className="num">Per user / mo</th></tr></thead>
        <tbody>
          {personas.map((p) => {
            const b = interp.baseline[p.id]
            return (
              <tr key={p.id}><td>{p.name}</td><td className="num">{p.headcount.toLocaleString()}</td>
                <td className="num">{b ? usd(b.microsoft_per_user_monthly) : '…'}</td>
                <td className="num">{b ? usd(b.tools_per_user_monthly) : '…'}</td>
                <td className="num"><b>{b ? usd(b.per_user_monthly) : '…'}</b></td></tr>
            )
          })}
        </tbody>
        {s && <tfoot><tr><td>Everyone</td><td className="num">{s.groups_headcount.toLocaleString()}</td>
          <td className="num">{money(s.baseline_microsoft_annual, 'yr')}</td><td className="num">{money(s.baseline_tools_annual, 'yr')}</td>
          <td className="num"><b>{usd(s.baseline_per_user_monthly)}</b></td></tr></tfoot>}
      </table>
      {s && Number(s.standing_annual) > 0 && (
        <p className="muted">Plus {money(s.standing_annual, 'yr')} for tool seats held by people outside these groups.</p>
      )}
    </Ask>
  )
}


// The last step: does the data line up, and is everything collected? Review's
// checks for the data steps (groups, licences, tools), each with a button back to
// the step that fixes it. Recommendations live in the detail view, not here.
// The guided flow collects what only the customer can tell us (G21). A check
// about reading the data — what a licence includes, what's set aside — is for
// the SA team on the detail view's Review, not a question for the customer.
const SA_ONLY = new Set(['license_unread', 'license_out_of_scope', 'capability_changes_unknown'])
// Where each check is fixed: the step, and for a tool the screen that prices it.
const GROUP_CHECKS = new Set(['no_groups', 'headcount_mismatch', 'headcount_vs_employees'])
function fixTarget(c, priceables, tools) {
  if (GROUP_CHECKS.has(c.code)) return ['groups', 0]
  if (c.step === 'groups') return ['microsoft', 0]
  const id = c.tool_id || ''
  const tool = tools.find((t) => t.id === id)
  const contractId = c.contract_id || (id.startsWith('contract-rest:') ? id.slice('contract-rest:'.length) : tool?.contract_id)
  const n = priceables.findIndex((p) => (contractId ? p.kind === 'contract' && p.contract.id === contractId
    : p.kind === 'tool' && p.tool.id === id))
  return ['tools', Math.max(n, 0)]
}
function CheckQ({ base, interp, personas, tools, priceables, onGo, onDetail }) {
  const review = useList(`${base}/review`)
  const all = (review?.checks || []).filter((c) => c.step === 'groups' || c.step === 'tools')
  const checks = all.filter((c) => !SA_ONLY.has(c.code))
  const forSa = all.length - checks.length
  const fixes = checks.filter((c) => c.severity !== 'info')
  const notes = checks.filter((c) => c.severity === 'info')
  const s = interp.data?.summary
  return (
    <Ask title={fixes.length ? 'A few things to sort out before the recommendation.' : 'Everything we need is collected.'}
      why="This checks that the groups, licences and tools line up. Fix what's listed, then go on to the recommendation.">
      {s && (
        <div className="guide-stats">
          <div><div className="muted">Groups</div><div className="guide-stat">{personas.length}</div></div>
          <div><div className="muted">People</div><div className="guide-stat">{s.groups_headcount.toLocaleString()}</div></div>
          <div><div className="muted">Tools</div><div className="guide-stat">{tools.filter((t) => !t.contract_id).length}</div></div>
          <div><div className="muted">Today, per year</div><div className="guide-stat">{usd(s.baseline_total_annual)}</div></div>
        </div>
      )}
      {fixes.map((c, n) => (
        <div key={n} className="check-row">
          <div className="err" style={{ margin: 0 }}>{c.message}</div>
          <button className="ghost sm" onClick={() => onGo(...fixTarget(c, priceables, tools))}>Fix ›</button>
        </div>
      ))}
      {notes.length > 0 && (
        <details className="check-notes"><summary>{notes.length} note{notes.length === 1 ? '' : 's'} (not blocking)</summary>
          {notes.map((c, n) => <div key={n} className="muted check-note">{c.message}</div>)}
        </details>
      )}
      {forSa > 0 && <p className="muted">{forSa} more check{forSa === 1 ? ' is' : 's are'} for the SA team, not the
        customer (for example what a licence includes). They're on the detail view's Review.</p>}
      <div className="guide-chips" style={{ marginTop: 24 }}>
        <button className={fixes.length ? 'ghost' : ''} onClick={() => onDetail('future')}>Continue to recommendations ›</button>
      </div>
    </Ask>
  )
}
