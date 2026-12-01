import { differs, discardAll, hasUnsaved, holdLeave, registerDraft, saveAll, stable, unsavedLabels } from '../src/unsaved'

const drop: Array<() => void> = []
afterEach(() => {
  while (drop.length) drop.pop()!()
})

const draft = (label: string, ok = true, log: string[] = []) => ({
  label,
  save: async () => {
    log.push(`save ${label}`)
    return ok
  },
  discard: () => log.push(`discard ${label}`),
})

describe('comparing a draft with what is saved', () => {
  it('ignores the order of keys and sees every other difference', () => {
    expect(stable({ b: 1, a: { d: 2, c: [3, { f: 1, e: 0 }] } })).toBe('{"a":{"c":[3,{"e":0,"f":1}],"d":2},"b":1}')
    expect(differs({ a: 1, b: [1, 2] }, { b: [1, 2], a: 1 })).toBe(false)
    expect(differs({ a: 1, b: [1, 2] }, { a: 1, b: [2, 1] })).toBe(true)
    expect(differs({ text: '' }, { text: ' ' })).toBe(true)
  })
})

describe('the drafts of a page', () => {
  it('are listed while registered, each label once', () => {
    expect(hasUnsaved()).toBe(false)
    drop.push(registerDraft(draft('Who may pass')), registerDraft(draft('Other sites')), registerDraft(draft('Other sites')))
    expect(hasUnsaved()).toBe(true)
    expect(unsavedLabels()).toEqual(['Who may pass', 'Other sites'])
    drop.splice(0).forEach((f) => f())
    expect(hasUnsaved()).toBe(false)
  })

  it('are saved in turn, stopping at the first that is not saved', async () => {
    const log: string[] = []
    drop.push(registerDraft(draft('a', true, log)), registerDraft(draft('b', false, log)), registerDraft(draft('c', true, log)))
    expect(await saveAll()).toBe(false)
    expect(log).toEqual(['save a', 'save b'])
  })

  it('skip a draft that the save before made clean', async () => {
    const log: string[] = []
    let c: () => void = () => undefined
    drop.push(
      registerDraft({ ...draft('a', true, log), save: async () => (log.push('save a'), c(), true) }),
      (c = registerDraft(draft('b', true, log))),
    )
    expect(await saveAll()).toBe(true)
    expect(log).toEqual(['save a'])
  })

  it('are all discarded together', () => {
    const log: string[] = []
    drop.push(registerDraft(draft('a', true, log)), registerDraft(draft('b', true, log)))
    discardAll()
    expect(log).toEqual(['discard a', 'discard b'])
  })
})

describe('leaving a page', () => {
  const event = (from: string, to: string) => ({ oldURL: `https://x.test/agent/admin/${from}`, newURL: `https://x.test/agent/admin/${to}` })

  it('is never held without unsaved changes', () => {
    expect(holdLeave(event('#/proxy', '#/gateways'))).toBe(false)
  })

  it('is not held when only the query of the same page changes', () => {
    drop.push(registerDraft(draft('a')))
    expect(holdLeave(event('#/preferences?s=a11y', '#/preferences?s=language'))).toBe(false)
  })

  it('is held for another page: the address goes back and the question waits', () => {
    drop.push(registerDraft(draft('a')))
    const back: string[] = []
    vi.stubGlobal('history', { state: null, replaceState: (_: unknown, __: string, url: string) => back.push(url) })
    try {
      expect(holdLeave(event('#/proxy', '#/apps/shop/agents'))).toBe(true)
      expect(back).toEqual(['https://x.test/agent/admin/#/proxy'])
    } finally {
      vi.unstubAllGlobals()
    }
  })
})
