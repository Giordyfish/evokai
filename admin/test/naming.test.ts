import { setLocale } from '../src/i18n'
import { MAX_DESCRIPTION, callersWarning, descriptionProblem, nameProblem, nameRule, short } from '../src/naming'

afterEach(() => setLocale('en'))

test('a name follows its kind: handles are restricted, labels are any short text', () => {
  expect(nameProblem('agent', 'help-desk_2')).toBeNull()
  expect(nameProblem('agent', 'help desk')).toBe(nameRule('agent'))
  expect(nameProblem('agent', 'x'.repeat(81))).toBe(nameRule('agent'))
  expect(nameProblem('mcp_server', '-shop')).toBe(nameRule('mcp_server'))
  expect(nameProblem('skill', 'returns.policy')).toBeNull()
  expect(nameProblem('knowledge_base', 'Norme')).toBe(nameRule('knowledge_base'))
  expect(nameProblem('workflow', 'every-night')).toBeNull()
  expect(nameProblem('application', 'Inkwell Books, back office')).toBeNull()
  expect(nameProblem('key', 'CI runner\n')).toBeNull() // trimmed
  expect(nameProblem('key', 'a\tb')).toBe(nameRule('key'))
  expect(nameProblem('eval_case', '   ')).toBe('A name is needed.')
})

test('a name another one of the kind has is refused', () => {
  expect(nameProblem('agent', 'desk', ['desk', 'helper'])).toBe('Another one already has this name.')
  expect(nameProblem('agent', 'front', ['desk', 'helper'])).toBeNull()
})

test('a description has a limit, counted once trimmed', () => {
  expect(descriptionProblem(` ${'x'.repeat(MAX_DESCRIPTION)} \n`)).toBeNull()
  expect(descriptionProblem('x'.repeat(MAX_DESCRIPTION + 1))).not.toBeNull()
  expect(descriptionProblem('x'.repeat(1024), 1024)).toBeNull()
})

test('callers outside Evokai are named for the kinds they address by name', () => {
  expect(callersWarning('agent')).toContain('session tokens')
  expect(callersWarning('channel')).toContain("channel's id")
  expect(callersWarning('workflow')).toContain('webhook')
  for (const k of ['mcp_server', 'skill', 'prompt', 'knowledge_base', 'eval_case', 'key', 'application', 'gateway', 'policy_test'] as const)
    expect(callersWarning(k)).toBeNull()
  setLocale('it')
  expect(callersWarning('agent')).toContain("l'id dell'agente")
})

test('a list shows the first line of a description, shortened', () => {
  expect(short('Answers about orders.\nAnd returns.')).toBe('Answers about orders.')
  expect(short('x'.repeat(100), 10)).toBe(`${'x'.repeat(9)}…`)
  expect(short(null)).toBe('')
  expect(short('  ')).toBe('')
})
