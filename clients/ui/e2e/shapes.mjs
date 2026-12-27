// The panel's shapes (floating, beside the page, wide), the small mode and the mark on the page, against the offline
// page (demo/fake.html). It starts its own dev server and checks what the pictures show.
//
//   node e2e/shapes.mjs [screenshots folder]
import { mkdirSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright'
import { createServer } from 'vite'

const out = process.argv[2] ?? 'test-results/shapes'
mkdirSync(out, { recursive: true })
const server = await createServer({ configFile: fileURLToPath(new URL('../demo/vite.config.ts', import.meta.url)), server: { port: 5176, strictPort: false }, logLevel: 'error' })
await server.listen()
const base = server.resolvedUrls.local[0]
const browser = await chromium.launch()
const wait = (ms) => new Promise((r) => setTimeout(r, ms))
const errors = []

async function page(name, query, viewport, scheme = 'light') {
  const p = await browser.newPage({ viewport, colorScheme: scheme })
  p.on('pageerror', (e) => errors.push(`${name}: ${e}`))
  for (let i = 0; i < 3; i++) {
    await p.goto(`${base}fake.html?scheme=${scheme}&${query}`)
    const ok = await p.waitForFunction(() => window.evokaiFake, null, { timeout: 15_000 }).then(() => true, () => false)
    await wait(300)
    if (ok && (await p.evaluate(() => !!window.evokaiFake).catch(() => false))) break
  }
  await p.addStyleTag({ content: 'body{padding-right:var(--evokai-chat-space,0)}' })
  const chat = p.locator('evokai-chat')
  const part = (x) => chat.locator(`[part~="${x}"]`)
  const check = (ok, what) => ok || errors.push(`${name}: ${what}`)
  return { p, chat, part, check, shot: (x = '') => p.screenshot({ path: `${out}/${name}${x}.png` }) }
}
const ask = async (box, text) => {
  await box.fill(text)
  await box.press('Enter')
}
const DESK = { width: 1100, height: 760 }
const GREET = 'greeting=Good morning, Marta. What are you working on?&conversations-url=/list'

const scenes = {
  async start() {
    const s = await page('start', GREET, DESK)
    await s.chat.evaluate((e) => e.open())
    await wait(900)
    await s.shot()
  },
  async float() {
    const s = await page('float', `${GREET}&scene=steps&steps=compact`, DESK)
    await s.chat.evaluate((e) => e.open())
    await wait(800)
    await ask(s.chat.locator('textarea'), 'What about order 1042?')
    await s.part('sources').waitFor()
    await wait(300)
    await s.shot()
  },
  async side() {
    const s = await page('side', `${GREET}&layout=side`, DESK, 'dark')
    await s.chat.evaluate((e) => e.open())
    await wait(800)
    await ask(s.chat.locator('textarea'), 'Which reason has the most returns?')
    await s.chat.locator('figure').first().waitFor()
    await wait(300)
    s.check((await s.p.evaluate(() => getComputedStyle(document.body).paddingRight)) === '408px', 'the page does not leave the room')
    await s.shot()
  },
  async wide() {
    const s = await page('wide', `${GREET}&layout=wide&scene=confirm`, DESK)
    await s.chat.evaluate((e) => e.open())
    await wait(800)
    await ask(s.chat.locator('textarea'), 'Refund order 1042')
    await s.part('confirm-card').waitFor()
    await s.part('menu-button').click()
    await wait(300)
    await s.shot()
  },
  async small() {
    const s = await page('small', 'scene=confirm', DESK)
    await s.part('launcher').hover()
    await wait(350)
    s.check((await s.part('voice-mini-action').count()) === 1, 'the launcher does not offer voice before the first opening')
    await s.shot('-actions')
    await s.part('small-action').click()
    await wait(300)
    await ask(s.part('small-input'), 'Refund order 1042')
    await s.part('confirm-card').waitFor()
    await wait(300)
    s.check((await s.chat.getAttribute('data-view')) === 'small', 'the panel opened')
    await s.shot()
  },
  async mark() {
    const s = await page('mark', 'scene=steps', DESK, 'dark')
    await s.chat.evaluate((e) => e.minimize())
    await wait(300)
    await ask(s.part('small-input'), 'What about order 1042?')
    await wait(500)
    await s.chat.evaluate((e) => e.show(document.querySelector('main'), { text: 'The Lighthouse Keeper' }))
    await wait(950)
    s.check((await s.p.locator('[data-evokai-mark]').count()) === 1, 'no mark on the page')
    await s.shot()
  },
  async select() {
    const s = await page('select', 'ask-selection', DESK)
    await s.p.locator('td', { hasText: 'A Field Guide to Moss' }).dblclick()
    await s.part('ask-selection').waitFor()
    await s.shot('-offer')
    await s.part('ask-selection').click()
    await wait(800)
    await ask(s.chat.locator('textarea'), 'Is it in stock?')
    await wait(500)
    s.check((await s.part('user-quote').count()) === 1, 'the quote is not in the message')
    await s.shot()
  },
  async phone() {
    const s = await page('phone', `${GREET}&scene=steps`, { width: 390, height: 844 })
    await s.chat.evaluate((e) => e.open())
    await wait(800)
    await ask(s.chat.locator('textarea'), 'What about order 1042?')
    await wait(600)
    await s.shot()
    await s.chat.evaluate((e) => e.show(document.querySelector('main'), { text: '1047' }))
    await wait(1100)
    s.check((await s.chat.getAttribute('data-view')) === 'small', 'the panel still covers the page')
    await s.shot('-small')
  },
}
const all = Object.values(scenes)
for (let i = 0; i < all.length; i += 4) await Promise.all(all.slice(i, i + 4).map((f) => f().catch((e) => errors.push(`${f.name}: ${e.message.split('\n')[0]}`))))
await browser.close()
await server.close()
if (errors.length) {
  console.error(`shapes: ${errors.join('; ')}`)
  process.exit(1)
}
console.log(`shapes: ok (${out})`)
