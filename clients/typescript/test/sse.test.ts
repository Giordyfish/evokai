import { readSse, SseParser, SseStalledError } from '../src/browser/sse'

const STREAM =
  ': ping\n\n' +
  'event: text\ndata: {"type":"text","delta":"Hello, déjà vu"}\n\n' +
  'event: chart\r\ndata: {"type":"chart",\r\ndata: "x":1}\r\n\r\n' +
  'event: done\rdata: {"type":"done"}\r\r'

function parseAll(chunks: Array<string | Uint8Array>) {
  const p = new SseParser()
  return [...chunks.flatMap((c) => p.push(c)), ...p.end()]
}

const expected = [
  { event: 'text', data: '{"type":"text","delta":"Hello, déjà vu"}' },
  { event: 'chart', data: '{"type":"chart",\n"x":1}' },
  { event: 'done', data: '{"type":"done"}' },
]

describe('SseParser', () => {
  test('parses a whole stream: comments, LF, CRLF, CR, multi-line data', () => {
    expect(parseAll([STREAM])).toEqual(expected)
  })

  test('the same messages wherever the text is split', () => {
    for (let i = 1; i < STREAM.length; i++) {
      expect(parseAll([STREAM.slice(0, i), STREAM.slice(i)])).toEqual(expected)
    }
  })

  test('the same messages wherever the bytes are split, even inside a multi-byte character', () => {
    const bytes = new TextEncoder().encode(STREAM)
    for (let i = 1; i < bytes.length; i++) {
      expect(parseAll([bytes.slice(0, i), bytes.slice(i)])).toEqual(expected)
    }
  })

  test('one byte at a time', () => {
    const bytes = new TextEncoder().encode(STREAM)
    expect(parseAll(Array.from(bytes, (b) => new Uint8Array([b])))).toEqual(expected)
  })

  test('fields: no space after the colon, id and retry; an unterminated message is dropped', () => {
    const p = new SseParser()
    expect(p.push('id: 7\nretry: 3000\nevent:x\ndata:1\n\ndata: dangling')).toEqual([{ event: 'x', data: '1', id: '7', retry: 3000 }])
    expect(p.end()).toEqual([])
  })

  test('a message without event is "message"', () => {
    expect(parseAll(['data: a\n\n'])).toEqual([{ event: 'message', data: 'a' }])
  })
})

describe('readSse', () => {
  const enc = new TextEncoder()
  /** A body that sends its chunks, then nothing more and never ends (a connection held open by a proxy). */
  function held(chunks: string[], everyMs = 0): ReadableStream<Uint8Array> {
    let i = 0
    return new ReadableStream<Uint8Array>({
      async pull(ctrl) {
        if (i < chunks.length) {
          if (everyMs && i > 0) await new Promise((r) => setTimeout(r, everyMs))
          ctrl.enqueue(enc.encode(chunks[i++] as string))
          return
        }
        await new Promise(() => undefined)
      },
    })
  }

  test('a stream that goes silent past idleMs ends with SseStalledError, after what it delivered', async () => {
    const got: string[] = []
    const read = async () => {
      for await (const m of readSse(held(['event: text\ndata: 1\n\n']), undefined, { idleMs: 30 })) got.push(m.data)
    }
    await expect(read()).rejects.toBeInstanceOf(SseStalledError)
    expect(got).toEqual(['1'])
  })

  test('with onIdle, silence asks it: false keeps the same stream open, true ends it quietly', async () => {
    const answers = [false, true]
    let asked = 0
    let cancelled = false
    let i = 0
    const body = new ReadableStream<Uint8Array>({
      async pull(ctrl) {
        if (i++ === 0) ctrl.enqueue(enc.encode('event: text\ndata: 1\n\n'))
        else await new Promise(() => undefined)
      },
      cancel() {
        cancelled = true
      },
    })
    const got: string[] = []
    for await (const m of readSse(body, undefined, { idleMs: 20, onIdle: async () => answers[asked++] ?? true })) got.push(m.data)
    expect(got).toEqual(['1'])
    expect(asked).toBe(2)
    expect(cancelled).toBe(true)
  })

  test('with onIdle, data that comes after a false answer is still read', async () => {
    let release: () => void = () => undefined
    const later = new Promise<void>((r) => (release = r))
    let i = 0
    const body = new ReadableStream<Uint8Array>({
      async pull(ctrl) {
        if (i === 0) ctrl.enqueue(enc.encode('event: text\ndata: 1\n\n'))
        else if (i === 1) {
          await later
          ctrl.enqueue(enc.encode('event: done\ndata: 2\n\n'))
        } else ctrl.close()
        i++
      },
    })
    const got: string[] = []
    const onIdle = async () => {
      release()
      return false
    }
    for await (const m of readSse(body, undefined, { idleMs: 20, onIdle })) got.push(m.data)
    expect(got).toEqual(['1', '2'])
  })

  test('pings keep a slow stream alive: only silence counts', async () => {
    const chunks = [': ping\n\n', ': ping\n\n', ': ping\n\n', 'event: done\ndata: 2\n\n']
    const got: string[] = []
    const body = held(chunks, 15)
    const read = async () => {
      for await (const m of readSse(body, undefined, { idleMs: 40 })) {
        got.push(m.data)
        if (m.event === 'done') return
      }
    }
    await read()
    expect(got).toEqual(['2'])
  })
})
