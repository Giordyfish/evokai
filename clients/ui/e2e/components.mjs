// The components of an answer in the built chat, on a page with a strict Content-Security-Policy (no inline styles or
// scripts), as a page that loads them by pieces and as a single file: what is downloaded and when, that nothing goes
// to another address, the look, the keyboard, a window over the chat, a reload, narrow panels.
//
//   npm run build && node e2e/components.mjs [screenshots folder] [chromium,webkit]
import { mkdirSync, readFileSync } from 'node:fs'
import { createServer } from 'node:http'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'
import * as engines from 'playwright'

const out = process.argv[2] ?? 'test-results/components'
mkdirSync(out, { recursive: true })
const here = (p) => fileURLToPath(new URL(p, import.meta.url))
const samples = JSON.parse(readFileSync(here('../test/components.json'), 'utf8'))
const PICTURE = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 4 3"><rect width="4" height="3" fill="#b9c4a0"/></svg>'
const drawn = JSON.parse(JSON.stringify(samples).replace(/https:[^"]*\.jpg/g, '/plate.svg').replace(/https:[^"]*\/(\w+)\.webm/g, '/$1.wav'))
// A second of a low tone, for the audio player.
const tone = Buffer.alloc(44 + 8000, 128)
tone.write('RIFF', 0)
tone.writeUInt32LE(36 + 8000, 4)
tone.write('WAVEfmt ', 8)
for (const [at, v] of [[16, 16], [24, 8000], [28, 8000], [40, 8000]]) tone.writeUInt32LE(v, at)
for (const [at, v] of [[20, 1], [22, 1], [32, 1], [34, 8]]) tone.writeUInt16LE(v, at)
tone.write('data', 36)
for (let i = 0; i < 8000; i++) tone[44 + i] = 128 + 60 * Math.sin((i * 220 * 2 * Math.PI) / 8000)

// The page's own script: the chat with a scripted Evokai. The question names the components to answer with.
const app = `
import { defineElements } from '@evokai/evokai-ui'
SINGLE
defineElements()
const usage = { dayPct: 1, monthPct: 1, companyPct: 1, monthOut: false }
const json = (b) => new Response(JSON.stringify(b), { status: 200, headers: { 'Content-Type': 'application/json' } })
const SAMPLES = ${JSON.stringify(drawn)}
// A picture of another site (the same server under another name).
SAMPLES.push({ type: 'component', component: 'far', drawn: 'image', id: 'far', props: { url: location.origin.replace('127.0.0.1', 'localhost') + '/plate.svg?q=42', alt: 'A plate' }, text: 'A plate' })
const parts = (q) => q.split(' ').flatMap((n) => SAMPLES.filter((x) => x.component === n)).map((x) => ({ ...x, component: x.drawn ?? x.component }))
const kept = () => JSON.parse(sessionStorage.kept ?? '[]')
let seq = 0
document.querySelector('evokai-chat').fetcher = async (input, init) => {
  const url = String(input), at = Date.now() / 1000 + 600
  if (url.endsWith('/token')) return json({ token: 'tok', conversationId: 'c1', expiresAt: at, usage, suggestions: [] })
  if (url.endsWith('/v1/session')) return json({ conversationId: 'c1', agent: 'helper', expiresAt: at, usage, memories: [], memory: { mode: 'off', consent: 'unknown', active: false, ask: false } })
  if (url.endsWith('/v1/session/conversation')) return json({ messages: kept().flatMap((q, i) => [{ id: 'u' + i, turnId: 't' + i, role: 'user', text: q, events: [], feedback: null }, { id: 'a' + i, turnId: 't' + i, role: 'assistant', text: 'Here it is.', feedback: null, events: [{ type: 'text', delta: 'Here it is.' }, ...parts(q)] }]), pending: null, lastSeq: 2 * kept().length, runningTurnId: null })
  if (url.endsWith('/v1/session/chat')) {
    const q = JSON.parse(init.body).text
    sessionStorage.kept = JSON.stringify([...kept(), q])
    const events = [{ type: 'conversation', id: 'c1', turnStarted: true }, { type: 'text', delta: 'Here it is.' }, ...parts(q), { type: 'done', conversationId: 'c1', reason: 'end_turn' }]
    return new Response(events.map((e) => 'event: ' + e.type + '\\ndata: ' + JSON.stringify({ turnId: 't' + kept().length, seq: ++seq, ...e }) + '\\n\\n').join(''), { status: 200, headers: { 'Content-Type': 'text/event-stream' } })
  }
  return json({})
}
`
const bundle = async (single) =>
  (
    await build({
      stdin: { contents: app.replace('SINGLE', single ? "import '@evokai/evokai-ui/components'" : ''), resolveDir: here('..') },
      alias: { '@evokai/evokai-ui': here('../dist/index.js'), '@evokai/evokai-ui/components': here('../dist/components.js') },
      logLevel: 'error', bundle: true, minify: true, write: false, format: 'esm', outdir: '/', entryNames: single ? 'single' : 'app', splitting: !single,
    })
  ).outputFiles
