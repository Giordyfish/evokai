/**
 * Charts, schemas, files, questions and confirmations drawn by the agent (the `chart`, `diagram`, `file`, `ask` and
 * `confirm` events), sized for a ~25rem panel. Plain SVG and CSS: thin marks, direct labels instead of axes, one
 * highlighted mark, no gridlines. Colours come from the theme's series; text always wears text colours, never a series
 * colour. The payloads are the service's (`Chart`, `Diagram`, `MadeFile`).
 */
import type { ComponentChildren, VNode } from 'preact'
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'preact/hooks'

import { confirmReasonText, localePack } from '@evokai/evokai-client/browser'
import type { CallApproval, Chart, ConfirmField, ConfirmReason, Diagram, KpiChart, MadeFile, Point, ShareChart, Unit, XYChart } from '@evokai/evokai-client/browser'
import { useUi } from './context'
import { Icon, type IconName } from './icons'
import { axisLabels, valueLabels, type Measure } from './plot'
import { fill, type Strings } from './strings'

let uid = 0
const SERIES = ['var(--ek-s1)', 'var(--ek-s2)', 'var(--ek-s3)', 'var(--ek-s4)', 'var(--ek-s5)']

function useFmt() {
  const { fmt, lang } = useUi()
  return (v: number, unit: Unit) => fmt(v, unit, lang)
}

/** The size that keeps a figure whole on one line: `rem`, or what its length allows in the card less `beside` (px). */
const whole = (text: string, beside = 0, rem = 1.75, share = 1) => ({ fontSize: `min(${rem}rem,calc((${100 * share}cqi - ${beside}px)/${(Math.max(4, text.length) * 0.64).toFixed(2)}))` })

/** A titled figure; `label` says it all in words when the content is one picture for a screen reader. */
function Frame({ title, subtitle, label, children }: { title: string; subtitle?: string; label?: string; children: ComponentChildren }) {
  return (
    <figure class="viz" part="chart">
      {title || subtitle ? (
        <figcaption>
          <span class="vt">{title}</span>
          {subtitle ? <span class="vs">{subtitle}</span> : null}
        </figcaption>
      ) : null}
      {label === undefined ? (
        children
      ) : (
        <div class="vb" role="img" aria-label={label}>
          {children}
        </div>
      )}
    </figure>
  )
}

function Legend({ items }: { items: Array<{ name: string; color: string; dashed?: boolean }> }) {
  return (
    <div class="legend" aria-hidden="true">
      {items.map((it) => (
        <span key={it.name}>
          <i style={{ background: it.dashed ? `repeating-linear-gradient(90deg, ${it.color} 0 3px, transparent 3px 5px)` : it.color }} />
          {it.name}
        </span>
      ))}
    </div>
  )
}

/** Rows of a name, its value and a bar: names wrap, so none is ever cut. */
function Bars({ c }: { c: XYChart }) {
  const f = useFmt()
  const max = Math.max(1e-9, ...c.points.map((p) => Math.abs(p.value)))
  const summary = c.points.map((p) => `${p.label} ${f(p.value, c.unit)}`).join(', ')
  return (
    <Frame title={c.title} subtitle={c.subtitle} label={summary}>
      <ul class="bars">
        {c.points.map((p, i) => (
          <li key={`${p.label}${i}`} class={c.highlight === p.label ? 'hi' : ''}>
            <span class="bl">{p.label}</span>
            <span class="num">{f(p.value, c.unit)}</span>
            <span class="bt" aria-hidden="true">
              <span style={{ width: `${Math.max(1, (Math.abs(p.value) / max) * 100)}%`, background: p.value < 0 ? 'var(--ek-ghost)' : 'var(--ek-s1)' }} />
            </span>
          </li>
        ))}
      </ul>
    </Frame>
  )
}

/** A column with only its far corners rounded, anchored to the baseline. */
function column(x: number, y0: number, y1: number, w: number) {
  const top = Math.min(y0, y1)
  const h = Math.abs(y1 - y0)
  const r = Math.min(4, w / 2, h)
  if (y1 <= y0) return `M${x},${top + h} V${top + r} Q${x},${top} ${x + r},${top} H${x + w - r} Q${x + w},${top} ${x + w},${top + r} V${top + h} Z`
  return `M${x},${top} V${top + h - r} Q${x},${top + h} ${x + r},${top + h} H${x + w - r} Q${x + w},${top + h} ${x + w},${top + h - r} V${top} Z`
}

const TEXT = 11

