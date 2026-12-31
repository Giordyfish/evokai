import { EvokaiSession, type EvokaiEvent } from '@evokai/evokai-client/browser'
import { Recorder, recorderOf } from '../src/developer/record'
import { defineElements, type EvokaiChatElement } from '../src/elements'
import { fakeEvokai, tick } from './fake'

defineElements()

async function until(fn: () => unknown, ms = 1500) {
  const end = Date.now() + ms
  while (!fn()) {
    if (Date.now() > end) throw new Error('timed out')
    await tick(10)
  }
}

const TURN = [
  { type: 'text', delta: 'It is ' },
  { type: 'text', delta: 'on.' },
  { type: 'client_tool', callId: 'k1', name: 'light', args: { on: true }, wait: true },
  { type: 'error', code: 'model', message: 'Late.' },
  { type: 'done', conversationId: 'c1', reason: 'end_turn' as const },
]

afterEach(() => {
  document.body.innerHTML = ''
  localStorage.clear()
})

/** A chat whose token allows the panel or not. */
async function mounted(attribute: boolean, allowed: boolean) {
  const evokai = fakeEvokai([TURN as never])
  const el = document.createElement('evokai-chat') as EvokaiChatElement
  el.fetcher = async (url, init) => {
    const r = await evokai.fetch(url, init)
    if (!String(url).endsWith('/v1/session')) return r
    return new Response(JSON.stringify({ ...((await r.json()) as object), developer: allowed }), { headers: { 'Content-Type': 'application/json' } })
  }
  el.tools = { light: () => ({ lit: 1 }) }
  el.setAttribute('base-url', 'https://agents.test/agent')
  el.setAttribute('token-url', '/api/agent/token')
  el.toggleAttribute('developer', attribute)
  document.body.append(el)
  await tick()
  const $ = (sel: string) => el.shadowRoot!.querySelector<HTMLElement>(sel)
  el.open()
  await until(() => $('textarea'))
  return { el, $ }
}

describe('the developer panel', () => {
  test.each([
    [true, false],
    [false, true],
  ])('needs the page and the token (attribute %s, token %s)', async (attribute, allowed) => {
    const { $ } = await mounted(attribute, allowed)
    await tick(80)
    expect($('[part~="developer"]')).toBeNull()
  })

  test('shows the events, the tools, what was sent, the errors and the times', async () => {
    const { el, $ } = await mounted(true, true)
    await until(() => $('[part~="developer"]'))
    $('[part~="developer-toggle"]')!.click()
    await until(() => $('[role="tablist"]'))
    await el.send('Is the light on?')
    const view = async (tab: string) => {
      $(`[data-tab="${tab}"]`)!.click()
      await tick(150)
      return $('[part~="developer-view"]')!.textContent!
    }
    expect(await view('events')).toContain('text × 2')
    const tools = await view('tools')
    expect(tools).toContain('light')
    expect(tools).toContain('"lit": 1')
    expect(await view('sent')).toContain('Is the light on?')
    expect(await view('errors')).toContain('Late.')
    expect(await view('times')).toContain('end_turn')
    // Never the credential.
    const report = recorderOf(el.controller!.session).report()
    expect(report).not.toContain('"tok"')
    expect(report).not.toContain('Bearer')
    // The arrow keys go through the views.
    $('[data-tab="times"]')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }))
    await tick()
    expect($('[data-tab="events"]')!.getAttribute('aria-selected')).toBe('true')
  })

  test('keeps the last events only, and no content of the files', async () => {
    const f = fakeEvokai([[{ type: 'text', delta: 'ok' }]])
    const session = new EvokaiSession({ baseUrl: 'https://a.test/agent', token: { token: 't' }, fetch: f.fetch as never })
    const rec = new Recorder(session)
    await session.chat({ text: 'Look', files: [new File(['private'], 'a.txt', { type: 'text/plain' })] })
    expect(rec.sent!.attachments).toEqual([{ name: 'a.txt', mediaType: 'text/plain' }])
    for (let i = 0; i < 400; i++) session.ingest({ type: 'navigate', path: `/${i}`, turnId: 'x', seq: 1000 + i } as unknown as EvokaiEvent)
    expect(rec.entries).toHaveLength(300)
    rec.clear()
    expect(rec.entries).toHaveLength(0)
  })
})