const files = new Map([...(await bundle(false)), ...(await bundle(true))].map((f) => [f.path, f.text]))
const page = (js) => `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Shop</title></head><body><h1>Shop</h1><evokai-chat base-url="/agent" token-url="/api/token" title="Ada"></evokai-chat><script type="module" src="/${js}.js"></script></body></html>`
const server = createServer((req, res) => {
  const path = new URL(req.url, 'http://x').pathname
  const js = files.get(path)
  if (path === '/call.wav') return res.writeHead(200, { 'Content-Type': 'audio/wav', 'Content-Length': tone.length }).end(tone)
  if (path === '/plate.svg') return res.writeHead(200, { 'Content-Type': 'image/svg+xml' }).end(PICTURE)
  if (!js && !['/app', '/single'].includes(path)) return res.writeHead(404).end()
  res.writeHead(200, {
    'Content-Type': js ? 'text/javascript' : 'text/html',
    'Content-Security-Policy': "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data: http://localhost:*; media-src 'self'; base-uri 'none'; form-action 'none'",
  })
  res.end(js ?? page(path.slice(1)))
})
await new Promise((r) => server.listen(0, '127.0.0.1', r))
const origin = `http://127.0.0.1:${server.address().port}`

const wrong = []
const is = (ok, what) => (ok ? undefined : wrong.push(what))
for (const name of (process.argv[3] ?? 'chromium').split(',')) {
  const browser = await engines[name].launch()
  for (const kind of ['app', 'single']) {
    const say = (what) => `${name}, ${kind}: ${what}`
    const p = await (await browser.newContext({ viewport: { width: 1200, height: 900 }, reducedMotion: 'reduce' })).newPage()
    // A headless Chrome without on-device speech ends the page that asks for it: this page has no microphone.
    await p.addInitScript(() => {
      for (const k of ['SpeechRecognition', 'webkitSpeechRecognition']) Object.defineProperty(window, k, { value: undefined })
    })
    const got = []
    // What the page makes in its own memory is no request (WebKit reports a `blob:` address too).
    p.on('request', (r) => /^(data:|blob:)/.test(r.url()) || got.push(r.url()))
    p.on('pageerror', (e) => wrong.push(say(e)))
    p.on('console', (m) => m.type() === 'error' && !/favicon|404/.test(m.text()) && !/style/i.test(m.text()) && wrong.push(say(m.text())))
    await p.goto(`${origin}/${kind}`)
    const chat = p.locator('evokai-chat')
    const ask = async (q) => {
      await p.waitForTimeout(50)
      const n = await chat.locator('.msg.assistant').count()
      await chat.locator('textarea.box, .composer textarea, textarea').last().fill(q)
      await p.keyboard.press('Enter')
      await chat.locator('.msg.assistant').nth(n).waitFor()
      await p.waitForFunction(() => !document.querySelector('evokai-chat').hasAttribute('data-busy'))
      await p.waitForFunction(() => !document.querySelector('evokai-chat').shadowRoot.querySelector('.cwait'))
    }
    await chat.locator('.launcher').first().click()
    await chat.locator('textarea').last().waitFor()
    await ask('hello')
    const before = got.length
    is(kind === 'single' ? got.filter((u) => u.endsWith('.js')).length === 1 : got.filter((u) => u.endsWith('.js')).length < files.size - 1, say('the components came before they were needed'))
    await ask('steps')
    await chat.locator('[data-component=steps]').waitFor()
    const first = got.length - before
    is(kind === 'single' ? first === 0 : first > 0 && first <= 8, say(`${first} files for the first component`))
    const n = got.length
    await ask('timeline')
    is(got.length === n, say('a second component of the same group downloaded again'))
    // The look came with it, without inline styles.
    const look = await chat.locator('[data-component=steps] .c-card').evaluate((el) => ({ pad: getComputedStyle(el).paddingTop, r: getComputedStyle(el).borderTopLeftRadius, panel: getComputedStyle(el.getRootNode().querySelector('.panel')).position }))
    is(look.pad === '16px' && look.r === '16px' && look.panel !== 'static', say(`no look: ${JSON.stringify(look)}`))

    // A form with the keyboard alone.
    await ask('form')
    const form = chat.locator('[data-component=form]')
    await form.getByLabel('Company').focus()
    await p.keyboard.press('Tab')
    is(await form.getByLabel('E-mail').evaluate((el) => el.getRootNode().activeElement === el), say('Tab does not reach the e-mail'))
    await p.keyboard.type('ada')
    await form.getByRole('button', { name: 'Ask for the visit' }).press('Enter')
    is((await form.getByLabel('E-mail').getAttribute('aria-invalid')) === 'true', say('a wrong e-mail is not said'))
    is(await form.getByLabel('E-mail').evaluate((el) => el.getRootNode().activeElement === el), say('the focus does not go to what is wrong'))
    await p.keyboard.press('End')
    await p.keyboard.type('@example.com')
    // The month under the date: opened, moved in and chosen with the keys.
    await form.locator('[data-field=day] button').first().press('Enter')
    await p.waitForFunction(() => document.querySelector('evokai-chat').shadowRoot.activeElement?.closest('.c-cal'))
    await p.keyboard.press('ArrowRight')
    await p.keyboard.press('Enter')
    const day = await form.locator('[data-field=day] input').inputValue()
    is(/^\d+\/\d+\/\d{4}$/.test(day), say(`no day chosen: «${day}»`))
    await p.screenshot({ path: `${out}/${name}-${kind}-form.png` })
    await form.getByRole('button', { name: 'Ask for the visit' }).press('Enter')
    await chat.locator('.c-closed').first().waitFor()

    // A window over the chat: Escape closes it alone and gives the focus back.
    await ask('dialog')
    const open = chat.getByRole('button', { name: 'Read the terms' })
    await open.press('Enter')
    await chat.locator('dialog[open]').waitFor()
    await p.screenshot({ path: `${out}/${name}-${kind}-dialog.png` })
    await p.keyboard.press('Escape')
    await chat.locator('dialog[open]').waitFor({ state: 'detached' })
    is(await chat.locator('.panel').isVisible(), say('Escape closed the chat too'))
    is(await open.evaluate((el) => el.getRootNode().activeElement === el), say('the focus is lost after the window'))

    // Several cards in one answer, a narrow kanban moved with its menu.
    await ask('product order customer shipment')
    is((await chat.locator('.cardrow').count()) === 1, say('the cards do not share a row'))
    await p.screenshot({ path: `${out}/${name}-${kind}-cards.png` })
    await ask('kanban')
    await chat.locator('[data-component=kanban] select').first().selectOption({ label: 'Shipped' })
    is(await chat.locator('[data-component=kanban]').getByRole('button', { name: 'Save' }).isVisible(), say('no way to save the moves'))
    await p.screenshot({ path: `${out}/${name}-${kind}-kanban.png` })

    // A recording plays with the keyboard; a film that is not there says so.
    await ask('audio video')
    const player = chat.locator('[data-component=audio]')
    await player.getByRole('button', { name: /^Play/ }).press('Enter')
    await player.getByRole('button', { name: /^(Pause|Stop)/ }).waitFor()
    await player.getByRole('button', { name: /^Play/ }).waitFor()
    await chat.locator('[data-component=video]', { hasText: 'cannot be played' }).waitFor()

    // A picture of another site: nothing is asked until the person presses, then the keyboard goes on from it.
    await ask('far')
    const held = chat.locator('.c-held').last()
    await held.waitFor()
    await p.waitForTimeout(100)
    is(!got.some((u) => u.includes('q=42')), say('a picture of another site loaded by itself'))
    await p.screenshot({ path: `${out}/${name}-${kind}-held.png` })
    await held.press('Enter')
    await chat.locator('.c-zoom img[src*="q=42"]').waitFor()
    await p.waitForFunction(() => document.querySelector('evokai-chat').shadowRoot.activeElement?.matches('.c-zoom'))
    const asked = () => got.filter((u) => u.includes('q=42')).length
    // The engine tells of a request a moment after it starts.
    for (let i = 0; i < 40 && !asked(); i++) await p.waitForTimeout(50)
    is(asked() > 0, say('the picture did not load after the press'))

    // All of them, at the width of a small phone and wide: nothing wider than the panel.
    await ask(samples.map((x) => x.component).join(' '))
    for (const width of [320, 390, 768, 1200]) {
      await p.setViewportSize({ width, height: 900 })
      await p.waitForTimeout(100)
      const over = await chat.locator('.msg.assistant').last().evaluate((el) => {
        const room = el.closest('.list, .msgs, .thread')?.getBoundingClientRect() ?? el.getBoundingClientRect()
        return [...el.querySelectorAll('.c')].filter((c) => !c.closest('.cardrow') && c.getBoundingClientRect().right > room.right + 1).map((c) => c.dataset.component)
      })
      is(!over.length, say(`wider than the panel at ${width}: ${over}`))
    }
    await p.setViewportSize({ width: 1200, height: 900 })

    // The conversation again after a reload.
    await p.waitForTimeout(200)
    const all = await chat.locator('[data-component]').count()
    await p.reload()
    await chat.locator('.panel, .launcher').first().waitFor()
    if (!(await chat.locator('.panel').isVisible())) await chat.locator('.launcher').first().click()
    await chat.locator('[data-component=kanban]').last().waitFor()
    await p.waitForFunction(() => !document.querySelector('evokai-chat').shadowRoot.querySelector('.cwait'))
    await p.waitForTimeout(200)
    const again = await chat.locator('[data-component]').count()
    is(again === all, say(`${all} components, ${again} after a reload`))
    is((await chat.locator('.c-closed').first().innerText()).includes('Sent'), say('a form that was sent does not say so after a reload'))
    const out_ = got.filter((u) => !u.startsWith(origin) && !u.includes('q=42'))
    is(!out_.length, say(`went elsewhere: ${out_}`))
    await p.context().close()
  }
  await browser.close()
}
server.close()
for (const w of wrong) console.log(`BAD  ${w}`)
console.log(`${wrong.length} problems`)
process.exit(wrong.length ? 1 : 0)
