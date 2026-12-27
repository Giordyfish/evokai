/**
 * Where the texts of a chart go, from the real width of the drawing and the real width of every text. Nothing here
 * draws: the functions return boxes that never meet, never leave the drawing and never sit on the line, and a text
 * without room is left out (the figure over the chart and the pointer give every value).
 */
export interface Box {
  x: number
  y: number
  w: number
  h: number
}
export interface Pt {
  x: number
  y: number
}
/** The width of a text in pixels, at a font size. */
export type Measure = (text: string, size: number) => number
export interface Label extends Box {
  /** The point it belongs to. */
  i: number
  text: string
}

export const meets = (a: Box, b: Box, gap = 0): boolean => a.x < b.x + b.w + gap && b.x < a.x + a.w + gap && a.y < b.y + b.h + gap && b.y < a.y + a.h + gap

/** Whether a segment enters a box (Liang-Barsky). */
export function crosses(a: Pt, b: Pt, box: Box, gap = 0): boolean {
  const dx = b.x - a.x
  const dy = b.y - a.y
  let from = 0
  let to = 1
  for (const [p, q] of [
    [-dx, a.x - (box.x - gap)],
    [dx, box.x + box.w + gap - a.x],
    [-dy, a.y - (box.y - gap)],
    [dy, box.y + box.h + gap - a.y],
  ] as const) {
    if (p === 0) {
      if (q < 0) return false
      continue
    }
    const r = q / p
    if (p < 0) from = Math.max(from, r)
    else to = Math.min(to, r)
    if (from > to) return false
  }
  return true
}

/** The text, or its start with an ellipsis, within a width. */
export function cut(text: string, max: number, size: number, measure: Measure): string {
  if (measure(text, size) <= max) return text
  const chars = [...text]
  let lo = 0
  let hi = chars.length
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1
    if (measure(`${chars.slice(0, mid).join('').trimEnd()}…`, size) <= max) lo = mid
    else hi = mid - 1
  }
  return lo ? `${chars.slice(0, lo).join('').trimEnd()}…` : ''
}

const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v))

/**
 * The labels under the points: as many as fit at a regular step, the last one always, and the first one too when that
 * does not cost half of them.
 */
export function axisLabels(labels: string[], xs: number[], width: number, y: number, size: number, measure: Measure, gap = 10): Label[] {
  const n = labels.length
  if (!n) return []
  const most = n === 1 ? width : Math.max(56, width * 0.3)
  const all = labels.map((l) => cut(l, Math.min(width, most), size, measure))
  const at = (i: number): Label => {
    const w = measure(all[i] as string, size)
    return { i, text: all[i] as string, x: clamp((xs[i] as number) - w / 2, 0, Math.max(0, width - w)), y, w, h: size * 1.3 }
  }
  const fits: Array<{ step: number; ticks: Label[] }> = []
  for (let step = 1; step <= n; step++) {
    const ticks: Label[] = []
    for (let i = n - 1; i >= 0; i -= step) ticks.unshift(at(i))
    if (ticks.every((t, k) => !k || (ticks[k - 1] as Label).x + (ticks[k - 1] as Label).w + gap <= t.x)) fits.push({ step, ticks })
  }
  const best = fits[0]?.ticks ?? [at(n - 1)]
  const whole = fits.find((f) => (n - 1) % f.step === 0)?.ticks
  return (whole && whole.length * 2 >= best.length && (whole.length > 2 || best.length < 3) ? whole : best).filter((t) => t.text)
}

/**
 * The values written beside their points, in order of importance: each one over or under its point, moved sideways when
 * that frees it, or left out.
 */
export function valueLabels(
  wanted: Array<{ i: number; text: string; below?: boolean }>,
  pts: Pt[],
  o: { width: number; top: number; bottom: number; size: number; measure: Measure; line?: Pt[][]; solid?: Box[]; away?: number },
): Label[] {
  const out: Label[] = []
  const h = o.size * 1.2
  const away = o.away ?? 8
  for (const { i, text, below } of wanted) {
    const p = pts[i]
    const w = o.measure(text, o.size)
    if (!p || w > o.width) continue
    const over = p.y - away - h
    const under = p.y + away
    const boxes = (below ? [under, over] : [over, under]).flatMap((y) => [p.x - w / 2, p.x - w + 6, p.x - 6].map((x) => ({ x: clamp(x, 0, o.width - w), y, w, h })))
    const free = boxes.find(
      (b) =>
        b.y >= o.top &&
        b.y + b.h <= o.bottom &&
        !out.some((x) => meets(x, b, 6)) &&
        !o.solid?.some((x) => meets(x, b, 1)) &&
        !o.line?.some((l) => l.some((q, k) => k > 0 && crosses(l[k - 1] as Pt, q, b, 2))),
    )
    if (free) out.push({ ...free, i, text })
  }
  return out
}
