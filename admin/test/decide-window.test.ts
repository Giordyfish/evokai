/**
 * The window of Evokai Desktop that asks about a message (desktop/ui/decide.js, no build): its words for each
 * question, in the language of Evokai's pages.
 */
const source = Object.values(import.meta.glob('../../desktop/ui/decide.js', { query: '?raw', import: 'default', eager: true }))[0] as string

type El = { textContent: string; hidden: boolean; disabled: boolean; checked: boolean; rows: El[]; click?: () => void }

function open(question: object, hash = '#en') {
  const made: Record<string, El> = {}
  const el = (): El & Record<string, unknown> => {
    const self = { textContent: '', hidden: false, disabled: false, checked: false, rows: [] as El[], style: { setProperty: () => {} } }
    return { ...self, append: (...x: El[]) => void self.rows.push(...x), addEventListener: (_: string, f: () => void) => void (made.last = Object.assign(made.last ?? el(), { click: f })) }
  }
  const document = { documentElement: { lang: '' }, getElementById: (id: string) => (made[id] ??= el()), createElement: el }
  const location = { hash, href: '' }
  const q = { control: 'scope', tool: 'Claude Code', items: [], more: 0, detail: '', canHide: false, lasting: false, seconds: 55, otherwise: 'stop', ...question }
  new Function('window', 'document', 'location', 'addEventListener', 'setTimeout', source)({ QUESTION: q }, document, location, () => {}, () => {})
  const said = (id: string) => made[id]!.textContent
  return { lang: document.documentElement.lang, title: said('title'), line: said('line'), send: said('send'), stop: said('stop'), hide: made.hide!.hidden ? null : said('hide'), rows: (made.items?.rows ?? []).map((li) => (li.rows.length ? li.rows.map((x) => x.textContent) : [li.textContent])) }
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

  it('promises nothing where nothing can be hidden', () => {
    expect(open({ ...hiding, canHide: false, more: 0 }).rows).toEqual([['a'], ['b']])
  })

  it('offers a blocked tool back', () => {
    const asked = { control: 'gateway.tool', language: 'it' }
    expect(open(asked)).toMatchObject({ title: 'Hai bloccato Claude Code. Lo riattivo?', send: 'Riattiva e invia', stop: 'Lascia bloccato', hide: null })
  })
})