/** The drawing's width and the width of its texts, read from the page and read again when either changes. */
function usePlot() {
  const box = useRef<HTMLDivElement>(null)
  const probe = useRef<SVGTextElement>(null)
  const seen = useRef(new Map<string, number>())
  const [w, setW] = useState(0)
  const [, again] = useState(0)
  useLayoutEffect(() => {
    const el = box.current
    if (!el) return
    const read = () => setW(Math.floor(el.clientWidth))
    const fonts = () => {
      seen.current.clear()
      again((n) => n + 1)
    }
    read()
    // The new height follows the new width: on the next frame, not inside the observer.
    let frame = 0
    const ro =
      typeof ResizeObserver === 'function'
        ? new ResizeObserver(() => {
            cancelAnimationFrame(frame)
            frame = requestAnimationFrame(read)
          })
        : null
    ro?.observe(el)
    const set = document.fonts as FontFaceSet | undefined
    set?.addEventListener?.('loadingdone', fonts)
    return () => {
      cancelAnimationFrame(frame)
      ro?.disconnect()
      set?.removeEventListener?.('loadingdone', fonts)
    }
  }, [])
  const measure: Measure = (text, size) => {
    const el = probe.current
    if (!el || typeof el.getComputedTextLength !== 'function') return text.length * size * 0.62
    const key = `${size} ${text}`
    let v = seen.current.get(key)
    if (v === undefined) {
      el.textContent = text
      v = Math.ceil(el.getComputedTextLength())
      seen.current.set(key, v)
    }
    return v
  }
  return { box, probe, w: w || 336, measure }
}

/**
 * Values over a sequence, as a line, an area or columns. The figure on top is the highlighted point (the last one by
 * default) and follows the pointer, a finger or the arrow keys; on the drawing only the texts with room for them.
 */
