import type { ConsoleMe, GatewayRules } from '@client/core/types'
import { CONTROL_GROUPS, CONTROL_IDS, CONTROL_ROWS, groupCount } from '../src/controlRules'
import { adminLabel, adminPages, isAdmin } from '../src/nav'

const views = (me: Partial<ConsoleMe>) => adminPages(me as ConsoleMe).flatMap((g) => g.views)

test('on one computer every setting is in one place, updates first', () => {
  expect(views({ desktop: true, modules: ['gateway'] })).toEqual(['program', 'preferences', 'modules', 'health'])
  expect(views({ desktop: true } as Partial<ConsoleMe>)).toEqual(['program', 'preferences', 'modules', 'health', 'usage', 'assistant'])
  for (const v of views({ desktop: true } as Partial<ConsoleMe>)) {
    expect(isAdmin(v, true)).toBe(true)
    expect(adminLabel(v)).not.toMatch(/^page\./)
  }
})

test('on a server the preferences stay apart from the administration', () => {
  expect(isAdmin('preferences')).toBe(false)
  expect(isAdmin('program')).toBe(false)
  expect(isAdmin('health')).toBe(true)
  expect(isAdmin('protection', true)).toBe(false)
})

test('a closed group counts its controls, and a tool counts its own over the others', () => {
  const up: GatewayRules = { controls: { 'input.unread': 'monitor', 'tools.policy': 'enforce' } }
  expect(groupCount('reads', { up, own: null })).toEqual({ enforce: 0, monitor: 1, off: 3 })
  expect(groupCount('reads', { up, own: { controls: { 'input.unread': 'off', scope: 'enforce' } } })).toEqual({ enforce: 1, monitor: 0, off: 3 })
  expect(groupCount('does', { up, own: {} })).toEqual({ enforce: 1, monitor: 0, off: 2 })
  expect(CONTROL_GROUPS.flatMap((g) => CONTROL_ROWS[g].map((r) => r.id))).toEqual(CONTROL_IDS)
})
