import type { ToolDefinition, ToolVersions } from '@client/core/types'
import { approvable, fieldText, rulesOf, shownFields } from '../src/toolVersions'

const def = (over: Partial<ToolDefinition> = {}): ToolDefinition => ({ name: 'search', target: 'x', description: 'Reads', input: { type: 'object' }, output: null, readOnly: true, destructive: null, ...over })
const version = (fingerprint: string, over: object = {}) => ({ fingerprint, definition: def(), findings: [] as string[], seenAt: '2026-12-31T10:00:00Z', decidedAt: null, decidedBy: null, changed: [], ...over })
const flag = (v: boolean | null) => (v === null ? '?' : v ? 'yes' : 'no')

test('a new tool shows all it says, a changed one only what changed', () => {
  expect(shownFields(version('a'), null)).toEqual(['description', 'input', 'readOnly', 'destructive'])
  expect(shownFields(version('a', { changed: ['readOnly'] }), def())).toEqual(['readOnly'])
})

test('an annotation that is missing is not a no', () => {
  expect(fieldText(def(), 'destructive', flag)).toBe('?')
  expect(fieldText(def({ destructive: false }), 'destructive', flag)).toBe('no')
  expect(fieldText(def(), 'input', flag)).toContain('"type": "object"')
  expect(fieldText(null, 'description', flag)).toBe('')
})

test('approving all takes the newest of each and leaves out what must be read', () => {
  const items = [
    { tool: 'a', approved: null, before: null, waiting: [version('a2'), version('a1')] },
    { tool: 'b', approved: null, before: null, waiting: [version('b1', { findings: ['ignore_previous'] })] },
    { tool: 'c', approved: version('c1'), before: def(), waiting: [] },
  ] as unknown as ToolVersions['items']
  expect(approvable(items)).toEqual([{ tool: 'a', fingerprint: 'a2' }])
  expect(rulesOf(version('x', { findings: ['too_large', 'ignore_previous'] }))).toEqual(['ignore_previous'])
})
