/**
 * Ask rules in the console: rows as the editor holds them, the rules as the service stores them, and the checks the
 * service makes again on save (see evokai.guard.ask). A rule only tightens.
 */
import type { AskRule } from '@client/core/types'

export type Effect = NonNullable<AskRule['effect']>
export type AmountOp = '>' | '>=' | '<' | '<=' | 'between'
export type AmountPer = 'call' | 'day' | 'week' | 'month'
export const OPS: readonly AmountOp[] = ['>', '>=', '<', '<=', 'between']
export const PERS: readonly AmountPer[] = ['call', 'day', 'week', 'month']

/** An amount limit as the editor holds it. */
export interface AmountRow {
  argument: string
  op: AmountOp
  value: string
  to: string
  currency: string
  currencyArgument: string
  per: AmountPer
}

export const blankAmount = (): AmountRow => ({ argument: 'amount', op: '>', value: '', to: '', currency: '', currencyArgument: '', per: 'call' })

/** One rule as the editor holds it: every field a string, tags comma separated. */
export interface RuleRow {
  id: string
  action: string
  argument: string
  part: 'value' | 'host'
  resource: string
  /** An exact comparison on a number of the call; null: none. */
  amount: AmountRow | null
  effect: Effect
  /** With the effect `manager`: who approves, and for how long the request waits (empty: 7 days). */
  role: 'operator' | 'owner'
  groups: string
  waitHours: string
  labelEn: string
  labelIt: string
  tags: string
}

export const blankRow = (): RuleRow => ({
  id: '',
  action: '',
  argument: '',
  part: 'value',
  resource: '*',
  amount: null,
  effect: 'ask',
  role: 'operator',
  groups: '',
  waitHours: '',
  labelEn: '',
  labelIt: '',
  tags: '',
})

/** A stored rule as an editor row. */
export function toRow(r: AskRule): RuleRow {
  return {
    id: r.id ?? '',
    action: r.action,
    argument: r.argument ?? '',
    part: r.part === 'host' ? 'host' : 'value',
    resource: r.resource ?? '*',
    amount: r.amount
      ? {
          argument: r.amount.argument,
          op: r.amount.op ?? '>',
          value: r.amount.value,
          to: r.amount.to ?? '',
          currency: r.amount.currency ?? '',
          currencyArgument: r.amount.currency_argument ?? '',
          per: r.amount.per ?? 'call',
        }
      : null,
    effect: r.effect ?? 'ask',
    // The role or a higher one: a rule that names both is the lower one's.
    role: r.approvers?.roles?.includes('operator') === false ? 'owner' : 'operator',
    groups: (r.approvers?.groups ?? []).join(', '),
    waitHours: r.wait_hours ? String(r.wait_hours) : '',
    labelEn: r.label?.en ?? '',
    labelIt: r.label?.it ?? '',
    tags: (r.tags ?? []).join(', '),
  }
}

function toAmount(a: AmountRow): NonNullable<AskRule['amount']> {
  const out: NonNullable<AskRule['amount']> = { argument: a.argument.trim(), op: a.op, value: a.value.trim() }
  if (a.op === 'between') out.to = a.to.trim()
  if (a.currency.trim()) {
    out.currency = a.currency.trim().toUpperCase()
    if (a.currencyArgument.trim()) out.currency_argument = a.currencyArgument.trim()
  }
  if (a.per !== 'call') out.per = a.per
  return out
}

/** Whether a text is an amount the service reads one way only: plain digits, a dot for the decimals. */
export const plainAmount = (text: string): boolean => /^\d+(\.\d+)?$/.test(text.trim())

export type AmountProblem = 'argument' | 'value' | 'to' | 'currency' | 'total'

/** What is wrong with an amount limit, as the service would say; null when it can be saved. */
export function amountProblem(a: AmountRow, effect: Effect): AmountProblem | null {
  if (!a.argument.trim()) return 'argument'
  if (!plainAmount(a.value)) return 'value'
  if (a.op === 'between' && (!plainAmount(a.to) || Number(a.to) < Number(a.value))) return 'to'
  if (a.currency.trim() ? !/^[A-Za-z]{3}$/.test(a.currency.trim()) : !!a.currencyArgument.trim()) return 'currency'
  if (a.per !== 'call' && (!['>', '>='].includes(a.op) || effect === 'default')) return 'total'
  return null
}

const listed = (text: string): string[] =>
  text
    .split(',')
    .map((x) => x.trim())
    .filter(Boolean)

