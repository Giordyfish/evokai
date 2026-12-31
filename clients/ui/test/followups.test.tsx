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

const DONE = { type: 'done' as const, conversationId: 'c1', reason: 'end_turn' as const, followUps: true }

async function mounted(items: string[] | null, turns: Parameters<typeof fakeEvokai>[0]) {
  const evokai = fakeEvokai(turns)
  const asked: unknown[] = []
  const el = document.createElement('evokai-chat') as EvokaiChatElement
  el.fetcher = async (url, init) => {
    if (!String(url).endsWith('/v1/session/follow-ups')) return evokai.fetch(url, init)
    asked.push(JSON.parse(String(init?.body)))
    return new Response(JSON.stringify(items ? { items } : { error: 'internal', message: 'No.' }), { status: items ? 200 : 500, headers: { 'Content-Type': 'application/json' } })
  }
  el.setAttribute('base-url', 'https://agents.test/agent')
  el.setAttribute('token-url', '/api/agent/token')
  document.body.append(el)
  await tick()
  const $$ = (sel: string) => [...el.shadowRoot!.querySelectorAll<HTMLElement>(sel)]
  el.open()
  await until(() => $$('textarea').length)
  const said = () => evokai.calls.filter((c) => c.url.endsWith('/v1/session/chat')).map((c) => (c.body as { text: string }).text)
  return { el, $$, asked, said }
}

afterEach(() => {
  document.body.innerHTML = ''
  localStorage.clear()
})

describe('<evokai-chat>: questions to go on with', () => {
  test('show under the last answer, are sent by a press and go with the next message', async () => {
    const { el, $$, asked, said } = await mounted(['And in October?', 'Who are the top five?'], [
      [{ type: 'text', delta: 'September went well.' }, DONE],
      [{ type: 'text', delta: 'Better.' }, { ...DONE, followUps: false }],
    ])
    await el.send('How was September?')
    await until(() => $$('[part~="follow-up"]').length)
    expect(asked).toEqual([{ turnId: 'tt' }])
    const group = $$('[part~="follow-ups"]')[0]!
    expect(group.getAttribute('aria-label')).toBe('You could ask')
    expect($$('[part~="follow-up"]').map((b) => b.textContent)).toEqual(['And in October?', 'Who are the top five?'])
    $$('[part~="follow-up"]')[0]!.click()
    await until(() => said().length === 2)
    expect(said()).toEqual(['How was September?', 'And in October?'])
    expect($$('[part~="follow-up"]')).toHaveLength(0)
    expect(asked).toHaveLength(1)
  })

  test('a failure shows nothing and no error', async () => {
    const { el, $$, asked } = await mounted(null, [[{ type: 'text', delta: 'Fine.' }, DONE]])
    await el.send('Hello')
    await until(() => asked.length)
    await tick(20)
    expect($$('[part~="follow-ups"]')).toHaveLength(0)
    expect($$('[role="alert"]')).toHaveLength(0)
  })
})
