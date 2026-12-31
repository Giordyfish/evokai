// @vitest-environment jsdom
import { bindForm, fillForm, formValues, type FormField, type PageForm } from '../src/browser/form'
import { EvokaiSession } from '../src/browser/session'
import type { ClientToolEvent } from '../src/core/types'
import { mockFetch } from './helpers/fetch'

const HTML = `
<form id="visit" aria-label="Book a visit">
  <label>Company <input name="company" required maxlength="40" value="Miralago"></label>
  <label for="m">E-mail</label><input id="m" name="email" type="email" aria-describedby="mh"><p id="mh">We answer here</p>
  <label>People <input name="people" type="number" min="1" max="9" value="2"></label>
  <label>Day <input name="day" type="date" min="2027-01-01"></label>
  <label>Place <select name="place"><option value="">Choose</option><option value="f">Factory</option><option value="s">Shop</option><option value="x" disabled>Closed</option></select></label>
  <fieldset><legend>Topics</legend><label><input type="checkbox" name="topics" value="b">Bowls</label><label><input type="checkbox" name="topics" value="p" checked>Plates</label></fieldset>
  <fieldset><legend>How</legend><label><input type="radio" name="how" value="car">Car</label><label><input type="radio" name="how" value="train">Train</label></fieldset>
  <label><input type="checkbox" name="lunch">We stay for lunch</label>
  <label>Notes <textarea name="notes"></textarea></label>
  <input name="ref" value="R1" readonly aria-label="Reference">
  <input name="secret" type="password" value="hunter2"><input name="token" type="hidden" value="t0k">
  <input name="card" autocomplete="cc-number" value="4111"><input name="code" autocomplete="one-time-code" value="123456">
  <input name="mine" data-evokai-ignore value="private"><input name="off" disabled value="x">
  <button name="go" value="1">Send</button>
</form>`

let el: HTMLFormElement
let form: PageForm
beforeEach(() => {
  document.body.innerHTML = HTML
  el = document.querySelector('form') as HTMLFormElement
  form = bindForm(el)
})

const field = (name: string): FormField => form.read()!.fields.find((f) => f.name === name)!

describe('a form of the page', () => {
  test('is read with labels, limits and options, never with what is private', () => {
    const s = form.read()!
    expect([s.id, s.title]).toEqual(['visit', 'Book a visit'])
    expect(s.fields.map((f) => f.name)).toEqual(['company', 'email', 'people', 'day', 'place', 'topics', 'how', 'lunch', 'notes', 'ref'])
    expect(JSON.stringify(s)).not.toMatch(/hunter2|t0k|4111|123456|private/)
    expect(field('company')).toEqual({ name: 'company', label: 'Company', type: 'text', value: 'Miralago', write: true, required: true, max_length: 40 })
    expect(field('email')).toMatchObject({ type: 'email', value: null, hint: 'We answer here' })
    expect(field('people')).toMatchObject({ type: 'number', value: 2, min: 1, max: 9 })
    expect(field('place')).toMatchObject({ type: 'choice', value: null, options: [{ value: 'f', label: 'Factory' }, { value: 's', label: 'Shop' }] })
    expect(field('topics')).toMatchObject({ type: 'choices', label: 'Topics', value: ['p'] })
    expect(field('how')).toMatchObject({ type: 'choice', label: 'How', value: null })
    expect(field('lunch')).toMatchObject({ type: 'boolean', label: 'We stay for lunch', value: false })
    expect(field('ref').write).toBe(false)
    el.remove()
    expect(form.read()).toBeNull()
  })

  test('the page chooses what the agent sees', () => {
    form = bindForm(el, { title: 'Visit', fields: (n) => (n === 'notes' ? false : n === 'email' ? 'read' : true) })
    expect(form.read()!.title).toBe('Visit')
    expect(form.read()!.fields.some((f) => f.name === 'notes')).toBe(false)
    expect(field('email').write).toBe(false)
  })

  test('is written like the person does, and marked until they change it', async () => {
    const seen: string[] = []
    el.addEventListener('input', (e) => seen.push(`input ${(e.target as HTMLInputElement).name}`))
    el.addEventListener('change', (e) => seen.push(`change ${(e.target as HTMLInputElement).name}`))
    const values = { email: 'ada@example.org', people: 4, day: '2027-01-12', place: 's', topics: ['b'], how: 'train', lunch: true, notes: 'Two\nlines' }
    const r = await fillForm(form, values, formValues(form.read()!))
    expect(r.kept).toEqual([])
    expect(r.written).toEqual(Object.keys(values))
    expect(r.values).toMatchObject(values)
    for (const n of Object.keys(values)) expect(seen, n).toEqual(expect.arrayContaining([`input ${n}`, `change ${n}`]))
    const email = el.elements.namedItem('email') as HTMLInputElement
    expect(email.hasAttribute('data-evokai-filled')).toBe(true)
    email.value = 'ada@'
    email.dispatchEvent(new Event('input', { bubbles: true }))
    expect(email.hasAttribute('data-evokai-filled')).toBe(false)
  })

  test('leaves the field the person is typing in, and what they changed meanwhile', async () => {
    const told = formValues(form.read()!)
    const company = el.elements.namedItem('company') as HTMLInputElement
    ;(el.elements.namedItem('notes') as HTMLTextAreaElement).value = 'Call first'
    company.focus()
    const r = await fillForm(form, { company: 'Porto', notes: 'Nothing', people: 3 }, told)
    expect(r.written).toEqual(['people'])
    expect(r.kept).toEqual([
      { name: 'company', why: 'typing' },
      { name: 'notes', why: 'changed' },
    ])
    expect(r.values).toMatchObject({ company: 'Miralago', notes: 'Call first', people: 3 })
    // Now the agent knows what is there: asked again, it may replace it.
    company.blur()
    expect((await fillForm(form, { notes: 'Nothing' }, r.values)).written).toEqual(['notes'])
    await expect(fillForm(form, { ref: 'R2' }, r.values)).rejects.toThrow('ref')
  })
})

