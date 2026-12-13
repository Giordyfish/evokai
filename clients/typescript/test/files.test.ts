// @vitest-environment jsdom
import { EvokaiSession, fileLinkFresh } from '../src/browser/session'
import { fromStored, initialState, reduce, type SessionState } from '../src/browser/store'
import type { EvokaiEvent, MadeFile } from '../src/core/types'
import { json, mockFetch } from './helpers/fetch'

const BASE = 'https://agents.test/agent'
const XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
const NOW_S = 1_765_650_000

const made = (extra: Partial<MadeFile> = {}): MadeFile => ({
  id: 'f_123',
  name: 'Sales November 2026.xlsx',
  mediaType: XLSX,
  size: 18342,
  path: `/v1/files/f_123?e=${NOW_S + 300}&s=old`,
  url: null,
  expiresAt: NOW_S + 300,
  ...extra,
})

const ev = (e: EvokaiEvent): { type: 'event'; event: EvokaiEvent } => ({ type: 'event', event: e })
const run = (s: SessionState, ...actions: Parameters<typeof reduce>[1][]) => actions.reduce(reduce, s)

/** Records the clicks on download anchors instead of navigating (jsdom does not download). */
function clicks(): { hrefs: Array<{ href: string; download: string }>; restore: () => void } {
  const hrefs: Array<{ href: string; download: string }> = []
  const spy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    hrefs.push({ href: this.href, download: this.download })
  })
  return { hrefs, restore: () => spy.mockRestore() }
}