function Plot({ c }: { c: XYChart }) {
  const f = useFmt()
  const { s } = useUi()
  const { box, probe, w: W, measure } = usePlot()
  const [id] = useState(() => `ekg${++uid}`)
  const [at, setAt] = useState<number | null>(null)
  const bars = c.type === 'column'
  const n = c.points.length
  const cmp = c.points.map((p) => c.compare?.points.find((q) => q.label === p.label))
  const all = [...c.points, ...cmp.filter((q): q is Point => !!q)].map((p) => p.value)
  let lo = Math.min(...all)
  let hi = Math.max(...all)
  if (bars || c.type === 'area') {
    lo = Math.min(0, lo)
    hi = Math.max(0, hi)
  }
  if (hi === lo) {
    hi += Math.abs(hi) || 1
    if (!bars) lo -= Math.abs(lo) || 1
  }
  const H = Math.round(Math.max(130, Math.min(210, W * 0.36)))
  const top = 20
  const base = H - 26 - (c.type === 'line' ? 14 : lo < 0 ? 16 : 0)
  const slot = W / n
  const x = (i: number) => (bars ? slot * i + slot / 2 : 6 + (i * (W - 12)) / Math.max(1, n - 1))
  const y = (v: number) => top + ((hi - v) / (hi - lo)) * (base - top)
  const pts = c.points.map((p, i) => ({ x: x(i), y: y(p.value) }))
  const others = cmp.flatMap((q, i) => (q ? [{ x: x(i), y: y(q.value) }] : []))
  const path = (ps: Array<{ x: number; y: number }>) => ps.map((p, i) => `${i ? 'L' : 'M'}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' ')

  const marked = c.highlight ? c.points.findIndex((p) => p.label === c.highlight) : -1
  const rest = marked >= 0 ? marked : n - 1
  const now = Math.min(n - 1, at ?? rest)
  const point = c.points[now] as Point
  const pair = !!c.compare
  const wide = Math.max(1, Math.min(pair ? 16 : 34, slot * (pair ? 0.36 : 0.62)))
  const left = (i: number) => (pair ? x(i) + 1 : x(i) - wide / 2)

  const of = (v: number, better: (a: number, b: number) => boolean) => c.points.reduce((m, p, i) => (better(p.value, (c.points[m] as Point).value) ? i : m), v)
  const max = of(0, (a, b) => a > b)
  const min = of(0, (a, b) => a < b)
  const texts = c.points.map((p) => f(p.value, c.unit))
  // Every value when each has its own room, else the ends of the scale; never twice the figure already on top.
  const every = bars ? texts.every((t) => measure(t, TEXT) <= slot - 6) : n <= 6
  const wanted = (every ? c.points.map((_, i) => i) : [...new Set([max, min, 0, n - 1])].filter((i) => i !== rest && texts[i] !== texts[rest])).map((i) => ({
    i,
    text: texts[i] as string,
    below: bars ? (c.points[i] as Point).value < 0 : i === min && i !== max,
  }))
  const tops = pts.map((p, i) => ({ x: bars && pair ? left(i) + wide / 2 : p.x, y: p.y }))
  const solid = bars
    ? c.points.flatMap((p, i) => {
        const col = (v: number, cx: number) => ({ x: cx, y: Math.min(y(0), y(v)), w: wide, h: Math.abs(y(v) - y(0)) })
        const q = cmp[i]
        return [col(p.value, left(i)), ...(q ? [col(q.value, x(i) - wide - 1)] : [])]
      })
    : undefined
  const values = valueLabels(wanted, tops, { width: W, top: 0, bottom: H - 22, size: TEXT, measure, away: bars ? 4 : 8, ...(solid ? { solid } : { line: [pts, others] }) })
  const axis = axisLabels(
    c.points.map((p) => p.label),
    c.points.map((_, i) => x(i)),
    W,
    H - 16,
    TEXT,
    measure,
  )

  const first = c.points[0] as Point
  const other = cmp[now]
  const diff = point.value - first.value
  const note = other
    ? `${c.compare?.name || s.previous} ${f(other.value, c.unit)}`
    : !bars && now > 0 && c.unit !== 'pct' && diff !== 0
      ? fill(s.since, { delta: `${diff > 0 ? '+' : '−'}${f(Math.abs(diff), c.unit)}`, label: first.label })
      : ''
  const pick = (e: { clientX: number; currentTarget: HTMLElement }) => {
    const r = e.currentTarget.getBoundingClientRect()
    const px = ((e.clientX - r.left) / (r.width || 1)) * W
    setAt(Math.max(0, Math.min(n - 1, bars ? Math.floor(px / slot) : Math.round(((px - 6) / Math.max(1, W - 12)) * (n - 1)))))
  }
  return (
    <Frame title={c.title} subtitle={c.subtitle}>
      <div class="rd" part="chart-value">
        <span class="rv num" style={whole(texts[now] ?? '')}>
          {texts[now]}
        </span>
        <span class="rl">
          <b>{point.label}</b>
          {note ? <span>{note}</span> : null}
        </span>
      </div>
      {n > 1 ? (
      <div
        ref={box}
        class="plot"
        part="plot"
        role="img"
        aria-label={c.points.map((p, i) => `${p.label} ${texts[i] ?? ''}`).join(', ')}
        tabIndex={0}
        style={{ height: `${H}px` }}
        onPointerMove={pick}
        onPointerDown={pick}
        onPointerLeave={() => setAt(null)}
        onBlur={() => setAt(null)}
        onKeyDown={(e) => {
          const to = { ArrowLeft: now - 1, ArrowRight: now + 1, Home: 0, End: n - 1 }[e.key]
          if (to === undefined) return
          e.preventDefault()
          setAt(Math.max(0, Math.min(n - 1, to)))
        }}
      >
        <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} class="chart" aria-hidden="true">
          <defs>
            <linearGradient id={id} x1="0" x2="0" y1="0" y2="1">
              <stop offset="0" stop-color="var(--ek-s1)" stop-opacity="0.26" />
              <stop offset="1" stop-color="var(--ek-s1)" stop-opacity="0" />
            </linearGradient>
          </defs>
          <text ref={probe} class="tx" font-size={TEXT} visibility="hidden" data-probe="" />
          {bars ? (
            <>
              {c.points.map((p, i) => {
                const q = cmp[i]
                const strong = at !== null ? i === now : marked < 0 || i === marked
                return (
                  <g key={`${p.label}${i}`}>
                    {q ? <path d={column(x(i) - wide - 1, y(0), y(q.value), wide)} fill="var(--ek-ghost)" /> : null}
                    <path class="mk" d={column(left(i), y(0), y(p.value), wide)} fill="var(--ek-s1)" opacity={strong ? 1 : 0.45} />
                  </g>
                )
              })}
              <line x1="0" x2={W} y1={y(0)} y2={y(0)} stroke="var(--ek-border)" />
            </>
          ) : (
            <>
              <line x1="0" x2={W} y1={H - 22} y2={H - 22} stroke="var(--ek-border)" />
              <path d={`${path(pts)} L${x(n - 1)},${H - 22} L${x(0)},${H - 22} Z`} fill={`url(#${id})`} />
              {others.length > 1 ? <path d={path(others)} fill="none" stroke="var(--ek-rest)" stroke-width="1.5" stroke-dasharray="3 4" stroke-linecap="round" stroke-linejoin="round" /> : null}
              <path class="ln" pathLength={1} d={path(pts)} fill="none" stroke="var(--ek-s1)" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" />
              {at !== null ? <line x1={x(now)} x2={x(now)} y1={8} y2={H - 22} stroke="var(--ek-subtle)" stroke-dasharray="2 3" /> : null}
              <circle cx={x(now)} cy={y(point.value)} r="4.5" fill="var(--ek-s1)" stroke="var(--ek-raised)" stroke-width="2" />
            </>
          )}
          {values.map((l) => (
            <text key={`v${l.i}`} x={l.x} y={l.y + TEXT} font-size={TEXT} class="tx" opacity={at !== null && !bars ? 0.35 : 1}>
              {l.text}
            </text>
          ))}
          {axis.map((l) => (
            <text key={`a${l.i}`} x={l.x} y={l.y + TEXT} font-size={TEXT} class={`tx ${at !== null && l.i === now ? 'strong' : ''}`}>
              {l.text}
            </text>
          ))}
        </svg>
      </div>
      ) : null}
      {pair ? <Legend items={[{ name: c.name || s.current, color: 'var(--ek-s1)' }, { name: c.compare?.name || s.previous, color: bars ? 'var(--ek-ghost)' : 'var(--ek-rest)', dashed: !bars }]} /> : null}
    </Frame>
  )
}