describe('in a session', () => {
  const call = (values: object): ClientToolEvent => ({ type: 'client_tool', callId: 'c1', name: 'ui_form', args: { values }, wait: true, turnId: 't', seq: 2 }) as unknown as ClientToolEvent

  test('goes with each message, and the agent’s values come back into it', async () => {
    const m = mockFetch({
      'POST /agent/v1/session/chat': () => new Response('event: done\ndata: {"type":"done","conversationId":"c","reason":"end_turn","turnId":"t","seq":1}\n\n', { headers: { 'Content-Type': 'text/event-stream' } }),
      'POST /agent/v1/session/tool-results': () => new Response('{"ok":true}', { headers: { 'Content-Type': 'application/json' } }),
    })
    const session = new EvokaiSession({ baseUrl: 'https://a.test/agent', token: { token: 'x' }, fetch: m.fetch })
    session.setForm(el)
    await session.chat({ text: 'Fill it in' })
    const body = m.calls.find((c) => c.url.endsWith('/chat'))!.body as { form: { fields: FormField[] } }
    expect(body.form.fields).toHaveLength(10)
    ;(el.elements.namedItem('people') as HTMLInputElement).value = '5'
    session.ingest(call({ people: 7, email: 'ada@example.org' }))
    await vi.waitFor(() => expect(m.calls.some((c) => c.url.endsWith('/tool-results'))).toBe(true))
    expect(m.calls.find((c) => c.url.endsWith('/tool-results'))!.body).toMatchObject({
      callId: 'c1',
      result: { written: ['email'], kept: [{ name: 'people', why: 'changed' }], values: { people: 5, email: 'ada@example.org' } },
    })
    session.setForm(null)
    await session.chat({ text: 'And now?' })
    expect((m.calls.filter((c) => c.url.endsWith('/chat')).at(-1)!.body as object)).not.toHaveProperty('form')
  })

  test('without a form the agent is told so', async () => {
    const m = mockFetch({ 'POST /agent/v1/session/tool-results': () => new Response('{"ok":true}', { headers: { 'Content-Type': 'application/json' } }) })
    const session = new EvokaiSession({ baseUrl: 'https://a.test/agent', token: { token: 'x' }, fetch: m.fetch })
    session.ingest(call({ a: 1 }))
    await vi.waitFor(() => expect(m.calls).toHaveLength(1))
    expect(m.calls[0]!.body).toEqual({ callId: 'c1', error: 'No form is open on the page.' })
  })
})
