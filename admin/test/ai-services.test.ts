/** Which AI services a choice blocks: the same answers as the service's (tests/test_ai_services.py). */
import type { AiBlocks, AiService } from '@client/core/types'
import { flip, found, isBlocked, NOTHING, openWhy, sameChoice, toggled } from '../src/aiServices'

const service = (id: string, more: Partial<AiService> = {}): AiService => ({ id, name: id, company: 'Example', country: 'US', region: 'us', kinds: ['chat'], domains: [`${id}.example`], provider: null, ...more })
const NOBODY = { read: [], spare: [] }
const blocks = (c: Partial<AiBlocks>): AiBlocks => ({ ...NOTHING, ...c })
const orca = service('orca', { country: 'CN', region: 'cn', kinds: ['chat', 'search'] })
const used = service('used', { provider: 'openai' })
const base = service('base', { kinds: ['developer'] })

describe('the AI services a choice blocks', () => {
  it('blocks by group, with exceptions', () => {
    expect(isBlocked(NOTHING, orca, NOBODY)).toBe(false)
    for (const c of [{ all: true }, { regions: ['cn' as const] }, { kinds: ['search' as const] }, { services: ['orca'] }]) {
      expect(isBlocked(blocks(c), orca, NOBODY)).toBe(true)
      expect(isBlocked(blocks({ ...c, allowed: ['orca'] }), orca, NOBODY)).toBe(false)
    }
  })

  it('leaves open what is read, and by group what is in use or what programs are built on', () => {
    const everything = blocks({ all: true, regions: ['us'], kinds: ['chat'] })
    expect(isBlocked(blocks({ services: ['used'] }), used, { read: ['openai'], spare: [] })).toBe(false)
    expect(isBlocked(everything, used, { read: [], spare: ['openai'] })).toBe(false)
    expect(isBlocked(blocks({ services: ['used'] }), used, { read: [], spare: ['openai'] })).toBe(true)
    expect(isBlocked(everything, base, NOBODY)).toBe(false)
    expect(isBlocked(blocks({ kinds: ['developer'] }), base, NOBODY)).toBe(true)
    expect(openWhy(everything, used, { read: ['openai'], spare: [] })).toBe('read')
    expect(openWhy(everything, used, { read: [], spare: ['openai'] })).toBe('spare')
    expect(openWhy(everything, base, NOBODY)).toBe('base')
    expect(openWhy(NOTHING, base, NOBODY)).toBeNull()
  })

  it('names a service only where the groups do not already say it', () => {
    const cn = blocks({ regions: ['cn'] })
    const open = flip(cn, orca, false, NOBODY)
    expect(open.allowed).toEqual(['orca'])
    expect(flip(open, orca, true, NOBODY)).toEqual(cn)
    const one = flip(NOTHING, orca, true, NOBODY)
    expect(one.services).toEqual(['orca'])
    expect(flip(one, orca, false, NOBODY)).toEqual(NOTHING)
  })

  it('compares choices whatever their order, and searches in everything shown', () => {
    expect(toggled(['a', 'b'], 'a', false)).toEqual(['b'])
    expect(sameChoice(blocks({ regions: ['cn', 'us'] }), blocks({ regions: ['us', 'cn'] }))).toBe(true)
    expect(sameChoice(blocks({ services: ['x'] }), blocks({ allowed: ['x'] }))).toBe(false)
    expect(found([orca, used], 'orca.exa', () => '')).toEqual([orca])
    expect(found([orca, used], ' China ', (s) => (s === orca ? 'China' : ''))).toEqual([orca])
    expect(found([orca, used], '', () => '')).toHaveLength(2)
  })
})
