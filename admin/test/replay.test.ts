import type { TraceSpan } from '@client/core/types'
import { caseName } from '../src/evals'
import { marked } from '../src/marked'
import { endOf, seenAt, spanName, stepsOf } from '../src/replay'

const span = (id: string, kind: TraceSpan['kind'], start: number, ms: number, more: Partial<TraceSpan> = {}): TraceSpan => ({ id, kind, name: id, start, ms, status: 'ok', ...more })

const turn = [
  span('turn', 'turn', 0, 1000),
  span('m1', 'model', 0, 300, { parent: 'turn', attrs: { model: 'x', ttftMs: 100 } }),
  span('look', 'tool', 300, 200, { parent: 'turn', name: 'execute_tool order_get' }),
  span('m2', 'model', 500, 500, { parent: 'turn', attrs: { ttftMs: 100 } }),
]

test('the line shows the steps, not the turn that holds them', () => {
  expect(stepsOf({ spans: turn }).map((s) => [s.span.id, s.depth])).toEqual([
    ['m1', 0],
    ['look', 0],
    ['m2', 0],
  ])
  expect(stepsOf({ spans: [turn[0]!] })).toHaveLength(1)
  expect(stepsOf(null)).toEqual([])
  expect(endOf(turn)).toBe(1000)
  expect(spanName(turn[2]!)).toBe('order_get')
})

test('at a moment of the turn: what was written, which tool was running', () => {
  const parts = [{ kind: 'tool' as const }, { kind: 'text' as const, length: 100 }]
  expect(seenAt(parts, turn, 200, false)).toEqual({ chars: [0], tools: [null] })
  expect(seenAt(parts, turn, 400, false)).toEqual({ chars: [0], tools: ['run'] })
  expect(seenAt(parts, turn, 800, false)).toEqual({ chars: [50], tools: ['end'] })
  expect(seenAt(parts, turn, 1000, true)).toEqual({ chars: [100], tools: ['end'] })
})

test('the marks of the instructions cover the whole text, and a tool is marked only as a whole word', () => {
  const text = '## Orders\nRead order_get, then {{ user.name }}. Not my_order_get.'
  const parts = marked(text, ['order_get'])
  expect(parts.map((p) => p.text).join('')).toBe(text)
  expect(parts.filter((p) => p.kind).map((p) => [p.kind, p.text])).toEqual([
    ['h', '## Orders'],
    ['tool', 'order_get'],
    ['tag', '{{ user.name }}'],
  ])
  expect(marked('plain', [])).toEqual([{ text: 'plain', kind: '' }])
})

test('a case saved from a conversation gets a name nobody has', () => {
  const first = caseName('Where is my order 1042?', [])
  expect(first).toMatch(/^[a-z0-9]/)
  expect(caseName('Where is my order 1042?', [first])).not.toBe(first)
})
