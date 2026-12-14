import type { MadeFile } from '@evokai/evokai-client/browser'

import { defineElements, type EvokaiChatElement } from '../src/elements'
import { ICON_NAMES } from '../src/icons'
import { fileKind, fileSize } from '../src/visuals'
import { fakeEvokai, tick } from './fake'

defineElements()

const XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
const LONG = 'Sales by region and format for November 2026, with the returns of every shop.xlsx'

const made = (extra: Partial<MadeFile> = {}): MadeFile => {
  const expiresAt = Math.floor(Date.now() / 1000) + 300
  return { id: 'f_1', name: LONG, mediaType: XLSX, size: 18342, path: `/v1/files/f_1?e=${expiresAt}&s=sig`, url: null, expiresAt, ...extra }
}

/** The fake service, with the link route answering `link` (a file, or an HTTP status). */
async function mounted(file: MadeFile, link: MadeFile | number = 404, lang?: string) {
  const evokai = fakeEvokai([[{ type: 'text', delta: 'Here is the workbook.' }, { type: 'file', file } as never]])
  const links: string[] = []
  const fetch = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const url = String(input)
    if (/\/v1\/session\/files\/[^/]+\/link$/.test(url)) {
      links.push(`${init?.method ?? 'GET'} ${url}`)
      return typeof link === 'number'
        ? new Response(JSON.stringify({ error: link === 404 ? 'unknown_file' : 'internal', message: 'No.' }), { status: link, headers: { 'Content-Type': 'application/json' } })
        : new Response(JSON.stringify(link), { status: 200, headers: { 'Content-Type': 'application/json' } })
    }
    return evokai.fetch(input, init)
  }
  const el = document.createElement('evokai-chat') as EvokaiChatElement
  el.fetcher = fetch
  el.setAttribute('base-url', 'https://agents.test/agent')
  el.setAttribute('token-url', '/api/agent/token')
  if (lang) el.setAttribute('locale', lang)
  document.body.append(el)
  await tick()
  const $ = (sel: string) => el.shadowRoot!.querySelector<HTMLElement>(sel)
  el.shadowRoot!.querySelector<HTMLElement>('.launcher')!.click()
  await until(() => $('textarea'))
  await el.send('Make me the workbook')
  await until(() => $('[part~="file"]'))
  return { el, $, links }
}

async function until(fn: () => unknown, ms = 1500) {
  const end = Date.now() + ms
  while (!fn()) {
    if (Date.now() > end) throw new Error('timed out')
    await tick(10)
  }
}

let clicked: Array<{ href: string; download: string }> = []
let spy: ReturnType<typeof vi.spyOn> | null = null

beforeEach(() => {
  clicked = []
  spy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    clicked.push({ href: this.href, download: this.download })
  })
})

afterEach(() => {
  spy?.mockRestore()
  document.body.innerHTML = ''
  localStorage.clear()
})

