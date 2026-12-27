import React from 'react'

// The readout's sections, drawn from `result.views.readout` — the same words and
// figures the customer PDF prints (backend/app/services/readout_content.py, which
// describes the shapes). Nothing here writes a heading, formats a number or adds
// anything up; it only chooses how the content looks on screen.

const tone = (c) => c.tone || ''

function Figure({ c }) {
  const text = <span className={tone(c)}>{c.text}</span>
  return c.strong ? <b>{text}</b> : text
}

function Row({ r }) {
  return (
    <tr className={r.kind ? `ro-${r.kind}` : ''}>
      {r.cells.map((c, i) => (
        <td key={i} className={`${c.num ? 'num' : ''} ${c.muted ? 'muted' : ''}`}>
          <Figure c={c} />
          {c.note && <span className="muted ro-aside"> {c.note}</span>}
          {c.sub && <div className="muted ro-aside">{c.sub}</div>}
        </td>
      ))}
    </tr>
  )
}

const Head = ({ t }) => (
  <thead><tr>{t.columns.map((c, i) => <th key={i} className={c.num ? 'num' : ''}>{c.label}</th>)}</tr></thead>
)
const Body = ({ t }) => <tbody>{t.rows.map((r, i) => <Row key={i} r={r} />)}</tbody>

export function ContentTable({ t, className = '' }) {
  if (!t) return null
  return (
    <table className={`ro-table ${className}`}>
      {t.columns.length > 0 && <Head t={t} />}
      <Body t={t} />
    </table>
  )
}

function Heading({ c, children }) {
  return (
    <>
      <div className="flex-between">
        <div>
          <div className="ro-eyebrow">{c.eyebrow}</div>
          <h2>{c.title}</h2>
        </div>
        {children}
      </div>
      {c.lede && <p className="hint">{c.lede}</p>}
    </>
  )
}

const Note = ({ text }) => (text ? <p className="muted ro-note">{text}</p> : null)

export function BottomLine({ c, children }) {
  return (
    <>
      <Heading c={c}>{children}</Heading>
      <div className={`headline headline-xl ${c.saves ? 'pos' : ''}`}>{c.figure}
        <span className="ro-per"> {c.per}</span></div>
      {c.sentence && <p className="ro-sentence">{c.sentence}</p>}
      <p className="muted ro-note">{c.horizon}</p>
      <ContentTable t={c.waterfall} className="ro-waterfall" />
      <Note text={c.note} />
      {c.groups && <><h3>{c.groups.title}</h3><ContentTable t={c.groups} /></>}
      <Ramp r={c.ramp} />
    </>
  )
}

// A bar per year from one shared zero line; the positions are the backend's.
function Ramp({ r }) {
  if (!r) return null
  return (
    <>
      <h3>{r.title}</h3>
      <div className="ramp">
        {r.rows.map((x) => (
          <div key={x.label} className={`ramp-row ${x.full ? 'ro-ramp-full' : ''}`}>
            <div className="ramp-label">{x.label}</div>
            <div className="ramp-track">
              {r.zero !== null && <div className="ramp-zero" style={{ left: `${r.zero}%` }} />}
              <div className={`ramp-bar ${x.tone}`} style={{ left: `${x.left}%`, width: `${x.width}%` }} />
            </div>
            <div className="ramp-value">
              <Figure c={x.amount} />
              {x.to_date && <div className="muted ro-aside">{x.to_date}</div>}
            </div>
          </div>
        ))}
      </div>
    </>
  )
}

