import { defineElements, type EvokaiChatElement } from '../src/elements'
import { CSS } from '../src/styles'
import { fakeEvokai, tick } from './fake'

defineElements()

async function mounted(turns: Parameters<typeof fakeEvokai>[0], attrs: Record<string, string> = {}) {
  const evokai = fakeEvokai(turns)
  const el = document.createElement('evokai-chat') as EvokaiChatElement
  el.fetcher = evokai.fetch
  el.setAttribute('base-url', 'https://agents.test/agent')
  el.setAttribute('token-url', '/api/agent/token')
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v)
  document.body.append(el)
  await tick()
  const $ = (sel: string) => el.shadowRoot!.querySelector<HTMLElement>(sel)
  const $$ = (sel: string) => [...el.shadowRoot!.querySelectorAll<HTMLElement>(sel)]
  $('.launcher')!.click()
  await until(() => $('textarea'))
  return { el, evokai, $, $$ }
}

async function until(fn: () => unknown, ms = 1500) {
  const end = Date.now() + ms
  while (!fn()) {
    if (Date.now() > end) throw new Error('timed out')
    await tick(10)
  }
}

async function type($: (sel: string) => HTMLElement | null, text: string) {
  const box = $('textarea') as HTMLTextAreaElement
  box.value = text
  box.dispatchEvent(new Event('input', { bubbles: true }))
  await tick()
  box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
}

const QUESTION =
  "Vuoi l'elenco dei contratti con attivazione prevista a novembre 2026, quelli attivati negli ultimi 12 mesi, oppure dei contratti con attivazione prevista nei prossimi tre mesi?"

const ask = (other: boolean) => ({
  type: 'ask',
  askId: 'a1',
  question: QUESTION,
  options: ['Novembre 2026', 'Ultimi 12 mesi', 'Contratti con attivazione prevista nei prossimi tre mesi'],
  multiple: false,
  other,
})

afterEach(() => {
  document.body.innerHTML = ''
  localStorage.clear()
})

describe('<evokai-chat>: question cards', () => {
  test('the whole question and one option per row, with a field for an answer of the person own', async () => {
    const { $, $$ } = await mounted([[ask(true) as never]])
    await type($, 'Contratti')
    await until(() => $('[part~="ask-card"]'))
    expect($('[part~="ask-card"] .q')!.textContent).toBe(QUESTION)
    const opts = $$('[part~="ask-option"]')
    expect(opts.map((o) => o.textContent)).toEqual(['1Novembre 2026', '2Ultimi 12 mesi', '3Contratti con attivazione prevista nei prossimi tre mesi'])
    // One per row: the options are a column, each as wide as the card, and their text wraps.
    expect(opts.every((o) => o.parentElement!.classList.contains('opts'))).toBe(true)
    const css = CSS
    expect(css).toMatch(/\.opts\{display:flex;flex-direction:column/)
    expect(css).toMatch(/\.chip\.opt\{[^}]*width:100%[^}]*white-space:normal/)
    expect(css).toMatch(/\.q\{[^}]*overflow-wrap:anywhere/)
    // The free answer is there at once, no «Other» button to open it.
    expect($('[part~="ask-free"] input')).not.toBeNull()
  })

  test('the free answer is sent as the person answer', async () => {
    const { $, evokai } = await mounted([[ask(true) as never], [{ type: 'text', delta: 'Ecco.' }]])
    await type($, 'Contratti')
    await until(() => $('[part~="ask-free"] input'))
    const input = $('[part~="ask-free"] input') as HTMLInputElement
    input.value = 'quello dei contratti previsti'
    input.dispatchEvent(new Event('input', { bubbles: true }))
    await tick()
    ;($('[part~="ask-free"]') as HTMLFormElement).requestSubmit()
    await until(() => evokai.calls.filter((c) => c.url.endsWith('/v1/session/chat')).length === 2)
    expect(evokai.calls.filter((c) => c.url.endsWith('/v1/session/chat'))[1]!.body).toMatchObject({ text: 'quello dei contratti previsti' })
  })

  test('without other, the field is there only with free-answer="always"', async () => {
    const plain = await mounted([[ask(false) as never]])
    await type(plain.$, 'Contratti')
    await until(() => plain.$('[part~="ask-card"]'))
    expect(plain.$('[part~="ask-free"]')).toBeNull()
    document.body.innerHTML = ''
    const always = await mounted([[ask(false) as never]], { 'free-answer': 'always' })
    await type(always.$, 'Contratti')
    await until(() => always.$('[part~="ask-card"]'))
    expect(always.$('[part~="ask-free"] input')).not.toBeNull()
  })

  test('a chosen option shows as the person message, like a typed one', async () => {
    const { $, $$ } = await mounted([[ask(true) as never], [{ type: 'text', delta: 'Ecco.' }]])
    await type($, 'Contratti')
    await until(() => $$('[part~="ask-option"]').length === 3)
    $$('[part~="ask-option"]')[1]!.click()
    await until(() => $('.panel')!.textContent!.includes('Ecco.'))
    const bubbles = $$('[part~="user-bubble"]')
    expect(bubbles.map((b) => b.textContent)).toEqual(['Contratti', 'Ultimi 12 mesi'])
    expect(bubbles[1]!.className).toBe(bubbles[0]!.className)
    expect(bubbles[1]!.hasAttribute('data-answer')).toBe(true)
    expect($('[part~="answer-chip"]')).toBeNull()
  })
})

