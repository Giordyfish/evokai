import { blankRow, controlsOf, fine, problemsOf, ruleOf, toRow, unknownControls } from '../src/securityAlerts'

const rule = { id: 'a', name: 'Attacks', enabled: true, controls: ['tools.', 'scope'], severity: 'high' as const, stopped_only: true, threshold: 3, window_minutes: 10, quiet_minutes: 60 }

test('a rule goes to the form and back unchanged', () => {
  expect(ruleOf(toRow(rule))).toEqual(rule)
  expect(fine(toRow(rule))).toBe(true)
})

test('numbers outside the limits, and text, are pointed out', () => {
  const row = toRow(rule)
  expect(problemsOf({ ...row, name: ' ', threshold: '0', window: '1.5', quiet: '4' })).toEqual({ name: true, threshold: true, window: true, quiet: true })
  expect(fine({ ...row, threshold: '' })).toBe(false)
  expect(fine({ ...row, quiet: '10080' })).toBe(true)
})

test('controls are ids or groups; the rest is named', () => {
  const ids = ['input.injection', 'scope', 'tools.args']
  expect(controlsOf('scope, tools. ,scope')).toEqual(['scope', 'tools.'])
  expect(unknownControls('scope, tools., input.injection, tools.rules', ids)).toEqual([])
  expect(unknownControls('tools, nope.', ids)).toEqual(['tools', 'nope.'])
})

test('a new rule never takes the id of another', () => {
  expect(blankRow([{ id: 'rule-2' }], 'x').id).toBe('rule-3')
  expect(blankRow([], 'x').id).toBe('rule-1')
})
