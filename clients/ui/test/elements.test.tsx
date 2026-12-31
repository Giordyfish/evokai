import { createElement } from 'react'
import { createRoot } from 'react-dom/client'
import { act } from 'react'

import { defineElements, EvokaiChatElement, type EvokaiVoiceElement } from '../src/elements'
import { EvokaiChat } from '../src/react'
import { trapFocus } from '../src/stage'
import { NEUTRAL_DARK, NEUTRAL_LIGHT, NEUTRAL_ORB } from '../src/theme'
import { fakeEvokai, tick } from './fake'

defineElements()

const CHART = {
  type: 'column',
  title: 'Revenue by format',
  subtitle: 'This week',
  unit: 'eur',
  points: [
    { label: 'Paperback', value: 1200 },
    { label: 'Hardback', value: 800 },
  ],
  highlight: 'Paperback',
  name: '',
  compare: null,
}

async function mounted(turns: Parameters<typeof fakeEvokai>[0] = [], attrs: Record<string, string> = {}) {
  const evokai = fakeEvokai(turns)
  const el = document.createElement('evokai-chat') as EvokaiChatElement
  el.fetcher = evokai.fetch
  el.setAttribute('base-url', 'https://agents.test/agent')
  el.setAttribute('token-url', '/api/agent/token')
  el.setAttribute('title', 'Ada')
  el.setAttribute('app-name', 'Acme')
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v)
  document.body.append(el)
  await tick()
  const $ = (sel: string) => el.shadowRoot!.querySelector<HTMLElement>(sel)
  const $$ = (sel: string) => [...el.shadowRoot!.querySelectorAll<HTMLElement>(sel)]
  return { el, evokai, $, $$ }
}

async function until(fn: () => unknown, ms = 1500) {
  const end = Date.now() + ms
  for (;;) {
    try {
      const v = fn()
      if (v) return v
    } catch {
      /* not yet */
    }
    if (Date.now() > end) throw new Error('timed out')
    await tick(10)
  }
}

afterEach(() => {
  document.body.innerHTML = ''
  localStorage.clear()
})