// The three pillars (GUIDED_PLAN G28): the PDF's own picture, in the app's colours.
export function Outcomes({ c }) {
  if (!c) return null
  const p = c.picture
  return (
    <div className="card ro">
      <Heading c={c} />
      <div className="ro-flow-scroll">
        <div className="ro-flow">
          <div className="ro-flow-heads muted">{c.heads.map((h) => <span key={h}>{h}</span>)}</div>
          <svg viewBox={`-1 -1 ${p.width + 2} ${p.height + 2}`} role="img" aria-label={c.alt}>
            {p.lines.map((l, i) => (
              <path key={i} d={l.d} className={l.moves ? 'moves' : 'stays'} strokeWidth={l.width} strokeOpacity={l.opacity} />
            ))}
            {p.dots.map((d, i) => <circle key={i} cx={d.x} cy={d.y} r="4" />)}
            {p.pills.map((x) => (
              <g key={x.y} className="pill">
                <rect x={x.x} y={x.y} width={x.w} height={x.h} rx={x.h / 2} />
                <text x={x.x + 9} y={x.y + 13.5} fontSize="8.5" fontWeight="600">{x.label}</text>
              </g>
            ))}
            {p.boxes.map((x) => (
              <g key={`${x.x}:${x.y}`} className={`box ${x.kind}`}>
                <rect x={x.x} y={x.y} width={x.w} height={x.h} rx="4" />
                <text x={x.x + 8} y={x.y + 13} fontSize="9.5" fontWeight="600">{x.label}</text>
                <text x={x.x + 8} y={x.y + 25} fontSize="8.5">{x.sub}</text>
              </g>
            ))}
          </svg>
        </div>
      </div>
      <Note text={c.note} />
    </div>
  )
}

// The tool inventory, what each person costs today, where seats and people differ.
export function TableSection({ c }) {
  if (!c) return null
  return <div className="card ro"><Heading c={c} /><ContentTable t={c.table} /><Note text={c.note} /></div>
}

function Chips({ label, found, cls }) {
  if (!found.length) return null
  return (
    <>
      <div className="ro-eyebrow ro-chips-label">{label}</div>
      <div className="pill-list">
        {found.map((o) => <span key={o.name} className={`badge ${cls}`} title={o.description}>{o.name}</span>)}
      </div>
    </>
  )
}

const Ledger = ({ t }) => <><h3>{t.title}</h3><ContentTable t={t} className="ro-ledger" /></>

// One group, read top to bottom as its PDF page is. `action` is the number trace;
// `children` the narrative with its editor.
export function Group({ g, action, children }) {
  return (
    <div className="card ro">
      <Heading c={g}>{action}</Heading>
      <p className="hint">{g.meta}</p>
      {children}
      <Ledger t={g.today} />
      <h3>{g.recommendation}</h3>
      <ContentTable t={g.moves} />
      <Ledger t={g.after} />
      <div className="popcheck">
        <span className="ro-change"><Figure c={g.change} /></span>{' '}
        <span className="muted">{g.change_per}<Figure c={g.change_annual} />{g.change_annual_per}</span>
      </div>
      <Chips label={g.gains_label} found={g.gains} cls="pos" />
      <Chips label={g.gives_up_label} found={g.gives_up} cls="warn" />
    </div>
  )
}

export function Services({ c }) {
  if (!c) return null
  return (
    <div className="card ro">
      <Heading c={c} />
      <table className="ro-table"><Head t={c.table} /><Body t={c.table} />
        <tfoot><Row r={c.total} /></tfoot></table>
      <Note text={c.note} />
    </div>
  )
}

export function Mdr({ c }) {
  if (!c) return null
  return (
    <div className="card ro">
      <Heading c={c} />
      <table className="ro-table"><Head t={c.today} /><Body t={c.today} /><Head t={c.after} /><Body t={c.after} />
        <tfoot><Row r={c.total} /></tfoot></table>
    </div>
  )
}

export function Assumptions({ c }) {
  return (
    <div className="card ro">
      <Heading c={c} />
      {c.licences && <><h3>{c.licences.title}</h3><ContentTable t={c.licences} /></>}
      <ul className="ro-list">{c.notes.map((n) => <li key={n.label}><b>{n.label}</b> {n.text}</li>)}</ul>
      {c.unused && <><h3>{c.unused.title}</h3><ContentTable t={c.unused} /></>}
      <details className="more">
        <summary>{c.method_title}</summary>
        {c.method.map((m) => <p key={m.title} className="ro-prose"><b>{m.title}.</b> {m.body}</p>)}
      </details>
    </div>
  )
}

export function NextSteps({ c }) {
  if (!c) return null
  return (
    <div className="card ro">
      <Heading c={c} />
      <ol className="ro-list">
        {c.steps.map((runs, i) => (
          <li key={i}>{runs.map((r, k) => (r.bold ? <b key={k}>{r.text}</b> : <span key={k}>{r.text}</span>))}</li>
        ))}
      </ol>
      <Note text={c.note} />
    </div>
  )
}
