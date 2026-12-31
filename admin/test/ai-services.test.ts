/** Which AI services a choice blocks: the same answers as the service's (tests/test_ai_services.py). */
import type { AiBlocks, AiService } from '@client/core/types'
import { flip, found, isBlocked, isException, newestOnly, noException, NOTHING, openWhy, readIn, sameChoice, toggled } from '../src/aiServices'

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
    expect(isBlocked(blocks({ services: ['used'] }), used, { read: ['used.example'], spare: [] })).toBe(false)
    expect(isBlocked(everything, used, { read: [], spare: ['openai'] })).toBe(false)
    expect(isBlocked(blocks({ services: ['used'] }), used, { read: [], spare: ['openai'] })).toBe(true)
    expect(isBlocked(everything, base, NOBODY)).toBe(false)
    expect(isBlocked(blocks({ kinds: ['developer'] }), base, NOBODY)).toBe(true)
    expect(openWhy(everything, used, { read: ['used.example'], spare: [] })).toBe('read')
    expect(openWhy(everything, used, { read: [], spare: ['openai'] })).toBe('spare')
    expect(openWhy(everything, base, NOBODY)).toBe('base')
    expect(openWhy(NOTHING, base, NOBODY)).toBeNull()
  })

  it('decides what is read by address, not by who makes it', () => {
    const api = service('api', { provider: 'openai', kinds: ['developer'], domains: ['api.maker.example', 'console.maker.example'] })
    const use = { read: ['api.maker.example', '*.wide.example'], spare: ['openai'] }
    expect(readIn(api, use)).toEqual(['api.maker.example'])
    expect(isBlocked(blocks({ services: ['api'] }), api, use)).toBe(true)
    expect(openWhy(blocks({ services: ['api'] }), api, use)).toBeNull()
    // A site whose app asks for the names under it (GitHub Copilot, Kiro).
    const wide = service('wide', { provider: 'github', domains: ['wide.example', 'app.wide.example'] })
    expect(openWhy(blocks({ services: ['wide'] }), wide, use)).toBe('read')
    // The maker's other services are not read with it.
    expect(readIn(used, use)).toEqual([])
    expect(isBlocked(blocks({ services: ['used'] }), used, use)).toBe(true)
  })

  it('shows an exception, and takes it away', () => {
    const cn = blocks({ regions: ['cn'], allowed: ['orca', 'used'] })
    expect(isException(cn, orca)).toBe(true)
    expect(noException(cn, orca)).toEqual(blocks({ regions: ['cn'], allowed: ['used'] }))
    expect(isBlocked(noException(cn, orca), orca, NOBODY)).toBe(true)
  })

  it('saves one change at a time, and only the newest of those made meanwhile', async () => {
    const sent: number[] = []
    let release = (): void => undefined
    let ended = 0
    const save = newestOnly<number>(
      (x) => {
        sent.push(x)
        return new Promise((go) => (release = go))
      },
      () => (ended += 1),
    )
    const all = save(1)
    await save(2)
    await save(3)
    expect(sent).toEqual([1])
    release()
    await new Promise((go) => setTimeout(go))
    expect(sent).toEqual([1, 3])
    expect(ended).toBe(0)
    release()
    await all
    expect(ended).toBe(1)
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
