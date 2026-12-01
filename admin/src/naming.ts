/**
 * Names and descriptions in the console (docs/naming.md): what each kind's name may be, what a rename asks the person
 * to know first, and how a description is shown in a list. Kept apart from the pages so tests read it without a
 * browser.
 */
import { t, type TextKey } from './i18n'

/** The kinds a person names in the console, as the service calls them. */
export type NamedKind =
  | 'agent'
  | 'mcp_server'
  | 'skill'
  | 'prompt'
  | 'knowledge_base'
  | 'workflow'
  | 'channel'
  | 'eval_case'
  | 'key'
  | 'application'
  | 'gateway'
  | 'policy_test'

/** Characters of a description (the service refuses more, with `description_too_long`). */
export const MAX_DESCRIPTION = 1000

interface Rule {
  re: RegExp | null
  max: number
  /** The rule as people read it: the key of its text. */
  hint: TextKey
}

const HANDLE: Rule = { re: /^[A-Za-z0-9_-]+$/, max: 80, hint: 'name.ruleHandle' }
const RULES: Record<NamedKind, Rule> = {
  agent: HANDLE,
  mcp_server: { re: /^[A-Za-z0-9][A-Za-z0-9_-]*$/, max: 80, hint: 'name.ruleHandle' },
  skill: { re: /^[A-Za-z0-9][A-Za-z0-9_.-]*$/, max: 80, hint: 'name.ruleDotted' },
  prompt: { re: /^[A-Za-z0-9][A-Za-z0-9_.-]*$/, max: 80, hint: 'name.ruleDotted' },
  knowledge_base: { re: /^[a-z0-9][a-z0-9_-]*$/, max: 80, hint: 'name.ruleLower' },
  workflow: { re: /^[a-z0-9][a-z0-9_-]*$/, max: 80, hint: 'name.ruleLower' },
  channel: HANDLE,
  eval_case: { re: null, max: 120, hint: 'name.ruleText' },
  key: { re: null, max: 120, hint: 'name.ruleText' },
  application: { re: null, max: 200, hint: 'name.ruleText' },
  gateway: { re: null, max: 120, hint: 'name.ruleText' },
  policy_test: { re: null, max: 120, hint: 'name.ruleText' },
}

/** What a kind's names may be, in the current language. */
export const nameRule = (kind: NamedKind): string => t(RULES[kind].hint, { max: RULES[kind].max })

/**
 * Why a new name cannot be saved, or null when it can.
 *
 * @param taken The names other resources of the kind have (compared as typed).
 */
export function nameProblem(kind: NamedKind, name: string, taken: readonly string[] = []): string | null {
  const v = name.trim()
  const rule = RULES[kind]
  if (!v) return t('name.empty')
  if (v.length > rule.max || /[\x00-\x1f\x7f]/.test(v) || (rule.re && !rule.re.test(v))) return nameRule(kind)
  if (taken.includes(v)) return t('name.taken')
  return null
}

/** Why a description cannot be saved, or null when it can. */
export const descriptionProblem = (text: string, max = MAX_DESCRIPTION): string | null =>
  text.trim().length > max ? t('name.descriptionTooLong', { max }) : null

/**
 * What a rename means for callers outside Evokai, or null when nothing outside uses the name. Shown before the
 * person confirms.
 */
export function callersWarning(kind: NamedKind): string | null {
  if (kind === 'agent') return t('name.warnAgent')
  if (kind === 'channel') return t('name.warnChannel')
  if (kind === 'workflow') return t('name.warnWorkflow')
  return null
}

/** A description cut for a list: its first line, at most `n` characters. */
export function short(text: string | null | undefined, n = 90): string {
  const first = (text ?? '').trim().split('\n')[0]!.trim()
  return first.length > n ? `${first.slice(0, n - 1).trimEnd()}…` : first
}

/** The lines of a rename's answer the person reads (what followed the new name). */
export const followed = (references: readonly string[]): string[] => references.filter((r) => r.trim())
