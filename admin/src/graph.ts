/**
 * A workflow as a drawing: where each step stands, the lines between them, and the small edits a person makes from
 * the drawing (a step changed, added after another, taken away). Pure: the page draws, the service checks.
 */
import type { WorkflowDefinition, WorkflowOutlineStep } from '@client/core/types'

import { WEEKDAYS, weekdayName } from './format'
import { num, t } from './i18n'
import { arrowsOf } from './workflows'

export const NODE_W = 236
export const NODE_H = 62
const GAP = 46
const SIDE = 150
export const START = '@start'
export const END = 'end'

export interface Box {
  id: string
  /** The centre, and the top. */
  x: number
  y: number
  w: number
  h: number
}
export interface Line {
  from: string
  to: string
  label: 'then' | 'else' | null
  path: string
  /** Where its label is written. */
  lx: number
  ly: number
}
export interface Drawing {
  boxes: Map<string, Box>
  lines: Line[]
  width: number
  height: number
}

/** The steps a step can go to, in order. */
function targets(s: WorkflowOutlineStep, below: string): Array<{ to: string; label: Line['label'] }> {
  const arrows = arrowsOf(s, below === END ? null : below)
  if (s.kind === 'condition') {
    const [a, b] = arrows
    if (a!.to === b!.to) return [{ to: a!.to, label: null }]
    return arrows.map((x) => ({ to: x.to, label: x.label as 'then' | 'else' }))
  }
  return [{ to: arrows[0]?.to ?? below, label: null }]
}

const R = 9
/** A line that goes down, across and down, with round corners. */
function down(x1: number, y1: number, x2: number, y2: number): string {
  if (Math.abs(x1 - x2) < 1) return `M${x1} ${y1}V${y2}`
  const m = y2 - GAP / 2
  const d = Math.sign(x2 - x1)
  return `M${x1} ${y1}V${m - R}Q${x1} ${m} ${x1 + d * R} ${m}H${x2 - d * R}Q${x2} ${m} ${x2} ${m + R}V${y2}`
}
/** A line that leaves from the right, goes down beside the steps it skips and comes back in from the right. */
function around(a: Box, b: Box, lane: number): string {
  const x1 = a.x + a.w / 2
  const y1 = a.y + a.h / 2
  const x2 = b.x + b.w / 2
  const y2 = b.y + b.h / 2
  return `M${x1} ${y1}H${lane - R}Q${lane} ${y1} ${lane} ${y1 + R}V${y2 - R}Q${lane} ${y2} ${lane - R} ${y2}H${x2}`
}

/**
 * Where everything stands. Steps go down by layers (jumps only go forward, so there is always one); the two ways of a
 * condition stand side by side when both lead somewhere of their own, and a way that only skips steps goes around them.
 */
