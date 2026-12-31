/** Pages shared with a link: the visitor's page and the console's form. */
import { baseOf, inkOn, PageApi, PageError, secretOf, themeOf } from '../src/share/link'
import { words, wordsFor } from '../src/share/words'
import { bodyOf, draftOf, problems, type SharedPage } from '../src/sharedPages'

const PAGE: SharedPage = {
  id: 'p1',
  agent: 'helper',
  status: 'open',
  title: 'Shop',
  welcome: '',
  look: { brand: '#0055aa', scheme: 'light' },
  noticeUrl: null,
  signIn: false,
  changes: true,
  messagesPerVisitor: 5,
  messagesPerAddress: 20,
  messagesPerDay: 50,
  expiresAt: null,
  createdAt: '2026-12-01T00:00:00Z',
  createdBy: 'key:x',
}
const NOW = new Date('2026-12-31T10:00:00')

describe('the visitor page', () => {
  it('reads the secret from the fragment only, and finds its service', () => {
    const secret = 'a'.repeat(43)
    expect(secretOf(`#${secret}`)).toBe(secret)
    for (const bad of ['', '#', '#short', `#${secret}<script>`]) expect(secretOf(bad)).toBeNull()
    expect(baseOf('/agent/p/')).toBe('/agent')
    expect(baseOf('/p/')).toBe('')
  })

  it('sends the secret in the body, never in the address, and says why it failed', async () => {
    const seen: Array<[string, RequestInit]> = []
    const answer = (status: number, body: unknown) =>
      new PageApi('/agent', 'S'.repeat(43), async (url, init) => {
        seen.push([String(url), init as RequestInit])
        return new Response(JSON.stringify(body), { status })
      })
    await answer(200, { token: 't' }).session({ conversationId: 'c1', reason: 'refresh' } as never, 'it')
    expect(seen[0]![0]).toBe('/agent/v1/pages/session')
    expect(JSON.parse(String(seen[0]![1].body))).toEqual({ link: 'S'.repeat(43), locale: 'it', conversationId: 'c1' })
    const e = await answer(404, { error: 'page_closed' }).view().catch((x: unknown) => x)
    expect(e).toBeInstanceOf(PageError)
    expect((e as PageError).code).toBe('page_closed')
  })

  it('writes on the brand colour in the ink that reads better', () => {
    expect(inkOn('#0a1040')).toBe('#ffffff')
    expect(inkOn('#ffe066')).toBe('#000000')
    expect(themeOf({ brand: '#ffe066' }).light).toEqual({ brand: '#ffe066', onBrand: '#000000' })
    expect(themeOf({})).toEqual({ scheme: 'auto', light: {}, dark: {} })
  })

  it('speaks English and Italian, English to anyone else', () => {
    expect(Object.keys(words.it)).toEqual(Object.keys(words.en))
    expect(wordsFor('it-CH')).toBe(words.it)
    expect(wordsFor('fr')).toBe(words.en)
    expect(JSON.stringify(words)).not.toContain(String.fromCharCode(0x2014))
  })
})

describe('the console form', () => {
  it('sends a page back as it came', () => {
    const body = bodyOf(draftOf(PAGE, 'other'), false)
    expect(body).toEqual({
      title: 'Shop',
      welcome: '',
      look: { brand: '#0055aa', scheme: 'light' },
      noticeUrl: null,
      signIn: false,
      changes: true,
      messagesPerVisitor: 5,
      messagesPerAddress: 20,
      messagesPerDay: 50,
      expiresAt: null,
    })
    expect(bodyOf(draftOf(null, 'helper'), true)).toMatchObject({ agent: 'helper', signIn: false, changes: false })
  })

  it('finds what is wrong, field by field', () => {
    const d = draftOf(null, 'helper')
    expect(problems(d, NOW).size).toBe(0)
    expect(problems({ ...d, until: '2026-12-31' }, NOW).size).toBe(0)
    expect([...problems({ ...d, brand: 'red', noticeUrl: 'http://x.example', messagesPerVisitor: '0', messagesPerAddress: '', messagesPerDay: '1e3', until: '2026-12-30' }, NOW)].sort()).toEqual([
      'address',
      'colour',
      'day',
      'notice',
      'until',
      'visitor',
    ])
  })
})