describe('<evokai-chat>: files the agent made', () => {
  test('a file part is a card: kind icon, name cut but whole in the title, type and size, a download button', async () => {
    const { $ } = await mounted(made())
    const card = $('[part~="file"]')!
    expect(card.dataset.kind).toBe('sheet')
    // After the answer's text, in the same message.
    expect(card.closest('.msg')!.textContent).toContain('Here is the workbook.')
    expect($('[part~="file-name"]')!.textContent).toBe(LONG)
    expect($('[part~="file-name"]')!.getAttribute('title')).toBe(LONG)
    expect($('[part~="file-info"]')!.textContent).toBe('Excel spreadsheet · 18 kB')
    const button = $('[part~="file-download"]') as HTMLButtonElement
    expect(button.tagName).toBe('BUTTON')
    expect(button.type).toBe('button')
    expect(button.getAttribute('aria-label')).toBe(`Download ${LONG}`)
    expect(button.textContent).toBe('Download')
    expect(card.innerHTML).not.toMatch(/[€$]|cost/i)
  })

  test('Italian: type label, size in the locale number format, download label', async () => {
    const { $ } = await mounted(made({ name: 'Report.pdf', mediaType: 'application/pdf', size: 1_234_567 }), 404, 'it')
    expect($('[part~="file"]')!.dataset.kind).toBe('pdf')
    expect($('[part~="file-info"]')!.textContent).toBe('PDF · 1,2 MB')
    expect($('[part~="file-download"]')!.textContent).toBe('Scarica')
    expect($('[part~="file-download"]')!.getAttribute('aria-label')).toBe('Scarica Report.pdf')
  })

  test('a click downloads from the event link while it lasts, with no request', async () => {
    const file = made()
    const { $, links } = await mounted(file)
    $('[part~="file-download"]')!.click()
    await until(() => clicked.length === 1)
    expect(clicked[0]).toEqual({ href: `https://agents.test/agent${file.path}`, download: LONG })
    expect(links).toEqual([])
    expect($('[part~="file-error"]')).toBeNull()
  })

  test('an expired link is renewed first, then downloaded', async () => {
    const expiresAt = Math.floor(Date.now() / 1000) + 300
    const fresh = made({ path: `/v1/files/f_1?e=${expiresAt}&s=new`, expiresAt })
    const { $, links } = await mounted(made({ expiresAt: Math.floor(Date.now() / 1000) - 5 }), fresh)
    $('[part~="file-download"]')!.click()
    await until(() => clicked.length === 1)
    expect(links).toEqual(['POST https://agents.test/agent/v1/session/files/f_1/link'])
    expect(clicked[0]!.href).toBe(`https://agents.test/agent/v1/files/f_1?e=${expiresAt}&s=new`)
  })

  test('a file that is gone says so inline, in Italian too, and the button stops', async () => {
    const { $ } = await mounted(made({ expiresAt: 1 }), 404, 'it')
    const button = $('[part~="file-download"]') as HTMLButtonElement
    button.click()
    await until(() => $('[part~="file-error"]'))
    expect($('[part~="file-error"]')!.textContent).toBe('File non più disponibile')
    expect($('[part~="file-error"]')!.getAttribute('role')).toBe('alert')
    expect(button.disabled).toBe(true)
    expect(clicked).toEqual([])
  })

  test('another failure asks to try again and keeps the button', async () => {
    const { $ } = await mounted(made({ expiresAt: 1 }), 500)
    const button = $('[part~="file-download"]') as HTMLButtonElement
    button.click()
    await until(() => $('[part~="file-error"]'))
    expect($('[part~="file-error"]')!.textContent).toBe('The download did not start. Try again.')
    await until(() => !button.disabled)
  })

  test('a reloaded conversation draws the card from its history and gets a fresh link on click', async () => {
    // What the service keeps: the card, never the link (it has expired by the time anyone reloads).
    const kept = { id: 'f_1', name: LONG, mediaType: XLSX, size: 18342 }
    const stored = [
      { id: 'u1', turnId: 't1', role: 'user', text: 'Make me the workbook', events: [], feedback: null },
      {
        id: 'a1',
        turnId: 't1',
        role: 'assistant',
        text: 'Here is the workbook.',
        events: [{ type: 'tool', name: 'skill_run', status: 'done' }, { type: 'file', file: kept }, { type: 'text', delta: 'Here is the workbook.' }],
        feedback: null,
      },
    ]
    const expiresAt = Math.floor(Date.now() / 1000) + 300
    const fresh = { ...kept, path: `/v1/files/f_1?e=${expiresAt}&s=new`, url: null, expiresAt }
    localStorage.setItem('evokai.conversation', 'c1')
    const evokai = fakeEvokai([])
    const links: string[] = []
    const el = document.createElement('evokai-chat') as EvokaiChatElement
    el.fetcher = async (input, init) => {
      const url = String(input)
      if (url.endsWith('/v1/session/conversation')) {
        return new Response(JSON.stringify({ messages: stored, pending: null, lastSeq: 9, runningTurnId: null }), { headers: { 'Content-Type': 'application/json' } })
      }
      if (/\/v1\/session\/files\/[^/]+\/link$/.test(url)) {
        links.push(`${init?.method ?? 'GET'} ${url}`)
        return new Response(JSON.stringify(fresh), { status: 200, headers: { 'Content-Type': 'application/json' } })
      }
      return evokai.fetch(input, init)
    }
    el.setAttribute('base-url', 'https://agents.test/agent')
    el.setAttribute('token-url', '/api/agent/token')
    document.body.append(el)
    await tick()
    const $ = (sel: string) => el.shadowRoot!.querySelector<HTMLElement>(sel)
    el.open()
    await until(() => $('[part~="file"]'))
    expect(el.shadowRoot!.querySelectorAll('[part~="file"]').length).toBe(1)
    expect($('[part~="file-name"]')!.textContent).toBe(LONG)
    expect($('[part~="file-info"]')!.textContent).toBe('Excel spreadsheet · 18 kB')
    $('[part~="file-download"]')!.click()
    await until(() => clicked.length === 1)
    expect(links).toEqual(['POST https://agents.test/agent/v1/session/files/f_1/link'])
    expect(clicked[0]).toEqual({ href: `https://agents.test/agent/v1/files/f_1?e=${expiresAt}&s=new`, download: LONG })
  })

  test('kinds and sizes', () => {
    const kind = (name: string, mediaType: string) => fileKind({ name, mediaType })
    expect(kind('a.docx', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document')).toBe('doc')
    expect(kind('a.pptx', 'application/vnd.openxmlformats-officedocument.presentationml.presentation')).toBe('slides')
    expect(kind('a.csv', 'text/csv')).toBe('csv')
    expect(kind('a.png', 'image/png')).toBe('image')
    expect(kind('a.xlsx', 'application/octet-stream')).toBe('sheet')
    expect(kind('a.bin', 'application/octet-stream')).toBe('other')
    expect(fileSize(950, 'en')).toBe('950 B')
    expect(fileSize(4_321, 'en')).toBe('4.3 kB')
    expect(fileSize(18_342, 'en')).toBe('18 kB')
    expect(fileSize(2_400_000, 'it')).toBe('2,4 MB')
    expect(ICON_NAMES).toEqual(expect.arrayContaining(['download', 'fileSheet', 'fileDoc', 'fileSlides', 'filePdf', 'fileCsv', 'fileImage']))
  })
})
