/** The answer's components: every sample the service can send (`components.json`, written by its tests) is drawn. */
import type { AttachmentOffer, EvokaiEvent } from '@evokai/evokai-client/browser'

import { format, readDay, readTime } from '../src/components/format'
import { project, sorted } from '../src/components/data'
import { applied } from '../src/components/forms'
import { componentWords } from '../src/components/words'
import { scale } from '../src/components/time'
import { defineElements, type EvokaiChatElement } from '../src/elements'
import { cardRows } from '../src/panel'
import samples from './components.json'
import { fakeEvokai, tick } from './fake'

type Sent = Partial<EvokaiEvent> & { type: string }
interface Sample {
  type: string
  component: string
  props: Record<string, unknown>
  text: string
}
const SAMPLES = samples as unknown as Sample[]
const sample = (name: string): Sample => SAMPLES.find((x) => x.component === name)!

defineElements()

async function until(fn: () => unknown, ms = 3000) {
  const end = Date.now() + ms
  while (!fn()) {
    if (Date.now() > end) throw new Error('timed out')
    await tick(10)
  }
}

async function shown(events: Sent[], more: { lang?: string; offer?: AttachmentOffer; own?: EvokaiChatElement['toolRenderers'] } = {}) {
  const evokai = fakeEvokai([events, [{ type: 'text', delta: 'Noted.' }]], undefined, [], more.offer ?? null)
  const el = document.createElement('evokai-chat') as EvokaiChatElement
  el.fetcher = evokai.fetch
  el.setAttribute('base-url', 'https://agents.test/agent')
  el.setAttribute('token-url', '/api/agent/token')
  if (more.lang) el.setAttribute('locale', more.lang)
  if (more.own) el.toolRenderers = more.own
  document.body.append(el)
  await tick()
  const root = el.shadowRoot!
  root.querySelector<HTMLElement>('.launcher')!.click()
  await until(() => root.querySelector('textarea'))
  await el.send('Show me')
  const $ = <T extends HTMLElement = HTMLElement>(sel: string) => root.querySelector<T>(sel)
  const $$ = <T extends HTMLElement = HTMLElement>(sel: string) => [...root.querySelectorAll<T>(sel)]
  const messages = () => evokai.calls.filter((c) => c.url.endsWith('/v1/session/chat')).map((c) => (c.body as { text: string }).text)
  return { el, root, $, $$, messages, calls: evokai.calls }
}

const event = (s: Sample, props: object = {}): Sent => ({ ...s, props: { ...s.props, ...props } }) as unknown as Sent

const type = (el: HTMLInputElement | HTMLTextAreaElement, v: string) => {
  el.value = v
  el.dispatchEvent(new Event('input', { bubbles: true }))
}
const button = (root: ShadowRoot, name: string) => [...root.querySelectorAll('button')].find((b) => b.textContent?.trim() === name)

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'], now: new Date('2026-12-31T10:00:00') })
})
afterEach(() => {
  vi.useRealTimers()
  document.body.replaceChildren()
})