describe('<evokai-chat>: the regenerate button', () => {
  // A new list each time: the fake takes its turns out of it.
  const regenerable = (): Parameters<typeof fakeEvokai>[0] => [[{ type: 'text', delta: 'Fatto.' }, { type: 'done', conversationId: 'c1', reason: 'end_turn', regenerable: true } as never]]

  test('is there by default', async () => {
    const { $ } = await mounted(regenerable())
    await type($, 'Ciao')
    await until(() => $('[part~="regenerate"] button'))
  })

  test('regenerate="off" hides it', async () => {
    const { $ } = await mounted(regenerable(), { regenerate: 'off' })
    await type($, 'Ciao')
    await until(() => $('.panel')!.textContent!.includes('Fatto.') && !$('[part~="stop-button"]'))
    await tick(20)
    expect($('[part~="regenerate"]')).toBeNull()
  })
})

describe('<evokai-chat>: the stop button', () => {
  test('stops a turn whose tool is running: the send button comes back and the typed text can be sent', async () => {
    const { $, evokai } = await mounted([
      [{ type: 'text', delta: 'Preparo il file.' }, { type: 'tool', name: 'skill_run', status: 'start' } as never, { type: 'hang' } as never],
      [{ type: 'text', delta: 'Ecco i contratti previsti.' }],
    ])
    await type($, 'Fammi un Excel')
    await until(() => $('[part~="stop-button"]') && $('[part~="tool"]'))
    // The person types while it works, then stops it.
    const box = $('textarea') as HTMLTextAreaElement
    box.value = 'quello dei contratti previsti'
    box.dispatchEvent(new Event('input', { bubbles: true }))
    await tick()
    $('[part~="stop-button"]')!.click()
    await until(() => evokai.calls.some((c) => /\/turns\/[^/]+\/cancel$/.test(c.url)))
    await until(() => !$('[part~="stop-button"]'))
    expect($('[part~="tool"]')!.dataset.status).toBe('stopped')
    expect($('[part~="tool"]')!.textContent).toContain(', stopped')
    expect(($('textarea') as HTMLTextAreaElement).value).toBe('quello dei contratti previsti')
    ;($('[part~="send-button"]') as HTMLButtonElement).click()
    await until(() => $('.panel')!.textContent!.includes('Ecco i contratti previsti.'))
  })
})
