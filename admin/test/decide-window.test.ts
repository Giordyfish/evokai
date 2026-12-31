/**
 * The window of Evokai Desktop that asks about a message (desktop/ui/decide.js, no build): its words for each
 * question, in the language of Evokai's pages.
 */
const source = Object.values(import.meta.glob('../../desktop/ui/decide.js', { query: '?raw', import: 'default', eager: true }))[0] as string

type El = { textContent: string; hidden: boolean; disabled: boolean; checked: boolean; rows: El[]; on: Record<string, () => void> }

function open(question: object, hash = '#en') {
  const made: Record<string, El> = {}
  const el = (): El & Record<string, unknown> => {
    const self: El & Record<string, unknown> = { textContent: '', hidden: false, disabled: false, checked: false, rows: [], on: {} }
    return Object.assign(self, {
      append: (...x: El[]) => void self.rows.push(...x),
      addEventListener: (name: string, f: () => void) => void (self.on[name] = f),
      setAttribute: () => {},
      animate: () => ({ cancel: () => {} }),
    })
  }
  const document = { documentElement: { lang: '' }, getElementById: (id: string) => (made[id] ??= el()), createElement: el }
  const location = { hash, href: '' }
  const q = { control: 'scope', tool: 'Claude Code', items: [], more: 0, detail: '', canHide: false, lasting: false, seconds: 55, idle: 60, least: 15, mascot: 'on', otherwise: 'stop', ...question }
  const names = ['window', 'document', 'location', 'addEventListener', 'setTimeout', 'clearTimeout', 'matchMedia']
  const LANGUAGE = hash === '#it' ? 'it' : 'en'
  new Function(...names, source)({ QUESTION: q, LANGUAGE }, document, location, () => {}, () => 1, () => {}, () => ({ matches: false }))
  const said = (id: string) => made[id]!.textContent
  return { made, location, lang: document.documentElement.lang, title: said('title'), line: said('line'), send: said('send'), stop: said('stop'), hide: made.hide!.hidden ? null : said('hide'), rows: (made.items?.rows ?? []).map((li) => (li.rows.length ? li.rows.map((x) => x.rows[0]?.textContent ?? x.textContent) : [li.textContent])) }
}

const hiding = { control: 'hiding', items: [{ type: 'email', text: 'a' }, { type: 'secret', text: 'b' }], canHide: true, lasting: true, otherwise: 'hide', more: 2 }

describe('the window that asks', () => {
  it('speaks the language of the pages before the one of the computer', () => {
    expect(open({ language: 'it' }, '#en').lang).toBe('it')
    expect(open({ language: 'en' }, '#it').lang).toBe('en')
    expect(open({}, '#it').lang).toBe('it')
    expect(open({ language: 'fr' }, '#it').lang).toBe('it')
  })

  it('says what happens to a message without an answer', () => {
    expect(open(hiding)).toMatchObject({ title: 'Shall I hide these 4?', hide: 'Hide and send', send: 'Send in clear', stop: 'Cancel' })
    expect(open(hiding).line).toContain('goes hidden')
    expect(open({ detail: 'x' }).line).toContain('stays stopped')
  })

  it('shows what the model will read instead', () => {
    const { rows } = open(hiding)
    expect(rows).toEqual([['a', '→', '[EMAIL_····]'], ['b', '→', '[SECRET_····]'], ['and 2 more']])
  })

  it('names the file, and says what of it goes as it is', () => {
    const file = { ...hiding, file: 'offer.docx', more: 0 }
    const read = open(file, '#it')
    expect(read).toMatchObject({ title: 'Nascondo questi 2 dati in «offer.docx»?', line: 'Se non rispondi, parte nascosto.' })
    expect(read.made.where!.textContent).toBe('Il tuo file per Claude Code')
    expect(read.made.note!.hidden).toBe(true)
    const some = open({ ...file, otherwise: 'stop', unread: { image: 2, file: 1 } }, '#it')
    expect(some.made.note!.textContent).toContain('2 immagini e un file allegato')
    expect(some.line).toBe('Se non rispondi, il file non parte.')
    const none = open({ control: 'input.unread', file: 'a.png', unread: { picture: 1 } })
    expect(none).toMatchObject({ title: 'Evokai cannot read «a.png»', hide: null, send: 'Send in clear', stop: 'Cancel' })
    expect(none.made.note!.textContent).toBe('If you send it, the AI gets it as it is.')
    const stuck = open({ control: 'input.unread', items: hiding.items, file: 'a.pdf', unread: { unwritable_layout: 1 } })
    expect(stuck.title).toBe('Evokai cannot hide the data in «a.pdf»')
  })

  it('tells what the tool added from what the person wrote', () => {
    const [a, b] = hiding.items
    const mixed = open({ ...hiding, more: 0, items: [a, { ...b, added: true }] }, '#it')
    expect(mixed.rows.map((r) => r[0])).toEqual(['a', 'Aggiunti da Claude Code, da note o file:', 'b'])
    expect(mixed.made.wrote!.textContent).toBe('Hai scritto')
    const all = open({ ...hiding, more: 0, items: [{ ...a, added: true }] })
    expect(all.rows.map((r) => r[0])).toEqual(['a'])
    expect(all.made.wrote!.textContent).toBe('Claude Code added')
  })

  it('promises nothing where nothing can be hidden', () => {
    expect(open({ ...hiding, canHide: false, more: 0 }).rows).toEqual([['a'], ['b']])
  })

  it('lets each value go or hides it', () => {
    const w = open({ ...hiding, more: 0 })
    const [, , cell] = w.made.items!.rows[1]!.rows
    cell!.on.click!()
    expect(cell!.rows[0]!.textContent).toBe('b')
    expect([w.made.title, w.made.hide, w.made.send].map((x) => x!.textContent)).toEqual(['Shall I hide 1 of these 2?', 'Send like this', 'All in clear'])
    w.made.hide!.on.click!()
    expect(w.location.href).toBe('evokai-do:decide?answer=hide&always=0&clear=1&plays=1')
    expect(w.made.mage).toMatchObject({ src: 'cast-mix.webp' })
    cell!.on.click!()
    expect(w.made.title!.textContent).toBe('Shall I hide these 2?')
  })

  it('has no time to show when it waits for the person', () => {
    const w = open({ ...hiding, seconds: 0 })
    expect([w.made.left!.hidden, w.line]).toEqual([true, 'The message waits for your answer.'])
    expect(open(hiding).made.left!.hidden).toBe(false)
  })

  it('shows the wizard as it was chosen', () => {
    const w = open({ ...hiding, mascot: 'hidden' })
    w.made.send!.on.click!()
    expect(w.made.wizard!.hidden).toBe(true)
    expect(w.location.href).toBe('evokai-do:decide?answer=send&always=0&clear=&plays=0')
    expect(open({ ...hiding, mascot: 'still' }).made.mage).toMatchObject({ src: 'wizard-still.png' })
  })

  it('offers a blocked tool back', () => {
    const asked = { control: 'gateway.tool', language: 'it' }
    expect(open(asked)).toMatchObject({ title: 'Hai bloccato Claude Code. Lo riattivo?', send: 'Riattiva e invia', stop: 'Lascia bloccato', hide: null })
  })
})