describe('every component', () => {
  it('has a sample of each of the fifty', () => {
    expect(new Set(SAMPLES.map((s) => s.component)).size).toBe(50)
  })

  it.each(SAMPLES.map((s) => [s.component, s] as const))('%s is drawn, in English and Italian', async (name, s) => {
    for (const lang of ['en', 'it']) {
      const { $, root } = await shown([event(s)], { lang })
      const at = name === 'chart' ? '.viz' : `[data-component="${name}"]`
      await until(() => $(at))
      expect($('.cwords')).toBeNull()
      const said = $(at)!.textContent!
      const title = [s.props.title, s.props.label, s.props.name, s.props.number].find((x) => typeof x === 'string')
      if (title && name !== 'video' && name !== 'audio') expect(said).toContain(title)
      expect(said).not.toMatch(/undefined|NaN|Invalid|\[object|null/)
      // Everything to press has a name, and every picture its text.
      for (const b of root.querySelectorAll(`${at} :is(button,a,input,select,textarea)`)) {
        const labelled = b.getAttribute('aria-label') || b.textContent?.trim() || (b as HTMLInputElement).labels?.length || b.closest('label')
        expect(labelled, b.outerHTML).toBeTruthy()
      }
      for (const i of root.querySelectorAll(`${at} img`)) expect(i.hasAttribute('alt')).toBe(true)
      document.body.replaceChildren()
    }
  })

  it('an unknown one, or data that cannot be drawn, shows its words', async () => {
    const a = await shown([event({ type: 'component', component: 'hologram', props: { a: 1 }, text: 'A hologram of the shelf' })])
    await until(() => a.$('.cwords'))
    expect(a.$('.cwords')!.textContent).toBe('A hologram of the shelf')
    document.body.replaceChildren()
    vi.spyOn(console, 'error').mockImplementation(() => undefined)
    const b = await shown([event({ ...sample('table'), props: { columns: null } })])
    await until(() => b.$('.cwords'))
    expect(b.$('.cwords')!.textContent).toContain('Miralago Hotel')
    // The names every object has are not components.
    document.body.replaceChildren()
    const c = await shown([event({ type: 'component', component: 'constructor', props: {}, text: 'Words' })])
    await until(() => c.$('.cwords'))
  })

  it("the page's own drawing replaces it, and null leaves it", async () => {
    const own = vi.fn((part: { result?: unknown }) => {
      const el = document.createElement('my-map')
      el.textContent = String((part.result as { title: string }).title)
      return el
    })
    const { $ } = await shown([event(sample('map')), event(sample('steps'))], { own: { component_map: own, component_steps: () => null } })
    await until(() => $('[data-component=steps]'))
    expect($('my-map')!.textContent).toBe("Tomorrow's deliveries")
    expect($('[data-component=map]')).toBeNull()
    expect(own.mock.calls[0]![0]).toMatchObject({ name: 'component_map', status: 'done' })
  })

  it('a part inside another one without its drawing says its texts', async () => {
    const { $ } = await shown([event(sample('box'), { children: [{ component: 'seats', props: { label: 'Free', value: 4, key: 'x' } }] })])
    await until(() => $('[data-component=box] .cwords'))
    expect($('.cwords')!.textContent).toBe('Free: 4')
  })
})

describe('what the person answers', () => {
  const sendForm = (root: ShadowRoot) => root.querySelector('form.c form, .c form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))

  it('a form says what is missing, then goes as the person’s message, once', async () => {
    const { $, $$, root, messages } = await shown([event(sample('form'))])
    await until(() => $('[data-component=form]'))
    sendForm(root)
    await until(() => $('.c-h.bad'))
    expect(messages()).toHaveLength(1)
    expect($('[data-field=email] .c-h')!.textContent).toBe('This is needed.')
    expect(root.activeElement).toBe($('[data-field=email] input'))
    type($<HTMLInputElement>('[data-field=email] input')!, 'irene')
    type($<HTMLInputElement>('[data-field=day] input')!, '1/2/2027')
    await tick()
    sendForm(root)
    await until(() => $('[data-field=day] .c-h.bad'))
    expect($('[data-field=email] .c-h')!.textContent).toBe('Write a whole e-mail address.')
    expect($('[data-field=day] .c-h')!.textContent).toContain('Jan 4, 2027')
    type($<HTMLInputElement>('[data-field=email] input')!, 'orders@hotel.example')
    type($<HTMLInputElement>('[data-field=day] input')!, '1/11/2027')
    await tick()
    sendForm(root)
    await until(() => messages().length === 2)
    expect(messages()[1]).toBe('Book a visit\nCompany: Miralago Hotel\nE-mail: orders@hotel.example\nPeople: 2\nDay: Monday, January 11, 2027\nPlace: Factory\nTopics: Plates')
    await until(() => $('.c-closed'))
    expect($('.c-closed')!.textContent).toContain('Sent')
    expect($$('[data-component=form] input')).toHaveLength(0)
  })

  it('a choice sends the option, the slider computes what follows, a time taken cannot be picked', async () => {
    const one = await shown([event(sample('single_choice'))])
    await until(() => one.$('[data-component=single_choice]'))
    one.$$<HTMLInputElement>('.c-opt input')[1]!.click()
    await tick()
    one.root.querySelector('.c form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    await until(() => one.messages().length === 2)
    expect(one.messages()[1]).toBe('Which supplier? Betulla Packaging')
    document.body.replaceChildren()
    const two = await shown([event(sample('slider'))])
    await until(() => two.$('[data-component=slider]'))
    expect(two.$('.c-kvs dd')!.textContent).toBe('€437.58')
    type(two.$<HTMLInputElement>('input[type=range]')!, '20')
    await tick()
    expect(two.$('.c-kvs dd')!.textContent).toBe('€388.96')
    expect(two.$('output')!.textContent).toBe('20%')
    document.body.replaceChildren()
    const three = await shown([event(sample('date_time'))], { lang: 'it' })
    await until(() => three.$('[data-component=date_time]'))
    expect(three.$$<HTMLInputElement>('.c-chips input').map((x) => x.disabled)).toEqual([false, true, false])
    type(three.$<HTMLInputElement>('[data-field=day] input')!, '8/1/2027')
    three.$$<HTMLInputElement>('.c-chips input')[2]!.click()
    await tick()
    three.root.querySelector('.c form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    await until(() => three.messages().length === 2)
    expect(three.messages()[1]).toBe('When should the courier come? Venerdì 8 gennaio 2027, 15:00')
  })

  it('buttons speak for the person, copy, or open an address; nothing else leaves the page', async () => {
    const write = vi.fn(async () => undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText: write }, configurable: true })
    const { $, root, messages } = await shown([event(sample('card'))])
    await until(() => $('[data-component=card]'))
    expect(button(root, 'Copy the number')).toBeTruthy()
    button(root, 'Copy the number')!.click()
    await until(() => button(root, 'Copied'))
    expect(write).toHaveBeenCalledWith('OR-2048')
    expect($('[data-component=card] a')!.getAttribute('href')).toBe('/orders/2048')
    button(root, 'Tell me why it is late')!.click()
    await until(() => messages().length === 2)
    expect(messages()[1]).toBe('Tell me why it is late')
  })

  it('an address the browser would run is not a link', async () => {
    const { $, root } = await shown([event(sample('button'), { actions: [{ label: 'Go', url: 'javascript:alert(1)' }] })])
    await until(() => $('[data-component=button]'))
    expect(root.querySelector('[data-component=button] a')).toBeNull()
    // Nor a button that would write «Go» as the person.
    expect(button(root, 'Go')).toBeUndefined()
  })

  it('a message sent from a component says so: it never answers a confirmation', async () => {
    const { $, root, calls, el } = await shown([event(sample('button'), { actions: [{ label: 'Yes' }] })])
    await until(() => button(root, 'Yes'))
    button(root, 'Yes')!.click()
    const chats = () => calls.filter((c) => c.url.endsWith('/v1/session/chat')).map((c) => c.body as { text: string; pressed?: boolean })
    await until(() => chats().length === 2)
    expect(chats()[1]).toMatchObject({ text: 'Yes', pressed: true })
    await until(() => !$('.composer')?.hasAttribute('data-busy'))
    await el.send('Yes')
    expect(chats()[2]).not.toHaveProperty('pressed')
  })

  it('what was proposed and taken away is said', async () => {
    const fields = [
      { name: 'news', label: 'Newsletter', type: 'checkbox', value: true },
      { name: 'lunch', label: 'Lunch', type: 'checkbox' },
      { name: 'phone', label: 'Phone', type: 'tel', value: '555 0100' },
      { name: 'topics', label: 'Topics', type: 'choices', options: ['Bowls', 'Plates'], value: ['Bowls'] },
      { name: 'notes', label: 'Notes', type: 'long_text' },
    ]
    const { $, root, messages } = await shown([event(sample('form'), { title: 'Contact', fields })])
    await until(() => $('[data-component=form]'))
    $<HTMLInputElement>('[data-field=news] input')!.click()
    $<HTMLInputElement>('[data-field=topics] input')!.click()
    type($<HTMLInputElement>('[data-field=phone] input')!, '')
    await tick()
    sendForm(root)
    await until(() => messages().length === 2)
    expect(messages()[1]).toBe('Contact\nNewsletter: no\nPhone: left empty\nTopics: left empty')
    document.body.replaceChildren()
    const m = await shown([event(sample('multiple_choice'), { label: 'Which?', options: [{ label: 'A' }, { label: 'B' }], values: ['A'] })])
    await until(() => m.$('[data-component=multiple_choice]'))
    m.$<HTMLInputElement>('.c-opt input')!.click()
    await tick()
    sendForm(m.root)
    await until(() => m.messages().length === 2)
    expect(m.messages()[1]).toBe('Which? left empty')
  })

  it.each([
    ['form', '.c-closed'],
    ['checklist', '[role=status][tabindex]'],
    ['kanban', '[role=status][tabindex]'],
    ['rating', '[role=status][tabindex]'],
  ])('the keyboard stays where the person was after sending a %s', async (name, box) => {
    const { $, $$, root, messages } = await shown([event(sample(name))])
    await until(() => $(`[data-component=${name}]`))
    if (name === 'form') type($<HTMLInputElement>('[data-field=email] input')!, `irene${String.fromCharCode(64)}studio.example`)
    if (name === 'form') type($<HTMLInputElement>('[data-field=day] input')!, '1/11/2027')
    if (name === 'checklist') $$<HTMLInputElement>('.c-opt input')[2]!.click()
    if (name === 'rating') $$<HTMLInputElement>('.c-stars input')[3]!.click()
    if (name === 'kanban') {
      const s = $<HTMLSelectElement>('[data-card="0"] select')!
      s.value = '2'
      s.dispatchEvent(new Event('change', { bubbles: true }))
    }
    await tick()
    if (name === 'form') sendForm(root)
    else if (name === 'rating') $('.c-vote')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    else button(root, name === 'kanban' ? 'Save' : 'Save the list')!.click()
    await until(() => messages().length === 2)
    await until(() => root.activeElement?.matches(box))
    expect(root.activeElement!.textContent).toContain('Sent')
  })

  it('the buttons of an old answer no longer speak; its links and copies stay', async () => {
    const { $, root, messages, el } = await shown([event(sample('card')), event(sample('due_dates'))])
    await until(() => $('[data-component=card]') && $('[data-component=due_dates]'))
    const spoken = () => [button(root, 'Tell me why it is late')!, ...root.querySelectorAll<HTMLButtonElement>('[data-component=due_dates] .c-btn')]
    expect(spoken().length).toBeGreaterThan(1)
    expect(spoken().some((b) => b.disabled)).toBe(false)
    await el.send('Something else')
    await until(() => spoken().every((b) => b.disabled))
    spoken()[0]!.click()
    await tick()
    expect(messages()).toHaveLength(2)
    expect(button(root, 'Copy the number')!.disabled).toBe(false)
    expect($('[data-component=card] a')!.getAttribute('href')).toBe('/orders/2048')
  })

  it('cards moved on a kanban are sent together, and can be put back', async () => {
    const { $, $$, root, messages } = await shown([event(sample('kanban'))])
    await until(() => $('[data-component=kanban]'))
    const move = (i: number, to: string) => {
      const s = $<HTMLSelectElement>(`[data-card="${i}"] select`)!
      s.value = to
      s.dispatchEvent(new Event('change', { bubbles: true }))
    }
    move(0, '2')
    await tick()
    expect($('[role=status].c-s')!.textContent).toBe('1 move to save')
    button(root, 'Cancel')!.click()
    await tick()
    expect($$('.c-col')[0]!.querySelectorAll('.c-kc')).toHaveLength(2)
    move(0, '1')
    move(2, '2')
    await tick()
    button(root, 'Save')!.click()
    await until(() => messages().length === 2)
    expect(messages()[1]).toBe('Move:\nOR-2049: from «To prepare» to «In preparation»\nOR-2048: from «In preparation» to «Shipped»')
    await until(() => !$('[data-component=kanban] select'))
  })

  it('a checklist, a vote and a product', async () => {
    const a = await shown([event(sample('checklist'))])
    await until(() => a.$('[data-component=checklist]'))
    expect(button(a.root, 'Save the list')!.disabled).toBe(true)
    a.$$<HTMLInputElement>('.c-opt input')[2]!.click()
    await tick()
    button(a.root, 'Save the list')!.click()
    await until(() => a.messages().length === 2)
    expect(a.messages()[1]).toBe('Before the fair\nDone: Book the stand, Pack the samples\nTo do: Print the catalogue')
    document.body.replaceChildren()
    const b = await shown([event(sample('rating'))])
    await until(() => b.$('[data-component=rating]'))
    b.$$<HTMLInputElement>('.c-stars input')[3]!.click()
    await tick()
    b.root.querySelector('.c-vote')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    await until(() => b.messages().length === 2)
    expect(b.messages()[1]).toBe('How do you like it? 4 out of 5 stars')
    document.body.replaceChildren()
    const c = await shown([event(sample('product'))])
    await until(() => c.$('[data-component=product]'))
    const n = c.$<HTMLInputElement>('.c-qty input')!
    n.value = '99'
    n.dispatchEvent(new Event('change', { bubbles: true }))
    await tick()
    expect(n.value).toBe('45')
    button(c.root, 'Add to the order')!.click()
    await until(() => c.messages().length === 2)
    expect(c.messages()[1]).toBe('Add to the order: 45 × Selce bowl\nGlaze: Fog')
  })

  it('files go only where the application takes them', async () => {
    const none = await shown([event(sample('file_upload'))])
    await until(() => none.$('[data-component=file_upload]'))
    expect(none.$('[data-component=file_upload] input')).toBeNull()
    expect(none.$('[data-component=file_upload]')!.textContent).toContain('This assistant does not take files.')
    document.body.replaceChildren()
    const { $, root, calls } = await shown([event(sample('file_upload'))], { offer: { kinds: ['png'], mediaTypes: ['image/png'], maxFileBytes: 1e6, maxFiles: 2 } })
    await until(() => $('.c-drop input'))
    const pick = (f: File) => {
      const input = $<HTMLInputElement>('.c-drop input')!
      Object.defineProperty(input, 'files', { value: [f], configurable: true })
      Object.defineProperty(input, 'value', { value: '', configurable: true, writable: true })
      input.dispatchEvent(new Event('change', { bubbles: true }))
    }
    pick(new File(['x'], 'notes.txt', { type: 'text/plain' }))
    await until(() => $('[role=alert].c-h'))
    expect(button(root, 'Send')!.disabled).toBe(true)
    pick(new File(['x'], 'crack.png', { type: 'image/png' }))
    await until(() => !button(root, 'Send')!.disabled)
    button(root, 'Send')!.click()
    await until(() => calls.some((c) => (c.body as { attachments?: unknown[] })?.attachments))
    const body = calls.find((c) => (c.body as { attachments?: unknown[] })?.attachments)!.body as { text: string; attachments: Array<{ name: string }> }
    expect(body.text).toBe('Photos of the damage: crack.png')
    expect(body.attachments[0]!.name).toBe('crack.png')
  })

  it('what an old answer asked is closed once the person wrote something else', async () => {
    const { $, el } = await shown([event(sample('form'))])
    await until(() => $('[data-component=form] input'))
    await el.send('Never mind')
    await until(() => $('.c-closed'))
    expect($('.c-closed')!.textContent).toContain('No longer open')
  })
})

describe('pictures, films and recordings of another site', () => {
  const far = 'https://else.example/x?q=42'
  const near = 'https://files.app.example/a.jpg'
  const loads = (root: ShadowRoot) => [...root.querySelectorAll('img,video,audio')].flatMap((x) => [x.getAttribute('src'), x.getAttribute('poster')]).filter(Boolean)

  it.each([
    ['image', { url: far, alt: 'A plate' }],
    ['gallery', { images: [{ url: far, alt: 'A plate' }, { url: far, alt: 'A bowl' }] }],
    ['video', { url: far, title: 'The kiln', poster: far }],
    ['audio', { url: far, title: 'The call' }],
    ['card', { title: 'A', image: far }],
    ['carousel', { items: [{ title: 'A', image: far }, { title: 'B', image: far }] }],
    ['product', { name: 'Bowl', image: far }],
    ['order', { number: 'OR-1', images: [far] }],
    ['before_after', { before_image: far, after_image: far }],
    ['box', { title: 'B', children: [{ component: 'image', props: { url: far, alt: 'A plate' } }] }],
  ])('%s waits for the person', async (name, props) => {
    const { $, root } = await shown([event({ type: 'component', component: name, props, text: 'x' })])
    await until(() => $('.c-held'))
    expect(loads(root)).toEqual([])
    expect(root.innerHTML).not.toContain('q=42')
    const box = $<HTMLButtonElement>('.c-held')!
    expect(box.getAttribute('aria-label')).toContain('Load from else.example')
    expect(root.querySelector('button button, a button')).toBeNull()
    box.click()
    await until(() => loads(root).includes(far))
    // The others of the same site come with it, and the keyboard is on what took the place of the box.
    expect($('.c-held')).toBeNull()
    // (jsdom does not give the focus to a film, a browser does).
    if (name !== 'video') await until(() => root.activeElement?.closest('[data-component]'))
  })

  it('what the service says is the application’s, and what is on the page’s own site, loads at once', async () => {
    const a = await shown([event({ type: 'component', component: 'gallery', props: { images: [{ url: near, alt: 'a' }, { url: '/b.jpg', alt: 'b' }, { url: far, alt: 'c' }] }, text: 'x' }, {}), { ...event({ type: 'component', component: 'video', props: { url: near, title: 'v', poster: far }, text: 'x' }), load: [near] } as never])
    await until(() => a.$('video'))
    // A list of its own for each component: without it nothing of another site loads.
    expect(loads(a.root)).toEqual(['/b.jpg', near])
    document.body.replaceChildren()
    const b = await shown([{ ...event({ type: 'component', component: 'box', props: { title: 'x', children: [{ component: 'image', props: { url: near, alt: 'a' } }] }, text: 'x' }), load: [near] } as never], { lang: 'it' })
    await until(() => b.$('img'))
    expect(loads(b.root)).toEqual([near])
  })
})

describe('reading and moving', () => {
  it('sorts by a column with empty cells last', () => {
    const rows = [{ n: 2 }, { n: null }, { n: 10 }, { n: 1 }]
    expect(sorted(rows, 'n', false, 'en').map((r) => r.n)).toEqual([1, 2, 10, null])
    expect(sorted(rows, 'n', true, 'en').map((r) => r.n)).toEqual([10, 2, 1, null])
  })

  it('a table says how it is sorted, long lists open whole', async () => {
    const { $, $$, root } = await shown([event(sample('table')), event(sample('list'), { items: Array.from({ length: 12 }, (_, i) => ({ title: `Order ${i}` })) })])
    await until(() => $('[data-component=list]') && $('[data-component=table]'))
    expect($$('th').map((t) => t.getAttribute('aria-sort'))).toEqual([null, null, 'descending', null, null, null])
    $$('th button')[0]!.click()
    await tick()
    expect($('th')!.getAttribute('aria-sort')).toBe('ascending')
    expect($('tbody td')!.textContent).toBe('Fiordaliso Shop')
    expect($$('[data-component=list] li')).toHaveLength(5)
    button(root, 'Show all 12')!.click()
    await tick()
    expect($$('[data-component=list] li')).toHaveLength(12)
  })

  it('tabs and the calendar follow the keys', async () => {
    const { $, $$, root } = await shown([event(sample('tabs')), event(sample('calendar'))])
    await until(() => $('[data-component=tabs]') && $('[data-component=calendar]'))
    const key = (el: Element, k: string) => el.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, composed: true, cancelable: true }))
    key($('[role=tab]')!, 'End')
    await tick()
    expect($$('[role=tab]').map((t) => t.getAttribute('aria-selected'))).toEqual(['false', 'false', 'true'])
    expect((root.activeElement as HTMLElement).textContent).toBe('Costs')
    expect($('.c-dayof')!.textContent).toContain('Miralago Hotel')
    key($('.c-cal [aria-pressed=true]')!, 'ArrowDown')
    await until(() => $('.c-cal [aria-pressed=true]')!.getAttribute('aria-label')!.includes('January 11'))
    await until(() => root.activeElement === $('.c-cal [aria-pressed=true]'))
    expect($('.c-dayof')!.textContent).toContain('Nothing on this day')
  })

  it('Escape closes a window of the answer, not the chat', async () => {
    const { $, root, el } = await shown([event(sample('dialog'))])
    await until(() => $('[data-component=dialog]'))
    button(root, 'Read the terms')!.click()
    await until(() => $('dialog[open] .c-body'))
    $('dialog .c-ib')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, composed: true, cancelable: true }))
    await tick()
    expect(el.isOpen).toBe(true)
  })

  it('three small cards or more share a row', () => {
    const c = (component: string) => ({ kind: 'component', id: '1', component, props: {}, text: '' }) as never
    const t = { kind: 'text', text: 'x' } as never
    expect(cardRows([t, c('product'), c('product'), c('order'), t, c('order'), c('order'), c('table')])).toEqual([undefined, 3, 0, 0, undefined, undefined, undefined, undefined])
  })
})

