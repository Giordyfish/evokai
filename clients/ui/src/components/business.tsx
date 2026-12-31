/** Document with lines and totals, customer, product, order, shipment, due dates. Totals come from the service. */
import { useId, useState } from 'preact/hooks'

import type { Drawings } from './index'
import { day } from './format'
import { Chips } from './fields'
import { Actions, Avatar, Badge, Card, Closed, Facts, fill, Ic, Photo, said, useAnswer, useChoice, useHost, useKit, useMore, type Action, type Fact, type Status } from './kit'
import { StepList, type Step } from './steps'

interface Line {
  description: string
  detail?: string
  quantity?: number
  unit?: string
  unit_price: number
  discount_percent?: number
  tax_percent?: number
  amount: number
}

interface Doc {
  title: string
  subtitle?: string
  currency: string
  lines: Line[]
  subtotal: number
  discount_percent?: number
  discount?: number
  shipping?: number
  tax_name?: string
  taxes?: Array<{ percent: number; base: number; amount: number }>
  total: number
  notes?: string
}

function Document({ p }: { p: Doc }) {
  const { w, f } = useKit()
  const { shown, more } = useMore(p.lines, 6)
  const money = (v: number) => f.num(v, p.currency, true)
  const taxes = p.taxes ?? []
  const plain = !p.discount && !p.shipping && !taxes.length
  return (
    <Card title={p.title} sub={p.subtitle}>
      <table class="c-table">
        <caption class="c-sr">{p.title}</caption>
        <thead>
          <tr>
            <th scope="col">{w.article}</th>
            <th scope="col" class="r">
              {w.amount}
            </th>
          </tr>
        </thead>
        <tbody>
          {shown.map((x, i) => (
            <tr key={i}>
              <td>
                {x.description}
                {x.detail ? <span class="c-s">{x.detail}</span> : null}
                <span class="c-s c-num">
                  {f.num(x.quantity ?? 1, x.unit)} × {money(x.unit_price)}
                  {x.discount_percent ? `, ${f.signed(-x.discount_percent, '%')}` : ''}
                </span>
              </td>
              <td class="r c-num">{money(x.amount)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {more}
      <dl class="c-tot c-num">
        {plain ? null : [<dt key="a">{w.subtotal}</dt>, <dd key="b">{money(p.subtotal)}</dd>]}
        {p.discount ? [<dt key="c">{fill(w.discount, { percent: p.discount_percent ? f.num(p.discount_percent, '%') : '' }).trim()}</dt>, <dd key="d">{f.signed(-p.discount, p.currency)}</dd>] : null}
        {p.shipping !== undefined ? [<dt key="e">{w.shipping}</dt>, <dd key="f">{money(p.shipping)}</dd>] : null}
        {taxes.map((t, i) => [
          <dt key={`t${i}`}>
            {p.tax_name ?? w.tax} {f.num(t.percent, '%')}
          </dt>,
          <dd key={`u${i}`}>{money(t.amount)}</dd>,
        ])}
        <dt class="sum">{w.total}</dt>
        <dd class="sum">{money(p.total)}</dd>
      </dl>
      {p.notes ? <p class="c-s">{p.notes}</p> : null}
    </Card>
  )
}

function Customer({ p }: { p: { name: string; subtitle?: string; fields?: Fact[]; last_order?: string; status?: Status; actions?: Action[] } }) {
  const { w } = useKit()
  return (
    <Card title={p.name} sub={p.subtitle} lead={<Avatar name={p.name} />} aside={p.last_order ? null : <Badge s={p.status} />}>
      <Facts items={p.fields} />
      {p.last_order ? (
        <>
          <hr />
          <div class="c-row">
            <span class="c-g">
              {w.lastOrder} <b class="c-num">{p.last_order}</b>
            </span>
            <Badge s={p.status} />
          </div>
        </>
      ) : null}
      <Actions items={p.actions} />
    </Card>
  )
}

function Product({ p }: { p: { name: string; detail?: string; image?: string; price?: number; currency?: string; variants?: { label: string; options: string[] }; quantity?: { value?: number; max?: number }; submit?: string } }) {
  const { w, f } = useKit()
  const a = useAnswer()
  const id = useId()
  const most = p.quantity?.max ?? 1_000_000
  const [v, setV] = useState(p.variants?.options[0] ?? '')
  const [n, setN] = useState(p.quantity?.value ?? 1)
  if (p.submit && a.done) return <Closed title={p.name} sent={a.sent} />
  const put = (x: number) => setN(Math.max(1, Math.min(most, Math.round(x) || 1)))
  const send = () => void a.send([said(p.submit as string, p.quantity ? `${f.num(n)} × ${p.name}` : p.name), ...(p.variants ? [said(p.variants.label, v)] : [])].join('\n'))
  return (
    <Card label={p.name}>
      {p.image ? (
        <span class="c-shot wide">
          <Photo src={p.image} alt={p.name} />
        </span>
      ) : null}
      <div class="c-row top">
        <div class="c-g">
          <p class="c-t">{p.name}</p>
          {p.detail ? <p class="c-s">{p.detail}</p> : null}
        </div>
        {p.price !== undefined ? <span class="c-t c-num">{f.num(p.price, p.currency, true)}</span> : null}
      </div>
      {p.variants ? <Chips label={p.variants.label} name={`${id}v`} value={v} onValue={setV} items={p.variants.options.map((x) => ({ label: x, value: x }))} /> : null}
      {p.quantity || p.submit ? (
        <div class="c-row wrap">
          {p.quantity ? (
            <span class="c-qty" role="group" aria-label={w.quantity}>
              <button type="button" class="c-ib" aria-label={w.fewer} disabled={n <= 1} onClick={() => put(n - 1)}>
                <Ic d="minus" />
              </button>
              <input class="c-num" inputMode="numeric" aria-label={w.quantity} value={n} onChange={(e) => put(Number(e.currentTarget.value.replace(/\D/g, '')))} />
              <button type="button" class="c-ib" aria-label={w.more} disabled={n >= most} onClick={() => put(n + 1)}>
                <Ic d="plus" />
              </button>
            </span>
          ) : null}
          <span class="c-g c-s" aria-live="polite">
            {p.quantity?.max !== undefined && n >= most ? fill(w.inStock, { n: f.num(most) }) : ''}
          </span>
          {p.submit ? (
            <button type="button" class="c-btn primary" disabled={a.busy} onClick={send}>
              {p.submit}
            </button>
          ) : null}
        </div>
      ) : null}
    </Card>
  )
}

function Order({ p }: { p: { number: string; subtitle?: string; status?: Status; summary?: string; total?: number; currency?: string; images?: string[]; fields?: Fact[]; actions?: Action[] } }) {
  const { f } = useKit()
  return (
    <Card title={p.number} sub={p.subtitle} aside={<Badge s={p.status} />}>
      {p.summary || p.total !== undefined || p.images?.length ? (
        <div class="c-row">
          {p.images?.length ? (
            <span class="c-stack">
              {p.images.map((x, i) => (
                <span key={i} class="c-pic">
                  <Photo src={x} alt="" />
                </span>
              ))}
            </span>
          ) : null}
          <span class="c-s c-g">{p.summary}</span>
          {p.total !== undefined ? <span class="c-t c-num">{f.num(p.total, p.currency, true)}</span> : null}
        </div>
      ) : null}
      {p.fields?.length ? <hr /> : null}
      <Facts items={p.fields} />
      <Actions items={p.actions} />
    </Card>
  )
}

function Shipment({ p }: { p: { title: string; subtitle?: string; status?: Status; steps: Step[]; arrival?: string; actions?: Action[] } }) {
  const { w } = useKit()
  const n = p.steps.length
  // Up to four steps fit side by side, with their notes, in the narrow panel; more go one under the other.
  const across = n <= 4 && !p.steps.some((x) => (x.note?.length ?? 0) > 24)
  return (
    <Card title={p.title} sub={p.subtitle} aside={<Badge s={p.status} icon={p.status?.tone === 'progress' ? 'truck' : undefined} />}>
      {across ? (
        <ol class="c-ship" style={{ '--n': n }}>
          {p.steps.map((x, i) => {
            const state = x.state ?? 'todo'
            return (
              <li key={i} data-s={state} {...(state === 'current' ? { 'aria-current': 'step' } : {})}>
                <i>
                  <Ic d={state === 'done' ? 'check' : state === 'current' ? 'truck' : i === n - 1 ? 'home' : 'box'} size={15} />
                </i>
                {x.label}
                <span class="c-sr"> ({w.stepStates[state]})</span>
                {x.note ? <span class="c-s">{x.note}</span> : null}
              </li>
            )
          })}
        </ol>
      ) : (
        <StepList steps={p.steps} />
      )}
      {p.arrival ? (
        <>
          <hr />
          <div class="c-row">
            <Ic d="clock" size={18} />
            <p class="c-g">{p.arrival}</p>
          </div>
        </>
      ) : null}
      <Actions items={p.actions} />
    </Card>
  )
}

interface Due {
  date: string
  title: string
  detail?: string
  amount: number
  action?: string
}

function DueDates({ p }: { p: { title?: string; currency: string; groups: Array<{ when: 'overdue' | 'week' | 'later'; total: number; items: Due[] }> } }) {
  const { w, f } = useKit()
  const h = useHost()
  const choice = useChoice()
  const money = (v: number) => f.num(v, p.currency, true)
  return (
    <Card title={p.title}>
      <div class="c-due">
        {p.groups.map((g) => (
          <section key={g.when} class={g.when === 'overdue' ? 'late' : ''}>
            <p class="c-dueh">
              <span>
                {g.when === 'overdue' ? <Ic d="warn" size={14} /> : null}
                {w.due[g.when]}
              </span>
              <span class="c-num">{money(g.total)}</span>
            </p>
            <ul>
              {g.items.map((x, i) => {
                const d = day(x.date)
                return (
                  <li key={i} class="c-row">
                    <span class="c-when" title={f.long(x.date)}>
                      <b class="c-num">{d?.getDate()}</b>
                      {d ? f.monthShort(d) : x.date}
                    </span>
                    <span class="c-g">
                      <span class="c-t">{x.title}</span>
                      <span class="c-s c-num">{x.detail ? `${x.detail}, ${money(x.amount)}` : money(x.amount)}</span>
                    </span>
                    {x.action ? (
                      <button type="button" class="c-btn" {...choice} aria-label={`${x.action}: ${x.title}`} onClick={() => void h.send(said(x.action as string, [x.title, x.detail, f.short(x.date), money(x.amount)].filter(Boolean).join(', ')))}>
                        {x.action}
                      </button>
                    ) : null}
                  </li>
                )
              })}
            </ul>
          </section>
        ))}
      </div>
    </Card>
  )
}

export default { document: Document, customer: Customer, product: Product, order: Order, shipment: Shipment, due_dates: DueDates } satisfies Drawings