describe('<evokai-chat>', () => {
  test('the launcher opens the panel, which mints a token and shows the starter questions and usage shares', async () => {
    const { el, evokai, $, $$ } = await mounted()
    const launcher = $('.launcher')!
    expect(launcher.getAttribute('aria-label')).toBe('Open Ada')
    expect(launcher.getAttribute('aria-expanded')).toBe('false')
    launcher.click()
    await until(() => $$('.starter').length === 2)
    expect(el.hasAttribute('open')).toBe(true)
    expect($('.panel')!.getAttribute('role')).toBe('dialog')
    expect($('#ek-title')!.textContent).toBe('Ada')
    expect(evokai.calls[0]).toMatchObject({ method: 'POST', url: '/api/agent/token', body: { conversationId: null } })
    expect($('.usage button')!.getAttribute('aria-label')).toBe('Use today: 13%')
    expect($('.tip')!.textContent).toContain('This month, Acme')
    expect(el.shadowRoot!.innerHTML).not.toMatch(/[€$]|usd|cost/i)
  })

  test('a call sent to a manager: its state, then running it once it is approved', async () => {
    const card = { type: 'approval' as const, approvalId: 'p1', item: 'Refund 1200 EUR', tool: 'refund', expiresAt: '2030-01-02T10:00:00Z' }
    const { $, $$, evokai } = await mounted([
      [{ ...card, status: 'pending' }],
      [{ ...card, status: 'approved', decidedBy: 'Grace', comment: 'Fine by me' }],
      [{ ...card, status: 'done' }],
    ])
    $('.launcher')!.click()
    await until(() => $('textarea'))
    const say = async (text: string) => {
      const box = $('textarea') as HTMLTextAreaElement
      box.value = text
      box.dispatchEvent(new Event('input', { bubbles: true }))
      await tick()
      box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
    }
    const shown = () => $('[part~="approval-card"]')!.textContent ?? ''
    await say('Refund order 7')
    await until(() => shown().includes('Waiting for someone to approve it'))
    expect($$('[part~="approval-card"] button').map((b) => b.textContent)).toEqual(['Give up'])
    await until(() => !($('[part~="approval-card"] button') as HTMLButtonElement).disabled)
    await say('Any news?')
    await until(() => shown().includes('Approved: you can run it'))
    expect(shown()).toContain('Decided by Grace')
    expect($('[part~="approval-comment"]')!.textContent).toBe('«Fine by me»')
    await until(() => !($$('[part~="approval-card"] button')[1] as HTMLButtonElement).disabled)
    $$('[part~="approval-card"] button')[1]!.click()
    await until(() => shown().includes('Approved and done'))
    expect($$('[part~="approval-card"]')).toHaveLength(1)
    expect($$('[part~="approval-card"] button')).toHaveLength(0)
    const last = evokai.calls.filter((c) => c.url.endsWith('/v1/session/chat')).at(-1)!
    expect(last.body).toMatchObject({ confirm: { actionId: 'p1', approve: true } })
  })

  test('a confirmation that shortens a text opens it whole, only on the item that has more', async () => {
    const whole = 'Dear reader, ' + 'your parcel is on its way. '.repeat(100)
    const { $, $$ } = await mounted([
      [{ type: 'confirm', actionId: 'a1', items: ['Close order 1', 'Send to ada@example.com: Dear reader'], details: [[], [{ name: 'body', value: whole }]] }],
    ])
    $('.launcher')!.click()
    await until(() => $('textarea'))
    const box = $('textarea') as HTMLTextAreaElement
    box.value = 'Write to Ada'
    box.dispatchEvent(new Event('input', { bubbles: true }))
    await tick()
    box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
    await until(() => $('.confirm'))
    const items = $$('.confirm li')
    expect(items[0]!.querySelector('details')).toBeNull()
    const more = items[1]!.querySelector('details')!
    expect(more.open).toBe(false)
    expect(more.querySelector('summary')!.textContent).toBe('Show everything')
    expect(more.querySelector('dt')!.textContent).toBe('body')
    expect(more.querySelector('dd')!.textContent).toBe(whole)
  })

  test('a turn renders Markdown, tool activity, a chart and a confirmation; deciding sends it', async () => {
    const { $, $$, evokai } = await mounted([
      [
        { type: 'tool', name: 'orders_search', status: 'start' },
        { type: 'tool', name: 'orders_search', status: 'done' },
        { type: 'text', delta: 'This week: **24** orders.\n\n| A | B |\n|---|---|\n| 1 | 2 |' },
        { type: 'chart', chart: CHART as never },
        { type: 'confirm', actionId: 'a1', items: ['Refund order 1042'] },
      ],
      [{ type: 'text', delta: 'Done.' }],
    ])
    $('.launcher')!.click()
    await until(() => $('textarea'))
    const box = $('textarea') as HTMLTextAreaElement
    box.value = 'How did this week go?'
    box.dispatchEvent(new Event('input', { bubbles: true }))
    await tick()
    box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
    await until(() => $('.confirm'))
    expect($('.bubble')!.textContent).toBe('How did this week go?')
    expect($('.md strong')!.textContent).toBe('24')
    expect($$('.md table td').map((x) => x.textContent)).toEqual(['1', '2'])
    // A tool without a label shows a generic one, never its raw name (kept in data-tool).
    expect($('.tool')!.textContent).toBe('Using a tool')
    expect($('.tool')!.dataset.tool).toBe('orders_search')
    expect($('figure .vt')!.textContent).toBe('Revenue by format')
    expect($('figure [role=img]')!.getAttribute('aria-label')).toBe('Paperback 1,200, Hardback 800')
    expect($('.confirm')!.getAttribute('role')).toBe('alertdialog')
    const confirm = $$('.confirm button').find((b) => b.textContent === 'Confirm')!
    confirm.click()
    await until(() => evokai.calls.filter((c) => c.url.endsWith('/chat')).length === 2)
    expect(evokai.calls.filter((c) => c.url.endsWith('/chat'))[1]!.body).toMatchObject({ confirm: { actionId: 'a1', approve: true } })
  })

  test('sentences no source supports get a mark that says why, live and in a table', async () => {
    const { el, $, $$, evokai } = await mounted(
      [
        [
          { type: 'text', delta: 'Rispondiamo entro **30 giorni** [1]. Costa 7,90 euro.\n\n| Voce | Euro |\n| --- | --- |\n| Reso | 12 |\n' },
          { type: 'done', conversationId: 'c1', reason: 'end_turn', sourceCheck: 'pending' } as never,
        ],
      ],
      { locale: 'it' },
    )
    evokai.sourceCheck = {
      status: 'checked',
      sentences: [
        { text: 'Costa 7,90 euro.', why: 'number' },
        { text: '| Reso | 12 |', why: 'contradicted', source: 1 },
        { text: 'Non è in questa risposta.', why: 'none' },
      ],
    }
    el.open()
    await until(() => $('textarea'))
    await el.send('resi?')
    await until(() => $('[part=doubt]'))
    const marks = $$('[part=doubt]')
    expect(marks.map((x) => x.querySelector('button')!.getAttribute('aria-label'))).toEqual(['Questa cifra non è nelle fonti lette.', 'La fonte 1 dice altro.'])
    expect(marks[0]!.closest('p')!.textContent).toBe('Rispondiamo entro 30 giorni [1]. Costa 7,90 euro.?')
    expect(marks[1]!.closest('td')!.textContent).toBe('12?')
    marks[0]!.dispatchEvent(new Event('pointerenter'))
    await tick()
    expect($('[part=doubt-card]')!.textContent).toBe('Questa cifra non è nelle fonti lette.')
    expect($('[part=source-check]')).toBeNull()
  })

  test('an answer that could not be checked says so, and has no mark', async () => {
    const { el, $, evokai } = await mounted([
      [
        { type: 'text', delta: 'Within 30 days.' },
        { type: 'done', conversationId: 'c1', reason: 'end_turn', sourceCheck: 'pending' } as never,
      ],
    ])
    evokai.sourceCheck = { status: 'not_checked', sentences: [] }
    el.open()
    await until(() => $('textarea'))
    await el.send('returns?')
    await until(() => $('[part=source-check]'))
    expect($('[part=source-check]')!.textContent).toBe('Not checked against the sources.')
    expect($('[part=doubt]')).toBeNull()
  })

  test('citations: superscript markers link to the sources listed under the answer, in Italian too', async () => {
    const cite = (index: number, url: string | null) => ({
      type: 'citation',
      index,
      kb: 'policies',
      documentId: `d${index}`,
      title: `Condizioni di vendita ${index}`,
      location: { page: 3, section: 'Art. 2', charStart: 0, charEnd: 10 },
      snippet: 'Un libro si può restituire entro trenta giorni.',
      url,
    })
    const { el, $, $$ } = await mounted(
      [
        [
          { type: 'tool', name: 'knowledge_search', status: 'start' },
          cite(1, 'https://docs.test/d1#page=3') as never,
          cite(2, null) as never,
          cite(3, 'https://docs.test/d3') as never,
          { type: 'tool', name: 'knowledge_search', status: 'done' },
          { type: 'text', delta: 'Si può restituire [2] entro trenta giorni [1]. Vedi [9] e [link](/x).' },
        ],
      ],
      { locale: 'it' },
    )
    el.open()
    await until(() => $('textarea'))
    await el.send('resi?')
    await until(() => $('[part=sources]'))
    expect($('.tool')!.textContent).toBe('Ricerca nei documenti')
    const sups = $$('[part=citation]')
    expect(sups.map((x) => x.firstElementChild!.textContent)).toEqual(['2', '1'])
    expect(sups[1]!.querySelector('a')!.getAttribute('href')).toBe('https://docs.test/d1#page=3')
    expect(sups[1]!.querySelector('a')!.getAttribute('target')).toBe('_blank')
    expect(sups[0]!.querySelector('a')).toBeNull()
    expect($('.md')!.textContent).toContain('[9]')
    expect($('.sources-title')!.textContent).toBe('21Fonti 2')
    // The passage over its marker, for the pointer and the keyboard.
    sups[1]!.dispatchEvent(new Event('pointerenter'))
    await tick()
    expect($('[part=citation-card]')!.textContent).toContain('p. 3 · Art. 2')
    sups[1]!.dispatchEvent(new Event('pointerleave'))
    await tick()
    expect($('[part=citation-card]')).toBeNull()
    const items = $$('[part=source]')
    expect(items.map((x) => x.getAttribute('data-index'))).toEqual(['2', '1'])
    expect(items[1]!.querySelector('.src-where')!.textContent).toBe('p. 3 · Art. 2')
    expect(items[1]!.querySelector('.src-snippet')!.textContent).toContain('restituire')
  })

  test('tool labels and texts can be replaced; Italian is built in', async () => {
    const { el, $ } = await mounted([[{ type: 'tool', name: 'orders_search', status: 'error' }]], { locale: 'it' })
    el.toolLabels = { orders_search: 'Cerco gli ordini' }
    el.strings = { tagline: 'Pronta' }
    el.open()
    await until(() => $('.panel'))
    expect($('.ht .sub')!.textContent).toBe('Pronta')
    expect($('textarea')!.getAttribute('placeholder')).toBe('Chiedi a Ada…')
    await el.send('ciao')
    await until(() => $('.tool'))
    expect($('.tool')!.textContent).toBe('Cerco gli ordini, non riuscito')
  })

  test('reasoning is collapsed; shown arguments say the call has not run', async () => {
    const { el, $, $$ } = await mounted([
      [
        { type: 'reasoning', delta: 'I look up ' },
        { type: 'reasoning', delta: 'the refund.' },
        { type: 'tool', name: 'order_refund', id: 'r', status: 'args', args: { reason: 'dam' } },
        { type: 'tool', name: 'order_refund', id: 'r', status: 'args', args: { reason: 'damaged', amount: 12 } },
        { type: 'tool', name: 'order_refund', id: 'r', status: 'waiting' },
      ],
    ])
    el.open()
    await until(() => $('.panel'))
    await el.send('refund')
    await until(() => $('.tool.waiting'))
    const details = $('details.reasoning') as HTMLDetailsElement
    expect(details.open).toBe(false)
    expect(details.querySelector('summary')!.textContent).toBe('Reasoning')
    expect(details.querySelector('.reasoning-text')!.textContent).toBe('I look up the refund.')
    expect($$('.tool').length).toBe(1)
    expect($('.tool')!.textContent).toBe('Using a tool, waiting for your confirmationreason: damaged, amount: 12')
    expect($('.tool-args')!.textContent).toBe('reason: damaged, amount: 12')
  })

  test('navigate events and relative links go through a cancelable evokai-navigate event', async () => {
    const { el, $ } = await mounted([[{ type: 'text', delta: 'See [the order](/orders/1042).' }, { type: 'navigate', path: '/orders' }]])
    const paths: string[] = []
    el.addEventListener('evokai-navigate', (e) => {
      e.preventDefault()
      paths.push((e as CustomEvent<{ path: string }>).detail.path)
    })
    el.open()
    await until(() => $('.panel'))
    await el.send('open it')
    await until(() => $('.md a'))
    expect(paths).toEqual(['/orders'])
    $('.md a')!.click()
    expect(paths).toEqual(['/orders', '/orders/1042'])
  })

  test('toolRenderers draw a tool\'s card instead of the default line', async () => {
    const { el, $, $$ } = await mounted([
      [
        { type: 'tool', name: 'orders_month', status: 'start' },
        { type: 'tool', name: 'orders_month', status: 'done' },
        { type: 'tool', name: 'stock_report', status: 'done' },
        { type: 'text', delta: 'Done.' },
      ],
    ])
    el.toolRenderers = {
      orders_month: (part) => {
        const d = document.createElement('div')
        d.className = 'mine'
        d.textContent = `${part.name}:${part.status}`
        return d
      },
      stock_report: () => null,
    }
    el.open()
    await until(() => $('.panel'))
    await el.send('orders')
    await until(() => $('.mine'))
    expect($('.mine')!.textContent).toBe('orders_month:done')
    expect($$('[part~="tool"]').map((x) => x.dataset.tool)).toEqual(['stock_report'])
  })

  test('a reloaded conversation shows the tool cards, charts and sources in the order they were shown live', async () => {
    const citation = { type: 'citation', index: 1, kb: 'kb', documentId: 'd', title: 'Returns policy', location: { charStart: 0, charEnd: 9 }, snippet: 's', url: null }
    const stored = [
      { id: 'u1', turnId: 't', role: 'user', text: 'How did October go?', events: [], feedback: null },
      { id: 'a1', turnId: 't', role: 'assistant', text: 'Let me check. ', events: [{ type: 'text', delta: 'Let me check. ' }, { type: 'tool', name: 'orders_month', status: 'done' }], feedback: null },
      { id: 'a2', turnId: 't', role: 'assistant', text: '24 orders [1].', events: [{ type: 'text', delta: '24 orders [1].' }, citation, { type: 'chart', chart: CHART }], feedback: null },
    ]
    localStorage.setItem('evokai.conversation', 'c1')
    const evokai = fakeEvokai([])
    const el = document.createElement('evokai-chat') as EvokaiChatElement
    el.fetcher = async (input, init) => {
      if (String(input).endsWith('/v1/session/conversation')) {
        return new Response(JSON.stringify({ messages: stored, pending: null, lastSeq: 9, runningTurnId: null }), { headers: { 'Content-Type': 'application/json' } })
      }
      return evokai.fetch(input, init)
    }
    el.setAttribute('base-url', 'https://agents.test/agent')
    el.setAttribute('token-url', '/api/agent/token')
    document.body.append(el)
    await tick()
    const $ = (sel: string) => el.shadowRoot!.querySelector<HTMLElement>(sel)
    el.open()
    await until(() => $('figure'))
    const answer = el.shadowRoot!.querySelectorAll('.msg.assistant')
    expect(answer.length).toBe(1)
    const order = [...answer[0]!.querySelectorAll<HTMLElement>('.md, .tool, figure')].map((x) => (x.matches('.tool') ? 'tool' : x.matches('figure') ? 'chart' : 'text'))
    expect(order).toEqual(['text', 'tool', 'text', 'chart'])
    expect($('.tool')!.dataset.tool).toBe('orders_month')
    expect(answer[0]!.textContent).toContain('Returns policy')
  })

  test('a tool card is drawn again only when its part changes, not on every token', async () => {
    const deltas = Array.from({ length: 12 }, (_, i) => ({ type: 'text' as const, delta: `w${i} ` }))
    const { el, $ } = await mounted([[{ type: 'tool', name: 'orders_month', status: 'done' }, ...deltas]])
    let drawn = 0
    el.toolRenderers = {
      orders_month: () => {
        drawn++
        return document.createElement('div')
      },
    }
    el.open()
    await until(() => $('.panel'))
    await el.send('orders')
    await until(() => $('.panel')!.textContent!.includes('w11'))
    expect(drawn).toBeLessThanOrEqual(2)
  })

  test('the tools property answers custom client tools', async () => {
    const { el, evokai, $ } = await mounted([[{ type: 'client_tool', callId: 'c1', name: 'kiosk_light', args: { on: true }, wait: true }]])
    const got: unknown[] = []
    el.tools = {
      kiosk_light: (args) => {
        got.push(args)
        return { lit: true }
      },
    }
    el.open()
    await until(() => $('.panel'))
    await el.send('light')
    await until(() => evokai.calls.some((c) => c.url.endsWith('/v1/session/tool-results')))
    expect(got).toEqual([{ on: true }])
    expect(evokai.calls.find((c) => c.url.endsWith('/v1/session/tool-results'))?.body).toEqual({ callId: 'c1', result: { lit: true } })
  })

  test('Ctrl+J toggles, Escape closes; the conversation is remembered', async () => {
    const { el, $ } = await mounted()
    dispatchEvent(new KeyboardEvent('keydown', { key: 'j', ctrlKey: true }))
    await until(() => el.hasAttribute('open'))
    await until(() => $('.panel'))
    dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    expect(el.hasAttribute('open')).toBe(false)
    await el.send('hi')
    expect(localStorage.getItem('evokai.conversation')).toBe('c1')
  })

  test('the conversation list comes from your endpoint and hides unused conversations', async () => {
    const { $, $$ } = await mounted([], { 'conversations-url': '/api/agent/conversations' })
    $('.launcher')!.click()
    await until(() => $('[part~="history-button"]'))
    $('[part~="history-button"]')!.click()
    await until(() => $$('.history button').length)
    expect($$('.history button').map((b) => b.textContent)).toEqual(['Order 1042'])
  })

  test('a theme object sets custom properties on the host', async () => {
    const { el } = await mounted()
    el.theme = { light: { brand: '#123456' }, scheme: 'dark', orb: { main: '#00ff00' } }
    await tick()
    expect(el.style.getPropertyValue('--evokai-brand-light')).toBe('#123456')
    expect(el.style.getPropertyValue('--evokai-orb-main')).toBe('#00ff00')
    expect(el.getAttribute('scheme')).toBe('dark')
  })

  test('the neutral preset works as an attribute and as a property, while evokai stays the default', async () => {
    const { el: def } = await mounted()
    expect(def.theme).toBeNull()
    expect(def.style.getPropertyValue('--evokai-surface-light')).toBe('')
    expect(def.style.getPropertyValue('--evokai-orb-main')).toBe('')

    const { el: byAttr } = await mounted([], { theme: 'neutral' })
    expect(byAttr.getAttribute('theme')).toBe('neutral')
    expect(byAttr.theme).toBe('neutral')
    expect(byAttr.style.getPropertyValue('--evokai-surface-light')).toBe(NEUTRAL_LIGHT.surface)
    expect(byAttr.style.getPropertyValue('--evokai-text-dark')).toBe(NEUTRAL_DARK.text)
    expect(byAttr.style.getPropertyValue('--evokai-orb-main')).toBe(NEUTRAL_ORB.main)

    const { el: byProp } = await mounted()
    byProp.theme = 'neutral'
    await tick()
    expect(byProp.theme).toBe('neutral')
    expect(byProp.style.getPropertyValue('--evokai-surface-light')).toBe(NEUTRAL_LIGHT.surface)
    expect(byProp.style.getPropertyValue('--evokai-surface-dark')).toBe(NEUTRAL_DARK.surface)
    expect(byProp.style.getPropertyValue('--evokai-orb-ink')).toBe(NEUTRAL_ORB.ink)
  })
})