describe('numbers, days and places', () => {
  const [en, it_] = [format('en-GB'), format('it-IT')]
  it('reads what a person of the language writes', () => {
    expect([it_.read('1.234,5'), it_.read('1.234'), it_.read('1,5'), it_.read('1.5'), en.read('1,234.5'), en.read('abc'), en.read('-3')]).toEqual([1234.5, 1234, 1.5, 1.5, 1234.5, null, -3])
    expect([readDay('4/1/2027', it_), readDay('4/1/2027', format('en-US')), readDay('04.01.27', format('de-DE')), readDay('2027-01-04', it_), readDay('31/2/2027', it_), readDay('4/1', it_)]).toEqual(['2027-01-04', '2027-04-01', '2027-01-04', '2027-01-04', null, null])
    expect(['9', '9:30', '9.30', '930', '3 pm', '12 am', '25:00', 'x'].map(readTime)).toEqual(['09:00', '09:30', '09:30', '09:30', '15:00', '00:00', null, null])
  })
  it('writes in the language', () => {
    expect(it_.num(41250.5, 'EUR')).toMatch(/^41\.250,50\s€$/)
    expect(it_.num(9840, 'EUR')).toMatch(/^9\.840\s€$/)
    expect(en.signed(-4.5, '%')).toBe('\u22124.5%')
    expect(it_.long('2027-01-08')).toBe('Venerdì 8 gennaio 2027')
    expect(it_.weekdays[0]).toMatch(/^lun/)
  })
  it('the same words in both languages', () => {
    expect(Object.keys(componentWords.it).sort()).toEqual(Object.keys(componentWords.en).sort())
    const holes = (x: unknown) => (JSON.stringify(x).match(/\{\w+\}/g) ?? []).sort()
    for (const k of Object.keys(componentWords.en) as Array<keyof typeof componentWords.en>) expect(holes(componentWords.it[k]), k).toEqual(holes(componentWords.en[k]))
    expect(JSON.stringify(componentWords)).not.toContain('\u2014')
  })
  it('keeps the places apart and their distances', () => {
    const { at, bar } = project([{ lat: 45, lon: 9 }, { lat: 46, lon: 9 }, { lat: 45, lon: 10 }])
    expect(at[0]![1]).toBeGreaterThan(at[1]![1])
    // A degree of longitude at 45 degrees is about 0.7 of one of latitude.
    expect((at[2]![0] - at[0]![0]) / (at[0]![1] - at[1]![1])).toBeCloseTo(Math.cos((45.5 * Math.PI) / 180), 2)
    expect(bar!.width).toBeLessThanOrEqual(90)
    expect(project([{ lat: 1, lon: 1 }])).toEqual({ at: [[170, 100]], bar: null })
    const over = project([{ lat: 0, lon: 179 }, { lat: 0, lon: -179 }]).at
    expect(over[1]![0]).toBeGreaterThan(over[0]![0])
  })
  it('a plan starts on a Monday, a long one is marked by months', () => {
    const s = scale([{ start: '2027-01-13', end: '2027-02-02' }])
    expect([new Date(s.from * 864e5).getUTCDay(), s.days, s.months]).toEqual([1, 28, false])
    const l = scale([{ start: '2027-01-13', end: '2028-02-02' }])
    expect(l.months).toBe(true)
    expect(l.marks.length).toBeLessThanOrEqual(8)
  })
  it('a slider applies its rule', () => {
    const at = (apply: 'discount' | 'increase' | 'multiply', amount: number) => applied({ label: '', amount, apply }, 10)
    expect(at('discount', 200)).toBeCloseTo(180)
    expect(at('increase', 200)).toBeCloseTo(220)
    expect(at('multiply', 3)).toBe(30)
  })
})
