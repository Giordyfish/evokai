import type { AgentDef } from '@client/core/types'

import { agentRow, decide, follow, follows, summary } from '../src/agentSettings'
import { capsFrom, rowsFrom } from '../src/caps'
import { setLocale } from '../src/i18n'
import { schemaFields, withKey } from '../src/schemaFields'
import { aboveAgentSettings, aboveApplicationSettings, rates, readSetting, SECURITY_FIELDS, writeSetting } from '../src/securityFields'
import {
  APPLICATION_SETTINGS, bodyOf, byThing, choose, dirty, helpOf, type Item, lock, looser, matches, nameOf, NO_DRAFT, PAGE_OF, rowOf, SETTING_IDS, type SettingsView,
  sourceText, split, valueText,
} from '../src/settings'

afterEach(() => setLocale('en'))

const item = (over: Partial<Item> & { id: string }): Item => ({ group: 'model', scope: 'agent', kind: 'int', lock: 'lower', default: 6, effective: 6, source: 'default', ...over })
const calls = item({ id: 'max_tool_calls_per_turn', unit: 'calls' })
const view = (items: Item[], locked: string[] = []): SettingsView => ({ version: 1, items, locked })
const agent = (over: Record<string, unknown> = {}): AgentDef => ({ name: 'helper', model: 'm', ...over }) as unknown as AgentDef

describe('a row of the system or of an application', () => {
  it('says where the value comes from', () => {
    expect(rowOf(calls, view([calls]), 'application', NO_DRAFT)).toMatchObject({ value: 6, source: 'default', own: false })
    const sys = { ...calls, system: 4, inherited: 4, effective: 4, source: 'system' as const }
    expect(rowOf(sys, view([sys]), 'application', NO_DRAFT)).toMatchObject({ value: 4, source: 'system', own: false, from: 'system' })
    const own = { ...sys, application: 3, effective: 3, source: 'application' as const }
    expect(rowOf(own, view([own]), 'application', NO_DRAFT)).toMatchObject({ value: 3, source: 'application', own: true, inherited: 4 })
  })

  it('a draft shows at once, and null goes back to inheriting', () => {
    const own = { ...calls, system: 4, inherited: 4, application: 3 }
    const back = choose(NO_DRAFT, own, 'application', null)
    expect(rowOf(own, view([own]), 'application', back)).toMatchObject({ value: 4, source: 'system', own: false, changed: true })
    expect(bodyOf(back)).toEqual({ values: { max_tool_calls_per_turn: null } })
    expect(dirty(choose(back, own, 'application', 3))).toBe(false)
  })

  it('a lock above that only lets lower keeps a lower choice and ignores a higher one', () => {
    const held = { ...calls, system: 4, inherited: 4, lockedBy: 'system' as const }
    expect(rowOf({ ...held, application: 3 }, view([]), 'application', NO_DRAFT)).toMatchObject({ value: 3, ignored: false, heldBy: 'system' })
    expect(rowOf({ ...held, application: 9 }, view([]), 'application', NO_DRAFT)).toMatchObject({ value: 4, ignored: true, source: 'system' })
    expect(rowOf({ ...held, lock: 'fixed', application: 3 }, view([]), 'application', NO_DRAFT)).toMatchObject({ value: 4, ignored: true })
  })

  it('sends the locks only when they changed', () => {
    const v = view([calls], ['a'])
    const on = lock(NO_DRAFT, v, calls.id, true)
    expect(bodyOf(on)).toEqual({ values: {}, locked: ['a', calls.id] })
    expect(dirty(lock(on, v, calls.id, false))).toBe(false)
  })

  it('knows what is looser for each kind', () => {
    expect(looser({}, true, false)).toBe(true)
    expect(looser({}, false, true)).toBe(false)
    expect(looser({}, ['pdf', 'png'], ['pdf'])).toBe(true)
    expect(looser({ options: ['off', 'ask', 'on'] }, 'on', 'ask')).toBe(true)
    expect(looser({}, 5, null)).toBe(false)
  })
})

describe('an agent', () => {
  const items = [calls, item({ id: 'show_reasoning', kind: 'bool', default: false, effective: true, source: 'application' }), item({ id: 'model_settings', kind: 'map', merge: 'merge', lock: 'none', default: {}, effective: { top_p: 0.5 }, source: 'application' })]

  it('follows what it lists, everything with *', () => {
    expect(agentRow(items[1]!, agent({ inherit: ['*'], show_reasoning: false }))).toMatchObject({ value: true, own: false, source: 'application' })
    expect(agentRow(items[1]!, agent({ show_reasoning: false }))).toMatchObject({ value: false, own: true, differs: true })
  })

  it('a choice leaves the list, following goes back to it', () => {
    const own = decide(agent({ inherit: ['*'] }), 'show_reasoning', false, items)
    expect(own).toMatchObject({ show_reasoning: false, inherit: ['*', '!show_reasoning'] })
    expect(follows(own, 'show_reasoning')).toBe(false)
    expect(follows(own, 'a_setting_added_later')).toBe(true)
    expect(decide(own, 'max_tool_calls_per_turn', 3, items).inherit).toEqual(['*', '!max_tool_calls_per_turn', '!show_reasoning'])
    expect(follow(own, ['show_reasoning'], items).inherit).toEqual(['*'])
    expect(follow(agent(), ['*'], items).inherit).toEqual(['*'])
  })

  it('keeps its own keys on top of a map it follows', () => {
    const def = agent({ inherit: ['*'], model_settings: { seed: 3 } })
    expect(agentRow(items[2]!, def)).toMatchObject({ value: { top_p: 0.5, seed: 3 }, own: true })
    expect(agentRow(items[2]!, follow(def, ['model_settings'], items))).toMatchObject({ value: { top_p: 0.5 }, own: false })
  })

  it('sums up what differs apart from what is only fixed', () => {
    const s = summary(items, agent({ show_reasoning: false, max_tool_calls_per_turn: 6, inherit: ['model_settings'] }))
    expect(s.different.map((r) => r.item.id)).toEqual(['show_reasoning'])
    expect(s.sameNow.map((r) => r.item.id)).toEqual(['max_tool_calls_per_turn'])
    expect(s.following).toBe(1)
  })

  it('a model nobody gives stays its own while the rest follows', () => {
    const model = item({ id: 'model', kind: 'text', lock: 'fixed', default: null, effective: null })
    expect(agentRow(model, agent({ inherit: ['*'] }))).toMatchObject({ value: 'm', source: 'agent', own: false })
    expect(decide(agent({ inherit: ['*'] }), 'model', 'n', [model])).toMatchObject({ model: 'n', inherit: ['*'] })
    expect(follows(agent(), 'markup')).toBe(true)
  })
})