describe('<evokai-voice> and focus', () => {
  test('the voice element needs a start from a gesture and renders nothing before', async () => {
    const v = document.createElement('evokai-voice') as EvokaiVoiceElement
    v.setAttribute('base-url', 'https://agents.test/agent')
    v.setAttribute('token-url', '/t')
    document.body.append(v)
    await tick()
    expect(v.shadowRoot!.querySelector('.stage')).toBeNull()
    expect(v.controller).not.toBeNull()
  })

  test('Tab cycles inside the stage', () => {
    const root = document.createElement('div')
    root.innerHTML = '<button id="a">a</button><button id="b">b</button><button id="c">c</button>'
    document.body.append(root)
    const c = root.querySelector<HTMLButtonElement>('#c')!
    c.focus()
    const tab = new KeyboardEvent('keydown', { key: 'Tab', cancelable: true })
    trapFocus(root, tab)
    expect(document.activeElement?.id).toBe('a')
    expect(tab.defaultPrevented).toBe(true)
    const back = new KeyboardEvent('keydown', { key: 'Tab', shiftKey: true, cancelable: true })
    trapFocus(root, back)
    expect(document.activeElement?.id).toBe('c')
  })
})

describe('React wrapper', () => {
  test('renders the element with attributes, properties and callbacks', async () => {
    const evokai = fakeEvokai([])
    const host = document.createElement('div')
    document.body.append(host)
    const opened: boolean[] = []
    const ref = { current: null as EvokaiChatElement | null }
    await act(async () => {
      createRoot(host).render(
        createElement(EvokaiChat, {
          ref,
          baseUrl: 'https://agents.test/agent',
          tokenUrl: '/api/agent/token',
          title: 'Ada',
          theme: { light: { brand: '#102030' } },
          toolLabels: { x: 'X' },
          skin: '[part~="user-bubble"]{color:red}',
          icons: { x: '<path d="M1 1"/>' },
          children: createElement('span', { slot: 'empty', id: 'mine' }, 'Hi'),
          voice: false,
          onOpenChange: (o: boolean) => opened.push(o),
        }),
      )
    })
    const el = host.querySelector('evokai-chat') as EvokaiChatElement
    expect(el).toBeInstanceOf(EvokaiChatElement)
    expect(ref.current).toBe(el)
    expect(el.getAttribute('title')).toBe('Ada')
    expect(el.getAttribute('voice')).toBe('off')
    expect(el.toolLabels).toEqual({ x: 'X' })
    el.fetcher = evokai.fetch
    el.open()
    expect(opened).toEqual([true])
    await tick()
    expect(el.style.getPropertyValue('--evokai-brand-light')).toBe('#102030')
    expect(el.skin).toBe('[part~="user-bubble"]{color:red}')
    expect(el.querySelector('#mine')!.getAttribute('slot')).toBe('empty')
  })
})