function Shares({ c }: { c: ShareChart }) {
  const f = useFmt()
  const { s, lang } = useUi()
  const total = c.points.reduce((t, p) => t + p.value, 0) || 1
  const pct = (v: number) => `${new Intl.NumberFormat(lang, { maximumFractionDigits: 1 }).format((v / total) * 100)}%`
  const color = (label: string, i: number) => (label === s.chartOther || label === 'Other' || label === 'Altro' ? 'var(--ek-rest)' : SERIES[i % SERIES.length])
  const label = `${c.points.map((p) => `${p.label} ${f(p.value, c.unit)}`).join(', ')}; ${s.total} ${f(total, c.unit)}`
  const R = 34
  const C = 2 * Math.PI * R
  const gap = c.points.length > 1 ? 2.5 : 0
  let acc = 0
  return (
    <Frame title={c.title} subtitle={c.subtitle} label={label}>
      <div class="sh">
        {c.type === 'donut' ? (
          <svg class="donut" viewBox="0 0 80 80" aria-hidden="true">
            <g transform="rotate(-90 40 40)">
              {c.points.map((p, i) => {
                const len = (p.value / total) * C
                const seg = <circle key={p.label} cx="40" cy="40" r={R} fill="none" stroke={color(p.label, i)} stroke-width="10" stroke-dasharray={`${Math.max(0.5, len - gap)} ${C}`} stroke-dashoffset={-acc} />
                acc += len
                return seg
              })}
            </g>
          </svg>
        ) : null}
        <div class="rd">
          <span class="rv num" style={whole(f(total, c.unit), c.type === 'donut' ? 100 : 0)}>
            {f(total, c.unit)}
          </span>
          <span class="rl">{s.total}</span>
        </div>
      </div>
      {c.type === 'stacked' ? (
        <div class="stack" aria-hidden="true">
          {c.points.map((p, i) => (
            <span key={p.label} style={{ flexGrow: p.value, flexBasis: 0, background: color(p.label, i) }} />
          ))}
        </div>
      ) : null}
      <ul class="shares">
        {c.points.map((p, i) => (
          <li key={p.label}>
            <i style={{ background: color(p.label, i) }} aria-hidden="true" />
            <span class="sl">{p.label}</span>
            <span class="num sv">{f(p.value, c.unit)}</span>
            <span class="num sub sp">{pct(p.value)}</span>
          </li>
        ))}
      </ul>
    </Frame>
  )
}

