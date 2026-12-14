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
