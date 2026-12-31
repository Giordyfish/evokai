import { blankAmount, blankRow, moveRow, overlap, ruleProblems, rulesOf, toRow, toRule } from '../src/askRules'

describe('ask rules in the console', () => {
  it('turn rows into the rules the service stores, leaving empty fields out', () => {
    const row = { ...blankRow(), action: ' crm_get ', argument: 'url', part: 'host' as const, resource: '*.internal', labelIt: 'Interni', tags: 'team:ops, , sales' }
    expect(toRule(row)).toEqual({ action: 'crm_get', effect: 'ask', argument: 'url', part: 'host', resource: '*.internal', label: { it: 'Interni' }, tags: ['team:ops', 'sales'] })
    expect(toRule({ ...blankRow(), action: 'x', effect: 'default' })).toEqual({ action: 'x', effect: 'default' })
    expect(rulesOf([blankRow(), { ...blankRow(), action: 'y' }])).toEqual([{ action: 'y', effect: 'ask' }])
  })

  it('read stored rules back unchanged', () => {
    const rule = { id: 'vip', action: 'crm_*', argument: 'code', resource: 'VIP-*', effect: 'ask' as const, label: { en: 'Key accounts', it: 'Clienti chiave' }, tags: ['team:ops'] }
    expect(toRule(toRow(rule))).toEqual(rule)
  })

  it('flag what the service refuses: lifting a write or another level, a value without its argument', () => {
    const rows = [
      { ...blankRow(), action: 'crm_*', effect: 'default' as const },
      { ...blankRow(), action: 'order_*' },
      { ...blankRow(), action: 'order_refund', effect: 'default' as const },
      { ...blankRow(), action: 'order_?et', effect: 'default' as const },
      { ...blankRow(), action: 'crm_get', resource: 'VIP-*' },
    ]
    expect(ruleProblems(rows, new Set(['order_refund']))).toEqual([
      { n: 1, kind: 'orphan', tool: 'crm_*' },
      { n: 3, kind: 'lifts', tool: 'order_refund' },
      { n: 5, kind: 'argument', tool: 'crm_get' },
    ])
    expect([overlap('crm_*', '*_get'), overlap('order_?et', 'crm_*'), overlap('a?c', '*b*')]).toEqual([true, false, true])
  })

  it('carry an amount as text, with only what was filled in', () => {
    const amount = { ...blankAmount(), value: ' 1500.50 ' }
    const row = { ...blankRow(), action: 'pay', effect: 'refuse' as const, amount }
    expect(toRule(row)).toEqual({ action: 'pay', effect: 'refuse', amount: { argument: 'amount', op: '>', value: '1500.50' } })
    const full = { argument: 'lines.amount', op: 'between' as const, value: '10', to: '20', currency: 'EUR', currency_argument: 'currency' }
    expect(toRule(toRow({ action: 'pay', effect: 'ask', amount: full }))).toEqual({ action: 'pay', effect: 'ask', amount: full })
    const total = { argument: 'amount', op: '>=' as const, value: '10', per: 'week' as const }
    expect(toRule(toRow({ action: 'pay', effect: 'ask', amount: total }))).toEqual({ action: 'pay', effect: 'ask', amount: total })
  })

  it('send a call to a manager with who approves and how long it waits', () => {
    expect(toRule({ ...blankRow(), action: 'pay', effect: 'manager' })).toEqual({ action: 'pay', effect: 'manager' })
    const rule = { action: 'pay', effect: 'manager' as const, approvers: { roles: ['owner' as const], groups: ['finance', 'heads'] }, wait_hours: 48 }
    expect(toRule(toRow(rule))).toEqual(rule)
    // Left behind by a change of effect: not sent, the service would refuse them.
    expect(toRule({ ...toRow(rule), effect: 'ask' })).toEqual({ action: 'pay', effect: 'ask' })
    const problem = (waitHours: string) => ruleProblems([{ ...blankRow(), action: 'pay', effect: 'manager', waitHours }], new Set()).map((x) => x.kind)
    expect([problem(''), problem('720'), problem('0'), problem('721'), problem('1.5')]).toEqual([[], [], ['wait'], ['wait'], ['wait']])
  })

  it('flag an amount the service would not read one way only', () => {
    const problem = (patch: object, effect: 'ask' | 'default' = 'ask') =>
      ruleProblems([{ ...blankRow(), action: 'pay' }, { ...blankRow(), action: 'pay', effect, amount: { ...blankAmount(), value: '10', ...patch } }], new Set()).map((x) => x.kind)
    expect(problem({})).toEqual([])
    expect(problem({ value: '1.500,00' })).toEqual(['amount.value'])
    expect(problem({ value: '' })).toEqual(['amount.value'])
    expect(problem({ argument: ' ' })).toEqual(['amount.argument'])
    expect(problem({ op: 'between', to: '9' })).toEqual(['amount.to'])
    expect(problem({ currency: 'euro' })).toEqual(['amount.currency'])
    expect(problem({ currencyArgument: 'currency' })).toEqual(['amount.currency'])
    expect(problem({ op: '<', per: 'day' })).toEqual(['amount.total'])
    expect(problem({ per: 'day' }, 'default')).toEqual(['amount.total'])
  })

  it('keep their order, which decides what an exception cancels', () => {
    const rows = ['a', 'b', 'c'].map((action) => ({ ...blankRow(), action }))
    expect(moveRow(rows, 2, -1).map((r) => r.action)).toEqual(['a', 'c', 'b'])
    expect(moveRow(rows, 0, -1)).toBe(rows)
  })
})
