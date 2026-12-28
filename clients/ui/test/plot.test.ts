import { axisLabels, crosses, cut, meets, valueLabels, type Box, type Measure } from '../src/plot'

// A repeatable random sequence: a failure names its seed.
const random = (seed: number) => () => {
  seed = (seed + 0x6d2b79f5) | 0
  let t = Math.imul(seed ^ (seed >>> 15), 1 | seed)
  t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t
  return ((t ^ (t >>> 14)) >>> 0) / 4294967296
}
const measure: Measure = (text, size) => Math.ceil([...text].reduce((w, c) => w + ('ilj.,: '.includes(c) ? 0.3 : 'mwMW€'.includes(c) ? 0.9 : 0.6) * size, 0))
const WORDS = ['Nov 2025', 'January 2026', 'Q1', 'Mon', 'Back office', 'Replacement for a damaged parcel', '3', 'Harbour Street', '日本語']
const inside = (b: Box, w: number, h: number) => b.x >= 0 && b.x + b.w <= w && b.y >= 0 && b.y + b.h <= h

test('whatever the data and the width, no text meets another, leaves the drawing or sits on the line', () => {
  const wrong: string[] = []
  for (let seed = 0; seed < 4000; seed++) {
    const r = random(seed)
    const n = 1 + Math.floor(r() * 24)
    const width = 120 + Math.floor(r() * 800)
    const height = 150
    const scale = 10 ** Math.floor(r() * 8)
    const flat = r() < 0.15
    const points = Array.from({ length: n }, () => ({ label: WORDS[Math.floor(r() * WORDS.length)] as string, value: flat ? scale : Math.round((r() - 0.3) * scale) }))
    const xs = points.map((_, i) => (n === 1 ? width / 2 : 6 + (i * (width - 12)) / (n - 1)))
    const ys = points.map(() => 20 + r() * 80)
    const pts = xs.map((x, i) => ({ x, y: ys[i] as number }))
    const axis = axisLabels(points.map((p) => p.label), xs, width, height - 16, 11, measure)
    const values = valueLabels(points.map((p, i) => ({ i, text: new Intl.NumberFormat('it').format(p.value), below: r() < 0.3 })), pts, { width, top: 0, bottom: height - 22, size: 11, measure, line: [pts] })
    const all = [...axis, ...values]
    const bad = (what: string) => wrong.push(`seed ${seed}: ${what}`)
    if (axis.at(-1)?.i !== n - 1) bad('the last point has no label')
    all.forEach((a, k) => {
      if (!inside(a, width, height)) bad(`outside: ${a.text}`)
      if (all.slice(k + 1).some((b) => meets(a, b))) bad(`over another: ${a.text}`)
    })
    if (values.some((v) => pts.some((q, i) => i > 0 && crosses(pts[i - 1]!, q, v)))) bad('a value on the line')
  }
  expect(wrong).toEqual([])
})

test('thirteen months in a narrow panel: evenly spaced, from the first to the last', () => {
  const months = ['Nov 2025', 'Dic 2025', 'Gen 2026', 'Feb 2026', 'Mar 2026', 'Apr 2026', 'Mag 2026', 'Giu 2026', 'Lug 2026', 'Ago 2026', 'Set 2026', 'Ott 2026', 'Nov 2026']
  const at = (w: number) => axisLabels(months, months.map((_, i) => 6 + (i * (w - 12)) / 12), w, 0, 11, measure).map((t) => t.i)
  expect(at(336)).toEqual([0, 3, 6, 9, 12])
  expect(at(200)).toEqual([0, 6, 12])
  expect(at(1200)).toEqual(months.map((_, i) => i))
})

test('a text is cut only when it does not fit, and says so', () => {
  expect(cut('Reclami', 200, 11, measure)).toBe('Reclami')
  const short = cut('Replacement for a damaged parcel', 60, 11, measure)
  expect(short.endsWith('…')).toBe(true)
  expect(measure(short, 11)).toBeLessThanOrEqual(60)
})
