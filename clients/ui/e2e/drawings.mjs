// Every drawing of the chat (demo/cases.ts) and every component of an answer (test/components.json, as they are and
// with data that is hard to fit, demo/components.tsx) at every width from a small phone to a wide panel, at three text
// sizes: no text over another, cut or outside. This is what keeps a chart readable whatever the data.
//
//   node e2e/drawings.mjs [screenshots folder] [chromium,webkit]      (the CI runs both engines)
import { mkdirSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import * as engines from 'playwright'
import { createServer } from 'vite'
import { audit } from './audit.mjs'

const out = process.argv[2] ?? 'test-results/drawings'
mkdirSync(out, { recursive: true })
const server = await createServer({ configFile: fileURLToPath(new URL('../demo/vite.config.ts', import.meta.url)), server: { port: 5177, strictPort: false }, logLevel: 'error' })
await server.listen()
const widths = Array.from({ length: 39 }, (_, i) => 240 + i * 18)
const seen = new Map()
let texts = 0
await Promise.all(
  (process.argv[3] ?? 'chromium').split(',').map(async (name) => {
    const browser = await engines[name].launch()
    for (const page of ['drawings', 'components']) {
      const p = await browser.newPage({ viewport: { width: 1000, height: 900 }, reducedMotion: 'reduce' })
      p.on('pageerror', (e) => seen.set(`${name}: ${e}`, ''))
      await p.goto(`${server.resolvedUrls.local[0]}${page}.html`)
      await p.waitForFunction(() => window.draw)
      await p.evaluate(`window.audit = ${audit}`)
      for (const font of [16, 20, 24])
        for (const w of widths) {
          const r = await p.evaluate(
            async ([w, font]) => {
              window.draw(w, font)
              for (let i = 0; i < 4; i++) await new Promise((r) => requestAnimationFrame(r))
              const at = document.getElementById('at').shadowRoot.querySelector('.msg')
              const read = (els, how) => els.map((el) => ({ ...window.audit(el), what: (el.dataset.name ?? el.querySelector('.vt,.q,.ct')?.textContent ?? el.className) + how }))
              const closed = read([...at.children], '')
              // The cards with something to open, once more with it open.
              const folds = [...at.querySelectorAll('details:not([open])')]
              for (const d of folds) d.open = true
              await new Promise((r) => requestAnimationFrame(r))
              const opened = read([...at.children].filter((el) => folds.some((d) => el.contains(d))), ' (open)')
              for (const d of folds) d.open = false
              return [...closed, ...opened]
            },
            [w, font],
          )
          for (const x of r) {
            texts += x.texts
            for (const y of x.wrong) seen.set(`${name} ${x.what}: ${y}`, [...(seen.get(`${name} ${x.what}: ${y}`) || []), `${w}/${font}`])
          }
          if (font === 16 && [240, 330, 402, 708].includes(w)) {
            // In parts: an engine refuses a picture taller than 32767 pixels, and all the components in a narrow column are.
            const height = await p.evaluate(() => document.documentElement.scrollHeight)
            for (let y = 0, i = 1; y < height; y += 16_000, i++)
              await p.screenshot({ path: `${out}/${name}-${page}-${w}${height > 16_000 ? `-${i}` : ''}.png`, fullPage: true, clip: { x: 0, y, width: 1000, height: Math.min(16_000, height - y) } })
          }
        }
      await p.close()
    }
    await browser.close()
  }),
)
await server.close()
for (const [k, v] of seen) console.log(`BAD  ${k}  (${v.length} times, ${v.slice(0, 4).join(' ')})`)
console.log(`${texts} texts measured, ${seen.size} problems`)
process.exit(seen.size ? 1 : 0)
