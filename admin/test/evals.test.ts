import type { EffortComparisonRow, EvalCase } from '@client/core/types'

import { setLocale } from '../src/i18n'
import {
  caseBody,
  draftTurns,
  dropTurn,
  effortRows,
  meanScoreText,
  newTurn,
  pickedEfforts,
  scoreText,
  skippedLines,
  turnsLabel,
  turnsReady,
  withScale,
} from '../src/evals'

afterEach(() => setLocale('en'))

const single: EvalCase = {
  name: 'october',
  input: 'How did October go?',
  page: { path: '/orders', title: null, text: '24 open' },
  checks: [{ type: 'contains', value: '24' }],
  turns: null,
  enabled: true,
  updatedAt: '2026-12-14T10:00:00Z',
}

const row = (effort: EffortComparisonRow['effort'], over: Partial<EffortComparisonRow> = {}): EffortComparisonRow => ({
  effort,
  passRate: 80,
  meanScore: 1.5,
  latencyMs: 4000,
  latencyP90Ms: 9000,
  outputTokens: 1200,
  budgetPct: 3.2,
  cases: 10,
  errors: 0,
  passes: true,
  recommended: false,
  current: false,
  ...over,
})

test('a case of one input stays one input; a second turn makes it a conversation', () => {
  const turns = draftTurns(single)
  expect(turns).toEqual([{ input: 'How did October go?', path: '/orders', pageText: '24 open', checks: [{ type: 'contains', value: '24' }] }])
  expect(caseBody(turns, true, '')).toEqual({
    input: 'How did October go?',
    page: { path: '/orders', title: null, text: '24 open' },
    checks: [{ type: 'contains', value: '24' }],
    enabled: true,
    description: '',
  })
  const two = [...turns, { ...newTurn(), input: 'And the margin?', checks: [{ type: 'rubric' as const, rubric: 'Right.', scale: '0-2' as const }] }]
  expect(caseBody(two, false, 'x')).toEqual({
    turns: [
      { input: 'How did October go?', page: { path: '/orders', title: null, text: '24 open' }, checks: [{ type: 'contains', value: '24' }] },
      { input: 'And the margin?', page: null, checks: [{ type: 'rubric', rubric: 'Right.', scale: '0-2' }] },
    ],
    enabled: false,
    description: 'x',
  })
  expect(turnsReady(two)).toBe(true)
  expect(turnsReady([...two, newTurn()])).toBe(false)
})

test('a stored conversation opens with its turns, and a new case with one empty turn', () => {
  const convo: EvalCase = { ...single, page: null, checks: [], turns: [{ input: 'A' }, { input: 'B', page: { path: '/b' }, checks: [] }] }
  expect(draftTurns(convo).map((d) => [d.input, d.path])).toEqual([
    ['A', ''],
    ['B', '/b'],
  ])
  expect(turnsLabel(convo)).toBe('2 turns')
  expect(turnsLabel(single)).toBe('')
  expect(draftTurns(null)).toEqual([{ input: '', path: '', pageText: '', checks: [{ type: 'contains', value: '' }] }])
  setLocale('it')
  expect(turnsLabel(convo)).toBe('2 turni')
})

test('a rubric turns graded and back, keeping its text', () => {
  const graded = withScale({ type: 'rubric', rubric: 'Right.' }, true)
  expect(graded).toEqual({ type: 'rubric', rubric: 'Right.', scale: '0-2', pass_at: null })
  expect(withScale({ type: 'rubric', rubric: 'Right.', scale: '0-2', pass_at: 1 }, false)).toEqual({ type: 'rubric', rubric: 'Right.' })
})

test('scores are out of 2, a dash without one', () => {
  expect(scoreText(1.5)).toBe('1.5/2')
  expect(scoreText(1.333)).toBe('1.33/2')
  expect(scoreText(null)).toBe('-')
  expect(meanScoreText(undefined)).toBe('-')
  expect(meanScoreText({ meanScore: 2 })).toBe('2/2')
  setLocale('it')
  expect(scoreText(1.5)).toBe('1,5/2')
})

test('efforts come in order, and the left-out ones are grouped by reason', () => {
  expect(effortRows([row('high'), row('none'), row('low')]).map((r) => r.effort)).toEqual(['none', 'low', 'high'])
  expect(pickedEfforts(['none', 'low', 'high', 'max'], new Set(['max', 'low', 'minimal'] as const))).toEqual(['low', 'max'])
  expect(
    skippedLines([
      { effort: 'minimal', reason: 'not_accepted' },
      { effort: 'low', reason: 'chat_tools' },
      { effort: 'high', reason: 'chat_tools' },
    ]),
  ).toEqual(['minimal: the model does not take this effort', expect.stringMatching(/^low, high: .*azure_api: responses/)])
})

test('removing a turn keeps each typed schema with its own turn', () => {
  expect(dropTurn({ '0:0': 'a', '1:0': 'b', '2:0': 'c', '2:1': 'd' }, 1)).toEqual({ '0:0': 'a', '1:0': 'c', '1:1': 'd' })
})