describe('skins', () => {
  test('a skin goes into the shadow root after the default look, which sits in a cascade layer', async () => {
    const { el } = await mounted()
    el.skin = ['[part~="panel"]{border-radius:0}', ':host([data-phase=speaking]) [part~="title"]{color:red}']
    await tick()
    const styles = [...el.shadowRoot!.querySelectorAll('style')]
    expect(styles[0]!.textContent!.startsWith('@layer evokai{')).toBe(true)
    expect(styles[1]!.textContent).toBe('[part~="panel"]{border-radius:0}\n:host([data-phase=speaking]) [part~="title"]{color:red}')
  })

  test('unstyled keeps the tokens and drops the look; the parts are there to style', async () => {
    const { el, $, $$ } = await mounted([], { unstyled: '' })
    const base = el.shadowRoot!.querySelector('style')!.textContent!
    expect(base).toContain('--ek-brand')
    expect(base).not.toContain('.launcher{')
    $('[part~="launcher"]')!.click()
    await until(() => $$('[part~="starter"]').length === 2)
    for (const part of ['panel', 'header', 'title', 'tagline', 'messages', 'composer', 'input', 'send-button', 'aurora'])
      expect($(`[part~="${part}"]`)).not.toBeNull()
    el.removeAttribute('unstyled')
    await tick()
    expect(el.shadowRoot!.querySelector('style')!.textContent).toContain('.launcher{')
  })

  test('the conversation state is on the host and icons can be replaced', async () => {
    const { el, $, $$ } = await mounted([[{ type: 'text', delta: 'Done.' }, { type: 'done' }]])
    el.icons = { up: '<svg viewBox="0 0 10 10"><circle cx="5" cy="5" r="4"/></svg>', plus: '<path d="M2 2h20"/>' }
    $('.launcher')!.click()
    await until(() => $$('.starter').length === 2)
    expect(el.getAttribute('data-phase')).toBe('idle')
    expect(el.hasAttribute('data-busy')).toBe(false)
    expect($('[part~="send-button"] [data-icon="up"] circle')).not.toBeNull()
    expect($('[part~="new-button"] svg[data-icon="plus"] path')!.getAttribute('d')).toBe('M2 2h20')
    $$('.starter')[0]!.click()
    await until(() => el.hasAttribute('data-busy'))
    await until(() => !el.hasAttribute('data-busy'))
    expect(el.getAttribute('data-phase')).toBe('idle')
  })
})