function Kpis({ c }: { c: KpiChart }) {
  const f = useFmt()
  const { lang } = useUi()
  const d1 = (v: number) => new Intl.NumberFormat(lang, { maximumFractionDigits: 1 }).format(v)
  const label = c.items.map((k) => `${k.label} ${f(k.value, k.unit)}${k.delta !== null ? `, ${k.delta > 0 ? '+' : ''}${d1(k.delta)}% ${k.note}` : ''}`).join('; ')
  return (
    <Frame title={c.title} subtitle={c.subtitle} label={label}>
      <dl class="kpis">
        {c.items.map((k, i) => {
          const text = f(k.value, k.unit)
          // A long figure takes the whole row; two short ones share it.
          const long = text.length > 11
          return (
          <div key={`${k.label}${i}`} class={long ? 'row' : undefined}>
            <dt>{k.label}</dt>
            <dd class="kv num" style={long ? whole(text) : whole(text, 10, 1.5, 0.5)}>
              {text}
            </dd>
            {k.delta !== null || k.note ? (
              <dd class="kn">
                {k.delta !== null ? (
                  <span class={`num ${k.delta < 0 ? 'down' : k.delta > 0 ? 'up' : ''}`}>
                    {k.delta > 0 ? '↑ +' : k.delta < 0 ? '↓ ' : ''}
                    {d1(k.delta)}%
                  </span>
                ) : null}
                {k.note ? <span>{k.note}</span> : null}
              </dd>
            ) : null}
          </div>
          )
        })}
      </dl>
    </Frame>
  )
}

function Picture({ c }: { c: Extract<Chart, { type: 'image' }> }) {
  // Only PNG and JPEG reach the client, as base64 the service checked; never an SVG or an address.
  const media = c.mediaType === 'image/jpeg' ? 'image/jpeg' : 'image/png'
  const safe = /^[A-Za-z0-9+/=]+$/.test(c.data) ? c.data : ''
  return (
    <Frame title={c.title} subtitle={c.subtitle} label={c.title}>
      {safe ? <img class="picture" src={`data:${media};base64,${safe}`} alt="" /> : null}
    </Frame>
  )
}

export function ChartView({ chart }: { chart: Chart }): VNode {
  switch (chart.type) {
    case 'image':
      return <Picture c={chart} />
    case 'kpi':
      return <Kpis c={chart} />
    case 'donut':
    case 'stacked':
      return <Shares c={chart} />
    case 'line':
    case 'area':
      return <Plot c={chart} />
    case 'column':
      // Long names have no room under columns: rows carry them whole.
      return !chart.compare && chart.points.some((p) => p.label.length > 12) ? <Bars c={chart} /> : <Plot c={chart} />
    default:
      return <Bars c={chart} />
  }
}

function Steps({ d }: { d: Extract<Diagram, { kind: 'steps' }> }) {
  const { s } = useUi()
  const word = { done: s.stepDone, current: s.stepCurrent, todo: s.stepTodo }
  return (
    <Frame title={d.title} label={d.steps.map((x, i) => `${i + 1}. ${x.label} (${word[x.state]})`).join(', ')}>
      <ol class="steps">
        {d.steps.map((x, i) => (
          <li key={`${x.label}${i}`} data-state={x.state}>
            <span class="dot" aria-hidden="true">
              {x.state === 'done' ? (
                <svg viewBox="0 0 12 12">
                  <path d="M2.5 6.2l2.2 2.2 4.8-4.8" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />
                </svg>
              ) : x.state === 'current' ? (
                <i />
              ) : null}
            </span>
            <span class="st">
              <span class="sl">{x.label}</span>
              {x.note ? <span class="sn">{x.note}</span> : null}
            </span>
          </li>
        ))}
      </ol>
    </Frame>
  )
}

function Tree({ d }: { d: Extract<Diagram, { kind: 'tree' }> }) {
  const note = (x: { label: string; note: string }) => `${x.label}${x.note ? ` ${x.note}` : ''}`
  return (
    <Frame title={d.title} label={`${note(d.root)}: ${d.children.map(note).join(', ')}`}>
      <div class="troot">
        <span class="chip">{d.root.label}</span>
        {d.root.note ? <span class="num strong">{d.root.note}</span> : null}
      </div>
      <ul class="tree">
        {d.children.map((c, i) => (
          <li key={`${c.label}${i}`}>
            <span class="tl">{c.label}</span>
            {c.note ? <span class="num sub">{c.note}</span> : null}
          </li>
        ))}
      </ul>
    </Frame>
  )
}