export function draw(steps: WorkflowOutlineStep[], heightOf: (s: WorkflowOutlineStep) => number = () => NODE_H, widthOf: (s: WorkflowOutlineStep) => number = () => NODE_W): Drawing {
  const ids = [START, ...steps.map((s) => s.id), END]
  const at = new Map(ids.map((id, i) => [id, i]))
  const edges: Array<{ from: string; to: string; label: Line['label'] }> = [{ from: START, to: steps[0]?.id ?? END, label: null }]
  steps.forEach((s, i) => {
    for (const x of targets(s, steps[i + 1]?.id ?? END)) {
      // A target that does not exist (yet) or that goes back is one of the problems the service lists: it is not drawn.
      if ((at.get(x.to) ?? -1) > i + 1) edges.push({ from: s.id, ...x })
    }
  })
  const into = new Map<string, string[]>()
  for (const e of edges) into.set(e.to, [...(into.get(e.to) ?? []), e.from])
  const layer = new Map<string, number>([[START, 0]])
  const over = new Map<string, string>([[START, START]])
  const x = new Map<string, number>([[START, 0]])
  const meet = (a: string, b: string): string => {
    let p = a
    let q = b
    while (p !== q) {
      if (at.get(p)! > at.get(q)!) p = over.get(p)!
      else q = over.get(q)!
    }
    return p
  }
  for (const id of ids.slice(1)) {
    const from = (into.get(id) ?? []).filter((f) => layer.has(f))
    if (!from.length) {
      // Nothing leads here: it stands under the step written before it, without a line.
      const prev = ids[at.get(id)! - 1]!
      layer.set(id, (layer.get(prev) ?? 0) + 1)
      over.set(id, START)
      x.set(id, x.get(prev) ?? 0)
      continue
    }
    layer.set(id, Math.max(...from.map((f) => layer.get(f)!)) + 1)
    over.set(id, from.reduce(meet))
    if (from.length > 1) {
      x.set(id, x.get(over.get(id)!)!)
      continue
    }
    const p = from[0]!
    const ways = edges.filter((e) => e.from === p)
    const both = ways.length === 2 && ways.every((e) => into.get(e.to)!.length === 1)
    x.set(id, x.get(p)! + (both ? (ways[0]!.to === id ? -SIDE : SIDE) : 0))
  }
  const byId = new Map(steps.map((s) => [s.id, s]))
  const size = (id: string) => {
    const s = byId.get(id)
    return s ? { w: widthOf(s), h: heightOf(s) } : id === END ? { w: 76, h: 30 } : { w: NODE_W, h: NODE_H }
  }
  // Steps of the same layer never overlap.
  const rows = Math.max(...layer.values()) + 1
  const boxes = new Map<string, Box>()
  let y = 14
  for (let r = 0; r < rows; r++) {
    const row = ids.filter((id) => layer.get(id) === r).sort((a, b) => x.get(a)! - x.get(b)! || at.get(a)! - at.get(b)!)
    let tall = 0
    let right = -Infinity
    const placed = row.map((id) => {
      const s = size(id)
      const cx = Math.max(x.get(id)!, right + 24 + s.w / 2)
      right = cx + s.w / 2
      tall = Math.max(tall, s.h)
      return { id, x: cx, y, ...s }
    })
    const shift = placed.length ? placed.reduce((n, b) => n + x.get(b.id)! - b.x, 0) / placed.length : 0
    for (const b of placed) boxes.set(b.id, { ...b, x: b.x + shift })
    y += tall + GAP
  }
  const pad = 16
  const left = Math.min(...[...boxes.values()].map((b) => b.x - b.w / 2))
  for (const b of boxes.values()) b.x += pad - left
  const all = [...boxes.values()]
  let edge = Math.max(...all.map((b) => b.x + b.w / 2))
  const lines: Line[] = []
  for (const e of edges) {
    const a = boxes.get(e.from)!
    const b = boxes.get(e.to)!
    const skips = layer.get(e.to)! - layer.get(e.from)! > 1 && all.some((o) => o.id !== a.id && o.id !== b.id && o.y > a.y && o.y < b.y && Math.abs(o.x - a.x) < (o.w + 8) / 2)
    if (skips) {
      const beside = all.filter((o) => o.y >= a.y && o.y <= b.y)
      const lane = Math.max(...beside.map((o) => o.x + o.w / 2)) + 26 + 18 * lines.filter((l) => l.path.includes('H') && l.path.startsWith(`M${a.x + a.w / 2} `)).length
      edge = Math.max(edge, lane + 20)
      lines.push({ ...e, path: around(a, b, lane), lx: a.x + a.w / 2 + 26, ly: a.y + a.h / 2 - 9 })
    } else {
      // The label stands on the last stretch, which belongs to this line only.
      const straight = Math.abs(a.x - b.x) < 1
      lines.push({ ...e, path: down(a.x, a.y + a.h, b.x, b.y), lx: b.x, ly: straight ? (a.y + a.h + b.y) / 2 : b.y - GAP / 2 })
    }
  }
  return { boxes, lines, width: edge + pad, height: y - GAP + 14 }
}

type Step = Record<string, unknown>

/** The step of an id in a definition, inside the branches too. */
export function stepIn(steps: Step[], id: string): Step | null {
  for (const s of steps) {
    if (s.id === id) return s
    for (const b of (Array.isArray(s.branches) ? s.branches : []) as Array<{ steps?: Step[] }>) {
      const f = stepIn(b.steps ?? [], id)
      if (f) return f
    }
  }
  return null
}

const mapSteps = (steps: Step[], f: (list: Step[]) => Step[]): Step[] =>
  f(steps.map((s) => (Array.isArray(s.branches) ? { ...s, branches: (s.branches as Array<{ steps?: Step[] }>).map((b) => ({ ...b, steps: mapSteps(b.steps ?? [], f) })) } : s)))

/** A definition with some fields of a step changed; an empty value takes the field away. */
export function patchStep(d: WorkflowDefinition, id: string, patch: Step): WorkflowDefinition {
  const clean = (s: Step) => Object.fromEntries(Object.entries({ ...s, ...patch }).filter(([, v]) => v !== undefined && v !== ''))
  return { ...d, steps: mapSteps(d.steps, (l) => l.map((s) => (s.id === id ? clean(s) : s))) }
}

/** A definition without a step; the steps that jumped to it go to the one after it. */
export function dropStep(d: WorkflowDefinition, id: string): WorkflowDefinition {
  return {
    ...d,
    steps: mapSteps(d.steps, (l) => {
      const i = l.findIndex((s) => s.id === id)
      if (i < 0) return l
      const after = (l[i + 1]?.id as string | undefined) ?? END
      return l
        .filter((s) => s.id !== id)
        .map((s) => Object.fromEntries(Object.entries(s).map(([k, v]) => [k, ['next', 'then', 'else'].includes(k) && v === id ? after : v])))
    }),
  }
}

