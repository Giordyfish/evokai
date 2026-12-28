// What `show_on_page` marks, on pages laid out by real engines: one text, a whole section, everything between two
// texts; that the mark covers it all, stays in the window and never takes the neighbours.
//
//   node e2e/highlight.mjs [chromium,webkit] [screenshots folder]
import { mkdirSync } from 'node:fs'
import { build } from 'esbuild'
import { fileURLToPath } from 'node:url'
import * as engines from 'playwright'

const js = (
  await build({ entryPoints: [fileURLToPath(new URL('../src/page.ts', import.meta.url))], bundle: true, write: false, format: 'iife', globalName: 'page' })
).outputFiles[0].text
const rows = (n) => Array.from({ length: n }, (_, i) => `<tr><td>Store ${i + 1}</td><td>${(i + 1) * 137}</td></tr>`).join('')
const html = `<!doctype html><meta name=viewport content="width=device-width"><style>
body{margin:0;font:15px system-ui;background:#f6f6f8}header{position:sticky;top:0;height:56px;background:#fff;border-bottom:1px solid #ddd;z-index:2}
main{padding:24px;max-width:900px;margin:auto}.card{background:#fff;border:1px solid #ddd;border-radius:10px;padding:16px;margin:16px 0}
.two{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:16px}table{width:100%;border-collapse:collapse}td,th{padding:8px;text-align:left}</style>
<header>Shop</header><main><h1>Overview</h1>
<div class=two><div class=card id=sales><h2>Sales</h2><p>This month</p><strong>12,400</strong></div>
<div class=card id=returns><h2>Returns</h2><p>This month</p><strong>310</strong></div></div>
<div id=plain><h2>Deliveries</h2><p id=d1>On time: 96%</p><p id=d2>Late: 4%</p><h3>By carrier</h3><p id=d3>North 60, South 40</p>
<h2>Stock</h2><p id=s1>Low on 12 items</p></div>
<div class=card id=stores><h2>Stores</h2><table id=list><tr><th>Store</th><th>Orders</th></tr>${rows(8)}</table><p>Updated today</p></div>
<section id=long><h2>All stores</h2><table>${rows(60).replaceAll('Store', 'Point')}</table></section></main>`
const cases = [
  ['one text', { text: '12,400' }, ['#sales strong'], ['#returns']],
  ['a section by its title', { text: 'Sales', section: true }, ['#sales'], ['#returns']],
  ['a section by a figure in it', { text: '310', section: true }, ['#returns'], ['#sales']],
  ['a title without a box', { text: 'Deliveries', section: true }, ['#d1', '#d3'], ['#s1', '#stores']],
  ['a card with its table', { text: 'Stores', section: true }, ['#stores'], ['#s1']],
  ['a table by a row', { text: 'Store 5', section: true }, ['#list'], ['#s1']],
  ['from a row to another', { text: 'Store 2', to: 'Store 6' }, ['#list tr:nth-child(3)', '#list tr:nth-child(7)'], ['#list tr:nth-child(1)', '#list tr:nth-child(9)']],
  ['two cards in one mark', { text: 'Sales', to: 'Returns' }, ['#sales h2', '#returns h2'], ['#plain']],
  ['a section taller than the window', { text: 'All stores', section: true }, ['#long h2'], ['#stores']],
]
let bad = 0
const shots = process.argv[3]
if (shots) mkdirSync(shots, { recursive: true })
await Promise.all(
  (process.argv[2] ?? 'chromium,webkit').split(',').map(async (name) => {
    const browser = await engines[name].launch()
    await Promise.all(
      [1280, 390].map(async (width) => {
        const p = await browser.newPage({ viewport: { width, height: 760 }, reducedMotion: 'reduce' })
        await p.setContent(html)
        await p.addScriptTag({ content: `${js};window.page=page` })
        for (const [what, args, inside, outside] of cases) {
          const wrong = await p.evaluate(
            async ([args, inside, outside]) => {
              scrollTo(0, 0)
              const out = window.page.showOnPage(document.querySelector('main'), args, { label: 'Assistant' })
              for (let i = 0; i < 6; i++) await new Promise((r) => requestAnimationFrame(r))
              const marks = document.querySelectorAll('[data-evokai-mark]')
              if (marks.length !== 1) return [`${marks.length} marks`]
              const box = (e) => e.getBoundingClientRect()
              const m = box(marks[0])
              const wrong = []
              for (const s of inside) {
                const r = box(document.querySelector(s))
                if (r.top < m.top - 1 || Math.min(r.bottom, innerHeight - 4) > m.bottom + 1 || r.left < m.left - 1 || r.right > m.right + 1) wrong.push(`${s} is not inside`)
                if (r.top >= innerHeight || r.bottom <= 56) wrong.push(`${s} is not in view`)
              }
              for (const s of outside) {
                const r = box(document.querySelector(s))
                if (r.top < m.bottom - 12 && r.bottom > m.top + 12 && r.left < m.right - 12 && r.right > m.left + 12) wrong.push(`${s} is taken too`)
              }
              if (m.left < 0 || m.top < 0 || m.right > innerWidth || m.bottom > innerHeight) wrong.push('the mark leaves the window')
              if (!out.shown) wrong.push('nothing told to the agent')
              return wrong
            },
            [args, inside, outside],
          )
          if (shots) await p.screenshot({ path: `${shots}/${name}-${width}-${cases.findIndex((c) => c[0] === what)}.png` })
          for (const w of wrong) {
            bad++
            console.log(`BAD  ${name} ${width} ${what}: ${w}`)
          }
        }
        await p.close()
      }),
    )
    await browser.close()
  }),
)
console.log(`${cases.length} marks at 2 widths, ${bad} problems`)
process.exit(bad ? 1 : 0)