describe('words', () => {
  it.each(['en', 'it'] as const)('every setting has a name and a help in %s', (l) => {
    setLocale(l)
    for (const id of [...SETTING_IDS, ...Object.values(SECURITY_FIELDS).flat().map((f) => f.id)]) {
      expect(nameOf(id), id).not.toMatch(/_|^set\./)
      expect(helpOf(id), id).not.toBe('')
    }
    for (const id of [...APPLICATION_SETTINGS, ...Object.keys(PAGE_OF)]) expect(SETTING_IDS).toContain(id)
  })

  it('finds a setting by its name, its id or its help, accents aside', () => {
    expect(matches('max_tool_calls_per_turn', 'tool calls')).toBe(true)
    expect(matches('max_tool_calls_per_turn', 'max_tool')).toBe(true)
    expect(matches('locale', 'tool calls')).toBe(false)
  })

  it('reads values and sources', () => {
    expect(valueText(calls, 4)).toBe('4 calls')
    expect(valueText(undefined, null)).toBe('not set')
    expect(valueText({ id: 'capabilities.x', kind: 'map' }, { enabled: true, config: { a: 1 } })).toMatch(/^On/i)
    expect(sourceText('system', 'application')).toBe('From the system')
    expect(sourceText('system', 'system')).toBe('Chosen here')
  })

  it('shows the common ones first and never hides a changed one', () => {
    const [main, more] = split(['model', 'temperature', 'azure_api', 'prompt_cache'], (x) => x, (x) => x === 'azure_api')
    expect(main).toEqual(['model', 'azure_api'])
    expect(more).toEqual(['temperature', 'prompt_cache'])
  })

  it('groups a preview by application and agent', () => {
    const change = (scope: 'application' | 'agent', name: string, id: string) => ({ scope, application: 'shop', name, id, before: 1, after: 2 })
    expect(byThing([change('agent', 'b', 'x'), change('application', 'shop', 'x'), change('agent', 'b', 'y')]).map((x) => [x.name, x.changes.length])).toEqual([['shop', 1], ['b', 2]])
  })
})

describe('forms instead of JSON', () => {
  it('draws the simple properties of a schema and names the others', () => {
    const { fields, rest } = schemaFields({
      properties: { limit: { anyOf: [{ type: 'integer', minimum: 1 }, { type: 'null' }], default: 5 }, mode: { enum: ['a', 'b'] }, names: { type: 'array', items: { type: 'string' } }, nested: { type: 'object' } },
      required: ['mode'],
    })
    expect(fields.map((f) => [f.id, f.kind, f.required])).toEqual([['limit', 'int', false], ['mode', 'enum', true], ['names', 'list', false]])
    expect(fields[0]).toMatchObject({ min: 1, default: 5 })
    expect(rest).toEqual(['nested'])
    expect(withKey({ a: 1 }, 'a', '')).toEqual({})
  })

  it('reads and writes one path of the security settings and leaves the rest alone', () => {
    const s = { links: { allow: ['x'] }, mine: { kept: 1 } }
    expect(readSetting(s, ['links', 'allow'])).toEqual(['x'])
    expect(writeSetting(s, ['links', 'allow'], undefined)).toEqual({ mine: { kept: 1 } })
    expect(writeSetting(s, ['tools', 'deny'], ['a'])).toEqual({ ...s, tools: { deny: ['a'] } })
    const above = { settings: { input: { max_chars: 9 } }, sources: { 'input.max_chars': 'system' as const } }
    const app = aboveApplicationSettings(above)
    expect([app.source('input.max_chars'), app.source('links.allow')]).toEqual(['system', 'default'])
    const agentUp = aboveAgentSettings({}, s, above)
    expect([agentUp.source('links.allow'), agentUp.source('input.max_chars'), agentUp.source('tools.deny')]).toEqual(['application', 'system', 'default'])
    expect(rates({ b: 1, '*': 2, a: 3 }).map(([k]) => k)).toEqual(['*', 'a', 'b'])
  })

  it('caps go to rows and back', () => {
    const caps = { application: [{ period: 'month' as const, amount: 9, resets: 1 }], subject: [{ period: 'day' as const, amount: 0.5 }] }
    expect(capsFrom(rowsFrom(caps))).toEqual({ ok: true, caps })
    expect(capsFrom([...rowsFrom(caps), ...rowsFrom(caps)])).toEqual({ ok: false, error: 'limits.capTwice' })
  })
})
