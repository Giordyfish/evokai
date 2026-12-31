/** Table, list, map, card, states: what the agent found. */
import { useMemo, useState } from 'preact/hooks'

import type { Drawings } from './index'
import { Actions, Badge, Card, Facts, href, Ic, linkProps, Photo, pct, Sideways, useKit, useMore, type Action, type Fact, type Kit, type Status } from './kit'

type Cell = string | number | Status | null | undefined
interface Column {
  key: string
  label: string
  type: 'text' | 'number' | 'date' | 'status' | 'change'
  unit?: string
}

const rank = (v: Cell): string | number | null => (v === null || v === undefined || v === '' ? null : typeof v === 'object' ? v.label : v)

/** Rows by a column; empty cells stay last whatever the direction. */
export function sorted(rows: Array<Record<string, Cell>>, key: string, down: boolean, lang: string): Array<Record<string, Cell>> {
  const by = new Intl.Collator(lang, { numeric: true, sensitivity: 'base' })
  return [...rows].sort((a, b) => {
    const [x, y] = [rank(a[key]), rank(b[key])]
    if (x === null || y === null) return x === y ? 0 : x === null ? 1 : -1
    const d = typeof x === 'number' && typeof y === 'number' ? x - y : by.compare(String(x), String(y))
    return down ? -d : d
  })
}

const right = (c: Column) => c.type === 'number' || c.type === 'change'

function show(v: Cell, c: Column, { f }: Kit, exact: boolean) {
  if (v === null || v === undefined || v === '') return <span class="c-s">-</span>
  if (typeof v === 'object') return <Badge s={v} />
  if (c.type === 'number' && typeof v === 'number') return f.num(v, c.unit, exact)
  if (c.type === 'change' && typeof v === 'number') return <span class={v > 0 ? 'up' : v < 0 ? 'down' : ''}>{f.signed(v, c.unit ?? '%')}</span>
  if (c.type === 'date') return f.short(String(v))
  return String(v)
}

