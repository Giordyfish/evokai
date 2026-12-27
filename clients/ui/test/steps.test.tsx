import type { Part } from '@evokai/evokai-client/browser'
import { defineElements, type EvokaiChatElement } from '../src/elements'
import { toolRepeats } from '../src/panel'
import { fakeEvokai, tick } from './fake'

defineElements()

async function until(fn: () => unknown, ms = 1500) {
  const end = Date.now() + ms
  while (!fn()) {
    if (Date.now() > end) throw new Error('timed out')
    await tick(10)
  }
}

afterEach(() => {
  document.body.innerHTML = ''
  localStorage.clear()
})

const tool = (name: string, status: 'start' | 'done' | 'error' = 'done', extra: Record<string, unknown> = {}): Part => ({ kind: 'tool', name, status, ...extra }) as Part

describe('toolRepeats', () => {
  test('folds runs of the same plain tool, and nothing else', () => {
    const parts: Part[] = [
      tool('run_code'),
      tool('list'),
      tool('list'),
      tool('list', 'start'),
      { kind: 'text', text: 'x' },
      tool('list'),
      tool('other'),
      tool('other', 'done', { client: true }),
      tool('other', 'done', { client: true }),
      tool('shown', 'done', { args: { a: 1 } }),
      tool('shown', 'done', { args: { a: 2 } }),
      tool('card'),
      tool('card'),
    ]
    expect(toolRepeats(parts, (n) => n === 'card')).toEqual([1, 3, 0, 0, 1, 1, 1, 1, 1, 1, 1, 1, 1])
  })
})

describe('<evokai-chat>: steps', () => {
  test('a program calling a tool in a loop shows one line with a count, and every step has a human label', async () => {
    const loop = Array.from({ length: 37 }, () => [
      { type: 'tool', name: 'registry_list', status: 'start' },
      { type: 'tool', name: 'registry_list', status: 'done' },
    ]).flat()
    const evokai = fakeEvokai([
      [
        { type: 'tool', name: 'run_code', status: 'start' },
        ...loop,
        { type: 'tool', name: 'run_code', status: 'done' },
        { type: 'tool', name: 'skill_run', status: 'start' },
        { type: 'tool', name: 'skill_run', status: 'done' },
        { type: 'tool', name: 'some_unlabelled_tool', status: 'start' },
        { type: 'tool', name: 'some_unlabelled_tool', status: 'done' },
        { type: 'text', delta: 'Fatto.' },
      ] as never,
    ])
    const el = document.createElement('evokai-chat') as EvokaiChatElement
    el.fetcher = evokai.fetch
    el.setAttribute('base-url', 'https://agents.test/agent')
    el.setAttribute('token-url', '/api/agent/token')
    el.setAttribute('locale', 'it')
    el.toolLabels = { registry_list: 'Scorro l’anagrafica' }
    document.body.append(el)
    await tick()
    const $ = (sel: string) => el.shadowRoot!.querySelector<HTMLElement>(sel)
    const $$ = (sel: string) => [...el.shadowRoot!.querySelectorAll<HTMLElement>(sel)]
    $('.launcher')!.click()
    await until(() => $('textarea'))
    const box = $('textarea') as HTMLTextAreaElement
    box.value = 'Contratti di novembre'
    box.dispatchEvent(new Event('input', { bubbles: true }))
    await tick()
    box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
    await until(() => $('.panel')!.textContent!.includes('Fatto.'))
    const lines = $$('[part~="tool"]')
    // Never a raw tool name: the app's label, Evokai's own, or a generic one (the name stays in data-tool).
    expect(lines.map((l) => l.textContent)).toEqual(['Elaboro i dati', 'Scorro l’anagrafica · 37 volte', 'Preparo il file', 'Uso uno strumento'])
    expect(lines[3]!.dataset.tool).toBe('some_unlabelled_tool')
    expect(lines[1]!.dataset.count).toBe('37')
    expect(lines[1]!.dataset.status).toBe('done')
  })
})

