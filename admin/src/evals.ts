/**
 * Evals as the console edits and reads them: a case's turns as the editor holds them and the body it saves (one input,
 * or a conversation of several turns), a graded rubric's score, and the reasoning effort comparison's rows. Shares
 * only: the console never shows an amount.
 */
import type { EffortComparisonRow, EvalCase, EvalCaseBody, EvalCheck, EvalSummary, ReasoningEffort, SkippedEffort } from '@client/core/types'

import { num, t } from './i18n'

/** The most turns of a case (the service refuses more). */
export const MAX_TURNS = 10
/** Every reasoning effort, from the least reasoning to the most. */
export const EFFORTS: ReasoningEffort[] = ['none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max']
/** The top score of a graded rubric. */
export const TOP_SCORE = 2

/** One turn as the editor holds it. */
export interface TurnDraft {
  input: string
  path: string
  pageText: string
  checks: EvalCheck[]
}

const blankTurn = (checks: EvalCheck[] = []): TurnDraft => ({ input: '', path: '', pageText: '', checks })

/** The turns of a case for the editor: its turns, or its one input as the only turn (a new case: one empty turn). */
export function draftTurns(c: EvalCase | null): TurnDraft[] {
  if (!c) return [blankTurn([{ type: 'contains', value: '' }])]
  if (c.turns?.length)
    return c.turns.map((x) => ({ input: x.input, path: x.page?.path ?? '', pageText: x.page?.text ?? '', checks: x.checks ?? [] }))
  return [{ input: c.input, path: c.page?.path ?? '', pageText: c.page?.text ?? '', checks: c.checks }]
}

/** A new empty turn (a follow-up question). */
export const newTurn = (): TurnDraft => blankTurn()

const pageOf = (d: TurnDraft) => (d.path || d.pageText ? { path: d.path || null, title: null, text: d.pageText || null } : null)

/** What the editor saves: one input with its page and checks, or `turns` when it holds more than one. */
export function caseBody(turns: TurnDraft[], enabled: boolean, description: string): EvalCaseBody {
  if (turns.length > 1)
    return { turns: turns.map((d) => ({ input: d.input, page: pageOf(d), checks: d.checks })), enabled, description }
  const [d] = turns
  return { input: d?.input ?? '', page: d ? pageOf(d) : null, checks: d?.checks ?? [], enabled, description }
}

/** Schema texts being typed (keyed `turn:check`) once a turn is removed: its own go, the later ones move up. */
export function dropTurn(texts: Record<string, string>, removed: number): Record<string, string> {
  const out: Record<string, string> = {}
  for (const [key, text] of Object.entries(texts)) {
    const [turn, check] = key.split(':').map(Number) as [number, number]
    if (turn === removed) continue
    out[`${turn > removed ? turn - 1 : turn}:${check}`] = text
  }
  return out
}

/** Whether every turn has its message. */
export const turnsReady = (turns: TurnDraft[]): boolean => turns.length > 0 && turns.every((d) => d.input.trim() !== '')

/** A rubric made graded (0 to 2, passing at 2) or pass/fail again. */
export function withScale(c: Extract<EvalCheck, { type: 'rubric' }>, graded: boolean): EvalCheck {
  return graded ? { type: 'rubric', rubric: c.rubric, scale: '0-2', pass_at: c.pass_at ?? null } : { type: 'rubric', rubric: c.rubric }
}

/** A score out of the top one: `1.5/2`, or a dash. */
export const scoreText = (v: number | null | undefined): string =>
  v == null ? '-' : `${num(Math.round(v * 100) / 100, { maximumFractionDigits: 2 })}/${TOP_SCORE}`

/** A run's mean score of its graded rubrics (a dash without one). */
export const meanScoreText = (s: Pick<EvalSummary, 'meanScore'> | undefined): string => scoreText(s?.meanScore)

/** A case's turn count for the list: `3 turns`, empty for a case of one input. */
export const turnsLabel = (c: EvalCase): string => (c.turns && c.turns.length > 1 ? t('evals.turnCount', { n: num(c.turns.length) }) : '')

/** An effort's name: the setting value, kept in English (a term of art). */
export const effortName = (e: ReasoningEffort): string => e

/** Why an effort cannot run, in words. */
export const skippedText = (s: SkippedEffort): string => t(`evals.eff.skip.${s.reason}`)

/** The efforts left out of a comparison, one line per reason: `max: the model does not take this effort`. */
export function skippedLines(skipped: SkippedEffort[]): string[] {
  const by = new Map<SkippedEffort['reason'], ReasoningEffort[]>()
  for (const s of skipped) by.set(s.reason, [...(by.get(s.reason) ?? []), s.effort])
  return [...by.entries()].map(([reason, efforts]) => `${efforts.map(effortName).join(', ')}: ${skippedText({ effort: efforts[0]!, reason })}`)
}

/** The rows of an effort comparison in effort order (the least reasoning first). */
export function effortRows(rows: EffortComparisonRow[]): EffortComparisonRow[] {
  return [...rows].sort((a, b) => EFFORTS.indexOf(a.effort) - EFFORTS.indexOf(b.effort))
}

/** The efforts picked to run, in effort order, among those the model takes. */
export function pickedEfforts(available: ReasoningEffort[], picked: ReadonlySet<ReasoningEffort>): ReasoningEffort[] {
  return EFFORTS.filter((e) => available.includes(e) && picked.has(e))
}

/** A free name for a case made from a question: its first words, lower case, and a number when it is taken. */
export function caseName(question: string, taken: string[]): string {
  const words = question
    .normalize('NFD')
    .replace(/[^\p{L}\p{N}\s]/gu, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
  const base = words.slice(0, 48).replace(/-[^-]*$/, (cut) => (words.length > 48 ? '' : cut)) || 'case'
  let name = base
  for (let n = 2; taken.includes(name); n++) name = `${base}-${n}`
  return name
}