function Table({ p }: { p: { title?: string; subtitle?: string; columns: Column[]; rows: Array<Record<string, Cell>>; sort?: string; descending?: boolean } }) {
  const kit = useKit()
  const [by, setBy] = useState<{ key: string; down: boolean } | null>(p.sort ? { key: p.sort, down: !!p.descending } : null)
  const rows = useMemo(() => (by ? sorted(p.rows, by.key, by.down, kit.f.lang) : p.rows), [p.rows, by, kit.f.lang])
  const { shown, more } = useMore(rows, 8)
  // Cents in the whole column, or in none.
  const exact = useMemo(() => new Set(p.columns.filter((c) => p.rows.some((r) => typeof r[c.key] === 'number' && !Number.isInteger(r[c.key]))).map((c) => c.key)), [p.columns, p.rows])
  const press = (c: Column) => setBy((b) => (b?.key === c.key ? { key: c.key, down: !b.down } : { key: c.key, down: right(c) }))
  const name = p.title ?? p.columns.map((c) => c.label).join(', ')
  return (
    <Card title={p.title} sub={p.subtitle} label={name}>
      <Sideways label={name}>
        <table class="c-table">
          <caption class="c-sr">{name}</caption>
          <thead>
            <tr>
              {p.columns.map((c) => (
                <th key={c.key} scope="col" class={right(c) ? 'r' : ''} {...(by?.key === c.key ? { 'aria-sort': by.down ? ('descending' as const) : ('ascending' as const) } : {})}>
                  <button type="button" onClick={() => press(c)}>
                    {c.label}
                    <Ic d="sort" size={12} />
                  </button>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {shown.map((r, i) => (
              <tr key={i}>
                {p.columns.map((c) => (
                  <td key={c.key} class={`${right(c) ? 'r ' : ''}${c.type === 'text' ? '' : 'c-num'}`}>
                    {show(r[c.key], c, kit, exact.has(c.key))}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </Sideways>
      {more}
    </Card>
  )
}

interface Item {
  title: string
  detail?: string
  value?: string
  status?: Status
  url?: string
}

function List({ p }: { p: { title?: string; subtitle?: string; items: Item[] } }) {
  const { shown, more } = useMore(p.items, 5)
  return (
    <Card title={p.title} sub={p.subtitle}>
      <ol class="c-lines">
        {shown.map((x, i) => {
          const to = href(x.url)
          return (
            <li key={i} class="c-row">
              <span class="c-g">
                <span class="c-t">{to ? <a {...linkProps(to)}>{x.title}</a> : x.title}</span>
                {x.detail ? <span class="c-s">{x.detail}</span> : null}
              </span>
              {x.value || x.status ? (
                <span class="c-end">
                  {x.value ? <span class="c-num">{x.value}</span> : null}
                  <Badge s={x.status} />
                </span>
              ) : null}
            </li>
          )
        })}
      </ol>
      {more}
    </Card>
  )
}

interface Place {
  label: string
  lat: number
  lon: number
  detail?: string
  time?: string
}

const W = 340
const H = 200
const PAD = 34
const KM = 111.32

/** Points on a flat drawing, north up, distances kept; and the length of a round scale bar in it. */
export function project(points: Array<{ lat: number; lon: number }>): { at: Array<[number, number]>; bar: { km: number; width: number } | null } {
  const lats = points.map((x) => x.lat)
  const lat0 = (Math.min(...lats) + Math.max(...lats)) / 2
  // Across the 180th meridian the short way round.
  const base = points[0]?.lon ?? 0
  const lons = points.map((x) => base + ((((x.lon - base + 180) % 360) + 360) % 360) - 180)
  const k = Math.max(0.05, Math.cos((lat0 * Math.PI) / 180))
  const xs = lons.map((x) => x * k * KM)
  const ys = lats.map((x) => -x * KM)
  const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)]
  if (x1 - x0 < 1e-6 && y1 - y0 < 1e-6) return { at: points.map(() => [W / 2, H / 2]), bar: null }
  const scale = Math.min((W - 2 * PAD) / Math.max(1e-6, x1 - x0), (H - 2 * PAD) / Math.max(1e-6, y1 - y0))
  const at = xs.map((x, i): [number, number] => [W / 2 + (x - (x0 + x1) / 2) * scale, H / 2 + ((ys[i] ?? 0) - (y0 + y1) / 2) * scale])
  const most = 90 / scale
  const ten = 10 ** Math.floor(Math.log10(most))
  const km = [5, 2, 1].map((n) => n * ten).find((n) => n <= most) ?? ten
  return { at, bar: { km, width: km * scale } }
}

function Map({ p }: { p: { title?: string; subtitle?: string; points: Place[]; route?: boolean } }) {
  const { w, f } = useKit()
  const [on, setOn] = useState(0)
  const { at, bar } = useMemo(() => project(p.points), [p.points])
  return (
    <Card title={p.title} sub={p.subtitle}>
      <div class="c-map">
        <svg viewBox={`0 0 ${W} ${H}`} aria-hidden="true">
          <path class="g" d={[1, 2, 3, 4, 5, 6, 7].map((i) => `M${i * 42.5} 0V${H}`).join('') + [1, 2, 3, 4].map((i) => `M0 ${i * 40}H${W}`).join('')} />
          {p.route ? <path class="r" d={at.map(([x, y], i) => `${i ? 'L' : 'M'}${x.toFixed(1)} ${y.toFixed(1)}`).join('')} /> : null}
        </svg>
        {bar ? (
          <span class="c-scale c-num" style={{ width: pct((bar.width / W) * 100) }}>
            <span>{bar.km < 1 ? f.num(bar.km * 1000, 'm') : f.num(bar.km, 'km')}</span>
          </span>
        ) : null}
        {at.map(([x, y], i) => (
          <button key={i} type="button" class="c-pin" style={{ left: pct((x / W) * 100), top: pct((y / H) * 100) }} aria-pressed={i === on} aria-label={`${i + 1}, ${p.points[i]?.label ?? ''}`} onClick={() => setOn(i)}>
            {i + 1}
          </button>
        ))}
      </div>
      <ol class="c-lines">
        {p.points.map((x, i) => (
          <li key={i}>
            <button type="button" class="c-pick" aria-pressed={i === on} onClick={() => setOn(i)}>
              <span class="c-pn" aria-hidden="true">
                {i + 1}
              </span>
              <span class="c-g">
                <span class="c-t">{x.label}</span>
                {x.detail ? <span class="c-s">{x.detail}</span> : null}
              </span>
              {x.time ? <span class="c-s c-num">{x.time}</span> : null}
            </button>
          </li>
        ))}
      </ol>
      <p class="c-s">{w.map}</p>
    </Card>
  )
}

function Sheet({ p }: { p: { title: string; subtitle?: string; status?: Status; image?: string; fields?: Fact[]; actions?: Action[] } }) {
  return (
    <Card
      title={p.title}
      sub={p.subtitle}
      aside={<Badge s={p.status} />}
      lead={
        p.image ? (
          <span class="c-pic">
            <Photo src={p.image} alt="" />
          </span>
        ) : null
      }
    >
      <Facts items={p.fields} />
      <Actions items={p.actions} />
    </Card>
  )
}

function States({ p }: { p: { title?: string; items: Array<{ label: string; status: Status }> } }) {
  const { shown, more } = useMore(p.items, 8)
  return (
    <Card title={p.title}>
      <ul class="c-lines">
        {shown.map((x, i) => (
          <li key={i} class="c-row">
            <span class="c-g">{x.label}</span>
            <Badge s={x.status} />
          </li>
        ))}
      </ul>
      {more}
    </Card>
  )
}

export default { table: Table, list: List, map: Map, card: Sheet, status: States } satisfies Drawings
