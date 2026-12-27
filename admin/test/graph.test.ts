import type { WorkflowDefinition, WorkflowOutlineStep } from '@client/core/types'
import { END, START, addStep, cronText, draw, dropStep, patchStep, stepIn } from '../src/graph'
import { setLocale } from '../src/i18n'

afterEach(() => setLocale('en'))

const step = (id: string, kind: WorkflowOutlineStep['kind'], more: Partial<WorkflowOutlineStep> = {}): WorkflowOutlineStep => ({ id, kind, title: id, ...more })
const def = (steps: Array<Record<string, unknown>>) => ({ name: 'returns', steps }) as unknown as WorkflowDefinition
const ids = (d: WorkflowDefinition) => d.steps.map((s) => (s as { id: string }).id)

test('steps go down one under the other, from the start to the end', () => {
  const d = draw([step('read', 'agent'), step('send', 'tool')])
  expect(d.lines.map((l) => [l.from, l.to])).toEqual([
    [START, 'read'],
    ['read', 'send'],
    ['send', END],
  ])
  const y = [START, 'read', 'send', END].map((id) => d.boxes.get(id)!.y)
  expect([...y].sort((a, b) => a - b)).toEqual(y)
})

test('the two ways of a condition are labelled, and no two boxes overlap', () => {
  const d = draw([step('ask', 'condition', { then: 'yes', else: 'no' }), step('yes', 'tool', { next: 'end' }), step('no', 'notify')])
  expect(d.lines.filter((l) => l.from === 'ask').map((l) => [l.to, l.label])).toEqual([
    ['yes', 'then'],
    ['no', 'else'],
  ])
  const all = [...d.boxes.values()]
  for (const a of all)
    for (const b of all)
      if (a !== b) expect(Math.abs(a.x - b.x) < (a.w + b.w) / 2 && a.y < b.y + b.h && b.y < a.y + a.h).toBe(false)
  for (const b of all) expect(b.x + b.w / 2).toBeLessThanOrEqual(d.width)
})

test('a step is found and changed inside a branch; an empty value takes the field away', () => {
  const d = def([{ id: 'both', kind: 'parallel', branches: [{ name: 'a', steps: [{ id: 'deep', kind: 'agent', agent: 'ada', title: 'Deep' }] }] }])
  const out = patchStep(d, 'deep', { agent: 'mira', title: '' })
  expect(stepIn(out.steps as never, 'deep')).toEqual({ id: 'deep', kind: 'agent', agent: 'mira' })
  expect(stepIn(d.steps as never, 'deep')).toMatchObject({ agent: 'ada', title: 'Deep' })
})

test('without a step, the ones that jumped to it go to the one after it', () => {
  const d = def([{ id: 'q', kind: 'condition', if: 'x', then: 'a', else: 'b' }, { id: 'a', kind: 'wait' }, { id: 'b', kind: 'wait' }])
  expect(dropStep(d, 'a').steps[0]).toMatchObject({ then: 'b', else: 'b' })
  expect(dropStep(d, 'b').steps[0]).toMatchObject({ then: 'a', else: 'end' })
})

test('a new step takes the jump of the one before it, and a name nobody has', () => {
  const d = def([{ id: 'agent', kind: 'agent', next: 'end' }, { id: 'last', kind: 'wait' }])
  const { definition, id } = addStep(d, 'agent', 'agent', { agent: 'ada' })
  expect(id).toBe('agent_2')
  expect(ids(definition)).toEqual(['agent', 'agent_2', 'last'])
  expect(definition.steps[0]).not.toHaveProperty('next')
  expect(definition.steps[1]).toMatchObject({ agent: 'ada', next: 'end' })
  expect(ids(addStep(d, START, 'wait', {}).definition)[0]).toBe('wait')
})

test('a plain schedule is written in words, any other as it is', () => {
  expect(cronText('0 7 * * *')).toMatch(/07:00/)
  expect(cronText('30 6 * * 1')).toMatch(/Monday.*06:30/)
  expect(cronText('*/5 * * * *')).toBe('*/5 * * * *')
  expect(cronText('0 7 1,15 * *')).toBe('0 7 1,15 * *')
  setLocale('it')
  expect(cronText('30 6 * * 1')).toMatch(/lunedì/)
})
