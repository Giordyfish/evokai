/** Proposed changes: their two sides, what was left out, and when the test cases may be believed. */
import { setLocale } from '../src/i18n'
import { droppedLines, reasonText, sides, triedOn, verdict } from '../src/improvements'

beforeEach(() => setLocale('en'))

const change = { id: 1, why: '', cases: [], removes: false }

it('shows every kind of change as before and after', () => {
  expect(sides({ ...change, field: 'instructions', before: 'Be brief.', after: 'Be brief and kind.' })).toEqual(['Be brief.', 'Be brief and kind.'])
  expect(sides({ ...change, field: 'preload_skills', name: 'returns', before: false, after: true })).toEqual(['Off', 'On'])
  const [a, b] = sides({ ...change, field: 'modules', name: 'tone', before: { on: true, params: { v: 'dry' } }, after: { on: true, params: { v: 'warm' } } })
  expect(a).toContain('dry')
  expect(b).toContain('warm')
})

it('says what was left out, the most frequent first, and an unknown reason as it is', () => {
  const lines = droppedLines({ dropped: { copied: 1, link: 3, newer: 2 } })
  expect(lines.map((l) => l.slice(-3))).toEqual(['(3)', '(2)', '(1)'])
  expect(lines[1]).toBe('newer (2)')
})

it('reads an unknown failure as an error', () => {
  expect(reasonText('something')).toBe(reasonText(null))
  expect(reasonText('limit')).not.toBe(reasonText(null))
})

it('the test cases count only for exactly the changes they ran on, once finished', () => {
  const x = { chosen: [1, 2] }
  const ran = (status: string, unjudged = 0) => ({ status, version: 'b', summary: { b: { unjudged } } }) as never
  expect(triedOn(x, new Set([2, 1]), ran('done'))).toBe(true)
  expect(triedOn(x, new Set([1]), ran('done'))).toBe(false)
  expect(triedOn(x, new Set([1, 2]), ran('limit'))).toBe(false)
  expect(triedOn(x, new Set([1, 2]), null)).toBe(false)
  // A case whose checks were all skipped says nothing of the changes.
  expect(triedOn(x, new Set([1, 2]), ran('done', 1))).toBe(false)
})

it('says better or worse only when the run compared both versions', () => {
  const run = (passRateDelta: number | null, status = 'done') => ({ status, comparison: { passRateDelta, latencyDeltaMs: null, tokensVsBaselinePct: null } }) as never
  expect(verdict(run(12.5))?.tone).toBe('ok')
  expect(verdict(run(-10))?.tone).toBe('bad')
  expect(verdict(run(0))?.tone).toBeUndefined()
  expect(verdict(run(null))).toBeNull()
  expect(verdict(run(10, 'running'))).toBeNull()
  expect(verdict(null)).toBeNull()
})
