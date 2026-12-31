/** The rules of the security alerts as the console edits them (`evokai.guard.alerts`). */
import type { SecurityAlertRule } from '@client/core/types'

export interface AlertRow extends Omit<SecurityAlertRule, 'controls' | 'threshold' | 'window_minutes' | 'quiet_minutes'> {
  /** As typed: ids separated by commas. */
  controls: string
  threshold: string
  window: string
  quiet: string
}

export const toRow = (r: SecurityAlertRule): AlertRow => {
  const { threshold, window_minutes, quiet_minutes, controls, ...rest } = r
  return { ...rest, controls: controls.join(', '), threshold: String(threshold), window: String(window_minutes), quiet: String(quiet_minutes) }
}

/** A new rule, with an id no other rule has. */
export function blankRow(rows: readonly { id: string }[], name: string): AlertRow {
  let n = rows.length + 1
  while (rows.some((r) => r.id === `rule-${n}`)) n++
  return { id: `rule-${n}`, name, enabled: true, controls: '', severity: 'medium', stopped_only: false, threshold: '10', window: '10', quiet: '60' }
}

export const controlsOf = (text: string): string[] => [...new Set(text.split(/[\s,;]+/).filter(Boolean))]

/** The ids of a rule that are neither a control nor a group of them. */
export function unknownControls(text: string, ids: readonly string[]): string[] {
  const known = new Set([...ids, 'tools.rules', ...ids.filter((x) => x.includes('.')).map((x) => `${x.split('.')[0]}.`)])
  return controlsOf(text).filter((x) => !known.has(x))
}

const whole = (text: string, min: number, max: number): boolean => /^\d{1,5}$/.test(text.trim()) && Number(text) >= min && Number(text) <= max

export interface AlertProblems {
  name: boolean
  threshold: boolean
  window: boolean
  quiet: boolean
}

/** What the service would refuse. */
export const problemsOf = (r: AlertRow): AlertProblems => ({
  name: !r.name.trim() || r.name.trim().length > 80,
  threshold: !whole(r.threshold, 1, 10_000),
  window: !whole(r.window, 1, 1_440),
  quiet: !whole(r.quiet, 5, 10_080),
})

export const fine = (r: AlertRow): boolean => !Object.values(problemsOf(r)).some(Boolean)

export const ruleOf = (r: AlertRow): SecurityAlertRule => ({
  id: r.id,
  name: r.name.trim(),
  enabled: r.enabled,
  controls: controlsOf(r.controls),
  severity: r.severity,
  stopped_only: r.stopped_only,
  threshold: Number(r.threshold),
  window_minutes: Number(r.window),
  quiet_minutes: Number(r.quiet),
})
