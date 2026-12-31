/** A fake Evokai behind `fetch`: a token endpoint, the session routes and scripted turns streamed as SSE. */
import type { Connection, EvokaiEvent, Memory, MemoryState, SourceCheck } from '@evokai/evokai-client/browser'

export interface Call {
  method: string
  url: string
  body: unknown
}

export function sseBody(events: Array<Partial<EvokaiEvent> & { type: string }>): string {
  return events.map((e, i) => `event: ${e.type}\ndata: ${JSON.stringify({ turnId: 't1', seq: i + 1, ...e })}\n\n`).join('')
}

export interface FakeMemory {
  mode: MemoryState['mode']
  consent: MemoryState['consent']
  items: Memory[]
}

export function memory(id: string, text: string, kind: Memory['kind'], extra: Partial<Memory> = {}): Memory {
  return { id, text, kind, agent: 'helper', source: 'agent', createdAt: '2026-11-03T10:00:00Z', updatedAt: null, expiresAt: null, lastUsedAt: null, uses: 0, ...extra }
}

/** The memory state the service would answer for a mode and a consent. */
export function memoryState(m: { mode: MemoryState['mode']; consent: MemoryState['consent'] }): MemoryState {
  const active = m.mode === 'on' ? m.consent !== 'declined' : m.mode === 'ask' ? m.consent === 'granted' : false
  return { mode: m.mode, consent: m.consent, active, ask: m.mode === 'ask' && m.consent === 'unknown' }
}

