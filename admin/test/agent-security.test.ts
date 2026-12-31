import type { SecurityPolicy, SecurityView } from '@client/core/types'
import { aboveAgent, aboveApplication, grouped, idleSettings, inheritedOf, parseSettings, resolveControl, sameJson, summarise, systemLocks, withBase, withLock, withLocks, withMode, withSettings } from '../src/agentSecurity'

const control = (id: string, def: 'off' | 'monitor' | 'enforce') => ({ id, label: id, enforce: '', owasp: [], default: def })
const controls = [control('input.injection', 'monitor'), control('output.secrets', 'enforce'), control('pii.model', 'off'), control('tools.args', 'monitor')]
const locked = (p: object, ids: string[]) => ({ ...p, locked: ids }) as SecurityPolicy

test('an agent wins over its application, also when it is looser', () => {
  const up = aboveAgent(controls, {}, { modes: { 'input.injection': 'enforce' } })
  expect(up.sources).toMatchObject({ 'input.injection': 'application', 'output.secrets': 'default' })
  expect(resolveControl('input.injection', up, null)).toMatchObject({ mode: 'enforce', source: 'application', looser: false, own: null })
  expect(resolveControl('input.injection', up, { modes: { 'input.injection': 'off' } })).toMatchObject({ mode: 'off', source: 'own', inherited: 'enforce', looser: true, held: null })
  expect(resolveControl('output.secrets', up, { mode: 'monitor' })).toMatchObject({ mode: 'monitor', source: 'own', own: null, looser: true })
})

test('the mode of a whole policy never reaches a control that is turned on by name', () => {
  const list = [...controls, control('tools.changes', 'off')]
  const app = aboveApplication(list, {})
  expect(resolveControl('tools.changes', app, { mode: 'enforce' })).toMatchObject({ mode: 'off', source: 'default', own: null })
  expect(resolveControl('tools.changes', app, { mode: 'off', modes: { 'tools.changes': 'enforce' } })).toMatchObject({ mode: 'enforce', source: 'own' })
  expect(aboveAgent(list, {}, { mode: 'enforce' }).modes).toMatchObject({ 'tools.changes': 'off', 'tools.args': 'enforce' })
})

test('a locked control can only be stricter', () => {
  const up = aboveAgent(controls, {}, locked({ modes: { 'input.injection': 'monitor' } }, ['input.injection']))
  expect(resolveControl('input.injection', up, { modes: { 'input.injection': 'off' } })).toMatchObject({ mode: 'monitor', source: 'application', held: 'lock', looser: false, least: { mode: 'monitor', by: 'lock' } })
  expect(resolveControl('input.injection', up, { modes: { 'input.injection': 'enforce' } })).toMatchObject({ mode: 'enforce', source: 'own', held: null })
  expect(resolveControl('tools.args', up, { modes: { 'tools.args': 'off' } }).mode).toBe('off')
  expect([...aboveAgent(controls, {}, locked({}, ['*'])).locked]).toHaveLength(controls.length)
})

test('a system minimum raises the application and the agent, and says so', () => {
  const floors = { 'input.injection': 'enforce' as const }
  const app = aboveApplication(controls, floors)
  expect(resolveControl('input.injection', app, null)).toMatchObject({ mode: 'enforce', source: 'system' })
  expect(resolveControl('input.injection', app, { modes: { 'input.injection': 'off' } })).toMatchObject({ mode: 'enforce', source: 'system', held: 'floor', own: 'off' })
  const up = aboveAgent(controls, floors, { mode: 'off' })
  expect(resolveControl('input.injection', up, { mode: 'monitor' })).toMatchObject({ mode: 'enforce', held: 'floor', least: { mode: 'enforce', by: 'floor' } })
})

test('the view of the service gives what agents inherit, the locks of the system included', () => {
  const view = {
    controls,
    policy: locked({ modes: { 'pii.model': 'enforce' } }, ['pii.model']),
    effective: { modes: {}, settings: {}, floors: {}, locked: ['pii.model', 'tools.args'] },
    agents: [],
  } as unknown as SecurityView
  expect(systemLocks(view)).toEqual(['tools.args'])
  expect([...inheritedOf(view).locked].sort()).toEqual(['pii.model', 'tools.args'])
  expect(inheritedOf(view).modes['pii.model']).toBe('enforce')
  expect(idleSettings(['input.injection', 'settings.pii.allow'])).toEqual(['pii.allow'])
})

test('a choice changes only its own part of the policy', () => {
  const policy = { mode: 'monitor', modes: { scope: 'off' }, links: { allow: ['example.org'] } } as SecurityPolicy
  const next = withMode(policy, 'input.injection', 'enforce')
  expect(next).toEqual({ ...policy, modes: { scope: 'off', 'input.injection': 'enforce' } })
  expect(sameJson(withMode(next, 'input.injection', null), policy)).toBe(true)
  expect(withBase(policy, null)).toEqual({ modes: { scope: 'off' }, links: { allow: ['example.org'] } })
  expect(withSettings(policy, {})).toEqual({ mode: 'monitor', modes: { scope: 'off' } })
  expect(withMode({ modes: { scope: 'off' } }, 'scope', null)).toBeNull()
  expect(withLocks(null, [])).toBeNull()
})

test('freeing one control spells out the lock on every one', () => {
  expect(withLock(['*'], controls, 'tools.args', false)).toEqual(['input.injection', 'output.secrets', 'pii.model'])
  expect(withLock([], controls, 'tools.args', true)).toEqual(['tools.args'])
  expect(withLock(['*'], controls, 'tools.args', true)).toEqual(['*'])
})

test('an agent is summed up by what really differs', () => {
  const up = aboveAgent(controls, {}, locked({}, ['output.secrets']))
  const sum = summarise(controls, up, { mode: 'monitor', links: { allow: [] } } as SecurityPolicy)
  // monitor is what injection and args already have, and secrets are locked: only personal data changes, stricter.
  expect(sum.differences.map((d) => d.id)).toEqual(['pii.model'])
  expect(sum).toMatchObject({ looser: 0, held: ['output.secrets'], settings: ['links'], count: { off: 0, monitor: 3, enforce: 1 } })
})

test('controls are grouped by what they protect; an unknown one is never lost', () => {
  expect(grouped([...controls, control('new.thing', 'off')]).map(([g, l]) => [g, l.length])).toEqual([['messages', 1], ['personal', 1], ['answers', 1], ['tools', 1], ['other', 1]])
})

test('settings are an object or nothing', () => {
  expect(parseSettings('')).toEqual({})
  expect(parseSettings('{"links": {}}')).toEqual({ links: {} })
  expect(parseSettings('[1]')).toBeNull()
  expect(parseSettings('{oops')).toBeNull()
})