describe('made files', () => {
  test('a live file event becomes a file part of its turn, after the text', () => {
    const file = made()
    const s = run(
      initialState(),
      ev({ type: 'conversation', id: 'c1', turnStarted: true, turnId: 't1', seq: 1 }),
      ev({ type: 'text', delta: 'Here is the workbook.', turnId: 't1', seq: 2 }),
      ev({ type: 'file', file, turnId: 't1', seq: 3 }),
    )
    expect(s.messages[0]!.parts).toEqual([
      { kind: 'text', text: 'Here is the workbook.' },
      { kind: 'file', file },
    ])
  })

  test('a stored file event is rebuilt in place, like a chart', () => {
    const file = made()
    const msgs = fromStored(
      [
        {
          id: 'm1',
          turnId: 't1',
          role: 'assistant',
          text: '',
          events: [{ type: 'text', delta: 'Done.' }, { type: 'file', file }, { type: 'text', delta: 'Anything else?' }],
          feedback: null,
        },
      ],
      null,
    )
    expect(msgs[0]!.parts.map((p) => p.kind)).toEqual(['text', 'file', 'text'])
    expect(msgs[0]!.parts[1]).toEqual({ kind: 'file', file })
  })

  test('an event type the store does not know is ignored, and a file event without a file draws nothing', () => {
    const s = run(
      initialState(),
      ev({ type: 'text', delta: 'a', turnId: 't', seq: 1 }),
      ev({ type: 'hologram', shape: 'cube', turnId: 't', seq: 2 } as unknown as EvokaiEvent),
      ev({ type: 'file', turnId: 't', seq: 3 } as unknown as EvokaiEvent),
    )
    expect(s.messages[0]!.parts).toEqual([{ kind: 'text', text: 'a' }])
    expect(s.lastSeq).toBe(3)
  })

  test('a link is used while it lasts more than 15 seconds', () => {
    const now = NOW_S * 1000
    expect(fileLinkFresh({ expiresAt: NOW_S + 300 }, now)).toBe(true)
    expect(fileLinkFresh({ expiresAt: NOW_S + 16 }, now)).toBe(true)
    expect(fileLinkFresh({ expiresAt: NOW_S + 15 }, now)).toBe(false)
    expect(fileLinkFresh({ expiresAt: NOW_S - 1 }, now)).toBe(false)
    expect(fileLinkFresh({ expiresAt: undefined as unknown as number }, now)).toBe(false)
  })

  test('a fresh link downloads from the event path under baseUrl, without a request', async () => {
    vi.useFakeTimers({ now: NOW_S * 1000, toFake: ['Date'] })
    const c = clicks()
    try {
      const m = mockFetch({})
      const s = new EvokaiSession({ baseUrl: BASE, token: 'tok', fetch: m.fetch })
      await s.downloadFile(made())
      expect(m.calls).toEqual([])
      expect(c.hrefs).toEqual([{ href: `${BASE}/v1/files/f_123?e=${NOW_S + 300}&s=old`, download: 'Sales November 2026.xlsx' }])
      // The anchor does not stay in the page.
      expect(document.querySelectorAll('a').length).toBe(0)
    } finally {
      c.restore()
      vi.useRealTimers()
    }
  })

  test('an expiring link is renewed with the session token, and the renewed one is reused', async () => {
    vi.useFakeTimers({ now: NOW_S * 1000, toFake: ['Date'] })
    const c = clicks()
    try {
      const fresh = made({ path: `/v1/files/f_123?e=${NOW_S + 400}&s=new`, url: `https://public.test/agent/v1/files/f_123?e=${NOW_S + 400}&s=new`, expiresAt: NOW_S + 400 })
      const m = mockFetch({ 'POST /agent/v1/session/files/f_123/link': () => json(fresh) })
      const s = new EvokaiSession({ baseUrl: BASE, token: 'tok', fetch: m.fetch })
      const stale = made({ expiresAt: NOW_S + 10 })
      expect(await s.fileHref(stale)).toBe(`${BASE}/v1/files/f_123?e=${NOW_S + 400}&s=new`)
      expect(m.calls).toHaveLength(1)
      expect(m.calls[0]!.method).toBe('POST')
      expect(m.calls[0]!.headers.authorization).toBe('Bearer tok')
      // The part still carries the old link: the session remembers the fresh one.
      await s.downloadFile(stale)
      expect(m.calls).toHaveLength(1)
      expect(c.hrefs.map((h) => h.href)).toEqual([`${BASE}/v1/files/f_123?e=${NOW_S + 400}&s=new`])
    } finally {
      c.restore()
      vi.useRealTimers()
    }
  })

  test('a file from the history has no link: one is asked for, then reused', async () => {
    vi.useFakeTimers({ now: NOW_S * 1000, toFake: ['Date'] })
    const c = clicks()
    try {
      const fresh = made({ path: `/v1/files/f_123?e=${NOW_S + 300}&s=new`, expiresAt: NOW_S + 300 })
      const m = mockFetch({ 'POST /agent/v1/session/files/f_123/link': () => json(fresh) })
      const s = new EvokaiSession({ baseUrl: BASE, token: 'tok', fetch: m.fetch })
      const stored = { id: 'f_123', name: 'Vendite.xlsx', mediaType: made().mediaType, size: 10 }
      expect(fileLinkFresh(stored)).toBe(false)
      await s.downloadFile(stored)
      await s.downloadFile(stored)
      expect(m.calls).toHaveLength(1)
      expect(c.hrefs.map((h) => h.href)).toEqual([`${BASE}/v1/files/f_123?e=${NOW_S + 300}&s=new`, `${BASE}/v1/files/f_123?e=${NOW_S + 300}&s=new`])
    } finally {
      c.restore()
      vi.useRealTimers()
    }
  })

  test('a file that is gone rejects with unknown_file and clicks nothing', async () => {
    vi.useFakeTimers({ now: NOW_S * 1000, toFake: ['Date'] })
    const c = clicks()
    try {
      const m = mockFetch({ 'POST /agent/v1/session/files/f_123/link': () => json({ error: 'unknown_file', message: 'Unknown file.' }, 404) })
      const s = new EvokaiSession({ baseUrl: BASE, token: 'tok', fetch: m.fetch })
      await expect(s.fileLink('f_123')).rejects.toMatchObject({ name: 'EvokaiNotFoundError', status: 404, code: 'unknown_file' })
      await expect(s.downloadFile(made({ expiresAt: NOW_S - 60 }))).rejects.toMatchObject({ status: 404, code: 'unknown_file' })
      expect(c.hrefs).toEqual([])
    } finally {
      c.restore()
      vi.useRealTimers()
    }
  })
})
