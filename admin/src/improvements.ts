/** Pure helpers of the proposed changes to an agent: what one says, what to read about its test run. */
import type { EvalRun, Improvement, ImprovementChange } from '@client/core/types'

import { has, num, t, tn, type TextKey } from './i18n'

/** Why a proposal is empty or failed (a reason a newer service added reads as an error). */
export const reasonText = (r: string | null): string => t((r && has(`imp.why.${r}`) ? `imp.why.${r}` : 'imp.why.error') as TextKey)

/** What was left out, one line a reason, the most frequent first. */
export const droppedLines = (x: Pick<Improvement, 'dropped'>): string[] =>
  Object.entries(x.dropped)
    .sort(([, a], [, b]) => b - a)
    .map(([why, n]) => `${has(`imp.drop.${why}`) ? t(`imp.drop.${why}` as TextKey) : why} (${num(n)})`)

const params = (v: unknown): string => JSON.stringify(v ?? {}, null, 2)

/** A change as two texts to compare: before and after. */
export function sides(c: ImprovementChange): [string, string] {
  if (c.field === 'modules') {
    const [a, b] = [c.before, c.after] as Array<{ on: boolean; params: Record<string, unknown> }>
    const side = (x: typeof a) => `${t(x!.on ? 'inh.v.on' : 'inh.v.off')}\n${params(x!.params)}`
    return [side(a!), side(b!)]
  }
  if (c.field === 'preload_skills') return [t(c.before ? 'inh.v.on' : 'inh.v.off'), t(c.after ? 'inh.v.on' : 'inh.v.off')]
  return [String(c.before ?? ''), String(c.after ?? '')]
}

/** What the test cases say of the changes: better, worse, the same; null until a run has both sides. */
export function verdict(run: Pick<EvalRun, 'status' | 'comparison'> | null): { tone: 'ok' | 'bad' | undefined; text: string } | null {
  const d = run?.status === 'done' ? run.comparison?.passRateDelta : null
  if (d == null) return null
  if (!d) return { tone: undefined, text: t('imp.same') }
  const n = num(Math.abs(d), { maximumFractionDigits: 1 })
  return d > 0 ? { tone: 'ok', text: t('imp.better', { n }) } : { tone: 'bad', text: t('imp.worse', { n }) }
}

/** Whether the test cases ran to the end, each with something checked, on exactly the changes ticked now. */
export const triedOn = (x: Pick<Improvement, 'chosen'>, picked: ReadonlySet<number>, run: Pick<EvalRun, 'status' | 'version' | 'summary'> | null): boolean =>
  run?.status === 'done' && !run.summary[run.version]?.unjudged && x.chosen.length === picked.size && x.chosen.every((c) => picked.has(c))

export const changesCount = (n: number): string => tn('imp.changes', n)