export const NEW_KINDS = ['agent', 'tool', 'condition', 'approval', 'wait', 'notify'] as const
export type NewKind = (typeof NEW_KINDS)[number]

/** A definition with a new step after another (first of all, after the start), and the new step's id. */
export function addStep(d: WorkflowDefinition, after: string, kind: NewKind, has: { agent?: string; tool?: string }): { definition: WorkflowDefinition; id: string } {
  let n = 1
  while (stepIn(d.steps, n === 1 ? kind : `${kind}_${n}`)) n++
  const id = n === 1 ? kind : `${kind}_${n}`
  const [server = 'server', tool = 'tool'] = (has.tool ?? '').split('/')
  const made: Step =
    kind === 'agent'
      ? { id, kind, agent: has.agent ?? 'agent', input: '{{ input }}' }
      : kind === 'tool'
        ? { id, kind, server, tool, arguments: {} }
        : kind === 'condition'
          ? { id, kind, if: 'true' }
          : kind === 'approval'
            ? { id, kind, question: t('wf.newQuestion') }
            : kind === 'wait'
              ? { id, kind, seconds: 3600 }
              : { id, kind, url: 'https://' }
  if (after === START) return { definition: { ...d, steps: [made, ...d.steps] }, id }
  let done = false
  const steps = mapSteps(d.steps, (l) => {
    const i = l.findIndex((s) => s.id === after)
    if (i < 0 || done) return l
    done = true
    // The step before jumped somewhere: the new one goes there in its place.
    const { next, ...before } = l[i]!
    return next === undefined ? [...l.slice(0, i + 1), made, ...l.slice(i + 1)] : [...l.slice(0, i), before, { ...made, next }, ...l.slice(i + 1)]
  })
  return { definition: { ...d, steps }, id }
}

export const EVERY = ['hour', 'day', 'week', 'month', 'custom'] as const
/** A schedule as a person picks it. `weekday` counts from Monday (0). */
export interface Schedule {
  every: (typeof EVERY)[number]
  /** `07:30`; of an hourly one only the minutes count. */
  time: string
  weekday: number
  day: number
  cron: string
}

/** A cron line as the fields of a form; one they cannot say is `custom`. */
export function readCron(cron: string): Schedule {
  const [m = '', h = '', dom = '', mon = '', dow = '', more] = cron.trim().split(/\s+/)
  const n = (v: string) => (/^\d+$/.test(v) ? Number(v) : null)
  const two = (v: number) => String(v).padStart(2, '0')
  const minute = n(m)
  const hour = n(h)
  const out: Schedule = { every: 'custom', time: `${two(hour ?? 8)}:${two(minute ?? 0)}`, weekday: ((n(dow) ?? 1) + 6) % 7, day: n(dom) ?? 1, cron }
  if (more !== undefined || mon !== '*' || minute === null) return out
  if (h === '*') return dom === '*' && dow === '*' ? { ...out, every: 'hour' } : out
  if (hour === null) return out
  if (dom === '*' && dow === '*') return { ...out, every: 'day' }
  if (dom === '*' && n(dow) !== null) return { ...out, every: 'week' }
  if (dow === '*' && n(dom) !== null) return { ...out, every: 'month' }
  return out
}

/** The cron line of a form's fields. */
export function writeCron(s: Schedule): string {
  if (s.every === 'custom') return s.cron
  const [h = 8, m = 0] = s.time.split(':').map(Number)
  if (s.every === 'hour') return `${m} * * * *`
  if (s.every === 'day') return `${m} ${h} * * *`
  if (s.every === 'week') return `${m} ${h} * * ${(s.weekday + 1) % 7}`
  return `${m} ${h} ${s.day} * *`
}

/** A cron line in words when it is a plain one (every day, a weekday, a day of the month, at an hour); else as it is. */
export function cronText(cron: string | null | undefined): string {
  const [m, h, dom, mon, dow, more] = (cron ?? '').trim().split(/\s+/)
  const n = (v: string | undefined) => (v && /^\d+$/.test(v) ? Number(v) : null)
  if (more || mon !== '*' || n(m) === null || (n(h) === null && h !== '*')) return cron ?? ''
  if (h === '*') return dom === '*' && dow === '*' ? t('wf.cron.hour', { m: num(n(m)!) }) : cron!
  const time = `${String(n(h)).padStart(2, '0')}:${String(n(m)).padStart(2, '0')}`
  if (dom === '*' && dow === '*') return t('wf.cron.day', { time })
  if (dom === '*' && n(dow) !== null) return t('wf.cron.week', { day: weekdayName(WEEKDAYS[(n(dow)! + 6) % 7]!), time })
  if (dow === '*' && n(dom) !== null) return t('wf.cron.month', { day: num(n(dom)!), time })
  return cron!
}