function Compare({ d }: { d: Extract<Diagram, { kind: 'compare' }> }) {
  const { s } = useUi()
  const diff = d.rows.filter((r) => r.differs).length
  return (
    <Frame
      title={d.title}
      subtitle={diff ? s.differences(diff) : s.same}
      label={d.rows.map((r) => `${r.label}: ${d.columns[0]} ${r.left || '-'}, ${d.columns[1]} ${r.right || '-'}${r.differs ? ` (${s.differs})` : ''}`).join('; ')}
    >
      <table class="compare">
        <thead>
          <tr>
            <th />
            <th>{d.columns[0]}</th>
            <th>{d.columns[1]}</th>
          </tr>
        </thead>
        <tbody>
          {d.rows.map((r, i) => (
            <tr key={`${r.label}${i}`} class={r.differs ? 'diff' : ''}>
              <td>
                {r.differs ? <i aria-hidden="true" /> : null}
                {r.label}
              </td>
              <td>{r.left || '-'}</td>
              <td>{r.right || '-'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </Frame>
  )
}

export function DiagramView({ diagram }: { diagram: Diagram }): VNode {
  if (diagram.kind === 'steps') return <Steps d={diagram} />
  if (diagram.kind === 'tree') return <Tree d={diagram} />
  return <Compare d={diagram} />
}

type FileKind = 'sheet' | 'doc' | 'slides' | 'pdf' | 'csv' | 'image' | 'other'

const OOXML = 'application/vnd.openxmlformats-officedocument.'
/** The extension of each media type the agent's files come in, and the kind of each extension. */
const EXT_OF: Record<string, string> = {
  [`${OOXML}spreadsheetml.sheet`]: 'xlsx',
  [`${OOXML}wordprocessingml.document`]: 'docx',
  [`${OOXML}presentationml.presentation`]: 'pptx',
  'application/pdf': 'pdf',
  'text/csv': 'csv',
}
const KIND_OF: Record<string, FileKind> = { xlsx: 'sheet', docx: 'doc', pptx: 'slides', pdf: 'pdf', csv: 'csv' }

/** What a made file is, by its media type, else by its extension. */
export function fileKind(f: Pick<MadeFile, 'name' | 'mediaType'>): FileKind {
  const t = (f.mediaType ?? '').toLowerCase()
  const kind = KIND_OF[EXT_OF[t] ?? (f.name ?? '').split('.').pop()?.toLowerCase() ?? '']
  return kind ?? (t.startsWith('image/') ? 'image' : 'other')
}

/** `sheet` as `Sheet`: the kind's icon is `fileSheet`, its label `fileTypeSheet`. */
const cap = (k: FileKind) => k.charAt(0).toUpperCase() + k.slice(1)

/** A size in bytes, in the page's language: «950 B», «18 kB», «2.4 MB». */
export function fileSize(bytes: number, lang: string): string {
  const n = Math.max(0, Number(bytes) || 0)
  const fmt = (v: number, digits: number) => new Intl.NumberFormat(lang, { maximumFractionDigits: digits }).format(v)
  if (n < 1000) return `${fmt(n, 0)} B`
  if (n < 1e6) return `${fmt(n / 1e3, n < 1e4 ? 1 : 0)} kB`
  return `${fmt(n / 1e6, 1)} MB`
}

/**
 * A file the agent made, as a compact card: its kind, name (cut with an ellipsis, whole in the title), size and a
 * download button. `onDownload` saves it (`EvokaiSession.downloadFile`); a 404 says the file is no longer available.
 */
export function FileCard({ file, onDownload }: { file: MadeFile; onDownload: () => Promise<void> }): VNode {
  const { s, lang } = useUi()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<'gone' | 'failed' | null>(null)
  const kind = fileKind(file)
  const type = s[`fileType${cap(kind)}` as keyof Strings] as string
  const download = async () => {
    if (busy) return
    setBusy(true)
    setError(null)
    try {
      await onDownload()
    } catch (e) {
      const err = e as { status?: number; code?: string } | null
      setError(err?.status === 404 || err?.code === 'unknown_file' ? 'gone' : 'failed')
    } finally {
      setBusy(false)
    }
  }
  return (
    <div class="filecard" part="file" data-kind={kind}>
      <div class="fcrow">
        <span class="fic" aria-hidden="true">
          <Icon d={`file${cap(kind)}` as IconName} size={20} />
        </span>
        <span class="fmeta">
          <span class="fname" part="file-name" title={file.name}>
            {file.name}
          </span>
          <span class="finfo" part="file-info">
            {type} · {fileSize(file.size, lang)}
          </span>
        </span>
        <button
          type="button"
          class="fdl"
          part="file-download"
          aria-label={fill(s.downloadFile, { name: file.name })}
          title={fill(s.downloadFile, { name: file.name })}
          disabled={busy || error === 'gone'}
          aria-busy={busy}
          onClick={() => void download()}
        >
          <Icon d="download" />
          <span>{s.download}</span>
        </button>
      </div>
      {error ? (
        <div class="err" part="file-error" role="alert">
          {error === 'gone' ? s.fileGone : s.downloadFailed}
        </div>
      ) : null}
    </div>
  )
}

/**
 * A question with tappable answers, one per row (long labels wrap). While it is the open question, keys 1 to 5 pick an
 * option when focus is not in a field (or the message box is still empty). With `other`, the last row is a field for
 * an answer of the person's own.
 */
export function AskCard(p: {
  question: string
  options: string[]
  multiple: boolean
  other: boolean
  answered: string[] | null
  active: boolean
  disabled: boolean
  onAnswer: (labels: string[]) => void
  keyTarget?: EventTarget | null
}): VNode {
  const { s } = useUi()
  const [sel, setSel] = useState<string[]>([])
  const [free, setFree] = useState('')
  const done = p.answered !== null
  const { multiple, onAnswer, disabled } = p
  const pick = useCallback(
    (o: string) => {
      if (done || disabled) return
      if (!multiple) return onAnswer([o])
      setSel((x) => (x.includes(o) ? x.filter((y) => y !== o) : [...x, o]))
    },
    [done, disabled, multiple, onAnswer],
  )
  useEffect(() => {
    if (!p.active || done) return
    const target = p.keyTarget ?? (typeof window !== 'undefined' ? window : null)
    if (!target) return
    const onKey = (ev: Event) => {
      const e = ev as KeyboardEvent
      const t = (e.composedPath?.()[0] ?? e.target) as HTMLElement | null
      const field = t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable)
      const emptyBox = t?.tagName === 'TEXTAREA' && t.dataset.evokai === 'composer' && !(t as HTMLTextAreaElement).value
      if (e.ctrlKey || e.metaKey || e.altKey || (field && !emptyBox)) return
      const i = Number(e.key) - 1
      if (Number.isInteger(i) && i >= 0 && i < p.options.length) {
        e.preventDefault()
        pick(p.options[i] as string)
      }
    }
    target.addEventListener('keydown', onKey)
    return () => target.removeEventListener('keydown', onKey)
  }, [p.active, done, p.options, pick, p.keyTarget])
  const extra = done ? (p.answered as string[]).filter((a) => !p.options.includes(a)) : []
  return (
    <div class="card ask" part="card ask-card" data-state={done ? 'answered' : 'open'}>
      <p class="q">{p.question}</p>
      <div role="group" aria-label={p.question} class="opts">
        {p.options.map((o, i) => {
          const chosen = done ? (p.answered as string[]).includes(o) : sel.includes(o)
          return (
            <button key={o} type="button" class={`opt ${chosen ? 'on' : ''} ${done && !chosen ? 'faded' : ''}`} part="ask-option" aria-pressed={chosen} disabled={done || p.disabled} onClick={() => pick(o)}>
              <i class={multiple ? 'box' : ''} aria-hidden="true">
                {chosen ? <Icon d="check" size={11} /> : null}
              </i>
              <span>{o}</span>
              {!done ? <kbd>{i + 1}</kbd> : null}
            </button>
          )
        })}
        {extra.map((x) => (
          <span key={x} class="opt on" part="ask-option">
            <i aria-hidden="true">
              <Icon d="check" size={11} />
            </i>
            <span>{x}</span>
          </span>
        ))}
        {p.other && !done ? (
          <form
            class="free"
            part="ask-free"
            onSubmit={(e) => {
              e.preventDefault()
              if (free.trim()) p.onAnswer([free.trim()])
            }}
          >
            <Icon d="edit" size={14} />
            <input value={free} disabled={p.disabled} onInput={(e) => setFree(e.currentTarget.value)} aria-label={s.yourAnswer} placeholder={s.writeAnswer} />
            <button type="submit" class="cb send" disabled={!free.trim() || p.disabled} aria-label={s.submit} title={s.submit}>
              <Icon d="up" size={14} />
            </button>
          </form>
        ) : null}
      </div>
      {p.multiple && !done ? (
        <div class="end">
          <button type="button" class="chip on strong" disabled={!sel.length || p.disabled} onClick={() => p.onAnswer(sel)}>
            {s.confirmChoice}
            {sel.length ? ` (${sel.length})` : ''}
          </button>
        </div>
      ) : null}
    </div>
  )
}

/** The fields a call's line shortens, in full, on demand. */
function Full(p: { label: string; fields: ConfirmField[] | undefined }): VNode | null {
  const { s } = useUi()
  if (!p.fields?.length) return null
  return (
    <details class="sources full" part="confirm-details">
      <summary class="sources-title">
        {s.confirmShowAll}
        <Icon d="down" size={13} />
      </summary>
      {/* Focusable: a long text scrolls inside, by keyboard too. */}
      <dl tabIndex={0} role="group" aria-label={p.label.slice(0, 80)}>
        {p.fields.map((f) => (
          <div key={f.name}>
            <dt>{f.name}</dt>
            <dd>{f.value}</dd>
          </div>
        ))}
      </dl>
    </details>
  )
}

/** A call somebody else must approve: where it stands, and running it once it is approved. */
export function ApprovalCard(p: { approval: CallApproval; disabled: boolean; onDecide: (run: boolean) => void }): VNode {
  const { s, lang } = useUi()
  const a = p.approval
  const titles: Record<CallApproval['status'], string> = {
    pending: s.approvalPending,
    approved: s.approvalApproved,
    rejected: s.approvalRejected,
    expired: s.approvalExpired,
    withdrawn: s.approvalWithdrawn,
    running: s.approvalRunning,
    done: s.approvalDone,
    failed: s.approvalFailed,
    unknown: s.approvalUnknown,
  }
  const mine = a.status === 'approved'
  const open = mine || a.status === 'pending'
  const until = open && a.expiresAt ? new Date(a.expiresAt).toLocaleString(lang, { dateStyle: 'medium', timeStyle: 'short' }) : ''
  const icon = mine || a.status === 'done' ? 'check' : a.status === 'pending' || a.status === 'running' ? 'edit' : 'x'
  return (
    <div class="card confirm" part="card approval-card" data-state={mine ? 'open' : a.status === 'done' ? 'approved' : 'closed'} role="group" aria-label={titles[a.status] ?? a.status}>
      <div class="ct" role="status">
        <i aria-hidden="true">
          <Icon d={icon} size={13} />
        </i>
        {titles[a.status] ?? a.status}
      </div>
      <ul>
        <li>
          {a.item}
          {a.decidedBy && <small>{s.approvalBy.replace('{who}', () => a.decidedBy ?? '')}</small>}
          {a.comment && <small part="approval-comment">«{a.comment}»</small>}
          {until && <small>{s.approvalUntil.replace('{when}', until)}</small>}
          <Full label={a.item} fields={a.details} />
        </li>
      </ul>
      {open ? (
        <div class="end">
          <button type="button" class="chip" disabled={p.disabled} onClick={() => p.onDecide(false)}>
            {s.approvalDrop}
          </button>
          {mine ? (
            <button type="button" class="chip on strong" disabled={p.disabled} onClick={() => p.onDecide(true)}>
              {s.approvalRun}
            </button>
          ) : null}
        </div>
      ) : null}
    </div>
  )
}

/** The card for an action that changes data: what changes, then confirm or cancel. */
export function ConfirmCard(p: {
  items: string[]
  why?: ConfirmReason[] | undefined
  /** The fields each item shortens, in full. */
  details?: ConfirmField[][] | undefined
  state: 'open' | 'approved' | 'rejected' | 'closed'
  disabled: boolean
  onDecide: (approve: boolean) => void
}): VNode {
  const { s, lang } = useUi()
  // Why an item waits: a rule's label, else the client's sentence for its key; a change needs no reason.
  const W = 'confirm.why.writes'
  const why = (i: number): string => {
    const w = p.why?.[i]
    return !w || w.key === W ? '' : confirmReasonText(w, localePack(lang))
  }
  const asks = !!p.why?.length && p.why.every((w) => w.key !== W)
  const sent = !!p.why?.length && p.why.every((w) => w.key === 'confirm.why.manager')
  const title = p.state === 'open' ? (asks ? s.confirmAskTitle : s.confirmTitle) : p.state === 'approved' ? (sent ? s.approvalSent : s.confirmed) : p.state === 'rejected' ? s.cancelled : s.closed
  return (
    <div class="card confirm" part="card confirm-card" data-state={p.state} role={p.state === 'open' ? 'alertdialog' : undefined} aria-label={title}>
      <div class="ct">
        <i aria-hidden="true">
          <Icon d={p.state === 'approved' ? 'check' : p.state === 'open' ? 'edit' : 'x'} size={13} />
        </i>
        {title}
      </div>
      <ul>
        {p.items.map((it, i) => (
          <li key={i}>
            {it}
            {why(i) && <small part="confirm-reason">{why(i)}</small>}
            <Full label={it} fields={p.details?.[i]} />
          </li>
        ))}
      </ul>
      {p.state === 'open' ? (
        <div class="end">
          <button type="button" class="chip" disabled={p.disabled} onClick={() => p.onDecide(false)}>
            {s.cancel}
          </button>
          <button type="button" class="chip on strong" disabled={p.disabled} onClick={() => p.onDecide(true)}>
            {s.confirm}
          </button>
        </div>
      ) : null}
    </div>
  )
}
