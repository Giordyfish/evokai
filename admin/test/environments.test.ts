/** Environments: what holds a promotion back, and what test shares with production. */
import type { AgentEnvironments } from '@client/core/types'

import { heldBack, sharedLines } from '../src/environments'
import { setLocale } from '../src/i18n'

beforeEach(() => setLocale('en'))

const at = '2026-12-31T10:00:00Z'
const view = (more: Partial<AgentEnvironments> = {}, tests: Partial<{ cases: number; passRate: number | null; unjudged: number }> = {}): AgentEnvironments => ({
  production: { version: 'aaa', previousVersion: null, updatedAt: at, updatedBy: null },
  test: { version: 'bbb', updatedAt: at, updatedBy: null, publishState: 'draft', tests: { cases: 3, passRate: 100, unjudged: 0, runId: null, against: null, at: null, ...tests }, shared: {} },
  minPassRate: null,
  ...more,
})

it('promotes what is in test, unless it is what people get already', () => {
  expect(heldBack(view())).toBeNull()
  expect(heldBack(view({ test: null }))).not.toBeNull()
  expect(heldBack(view({ production: { version: 'bbb', previousVersion: null, updatedAt: at, updatedBy: null } }))).not.toBeNull()
})

it('without a condition the test cases do not matter', () => {
  expect(heldBack(view({}, { cases: 0, passRate: null }))).toBeNull()
})

it('with a condition says what is missing: cases, a run, checks that were made, or a better result', () => {
  const held = (tests: Parameters<typeof view>[1]) => heldBack(view({ minPassRate: 90 }, tests))
  const said = [held({ cases: 0, passRate: null }), held({ passRate: null }), held({ passRate: null, unjudged: 2 }), held({ passRate: 89.9 })]
  expect(said.every(Boolean) && new Set(said).size).toBe(4)
  expect(held({ passRate: 90 })).toBeNull()
  expect(heldBack(view({ minPassRate: 0 }, { passRate: 0 }))).toBeNull()
})

it('names what test does not isolate', () => {
  const v = view()
  v.test!.shared = { skills: ['returns', 'tone'], mcpServers: ['shop'] }
  expect(sharedLines(v)).toEqual(['Skills: returns, tone', 'MCP servers: shop'])
  expect(sharedLines(view({ test: null }))).toEqual([])
})
