import { defineElements, type EvokaiChatElement } from '../src/elements'
import { cleanText, pickTarget } from '../src/page'
import { splitQuote, withQuote } from '../src/panel'
import { fakeEvokai, tick } from './fake'

defineElements()

const PAGE = '<main><h2>Orders</h2><table><tbody><tr><td>1042</td><td>The Lighthouse Keeper</td></tr></tbody></table></main>'

async function mounted(turns: Parameters<typeof fakeEvokai>[0] = [], attrs: Record<string, string> = {}) {
  const evokai = fakeEvokai(turns)
  document.body.innerHTML = PAGE
  const el = document.createElement('evokai-chat') as EvokaiChatElement
  el.fetcher = evokai.fetch
  el.setAttribute('base-url', 'https://agents.test/agent')
  el.setAttribute('token-url', '/api/agent/token')
  el.setAttribute('title', 'Ada')
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v)
  document.body.append(el)
  await tick()
  const $ = (part: string) => el.shadowRoot!.querySelector<HTMLElement>(`[part~="${part}"]`)
  return { el, evokai, $ }
}

async function until(fn: () => unknown, ms = 1500) {
  const end = Date.now() + ms
  while (!fn()) {
    if (Date.now() > end) throw new Error('timed out')
    await tick(10)
  }
}

const type = (box: HTMLElement, value: string) => {
  ;(box as HTMLInputElement).value = value
  box.dispatchEvent(new Event('input', { bubbles: true }))
}

afterEach(() => {
  document.body.innerHTML = ''
  localStorage.clear()
})

describe('the small mode', () => {
  test('the launcher offers it; a question is answered in the bubble with the panel closed', async () => {
    const { el, $ } = await mounted([[{ type: 'text', delta: 'It shipped **today**.' }]])
    await until(() => $('small-action'))
    $('small-action')!.click()
    await until(() => el.getAttribute('data-view') === 'small' && $('small-bubble'))
    expect(el.isOpen).toBe(false)
    type($('small-input')!, 'Where is order 1042?')
    await tick()
    ;($('small-composer') as HTMLFormElement).requestSubmit()
    await until(() => $('small-answer')?.textContent?.includes('It shipped today.'))
    expect(el.getAttribute('data-view')).toBe('small')
  })

  test('a confirmation is decided in the bubble', async () => {
    const { el, evokai, $ } = await mounted([[{ type: 'confirm', actionId: 'a1', items: ['Refund order 1042'] }]])
    el.minimize()
    await until(() => $('small-bubble'))
    await el.send('refund it')
    await until(() => $('confirm-card'))
    ;[...$('confirm-card')!.querySelectorAll('button')].at(-1)!.click()
    await until(() => evokai.calls.filter((c) => c.url.endsWith('/chat')).length === 2)
    expect(evokai.calls.filter((c) => c.url.endsWith('/chat'))[1]!.body).toMatchObject({ confirm: { actionId: 'a1', approve: true } })
  })

  test('opening the panel leaves it, minimize goes back, Escape closes it', async () => {
    const { el, $ } = await mounted()
    const seen: boolean[] = []
    el.addEventListener('evokai-small', (e) => seen.push((e as CustomEvent<{ small: boolean }>).detail.small))
    el.minimize()
    await until(() => $('small-bubble'))
    el.open()
    await until(() => el.getAttribute('data-view') === 'chat' && $('menu-button'))
    expect(el.isSmall).toBe(false)
    $('menu-button')!.click()
    await until(() => $('small-menu-item'))
    $('small-menu-item')!.click()
    await until(() => $('small-bubble'))
    expect(el.isOpen).toBe(false)
    $('small-input')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, composed: true, cancelable: true }))
    await until(() => el.getAttribute('data-view') === 'closed')
    expect(seen).toEqual([true, false, true, false])
  })
})

describe('the shapes of the panel', () => {
  test('beside the page it says how much room it takes, and the choice is remembered', async () => {
    const { el, $ } = await mounted()
    const space = () => document.documentElement.style.getPropertyValue('--evokai-chat-space')
    el.open()
    await until(() => $('menu-button'))
    expect(space()).toBe('0px')
    $('menu-button')!.click()
    await until(() => $('layout-menu-item'))
    $('layout-menu-item')!.click()
    await until(() => el.getAttribute('data-layout') === 'side' && $('edge'))
    expect(space()).toBe('408px')
    $('edge')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }))
    await until(() => space() !== '408px')
    el.close()
    await until(() => space() === '0px')
    el.remove()
    const again = await mounted([], { layout: 'wide' })
    expect(again.el.layout).toBe('side')
  })

  test('layout-switch="off" keeps the shape of the page', async () => {
    localStorage.setItem('evokai.layout', '{"layout":"side"}')
    const { el, $ } = await mounted([], { layout: 'wide', 'layout-switch': 'off' })
    el.open()
    await until(() => $('new-button'))
    expect(el.layout).toBe('wide')
    $('menu-button')?.click()
    await tick(20)
    expect($('layout-menu-item')).toBeNull()
  })
})

describe('the page', () => {
  test('a place is marked with the name of the assistant, and only one at a time', async () => {
    const { el } = await mounted()
    const row = document.querySelector('tr')!
    row.scrollIntoView = () => undefined
    row.getClientRects = () => [{}] as unknown as DOMRectList
    expect(el.highlight('tr')).toBe(true)
    await until(() => document.querySelector('[data-evokai-mark]'))
    expect(document.querySelector('[data-evokai-mark]')!.textContent).toBe('Ada')
    expect(el.highlight(row, 'Here')).toBe(true)
    await until(() => document.querySelector('[data-evokai-mark]')?.textContent === 'Here')
    expect(document.querySelectorAll('[data-evokai-mark]').length).toBe(1)
    expect(el.highlight('.nothing')).toBe(false)
  })

  test('the innermost element that shows a text, and the text as the person reads it', () => {
    expect(pickTarget(['Orders 1042 The Lighthouse Keeper', '1042 The Lighthouse Keeper', 'The Lighthouse  Keeper'], 'the lighthouse')).toBe(2)
    expect(pickTarget(['Orders'], 'invoices')).toBe(-1)
    expect(cleanText('Orders\n\n  1042 \n')).toBe('Orders\n1042')
  })

  test('a quote travels over the question and comes back out of it', () => {
    expect(splitQuote(withQuote('The Lighthouse Keeper', 'In stock?'))).toEqual({ quote: 'The Lighthouse Keeper', text: 'In stock?' })
    expect(splitQuote('In stock?')).toEqual({ quote: null, text: 'In stock?' })
  })
})

test('an answer that arrives while the panel is closed leaves a dot on the launcher', async () => {
  const { el, $ } = await mounted([[{ type: 'text', delta: 'Done.' }]])
  await until(() => el.getAttribute('data-view') === 'closed')
  await el.send('go')
  await until(() => $('unread'))
  expect($('launcher')!.getAttribute('aria-label')).toMatch(/answer is ready/)
  el.open()
  await until(() => !$('unread'))
})