export function fakeEvokai(
  turns: Array<Array<Partial<EvokaiEvent> & { type: string }>>,
  mem: FakeMemory = { mode: 'on', consent: 'unknown', items: [] },
  connections: Connection[] = [],
  attachments: unknown = null,
  /** HTTP errors the next chat requests get, in order, before any scripted turn. */
  refusals: Array<{ status: number; code: string }> = [],
) {
  const calls: Call[] = []
  let seq = 0
  const usage = { dayPct: 12.5, monthPct: 4, companyPct: 2, monthOut: false }
  const fetch = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const url = String(input)
    const method = init?.method ?? 'GET'
    const body = init?.body ? JSON.parse(String(init.body)) : undefined
    calls.push({ method, url, body })
    const json = (b: unknown, status = 200) => new Response(JSON.stringify(b), { status, headers: { 'Content-Type': 'application/json' } })
    if (url.endsWith('/token')) return json({ token: 'tok', conversationId: 'c1', expiresAt: Date.now() / 1000 + 600, usage, suggestions: ['How did last week go?', 'What ships this week?'] })
    if (url.endsWith('/v1/session')) return json({ conversationId: 'c1', agent: 'helper', expiresAt: Date.now() / 1000 + 600, usage, memories: [], memory: memoryState(mem), attachments })
    if (url.endsWith('/v1/session/memories') && method === 'GET') return json({ memory: memoryState(mem), items: memoryState(mem).active ? mem.items : [] })
    if (url.endsWith('/v1/session/memory-consent')) {
      if (mem.mode === 'off') return json({ error: 'memory_off', message: 'Memory is off for this application.' }, 409)
      const granted = (body as { granted: boolean }).granted
      mem.consent = granted ? 'granted' : 'declined'
      const deleted = granted ? 0 : mem.items.length
      if (!granted) mem.items = []
      return json({ memory: memoryState(mem), deleted })
    }
    const one = /\/v1\/session\/memories\/([^/?]+)$/.exec(url)
    if (one && method === 'PATCH') {
      const text = (body as { text: string }).text
      if (/password/i.test(text)) return json({ error: 'memory_refused', message: 'A memory may not hold instructions, secrets or personal data.' }, 400)
      const at = mem.items.findIndex((x) => x.id === one[1])
      if (at < 0) return json({ error: 'unknown_memory' }, 404)
      const next = { ...mem.items[at]!, text, source: 'person' as const, updatedAt: '2026-11-15T09:00:00Z' }
      mem.items[at] = next
      return json(next)
    }
    if (method === 'DELETE' && url.includes('/v1/session/memories')) {
      const before = mem.items.length
      mem.items = one ? mem.items.filter((x) => x.id !== one[1]) : []
      return json({ deleted: before - mem.items.length })
    }
    if (url.endsWith('/v1/session/connections') && method === 'GET') return json({ connections })
    const done = /\/v1\/session\/connections\/([^/]+)\/complete$/.exec(url)
    if (done && method === 'POST') {
      const code = (JSON.parse(String(init?.body ?? '{}')) as { code?: string }).code
      const c = connections.find((x) => x.provider === done[1])
      if (code !== 'good-code' || !c) return json({ error: 'confirm', message: 'Nothing to confirm.' }, 400)
      Object.assign(c, { status: 'connected', account: 'ada@example.com' })
      return json({ provider: c.provider, title: c.title, account: 'ada@example.com' })
    }
    const conn = /\/v1\/session\/connections\/([^/]+)(\/start)?$/.exec(url)
    if (conn && method === 'POST') return json({ provider: conn[1], authorizeUrl: `https://login.test/authorize?p=${conn[1]}`, expiresAt: 1 })
    if (conn && method === 'DELETE') {
      const c = connections.find((x) => x.provider === conn[1])
      if (c) Object.assign(c, { status: 'not_connected', account: null, lastUsedAt: null })
      return new Response(null, { status: 204 })
    }
    if (url.endsWith('/source-check')) return json(out.sourceCheck)
    if (url.endsWith('/v1/session/conversation')) return json({ messages: [], pending: null, lastSeq: 0, runningTurnId: null })
    if (url.endsWith('/v1/session/chat') || url.endsWith('/v1/session/regenerate')) {
      const refused = refusals.shift()
      if (refused) return json({ error: refused.code, message: 'Refused.' }, refused.status)
      const events = (turns.shift() ?? [{ type: 'text', delta: 'ok' }]).map((e) => ({ ...e, seq: ++seq, turnId: `t${seq}` }))
      // Every turn is 'tt' unless the test names its own (a regeneration replaces an earlier turn).
      const named = events.find((e) => 'turn' in e) as { turn?: string } | undefined
      const tid = named?.turn ?? 'tt'
      // A `hang` event: the turn goes on (a long tool) until the request is closed, and its `done` never comes.
      const hang = events.findIndex((e) => (e.type as string) === 'hang')
      const all = [
        { type: 'conversation', id: 'c1', turnStarted: true, seq: ++seq, turnId: tid },
        ...(hang >= 0 ? events.slice(0, hang) : events),
        ...(hang >= 0 ? [] : [{ type: 'done', conversationId: 'c1', reason: 'end_turn', seq: ++seq, turnId: tid }]),
      ]
      const text = all.map((e) => `event: ${e.type}\ndata: ${JSON.stringify({ ...e, turnId: tid })}\n\n`).join('')
      if (hang < 0) return new Response(text, { status: 200, headers: { 'Content-Type': 'text/event-stream' } })
      const signal = init?.signal
      let sent = false
      const stream = new ReadableStream<Uint8Array>({
        async pull(ctrl) {
          if (!sent) {
            sent = true
            ctrl.enqueue(new TextEncoder().encode(text))
            return
          }
          await new Promise<void>((r) => signal?.addEventListener('abort', () => (ctrl.error(new DOMException('aborted', 'AbortError')), r())))
        },
      })
      return new Response(stream, { status: 200, headers: { 'Content-Type': 'text/event-stream', 'X-Turn-Id': tid } })
    }
    if (/\/v1\/session\/turns\/[^/]+\/cancel$/.test(url)) return json({ ok: true, cancelled: true })
    if (url.includes('/feedback')) return json({ ok: true })
    if (url.endsWith('/v1/session/tool-results')) return json({ ok: true })
    if (url.endsWith('/conversations')) return json({ items: [{ id: 'c0', title: 'Order 1042' }, { id: 'c9', title: 'Conversation' }] })
    return json({ error: 'not_found' }, 404)
  }
  /** `sourceCheck`: what the source-check route answers. */
  const out = { fetch, calls, usage, mem, connections, sourceCheck: { status: 'pending', sentences: [] } as SourceCheck }
  return out
}

export const tick = (ms = 0) => new Promise((r) => setTimeout(r, ms))