describe('<evokai-chat>: steps="compact"', () => {
  async function mounted(turn: unknown[], attrs: Record<string, string>) {
    const evokai = fakeEvokai([turn as never])
    const el = document.createElement('evokai-chat') as EvokaiChatElement
    el.fetcher = evokai.fetch
    el.setAttribute('base-url', 'https://agents.test/agent')
    el.setAttribute('token-url', '/api/agent/token')
    el.setAttribute('locale', 'it')
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v)
    // The page handles the move (no real navigation in the test).
    el.addEventListener('navigate', (e) => e.preventDefault())
    el.toolLabels = { registry_list: 'Scorro l’anagrafica', agencies: 'Leggo il cruscotto' }
    document.body.append(el)
    await tick()
    const $ = (sel: string) => el.shadowRoot!.querySelector<HTMLElement>(sel)
    const $$ = (sel: string) => [...el.shadowRoot!.querySelectorAll<HTMLElement>(sel)]
    $('.launcher')!.click()
    await until(() => $('textarea'))
    const box = $('textarea') as HTMLTextAreaElement
    box.value = 'Contratti di novembre'
    box.dispatchEvent(new Event('input', { bubbles: true }))
    await tick()
    box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
    return { $, $$ }
  }
  const steps = [
    { type: 'tool', name: 'agencies', status: 'start' },
    { type: 'tool', name: 'agencies', status: 'done' },
    { type: 'navigate', path: '/backend/registry' },
    { type: 'tool', name: 'registry_list', status: 'start' },
    { type: 'tool', name: 'registry_list', status: 'done' },
    { type: 'tool', name: 'registry_list', status: 'start' },
    { type: 'tool', name: 'registry_list', status: 'done' },
    { type: 'tool', name: 'skill_run', status: 'start' },
  ]
  const shown = (el: HTMLElement) => !el.closest('[hidden]')

  test('while the turn runs: every step on an open thread, the one in progress last', async () => {
    const { $, $$ } = await mounted([...steps, { type: 'hang' }], { steps: 'compact' })
    await until(() => $$('[part~="tool"]').some((l) => l.dataset.tool === 'skill_run'))
    expect($('[part~="steps-toggle"]')).toBeNull()
    const visible = $$('[part~="tool"]').filter(shown)
    expect(visible.map((l) => l.textContent)).toEqual(['Leggo il cruscotto', '/backend/registry', 'Scorro l’anagrafica · 2 volte', 'Preparo il file…'])
    expect(visible.at(-1)!.dataset.status).toBe('start')
  })

  test('a step that failed and then worked says it was tried again, not that it failed', async () => {
    const { $, $$ } = await mounted(
      [
        { type: 'tool', name: 'agencies', status: 'start' },
        { type: 'tool', name: 'agencies', status: 'error' },
        { type: 'tool', name: 'registry_list', status: 'start' },
        { type: 'tool', name: 'registry_list', status: 'error' },
        { type: 'tool', name: 'agencies', status: 'start' },
        { type: 'tool', name: 'agencies', status: 'done' },
        { type: 'text', delta: 'Ecco.' },
      ],
      { steps: 'compact' },
    )
    await until(() => $('.panel')!.textContent!.includes('Ecco.'))
    expect($$('[part~="tool"]').map((l) => [l.textContent, l.dataset.status])).toEqual([
      ['Leggo il cruscotto, riprovato', 'retried'],
      ['Scorro l’anagrafica, non riuscito', 'error'],
      ['Leggo il cruscotto', 'done'],
    ])
  })

  test('once the turn ends, every step is in the closed list above the answer', async () => {
    const { $, $$ } = await mounted([...steps, { type: 'tool', name: 'skill_run', status: 'done' }, { type: 'text', delta: 'Ecco il file.' }], { steps: 'compact' })
    await until(() => $('.panel')!.textContent!.includes('Ecco il file.'))
    await until(() => !$('[part~="stop-button"]'))
    const toggle = $('[part~="steps-toggle"]') as HTMLButtonElement
    expect(toggle.textContent).toBe('4 passaggi')
    expect($$('[part~="tool"], [part~="navigation"]').filter(shown)).toEqual([])
    toggle.click()
    await tick()
    expect($$('[part~="tool"]').filter(shown)).toHaveLength(4)
    const block = $('[part~="steps"]')!
    const answer = [...$$('p')].find((x) => x.textContent === 'Ecco il file.')!
    expect(block.compareDocumentPosition(answer) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  test('without it, every step keeps its own line', async () => {
    const { $, $$ } = await mounted([...steps, { type: 'tool', name: 'skill_run', status: 'done' }, { type: 'text', delta: 'Ecco il file.' }], {})
    await until(() => $('.panel')!.textContent!.includes('Ecco il file.'))
    expect($('[part~="steps-toggle"]')).toBeNull()
    expect($$('[part~="tool"], [part~="navigation"]').map((l) => l.textContent)).toEqual([
      'Leggo il cruscotto',
      '/backend/registry',
      'Scorro l’anagrafica · 2 volte',
      'Preparo il file',
    ])
  })
})