/** An editor row as the rule the service stores (empty fields left out). */
export function toRule(row: RuleRow): AskRule {
  const label: Record<string, string> = {}
  if (row.labelEn.trim()) label.en = row.labelEn.trim()
  if (row.labelIt.trim()) label.it = row.labelIt.trim()
  const tags = listed(row.tags)
  const argument = row.argument.trim()
  const out: AskRule = { action: row.action.trim(), effect: row.effect }
  if (row.id.trim()) out.id = row.id.trim()
  if (argument) {
    out.argument = argument
    if (row.part === 'host') out.part = 'host'
  }
  const resource = row.resource.trim() || '*'
  if (argument && resource !== '*') out.resource = resource
  if (row.amount) out.amount = toAmount(row.amount)
  if (row.effect === 'manager') {
    const groups = listed(row.groups)
    if (row.role === 'owner' || groups.length) out.approvers = { roles: [row.role], groups }
    if (row.waitHours.trim()) out.wait_hours = Number(row.waitHours.trim())
  }
  if (Object.keys(label).length) out.label = label
  if (tags.length) out.tags = tags
  return out
}

/** The rows that can be saved (a rule needs its tool). */
export const rulesOf = (rows: RuleRow[]): AskRule[] => rows.filter((r) => r.action.trim()).map(toRule)

/** Whether two whole-value patterns (`*`, `?`) can match the same name (as evokai.guard.ask.overlap). */
export function overlap(a: string, b: string): boolean {
  const memo = new Map<string, boolean>()
  const ov = (i: number, j: number): boolean => {
    const k = `${i},${j}`
    const known = memo.get(k)
    if (known !== undefined) return known
    let r: boolean
    if (i === a.length && j === b.length) r = true
    else if (a[i] === '*') r = ov(i + 1, j) || (j < b.length && ov(i, j + 1))
    else if (b[j] === '*') r = ov(i, j + 1) || (i < a.length && ov(i + 1, j))
    else r = i < a.length && j < b.length && (a[i] === b[j] || a[i] === '?' || b[j] === '?') && ov(i + 1, j + 1)
    memo.set(k, r)
    return r
  }
  return ov(0, 0)
}

/** Hours a request may wait: empty (the default), or a whole number up to 30 days. */
export const validWait = (text: string): boolean => !text.trim() || (/^\d{1,3}$/.test(text.trim()) && Number(text) >= 1 && Number(text) <= 720)

export type RuleProblem = { n: number; kind: 'lifts' | 'orphan' | 'argument' | 'wait' | `amount.${AmountProblem}`; tool: string }

/**
 * What the service would refuse: a `default` rule that names a tool that changes data exactly (its confirmation can
 * never be removed), a `default` rule with no `ask` above it in the same list that could match the same tools (it
 * could only lift another level's ask, which a rule never does), a value pattern without its argument, and an amount
 * that is not complete.
 *
 * Returns problems as `{ n, kind, tool }`, `n` counted from 1.
 */
export function ruleProblems(rows: RuleRow[], mutating: ReadonlySet<string>): RuleProblem[] {
  const out: RuleProblem[] = []
  rows.forEach((r, i) => {
    const action = r.action.trim()
    if (!action) return
    if (r.effect === 'default') {
      if (!/[*?]/.test(action) && mutating.has(action)) out.push({ n: i + 1, kind: 'lifts', tool: action })
      else if (!rows.slice(0, i).some((x) => x.effect !== 'default' && x.action.trim() && overlap(x.action.trim(), action)))
        out.push({ n: i + 1, kind: 'orphan', tool: action })
    }
    if (!r.argument.trim() && r.resource.trim() && r.resource.trim() !== '*') out.push({ n: i + 1, kind: 'argument', tool: action })
    if (r.effect === 'manager' && !validWait(r.waitHours)) out.push({ n: i + 1, kind: 'wait', tool: action })
    const amount = r.amount && amountProblem(r.amount, r.effect)
    if (amount) out.push({ n: i + 1, kind: `amount.${amount}`, tool: action })
  })
  return out
}

/** Move a row up (-1) or down (+1); the order matters (an exception cancels the rules above it). */
export function moveRow(rows: RuleRow[], i: number, d: -1 | 1): RuleRow[] {
  const j = i + d
  if (j < 0 || j >= rows.length) return rows
  const next = [...rows]
  ;[next[i], next[j]] = [next[j]!, next[i]!]
  return next
}
