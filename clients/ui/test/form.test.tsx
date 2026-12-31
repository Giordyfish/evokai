import { EvokaiSession, type ClientToolEvent } from '@evokai/evokai-client/browser'
import { createElement } from 'react'
import { flushSync } from 'react-dom'
import { createRoot } from 'react-dom/client'

import { defineElements, type EvokaiChatElement } from '../src/elements'
import { EvokaiChat } from '../src/react'
import { fakeEvokai, tick } from './fake'

defineElements()

const session = () => new EvokaiSession({ baseUrl: 'https://a.test/agent', token: { token: 't' }, fetch: f.fetch as never })
let f: ReturnType<typeof fakeEvokai>
const DONE = [{ type: 'done' as const, conversationId: 'c1', reason: 'end_turn' as const }]

function page(attributes: string): EvokaiChatElement {
  document.body.innerHTML = `<main></main><evokai-chat ${attributes}></evokai-chat>`
  return document.querySelector('evokai-chat') as EvokaiChatElement
}
const sent = () => (f.calls.filter((c) => c.url.endsWith('/chat')).at(-1)?.body as { form?: { fields: Array<{ name: string; value: unknown }> } }).form

describe('the form of the page', () => {
  beforeEach(() => {
    f = fakeEvokai([DONE, DONE, DONE])
  })

  test('form-selector finds it when a message is sent, and again after the page replaced it', async () => {
    const s = session()
    const chat = page('form-selector="#visit"')
    chat.session = s
    expect(chat.controller?.session).toBe(s)
    await s.chat({ text: 'a' })
    expect(sent()).toBeUndefined()
    const main = document.querySelector('main') as HTMLElement
    main.innerHTML = '<form id="visit"><input name="company" value="Miralago"></form>'
    await s.chat({ text: 'b' })
    expect(sent()?.fields).toMatchObject([{ name: 'company', value: 'Miralago' }])
    main.innerHTML = '<form id="visit"><input name="company" value="Porto"></form>'
    s.ingest({ type: 'client_tool', callId: 'c1', name: 'ui_form', args: { form: 'visit', values: { company: 'Aurora' } }, wait: false, turnId: 't9', seq: 90 } as unknown as ClientToolEvent)
    // The page's new form holds something the agent has not read: it stays.
    await vi.waitFor(() => expect(main.querySelector('input')?.value).toBe('Porto'))
    await s.chat({ text: 'c' })
    s.ingest({ type: 'client_tool', callId: 'c2', name: 'ui_form', args: { form: 'visit', values: { company: 'Aurora' } }, wait: false, turnId: 't9', seq: 91 } as unknown as ClientToolEvent)
    await vi.waitFor(() => expect(main.querySelector('input')?.value).toBe('Aurora'))
  })

  test('the property wins, and a session’s own form is left alone', async () => {
    const s = session()
    s.setForm({ read: () => ({ fields: [{ name: 'mine', value: 'x' }] }), write: () => undefined })
    const chat = page('')
    chat.session = s
    expect(chat.controller).not.toBeNull()
    await s.chat({ text: 'a' })
    expect(sent()?.fields[0]?.name).toBe('mine')
    const form = document.createElement('form')
    form.innerHTML = '<input name="other">'
    document.body.append(form)
    chat.form = form
    await s.chat({ text: 'b' })
    expect(sent()?.fields[0]?.name).toBe('other')
    chat.form = null
    await s.chat({ text: 'c' })
    expect(sent()).toBeUndefined()
  })

  test('drawn again and again in React, it is bound once and what the person changed stays', async () => {
    const s = session()
    document.body.innerHTML = '<form id="visit"><input name="company" value="Miralago"></form><div></div>'
    const form = document.querySelector('form') as HTMLFormElement
    const added = vi.spyOn(form, 'addEventListener')
    const root = createRoot(document.querySelector('div') as HTMLElement)
    const draw = async (more: object = {}) => {
      flushSync(() => root.render(createElement(EvokaiChat, { session: s, form, ...more })))
      await tick()
    }
    await draw()
    const once = added.mock.calls.length
    expect(once).toBeGreaterThan(0)
    await s.chat({ text: 'a' })
    const input = form.querySelector('input') as HTMLInputElement
    input.value = 'Porto'
    for (const title of ['one', 'two', 'three']) await draw({ title })
    s.ingest({ type: 'client_tool', callId: 'c1', name: 'ui_form', args: { form: 'visit', values: { company: 'Aurora' } }, wait: true, turnId: 't9', seq: 90 } as unknown as ClientToolEvent)
    await vi.waitFor(() => expect(f.calls.some((c) => c.url.endsWith('/tool-results'))).toBe(true))
    expect(input.value).toBe('Porto')
    expect(new Set(added.mock.calls.map((c) => c[1])).size).toBeLessThanOrEqual(once)
    const removed = vi.spyOn(form, 'removeEventListener')
    root.unmount()
    await tick()
    expect(removed.mock.calls.length).toBeGreaterThan(0)
  })
})
