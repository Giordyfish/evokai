/** Figures with their change, key figures, a goal, small trends, a traffic light. */
import type { VNode } from 'preact'

import type { Drawings } from './index'
import { Actions, Card, fill, Ic, pct, useKit, useMore, type Action, type Pic } from './kit'

interface Figure {
  label: string
  value: number
  unit?: string
  previous?: number
  change?: number
  change_unit?: string
  better?: 'up' | 'down'
  note?: string
}

/** A change with its sign, and an icon that says whether it is good news: never the colour alone. */
export function Change({ v, unit, better = 'up' }: { v: number | null | undefined; unit?: string | undefined; better?: 'up' | 'down' | undefined }): VNode | null {
  const { w, f } = useKit()
  if (v === null || v === undefined) return null
  if (v === 0) return <span class="c-chg">{f.signed(0, unit)}</span>
  const good = v > 0 === (better === 'up')
  return (
    <span class={`c-chg ${good ? 'ok' : 'bad'}`}>
      <Ic d={good ? 'check' : 'warn'} size={12} />
      {f.signed(v, unit)}
      <span class="c-sr"> ({good ? w.better : w.worse})</span>
    </span>
  )
}

function Value({ x, small }: { x: Figure; small?: boolean }) {
  const { f } = useKit()
  return (
    <>
      <span class={`c-big c-num${small ? ' small' : ''}`} style={{ '--n': f.num(x.value, x.unit).length }}>{f.num(x.value, x.unit)}</span>
      {x.change !== undefined || x.note || x.previous !== undefined ? (
        <span class="c-s c-num">
          <Change v={x.change} unit={x.change_unit ?? '%'} better={x.better} />
          {x.change !== undefined && (x.note || x.previous !== undefined) ? ' ' : ''}
          {x.note ?? ''}
          {x.previous !== undefined ? `${x.note ? ' ' : ''}(${f.num(x.previous, x.unit)})` : ''}
        </span>
      ) : null}
    </>
  )
}

const One = ({ p }: { p: Figure }) => (
  <Card label={p.label}>
    <p class="c-fig">
      <span class="c-s">{p.label}</span>
      <Value x={p} />
    </p>
  </Card>
)

function Indicators({ p }: { p: { title?: string; subtitle?: string; items: Figure[] } }) {
  return (
    <Card title={p.title} sub={p.subtitle}>
      <dl class="c-kpis">
        {p.items.map((x, i) => (
          <div key={i}>
            <dt>{x.label}</dt>
            <dd>
              <Value x={{ ...x, previous: undefined } as Figure} small />
            </dd>
          </div>
        ))}
      </dl>
    </Card>
  )
}

function Goal({ p }: { p: { label: string; value: number; target: number; minimum?: number; unit?: string } }) {
  const { w, f } = useKit()
  const share = (p.value / p.target) * 100
  const min = p.minimum !== undefined && p.minimum > 0 && p.minimum < p.target ? (p.minimum / p.target) * 100 : null
  return (
    <Card title={p.label} aside={<span class="c-t c-num">{f.num(Math.floor(share * 10) / 10 >= 100 ? Math.round(share) : Math.floor(share), '%')}</span>}>
      <div class={`c-goal${min === null ? '' : ' min'}`} role="meter" aria-label={p.label} aria-valuemin={0} aria-valuemax={p.target} aria-valuenow={Math.max(0, Math.min(p.target, p.value))} aria-valuetext={`${f.num(p.value, p.unit)} / ${f.num(p.target, p.unit)}`}>
        <div class="c-track">
          <span style={{ width: pct(share) }} />
        </div>
        {min === null ? null : (
          <>
            <b style={{ left: pct(min) }} />
            {/* The words stay in the card wherever the mark is. */}
            <em class="c-num" style={min > 50 ? { right: pct(100 - min) } : { left: pct(min) }}>
              {fill(w.minimum, { value: f.num(p.minimum as number, p.unit) })}
            </em>
          </>
        )}
      </div>
      <dl class="c-kvs c-num">
        <dt>{w.reached}</dt>
        <dd>
          {f.num(p.value, p.unit)}
          {p.value < p.target ? <span class="c-s">, {fill(w.toGo, { value: f.num(Math.round((p.target - p.value) * 100) / 100, p.unit) })}</span> : null}
        </dd>
        <dt>{w.target}</dt>
        <dd>{f.num(p.target, p.unit)}</dd>
      </dl>
    </Card>
  )
}

/** The points of a small line, in its box. */
export function line(values: number[], width: number, height: number, pad = 4): Array<[number, number]> {
  const lo = Math.min(...values)
  const hi = Math.max(...values)
  return values.map((v, i) => [pad + (i * (width - 2 * pad)) / Math.max(1, values.length - 1), hi === lo ? height / 2 : height - pad - ((v - lo) / (hi - lo)) * (height - 2 * pad)])
}

function Sparkline({ p }: { p: { title?: string; subtitle?: string; unit?: string; items: Array<{ label: string; values: number[]; change?: number }> } }) {
  const { w, f } = useKit()
  const { shown, more } = useMore(p.items, 6)
  return (
    <Card title={p.title} sub={p.subtitle}>
      <ul class="c-lines">
        {shown.map((x, i) => {
          const pts = line(x.values, 98, 28)
          const [cx, cy] = pts.at(-1) as [number, number]
          const last = x.values.at(-1) as number
          return (
            <li key={i} class="c-row">
              <span class="c-g">
                <span>{x.label}</span>
                <span class="c-s c-num">{f.num(last, p.unit)}</span>
              </span>
              <svg class="c-spark" width="98" height="28" viewBox="0 0 98 28" role="img" aria-label={fill(w.fromTo, { from: f.num(x.values[0] as number, p.unit), to: f.num(last, p.unit) })}>
                <polyline points={pts.map((q) => q.map((n) => n.toFixed(1)).join(',')).join(' ')} />
                <circle cx={cx} cy={cy} r="3" />
              </svg>
              <span class="c-num c-delta">{x.change === undefined || x.change === null ? '-' : f.signed(x.change, '%')}</span>
            </li>
          )
        })}
      </ul>
      {more}
    </Card>
  )
}

const ATTENTION: [string, Pic] = ['warn', 'minus']
const LAMP: Record<string, [string, Pic]> = { good: ['ok', 'check'], attention: ATTENTION, problem: ['bad', 'x'] }

function TrafficLight({ p }: { p: { title?: string; items: Array<{ label: string; detail?: string; state: 'good' | 'attention' | 'problem'; note: string }>; actions?: Action[] } }) {
  const { shown, more } = useMore(p.items, 6)
  return (
    <Card title={p.title}>
      <ul class="c-lines">
        {shown.map((x, i) => {
          const [cls, icon] = LAMP[x.state] ?? ATTENTION
          return (
            <li key={i} class="c-row">
              <span class={`c-lamp ${cls}`}>
                <Ic d={icon} />
              </span>
              <span class="c-g">
                <span class="c-t">{x.label}</span>
                {x.detail ? <span class="c-s c-num">{x.detail}</span> : null}
              </span>
              <span class="c-s end">{x.note}</span>
            </li>
          )
        })}
      </ul>
      {more}
      <Actions items={p.actions} />
    </Card>
  )
}

export default { figure: One, indicators: Indicators, goal: Goal, sparkline: Sparkline, traffic_light: TrafficLight } satisfies Drawings
