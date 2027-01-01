/** The rows of the Protection page: one for each AI, what it counts as, and what is chosen for all the others. */
import { describe, expect, it } from 'vitest'

import type { AiBlocks, AiService, DesktopProtection } from '@client/core/types'
import { NOTHING } from '../src/aiServices'
import { choiceOf, families, goesPast, group, modeOf, standing, told } from '../src/desktopAis'

type Tool = DesktopProtection['tools'][number]
type Chat = DesktopProtection['chats']['tools'][number]

const tool = (id: string, more: Partial<Tool> = {}): Tool => ({ id, name: id, choice: 'protect', state: 'connected', file: 'f', problem: '', ...more })
const chat = (id: string, more: Partial<Chat> = {}): Chat => ({ id, name: id, choice: 'protect', refused: false, ...more })
const view = (tools: Tool[], chats: Chat[], on = true) => ({ tools, chats: { on, running: on, problem: '' as const, detail: '', keeps: true, onedrive: { on: false, running: false, problem: '', detail: '', refusedAt: null }, tools: chats } })
const FIX = { where: '/x', key: 'k', proxy: 'p', admin: false }

describe('one row for each AI', () => {
  it('puts the ways to use an AI together, Microsoft Copilot on its own', () => {
    const all = families(view([tool('claude_code'), tool('codex', { state: 'absent' })], [chat('claude'), chat('chatgpt'), chat('m365_copilot'), chat('copilot')]))
    expect(all.map((f) => [f.name, f.places.map((p) => p.id)])).toEqual([
      ['Claude', ['claude_code', 'claude']],
      ['ChatGPT', ['chatgpt']],
      ['Microsoft Copilot', ['m365_copilot']],
      ['GitHub Copilot', ['copilot']],
    ])
  })

  it('shows the coding tools alone while the chats are not read, and a tool nobody listed', () => {
    expect(families(view([tool('claude_code'), tool('new_one')], [chat('claude'), chat('grok')], false)).map((f) => f.id)).toEqual(['claude', 'new_one'])
  })

  it('has one choice only when its places agree', () => {
    const [same] = families(view([tool('claude_code')], [chat('claude')]))
    const [mixed] = families(view([tool('claude_code')], [chat('claude', { choice: 'pass' })]))
    expect([choiceOf(same!), choiceOf(mixed!)]).toEqual(['protect', null])
    expect([standing(same!), standing(mixed!)]).toEqual(['protect', 'pass'])
  })

  it('never counts as protected what goes past Evokai', () => {
    const at = (t: Tool[], c: Chat[] = []) => standing(families(view(t, c))[0]!)
    expect(at([tool('codex', { state: 'other', fix: FIX })])).toBe('fix')
    expect(at([tool('claude_code')], [chat('claude', { bypass: { why: 'managed', key: '', where: '', proxy: '' } })])).toBe('fix')
    expect(at([tool('claude_code')], [chat('claude', { bypass: { why: 'company', key: '', where: '', proxy: '' } })])).toBe('protect')
    expect(at([tool('gemini_cli', { state: 'login' })])).toBe('pass')
    expect(at([tool('codex', { choice: 'block' })])).toBe('block')
    expect(at([tool('opencode', { state: 'nokey', choice: 'pass' })])).toBe('pass')
    expect(goesPast(families(view([tool('codex', { state: 'other', choice: 'pass' })], []))[0]!.places[0]!)).toBe(false)
  })
})

describe('all the other AIs', () => {
  const s = (id: string, region: 'cn' | 'eu', kinds: AiService['kinds'] = ['chat']): AiService => ({ id, name: id.toUpperCase(), company: id, country: 'CN', region, kinds, domains: [`${id}.com`], provider: null })
  const items = [s('a', 'cn'), s('b', 'cn'), s('c', 'eu', ['images'])]
  const use = { read: [], spare: [] }

  it('says how they are', () => {
    expect([modeOf(NOTHING), modeOf({ ...NOTHING, services: ['a'] }), modeOf({ ...NOTHING, all: true })]).toEqual(['open', 'some', 'all'])
    const c: AiBlocks = { ...NOTHING, regions: ['cn'], allowed: ['b'] }
    expect(told(c, items, use)).toEqual({ n: 1, groups: ['cn'], but: ['B'] })
  })

  it('blocks and opens a whole group, with what was chosen one by one in it', () => {
    const c = group({ ...NOTHING, services: ['a', 'c'], allowed: ['b'] }, items, 'regions', 'cn', true)
    expect(c).toEqual({ ...NOTHING, regions: ['cn'], services: ['a', 'c'] })
    expect(group(c, items, 'regions', 'cn', false)).toEqual({ ...NOTHING, services: ['c'] })
    expect(group(NOTHING, items, 'kinds', 'images', true).kinds).toEqual(['images'])
  })
})
