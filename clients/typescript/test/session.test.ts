import { EvokaiSession, isLimitError } from '../src/browser/session'
import type { EvokaiEvent } from '../src/core/types'
import { frame, json, mockFetch, sse } from './helpers/fetch'

const BASE = 'https://agents.test/agent'

const turn = (turnId: string, from: number): EvokaiEvent[] => [
  { type: 'conversation', id: 'c1', turnStarted: true, turnId, seq: from },
  { type: 'text', delta: 'Order 1042 is ', turnId, seq: from + 1 },
  { type: 'text', delta: 'shipped.', turnId, seq: from + 2 },
  { type: 'usage', dayPct: 30, monthPct: 10, companyPct: 2, monthOut: false, turnId, seq: from + 3 },
  { type: 'done', conversationId: 'c1', reason: 'end_turn', turnId, seq: from + 4 },
]

describe('EvokaiSession', () => {
  test('streams a turn into the store, with the bearer token and the page', async () => {
    const body = turn('t1', 1).map(frame).join(': ping\n\n')
    // Split the stream into awkward pieces: mid-field, mid-character, mid-CRLF.
    const chunks = [body.slice(0, 7), body.slice(7, 61), body.slice(61, 200), body.slice(200)]
    const m = mockFetch({ 'POST /agent/v1/session/chat': () => sse(chunks, { turnId: 't1' }) })
    const s = new EvokaiSession({ baseUrl: BASE, token: 'tok', fetch: m.fetch, getPage: () => ({ path: '/x', title: 'X' }) })
    const seen: string[] = []
    s.on('*', (e) => e.type !== 'phase' && seen.push(e.type))
    const phases: string[] = []
    s.on('phase', (e) => phases.push(e.phase))
    const done = await s.chat({ text: ' Where is order 1042? ' })
    expect(done?.reason).toBe('end_turn')
    expect(seen).toEqual(['conversation', 'text', 'text', 'usage', 'done'])
    expect(phases).toEqual(['thinking', 'idle'])
    const call = m.calls[0]!
    expect(call.headers.authorization).toBe('Bearer tok')
    expect(call.headers.accept).toBe('text/event-stream')
    expect(call.body).toEqual({ mode: 'text', resumable: true, text: 'Where is order 1042?', page: { path: '/x', title: 'X' } })
    const st = s.state
    expect(st.busy).toBe(false)
    expect(st.usage?.dayPct).toBe(30)
    expect(st.messages.map((x) => [x.role, x.parts])).toEqual([
      ['user', [{ kind: 'text', text: 'Where is order 1042?' }]],
      ['assistant', [{ kind: 'text', text: 'Order 1042 is shipped.' }]],
    ])
  })

  test('the outcome of a source check is fetched after done, asking again while it is pending', async () => {
    const events = turn('t1', 1)
    events[4] = { ...(events[4] as Extract<EvokaiEvent, { type: 'done' }>), sourceCheck: 'pending' }
    const sentences = [{ text: 'shipped.', why: 'none', source: null }]
    const m = mockFetch({
      'POST /agent/v1/session/chat': () => sse(events.map(frame), { turnId: 't1' }),
      'GET /agent/v1/session/turns/t1/source-check': [() => json({ status: 'pending', sentences: [] }), () => json({ status: 'checked', sentences })],
    })
    const s = new EvokaiSession({ baseUrl: BASE, token: 'tok', fetch: m.fetch })
    const checked = new Promise((ok) => s.on('source_check', ok))
    await s.chat({ text: 'hello' })
    expect(s.state.busy).toBe(false)
    await checked
    expect(s.state.messages[1]!.sourceCheck).toEqual({ status: 'checked', sentences })
    expect(s.state.messages[1]!.parts).toEqual([{ kind: 'text', text: 'Order 1042 is shipped.' }])
    expect(s.state.lastSeq).toBe(5)
  })

  test('a dropped stream is completed by replaying the events after the last seq', async () => {
    const events = turn('t1', 11)
    const m = mockFetch({
      // The connection dies after two events.
      'POST /agent/v1/session/chat': () => sse(events.slice(0, 2).map(frame), { turnId: 't1', fail: true }),
      // The first replay overlaps (seq 12 again) and has not reached the end; the second has it.
      'GET /agent/v1/session/events': [
        () => json({ events: events.slice(1, 3) }),
        () => json({ events: events.slice(3) }),
      ],
    })
    const s = new EvokaiSession({ baseUrl: BASE, token: 'tok', fetch: m.fetch, replay: { attempts: 5, delayMs: 1 } })
    const texts: string[] = []
    s.on('text', (e) => texts.push(e.delta))
    const done = await s.chat({ text: 'hello' })
    expect(done?.turnId).toBe('t1')
    const replays = m.calls.filter((c) => c.url.includes('/events'))
    expect(new URL(replays[0]!.url).searchParams.get('after')).toBe('12')
    expect(new URL(replays[1]!.url).searchParams.get('after')).toBe('13')
    expect(texts).toEqual(['Order 1042 is ', 'shipped.'])
    expect(s.state.messages[1]!.parts).toEqual([{ kind: 'text', text: 'Order 1042 is shipped.' }])
    expect(s.state.busy).toBe(false)
    expect(s.state.lastSeq).toBe(15)
  })

  test('a stream held open without a byte is given up and the turn completed by replay', async () => {
    const events = turn('t1', 21)
    const enc = new TextEncoder()
    let sent = 0
    const m = mockFetch({
      // Two events, then nothing: no ping, no end (a proxy that never forwards the end of the response).
      'POST /agent/v1/session/chat': () =>
        new Response(
          new ReadableStream<Uint8Array>({
            async pull(ctrl) {
              if (sent < 2) ctrl.enqueue(enc.encode(frame(events[sent++]!)))
              else await new Promise(() => undefined)
            },
          }),
          { status: 200, headers: { 'Content-Type': 'text/event-stream', 'X-Turn-Id': 't1' } },
        ),
      'GET /agent/v1/session/events': () => json({ events: events.slice(2) }),
    })
    const s = new EvokaiSession({
      baseUrl: BASE,
      token: 'tok',
      fetch: m.fetch,
      replay: { attempts: 2, delayMs: 1 },
      streamIdleMs: 40,
    })
    const done = await s.chat({ text: 'hello' })
    expect(done?.turnId).toBe('t1')
    expect(m.calls.filter((c) => c.url.includes('/events'))).toHaveLength(1)
    expect(s.state.messages[1]!.parts).toEqual([{ kind: 'text', text: 'Order 1042 is shipped.' }])
    expect(s.state.busy).toBe(false)
  })

  test('a silent stream of a turn still running is kept open, never closed (closing would cancel the turn)', async () => {
    const events = turn('t1', 31)
    const enc = new TextEncoder()
    let sent = 0
    let release: () => void = () => undefined
    const later = new Promise<void>((r) => (release = r))
    let closed = false
    const m = mockFetch({
      'POST /agent/v1/session/chat': () =>
        new Response(
          new ReadableStream<Uint8Array>({
            async pull(ctrl) {
              if (sent === 2) await later // silent until the replay has looked once
              if (sent < events.length) ctrl.enqueue(enc.encode(frame(events[sent++]!)))
              else ctrl.close()
            },
            cancel() {
              closed = true
            },
          }),
          { status: 200, headers: { 'Content-Type': 'text/event-stream', 'X-Turn-Id': 't1' } },
        ),
      // The turn is still at work: the replay has nothing after what the stream gave.
      'GET /agent/v1/session/events': () => {
        release()
        return json({ events: [] })
      },
    })
    const s = new EvokaiSession({ baseUrl: BASE, token: 'tok', fetch: m.fetch, replay: { attempts: 8, delayMs: 1 }, streamIdleMs: 30 })
    const done = await s.chat({ text: 'hello' })
    expect(done?.turnId).toBe('t1')
    expect(closed).toBe(false)
    expect(m.calls.filter((c) => c.method === 'POST')).toHaveLength(1)
    expect(s.state.messages[1]!.parts).toEqual([{ kind: 'text', text: 'Order 1042 is shipped.' }])
  })

  test('cancel posts to the running turn only', async () => {
    let release: () => void = () => undefined
    const gate = new Promise<void>((r) => (release = r))
    const m = mockFetch({
      'POST /agent/v1/session/chat': () => {
        const enc = new TextEncoder()
        let step = 0
        const stream = new ReadableStream<Uint8Array>({
          async pull(ctrl) {
            if (step++ === 0) ctrl.enqueue(enc.encode(frame({ type: 'conversation', id: 'c', turnStarted: true, turnId: 'tX', seq: 1 })))
            else {
              await gate
              ctrl.enqueue(enc.encode(frame({ type: 'done', conversationId: 'c', reason: 'cancelled', turnId: 'tX', seq: 2 })))
              ctrl.close()
            }
          },
        })
        return new Response(stream, { headers: { 'Content-Type': 'text/event-stream' } })
      },
      'POST /agent/v1/session/turns/tX/cancel': () => {
        release()
        return json({ ok: true, cancelled: true })
      },
    })
    const s = new EvokaiSession({ baseUrl: BASE, token: 'tok', fetch: m.fetch })
    const pending = s.chat({ text: 'stop me' })
    await vi.waitFor(() => expect(s.state.currentTurn?.turnId).toBe('tX'))
    expect(await s.cancel()).toBe(true)
    const done = await pending
    expect(done?.reason).toBe('cancelled')
  })

  test('a stop (cancel, then the stream closed before its done) leaves the session idle', async () => {
    // The stop button: the cancel answers at once, the stream is closed right after, and the turn's `done` (sent by the
    // service once the turn has unwound) never reaches this stream.
    const m = mockFetch({
      'POST /agent/v1/session/chat': (call) => {
        const enc = new TextEncoder()
        let step = 0
        const stream = new ReadableStream<Uint8Array>({
          async pull(ctrl) {
            if (step++ === 0) ctrl.enqueue(enc.encode(frame({ type: 'conversation', id: 'c', turnStarted: true, turnId: 'tS', seq: 1 })))
            // Like a real fetch: closing the request errors its body.
            else await new Promise<void>((r) => call.signal?.addEventListener('abort', () => (ctrl.error(new DOMException('aborted', 'AbortError')), r())))
          },
        })
        return new Response(stream, { headers: { 'Content-Type': 'text/event-stream', 'X-Turn-Id': 'tS' } })
      },
      'POST /agent/v1/session/turns/tS/cancel': () => json({ ok: true, cancelled: true }),
    })
    const s = new EvokaiSession({ baseUrl: BASE, token: 'tok', fetch: m.fetch })
    const pending = s.chat({ text: 'stop me' })
    await vi.waitFor(() => expect(s.state.currentTurn?.turnId).toBe('tS'))
    expect(await s.cancel()).toBe(true)
    s.abort()
    expect(await pending).toBeNull()
    expect(s.state.busy).toBe(false)
    expect(s.state.currentTurn).toBeNull()
    // Nothing was said: only the question stays, like after the turn's own `done`.
    expect(s.state.messages.map((x) => x.role)).toEqual(['user'])
  })

  test('a stop keeps what was said, marks the answer interrupted and ends the running tool', async () => {
    const m = mockFetch({
      'POST /agent/v1/session/chat': (call) => {
        const enc = new TextEncoder()
        const first = [
          { type: 'conversation', id: 'c', turnStarted: true, turnId: 'tT', seq: 1 },
          { type: 'text', delta: 'Preparo il file. ', turnId: 'tT', seq: 2 },
          { type: 'tool', name: 'skill_run', status: 'start', turnId: 'tT', seq: 3 },
        ]
        let step = 0
        const stream = new ReadableStream<Uint8Array>({
          async pull(ctrl) {
            if (step++ === 0) ctrl.enqueue(enc.encode(first.map((e) => frame(e)).join('')))
            else await new Promise<void>((r) => call.signal?.addEventListener('abort', () => (ctrl.error(new DOMException('aborted', 'AbortError')), r())))
          },
        })
        return new Response(stream, { headers: { 'Content-Type': 'text/event-stream', 'X-Turn-Id': 'tT' } })
      },
      'POST /agent/v1/session/turns/tT/cancel': () => json({ ok: true, cancelled: true }),
    })
    const s = new EvokaiSession({ baseUrl: BASE, token: 'tok', fetch: m.fetch })
    const pending = s.chat({ text: 'Fammi un Excel' })
    await vi.waitFor(() => expect(s.state.messages.at(-1)?.parts.length).toBe(2))
    await s.cancel()
    s.abort()
    await pending
    const answer = s.state.messages.at(-1)!
    expect(s.state.busy).toBe(false)
    expect(answer.interrupted).toBe(true)
    expect(answer.parts).toEqual([
      { kind: 'text', text: 'Preparo il file. ' },
      { kind: 'tool', name: 'skill_run', status: 'stopped' },
    ])
  })

  test('a stop while following a turn started elsewhere (no stream of this page) leaves the session idle', async () => {
    const m = mockFetch({
      'GET /agent/v1/session/conversation': () =>
        json({ conversationId: 'c', messages: [{ role: 'user', text: 'hi', messageId: 'm1' }], lastSeq: 3, runningTurnId: 'tR' }),
      'GET /agent/v1/session/events': () => json({ events: [] }),
      'POST /agent/v1/session/turns/tR/cancel': () => json({ ok: true, cancelled: true }),
    })
    const s = new EvokaiSession({ baseUrl: BASE, token: 'tok', fetch: m.fetch, replay: { attempts: 2, delayMs: 1 } })
    await s.loadConversation()
    expect(s.state.busy).toBe(true)
    expect(await s.stop()).toBe(true)
    expect(s.state.busy).toBe(false)
    expect(s.state.currentTurn).toBeNull()
  })

  test('a page reloaded during an answer follows it live, from its first event to its end', async () => {
    const events = turn('t1', 11)
    const m = mockFetch({
      'GET /agent/v1/session/conversation': () =>
        json({ conversationId: 'c1', messages: [{ role: 'user', text: 'hi', messageId: 'm1' }], lastSeq: 10, runningTurnId: 't1' }),
      // The stream breaks once: the client goes on from the last event it got.
      'GET /agent/v1/session/events': [
        () => sse([frame(events[0]!), ': ping\n\n', frame(events[1]!)], { fail: true }),
        () => sse(events.slice(2).map(frame)),
      ],
    })
    const s = new EvokaiSession({ baseUrl: BASE, token: 'tok', fetch: m.fetch, replay: { attempts: 3, delayMs: 1 } })
    await s.loadConversation()
    expect(s.state.busy).toBe(true)
    await vi.waitFor(() => expect(s.state.busy).toBe(false))
    expect(s.state.messages.at(-1)).toMatchObject({ role: 'assistant', parts: [{ kind: 'text', text: 'Order 1042 is shipped.' }] })
    const follows = m.calls.filter((c) => c.url.includes('/events'))
    expect(follows.map((c) => new URL(c.url).searchParams.get('after'))).toEqual(['10', '12'])
    expect(follows[0]!.headers.accept).toBe('text/event-stream')
  })

  test('a followed turn that never ends (its instance is gone) does not keep the page waiting', async () => {
    const m = mockFetch({
      'GET /agent/v1/session/conversation': () => json({ conversationId: 'c1', messages: [], lastSeq: 3, runningTurnId: 't1' }),
      'GET /agent/v1/session/events': () => sse([]),
    })
    const s = new EvokaiSession({ baseUrl: BASE, token: 'tok', fetch: m.fetch, replay: { attempts: 2, delayMs: 1 } })
    await s.loadConversation()
    await vi.waitFor(() => expect(s.state.busy).toBe(false))
    expect(s.state.lastDone).toBeNull()
  })

  test.each([
    [{}, 'text', true, 1],
    [{ resumable: false }, 'text', undefined, 0],
    [{}, 'voice', undefined, 0],
  ] as const)('options %o, %s: asks to resume (%s) and then tells the service when the page aborts', async (opts, mode, asked, cancels) => {
    const m = mockFetch({
      'POST /agent/v1/session/chat': (call) => {
        const enc = new TextEncoder()
        const stream = new ReadableStream<Uint8Array>({
          start(ctrl) {
            ctrl.enqueue(enc.encode(frame({ type: 'conversation', id: 'c', turnStarted: true, turnId: 't2', seq: 3 })))
            call.signal?.addEventListener('abort', () => ctrl.error(new DOMException('aborted', 'AbortError')))
          },
        })
        return new Response(stream, { headers: { 'Content-Type': 'text/event-stream', 'X-Turn-Id': 't2' } })
      },
      'POST /agent/v1/session/turns/t2/cancel': () => json({ ok: true, cancelled: true }),
    })
    const s = new EvokaiSession({ baseUrl: BASE, token: 'tok', fetch: m.fetch, ...opts })
    const chat = s.chat({ text: 'hi', mode })
    await vi.waitFor(() => expect(s.state.lastSeq).toBe(3))
    s.abort()
    expect(await chat).toBeNull()
    expect(s.state.busy).toBe(false)
    expect((m.calls[0]!.body as { resumable?: boolean }).resumable).toBe(asked)
    await vi.waitFor(() => expect(m.calls.filter((c) => c.url.endsWith('/cancel'))).toHaveLength(cancels))
  })

  test('a stop of a turn followed by replay takes its done from the replay', async () => {
    let cancelled = false
    const m = mockFetch({
      'GET /agent/v1/session/conversation': () =>
        json({ conversationId: 'c', messages: [{ role: 'user', text: 'hi', messageId: 'm1' }], lastSeq: 3, runningTurnId: 'tR' }),
      'GET /agent/v1/session/events': () =>
        json({
          events: cancelled
            ? [
                { type: 'text', delta: 'Ecco ', turnId: 'tR', seq: 4 },
                { type: 'done', conversationId: 'c', reason: 'cancelled', turnId: 'tR', seq: 5 },
              ]
            : [],
        }),
      'POST /agent/v1/session/turns/tR/cancel': () => {
        cancelled = true
        return json({ ok: true, cancelled: true })
      },
    })
    const s = new EvokaiSession({ baseUrl: BASE, token: 'tok', fetch: m.fetch, replay: { attempts: 3, delayMs: 1 } })
    await s.loadConversation()
    await s.stop()
    expect(s.state.busy).toBe(false)
    expect(s.state.lastDone?.reason).toBe('cancelled')
    expect(s.state.messages.at(-1)).toMatchObject({ role: 'assistant', interrupted: true, parts: [{ kind: 'text', text: 'Ecco ' }] })
  })

  test('a stop of a turn that already ended elsewhere takes its real ending from the replay', async () => {
    const m = mockFetch({
      'GET /agent/v1/session/conversation': () => json({ conversationId: 'c', messages: [], lastSeq: 3, runningTurnId: 'tR' }),
      'GET /agent/v1/session/events': [
        () => json({ events: [] }),
        () => json({ events: [{ type: 'text', delta: 'Fatto.', turnId: 'tR', seq: 4 }, { type: 'done', conversationId: 'c', reason: 'end_turn', turnId: 'tR', seq: 5, regenerable: true }] }),
      ],
      'POST /agent/v1/session/turns/tR/cancel': () => json({ ok: true, cancelled: false }),
    })
    const s = new EvokaiSession({ baseUrl: BASE, token: 'tok', fetch: m.fetch, replay: { attempts: 1, delayMs: 1 } })
    await s.loadConversation()
    expect(await s.stop()).toBe(false)
    expect(s.state.busy).toBe(false)
    expect(s.state.lastDone?.reason).toBe('end_turn')
    expect(s.state.messages.at(-1)).toMatchObject({ role: 'assistant', regenerable: true })
    expect(s.state.messages.at(-1)?.interrupted).toBeUndefined()
  })

  test('a stop whose cancel fails still ends the turn on the page', async () => {
    const m = mockFetch({
      'GET /agent/v1/session/conversation': () => json({ conversationId: 'c', messages: [], lastSeq: 3, runningTurnId: 'tR' }),
      'GET /agent/v1/session/events': () => json({ events: [] }),
      'POST /agent/v1/session/turns/tR/cancel': () => json({ error: 'unavailable', message: 'down' }, 503),
    })
    const s = new EvokaiSession({ baseUrl: BASE, token: 'tok', fetch: m.fetch, replay: { attempts: 1, delayMs: 1 } })
    await s.loadConversation()
    expect(await s.stop()).toBe(false)
    expect(s.state.busy).toBe(false)
  })

  test('after a stop nothing earlier can be edited or regenerated until the service says so again', async () => {
    let n = 0
    const m = mockFetch({
      'POST /agent/v1/session/chat': (call) => {
        if (n++ === 0) return sse([frame({ type: 'text', delta: 'Uno.', turnId: 't1', seq: 1 }), frame({ type: 'done', conversationId: 'c', reason: 'end_turn', turnId: 't1', seq: 2, rewritable: true, regenerable: true } as never)], { turnId: 't1' })
        const enc = new TextEncoder()
        let step = 0
        const stream = new ReadableStream<Uint8Array>({
          async pull(ctrl) {
            if (step++ === 0) ctrl.enqueue(enc.encode(frame({ type: 'conversation', id: 'c', turnStarted: true, turnId: 't2', seq: 3 })))
            else await new Promise<void>((r) => call.signal?.addEventListener('abort', () => (ctrl.error(new DOMException('aborted', 'AbortError')), r())))
          },
        })
        return new Response(stream, { headers: { 'Content-Type': 'text/event-stream', 'X-Turn-Id': 't2' } })
      },
      'POST /agent/v1/session/turns/t2/cancel': () => json({ ok: true, cancelled: true }),
    })
    const s = new EvokaiSession({ baseUrl: BASE, token: 'tok', fetch: m.fetch })
    await s.chat({ text: 'uno' })
    expect(s.state.messages.some((x) => x.rewritable || x.regenerable)).toBe(true)
    const pending = s.chat({ text: 'due' })
    await vi.waitFor(() => expect(s.state.currentTurn?.turnId).toBe('t2'))
    await s.stop()
    await pending
    expect(s.state.busy).toBe(false)
    expect(s.state.messages.some((x) => x.rewritable || x.regenerable)).toBe(false)
  })

  test('a refused token is replaced via getToken and the request retried', async () => {
    const m = mockFetch({
      'GET /agent/v1/session': [
        () => json({ error: 'unauthorized', message: 'Invalid session.' }, 401),
        (c) => json({ conversationId: 'c9', agent: 'a', expiresAt: 0, usage: { dayPct: 12, monthPct: null, companyPct: 40, monthOut: false }, memories: [], auth: c.headers.authorization }),
      ],
    })
    const asked: string[] = []
    const s = new EvokaiSession({
      baseUrl: BASE,
      fetch: m.fetch,
      getToken: ({ reason }) => {
        asked.push(reason)
        return { token: `tok-${asked.length}`, conversationId: 'c9', voiceEngine: 'server' }
      },
    })
    const info = await s.info()
    expect(asked).toEqual(['initial', 'refresh'])
    expect(m.calls.map((c) => c.headers.authorization)).toEqual(['Bearer tok-1', 'Bearer tok-2'])
    expect(info.usage.dayPct).toBe(12)
    expect(s.usage?.companyPct).toBe(40)
    expect(s.voiceEngine).toBe('server')
    expect(s.state.voiceEngine).toBe('server')
  })

  test('asks for the state of a call that waits for a manager until it is decided', async () => {
    const card = { approvalId: 'p1', status: 'pending', item: 'Refund 1200 EUR' }
    const stored = [{ id: 'm1', role: 'assistant', text: 'Sent.', events: [{ type: 'approval', ...card }], feedback: null }]
    const m = mockFetch({
      'GET /agent/v1/session/conversation': () => json({ messages: stored, pending: null, approvals: [card], lastSeq: 2, runningTurnId: null }),
      'GET /agent/v1/session/approvals': [
        () => json({ items: [card] }),
        () => json({ error: 'internal', message: 'x' }, 500),
        () => json({ items: [{ ...card, status: 'approved', decidedBy: 'Ada' }] }),
      ],
    })
    const s = new EvokaiSession({ baseUrl: BASE, token: 'tok', fetch: m.fetch, approvalsEveryMs: 5 })
    await s.loadConversation()
    const status = () => s.state.messages.flatMap((x) => x.parts).map((p) => (p.kind === 'approval' ? p.approval.status : ''))
    await vi.waitFor(() => expect(status()).toContain('approved'))
    const asked = m.calls.length
    await new Promise((r) => setTimeout(r, 40))
    expect(m.calls).toHaveLength(asked)
    s.dispose()
  })

  test('approvalsEveryMs: 0 never asks', async () => {
    const stored = [{ id: 'm1', role: 'assistant', text: '', events: [{ type: 'approval', approvalId: 'p1', status: 'pending', item: 'x' }], feedback: null }]
    const m = mockFetch({
      'GET /agent/v1/session/conversation': () => json({ messages: stored, pending: null, lastSeq: 2, runningTurnId: null }),
    })
    const s = new EvokaiSession({ baseUrl: BASE, token: 'tok', fetch: m.fetch, approvalsEveryMs: 0 })
    await s.loadConversation()
    await new Promise((r) => setTimeout(r, 20))
    expect(m.calls).toHaveLength(1)
  })

  test('confirm and answer helpers send the right bodies', async () => {
    const m = mockFetch({
      'POST /agent/v1/session/chat': [
        () => sse([frame({ type: 'conversation', id: 'c', turnStarted: true, turnId: 'a', seq: 1 }), frame({ type: 'done', conversationId: 'c', reason: 'end_turn', turnId: 'a', seq: 2 })]),
        () => sse([frame({ type: 'conversation', id: 'c', turnStarted: true, turnId: 'b', seq: 3 }), frame({ type: 'done', conversationId: 'c', reason: 'end_turn', turnId: 'b', seq: 4 })]),
      ],
    })
    const s = new EvokaiSession({ baseUrl: BASE, token: 'tok', fetch: m.fetch, getHistory: () => [{ role: 'user', text: 'before', content: [] }] })
    await s.confirm('act1', false, { mode: 'voice' })
    await s.answer('q1', ['Paperback', 'Hardback'])
    expect(m.calls[0]!.body).toEqual({ mode: 'voice', confirm: { actionId: 'act1', approve: false }, history: [{ role: 'user', text: 'before', content: [] }] })
    expect(m.calls[1]!.body).toMatchObject({ mode: 'text', text: 'Paperback, Hardback' })
    expect(s.state.messages.find((x) => x.role === 'user')?.answer).toBe(true)
  })

  test('handleTool runs a client tool and posts the result of one that waits', async () => {
    const call = (callId: string, name: string, wait: boolean, seq: number) =>
      frame({ type: 'client_tool', callId, name, args: { on: true }, wait, turnId: 't', seq })
    const m = mockFetch({
      'POST /agent/v1/session/chat': () =>
        sse([
          call('c1', 'kiosk_light', true, 1),
          call('c2', 'kiosk_light', false, 2),
          call('c3', 'kiosk_print', true, 3),
          call('c4', 'nobody', true, 4),
          frame({ type: 'done', conversationId: 'c', reason: 'end_turn', turnId: 't', seq: 5 }),
        ]),
      'POST /agent/v1/session/tool-results': () => json({ ok: true }),
    })
    const s = new EvokaiSession({ baseUrl: BASE, token: 'tok', fetch: m.fetch })
    const lit: unknown[] = []
    s.handleTool('kiosk_light', (args) => {
      lit.push(args)
      return { lit: true }
    })
    s.handleTool('kiosk_print', () => {
      throw new Error('No paper')
    })
    await s.chat({ text: 'go' })
    await new Promise((r) => setTimeout(r, 0))
    expect(lit).toEqual([{ on: true }, { on: true }])
    const posted = m.calls.filter((c) => c.url.endsWith('/tool-results')).map((c) => c.body)
    expect(posted).toEqual([
      { callId: 'c1', result: { lit: true } },
      { callId: 'c3', error: 'No paper' },
      { callId: 'c4', error: 'No handler for nobody in this client.' },
    ])
  })

  test('renderTool gets each tool part from the events, and a client tool’s own result', async () => {
    const m = mockFetch({
      'POST /agent/v1/session/chat': () =>
        sse([
          frame({ type: 'tool', name: 'orders_month', status: 'start', turnId: 't', seq: 1 }),
          frame({ type: 'tool', name: 'orders_month', status: 'done', turnId: 't', seq: 2 }),
          frame({ type: 'client_tool', callId: 'c1', name: 'kiosk_light', args: { on: true }, wait: true, turnId: 't', seq: 3 }),
          frame({ type: 'chart', chart: { type: 'kpi', title: 'Orders', items: [] }, turnId: 't', seq: 4 }),
          frame({ type: 'done', conversationId: 'c', reason: 'end_turn', turnId: 't', seq: 5 }),
        ]),
      'POST /agent/v1/session/tool-results': () => json({ ok: true }),
    })
    const s = new EvokaiSession({ baseUrl: BASE, token: 'tok', fetch: m.fetch })
    const seen: unknown[] = []
    for (const name of ['orders_month', 'kiosk_light', 'ui_chart']) s.renderTool(name, (part) => seen.push(part))
    s.handleTool('kiosk_light', () => ({ lit: true }))
    await s.chat({ text: 'go' })
    await new Promise((r) => setTimeout(r, 0))
    expect(seen).toEqual([
      { name: 'orders_month', status: 'start' },
      { name: 'orders_month', status: 'done' },
      { name: 'kiosk_light', status: 'start', callId: 'c1', args: { on: true } },
      { name: 'kiosk_light', status: 'done', callId: 'c1', args: { on: true }, result: { lit: true } },
      { name: 'ui_chart', status: 'done', result: { type: 'kpi', title: 'Orders', items: [] } },
    ])
    const part = s.state.messages.at(-1)!.parts.find((p) => p.kind === 'tool' && p.name === 'kiosk_light')
    expect(part).toMatchObject({ status: 'done', args: { on: true }, result: { lit: true }, client: true })
  })

  test('external storage: the turn’s new messages reach onMessages', async () => {
    const msgs = [{ role: 'user' as const, text: 'hi', content: [] }]
    const m = mockFetch({
      'POST /agent/v1/session/chat': () => sse([frame({ type: 'done', conversationId: 'c', reason: 'end_turn', turnId: 'x', seq: 1, messages: msgs })]),
    })
    const got: unknown[] = []
    const s = new EvokaiSession({ baseUrl: BASE, token: 'tok', fetch: m.fetch, onMessages: (x) => got.push(x) })
    await s.chat({ text: 'hi' })
    expect(got).toEqual([msgs])
  })

  test('an HTTP error becomes the session error and the message error', async () => {
    const m = mockFetch({ 'POST /agent/v1/session/chat': () => json({ error: 'origin', message: 'Origin not allowed.' }, 403) })
    const s = new EvokaiSession({ baseUrl: BASE, token: 'tok', fetch: m.fetch })
    expect(await s.chat({ text: 'x' })).toBeNull()
    expect(s.state.error).toEqual({ code: 'origin', message: 'Origin not allowed.' })
    expect(s.state.busy).toBe(false)
    expect(s.state.messages[1]!.parts).toEqual([{ kind: 'error', code: 'origin', message: 'Origin not allowed.' }])
  })

  test('switching conversation asks for a token bound to it and loads it', async () => {
    const m = mockFetch({
      'GET /agent/v1/session/conversation': () =>
        json({ messages: [{ id: 'm1', role: 'user', text: 'old', events: [], feedback: null }], pending: null, lastSeq: 9, runningTurnId: null }),
    })
    const asked: Array<string | null> = []
    const s = new EvokaiSession({
      baseUrl: BASE,
      fetch: m.fetch,
      getToken: ({ conversationId }) => {
        asked.push(conversationId)
        return { token: 'tok', conversationId: conversationId ?? 'new' }
      },
    })
    await s.switchConversation('old')
    expect(asked).toEqual(['old'])
    expect(s.state.conversationId).toBe('old')
    expect(s.state.lastSeq).toBe(9)
    expect(s.state.messages).toHaveLength(1)
    await s.newConversation()
    expect(asked).toEqual(['old', null])
    expect(s.state.conversationId).toBe('new')
    expect(s.state.messages).toHaveLength(0)
  })

  test('usage: from the token, then from events; subscribers hear every change; limit errors are typed', async () => {
    const m = mockFetch({
      'POST /agent/v1/session/chat': () =>
        sse([
          frame({ type: 'error', code: 'limit', limit: 'subject_day', message: 'You have reached today’s limit.', turnId: 't', seq: 1 }),
          frame({ type: 'usage', dayPct: 100, monthPct: 40, companyPct: 3, monthOut: false, turnId: 't', seq: 2 }),
          frame({ type: 'done', conversationId: 'c', reason: 'limit', turnId: 't', seq: 3 }),
        ]),
    })
    const s = new EvokaiSession({
      baseUrl: BASE,
      fetch: m.fetch,
      getToken: () => ({ token: 't', usage: { dayPct: 90, monthPct: 40, companyPct: 3, monthOut: false } }),
    })
    const heard: number[] = []
    s.subscribeUsage((u) => heard.push(u.dayPct ?? -1))
    const limits: string[] = []
    s.on('error', (e) => isLimitError(e) && limits.push(e.limit))
    await s.chat({ text: 'again' })
    expect(heard).toEqual([90, 100])
    expect(limits).toEqual(['subject_day'])
  })
})
