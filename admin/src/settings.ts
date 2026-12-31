/**
 * Settings that go down from the system to the applications and from an application to its agents. The service keeps
 * the registry (which settings exist, their kind, their limits, what a lock means) and says for each one what every
 * level gives; this module turns that into rows, keeps the draft of a page and writes the body of a save. No setting
 * is described here: a new one in the registry gets its row by itself, its words are `set.<id>` in src/i18n.
 */
import { modelName } from './format'
import { has, num, t, type TextKey } from './i18n'
import { settingsEn } from './i18n/settings.en'
import type { Tab } from './state'
import { differs } from './unsaved'

export type Level = 'system' | 'application'
export type Source = 'default' | 'deployment' | Level | 'agent'
export type Kind = 'bool' | 'int' | 'number' | 'enum' | 'text' | 'list' | 'map'
/** What a lock allows below it: nothing, or only less than what it fixes. A setting may have no lock at all. */
export type LockKind = 'fixed' | 'lower' | 'none'

export interface Item {
  id: string
  group: string
  scope: 'agent' | 'application'
  kind: Kind
  options?: string[]
  min?: number
  max?: number
  unit?: string
  /** The JSON Schema of a value with parts (a capability's settings). */
  schema?: unknown
  merge?: 'replace' | 'merge' | 'add'
  lock: LockKind
  default: unknown
  system?: unknown
  application?: unknown
  /** What applies at this level without its own choice. */
  inherited?: unknown
  effective: unknown
  source: Source
  lockedBy?: Level | null
  /** Other fields of this level that decide the same thing and do not count, because of a lock. */
  held?: string[]
}

export interface SettingsView {
  version: number
  items: Item[]
  /** The locks this level puts on the lower ones. */
  locked: string[]
  /** The application's agents, with what a lock holds of each (an application's view). */
  agents?: { name: string; items: Record<string, { held?: string[] }> }[]
  /** The models to choose from (the system's view). */
  models?: string[]
}

/** What a page changed and did not save: a value per setting (null goes back to inheriting) and the locks. */
export interface Draft {
  values: Record<string, unknown>
  locked: string[] | null
}
export const NO_DRAFT: Draft = { values: {}, locked: null }

export interface Change {
  scope: 'application' | 'agent'
  /** The application's slug: its own, or that of the agent. */
  application: string
  name: string
  id: string
  before: unknown
  after: unknown
}

export interface SaveBody {
  values: Record<string, unknown>
  /** Every lock of the level; left out, they stay. */
  locked?: string[]
  note?: string | null
}

/** What a preview may also look at: the whole new security or data protection part. */
export interface PreviewBody extends SaveBody {
  security?: unknown
  data_protection?: unknown
}

export interface SettingsApi {
  get(): Promise<SettingsView>
  put(body: SaveBody): Promise<SettingsView>
  preview(body: PreviewBody): Promise<{ changes: Change[] }>
}

const unset = (v: unknown): v is null | undefined => v === null || v === undefined
export const equal = (a: unknown, b: unknown): boolean => !differs(a ?? null, b ?? null)

// ── one row ──────────────────────────────────────────────────────────────────────────────────────────────────────

export interface Row {
  item: Item
  /** What applies, with the draft. */
  value: unknown
  source: Source
  /** This level chose it. */
  own: boolean
  /** What applies without the choice made here, and who gives it. */
  inherited: unknown
  from: Source
  /** A lock of a level above. */
  heldBy: Level | null
  /** This level's choice is looser than the lock above allows, so it does not apply. */
  ignored: boolean
  /** This level's lock on the lower ones. */
  locked: boolean
  /** Changed and not saved. */
  changed: boolean
}

/** Whether `v` asks for more than `limit` allows: a higher number, on instead of off, an entry that is not in the list,
 * a choice further along the options (the registry lists them from the most restrictive). */
export function looser(item: Pick<Item, 'options'>, v: unknown, limit: unknown): boolean {
  if (typeof v === 'string' && typeof limit === 'string' && item.options) return item.options.indexOf(v) > item.options.indexOf(limit)
  if (typeof v === 'number') return typeof limit === 'number' && v > limit
  if (typeof v === 'boolean') return v && limit === false
  if (Array.isArray(v)) return Array.isArray(limit) && v.some((x) => !limit.some((y) => equal(x, y)))
  return false
}

const above = (item: Item, level: Level): { value: unknown; from: Source } => {
  const start = item.source === 'deployment' ? 'deployment' : 'default'
  const value = item.inherited !== undefined ? item.inherited : level === 'application' && !unset(item.system) ? item.system : item.default
  return { value, from: level === 'application' && !unset(item.system) ? 'system' : start }
}

const lockAbove = (item: Item, level: Level): Level | null => (level === 'application' && item.lockedBy === 'system' ? 'system' : null)

export function rowOf(item: Item, view: SettingsView, level: Level, draft: Draft): Row {
  const up = above(item, level)
  const saved = item[level]
  const own = item.id in draft.values ? draft.values[item.id] : saved
  const heldBy = lockAbove(item, level)
  const ignored = !unset(own) && !!heldBy && (item.lock === 'lower' ? looser(item, own, up.value) : !equal(own, up.value))
  const applies = !unset(own) && !ignored
  const locked = (draft.locked ?? view.locked).includes(item.id)
  return {
    item,
    value: applies ? own : up.value,
    source: applies ? level : up.from,
    own: !unset(own),
    inherited: up.value,
    from: up.from,
    heldBy,
    ignored,
    locked,
    changed: item.id in draft.values || locked !== view.locked.includes(item.id),
  }
}

// ── the draft ────────────────────────────────────────────────────────────────────────────────────────────────────

/** The draft with a value chosen here, or null to go back to what the level above gives. */
export function choose(draft: Draft, item: Item, level: Level, value: unknown): Draft {
  const values = { ...draft.values }
  if (equal(value, item[level])) delete values[item.id]
  else values[item.id] = value ?? null
  return { ...draft, values }
}

export function lock(draft: Draft, view: SettingsView, id: string, on: boolean): Draft {
  const saved = view.locked
  const now = (draft.locked ?? saved).filter((x) => x !== id)
  const next = on ? [...now, id] : now
  return { ...draft, locked: equal([...next].sort(), [...saved].sort()) ? null : next }
}

export const dirty = (d: Draft): boolean => d.locked !== null || Object.keys(d.values).length > 0

export const bodyOf = (d: Draft): SaveBody => ({ values: d.values, ...(d.locked ? { locked: d.locked } : {}) })

// ── finding a setting ────────────────────────────────────────────────────────────────────────────────────────────

/** `capabilities.code_mode` is the capability code_mode; `grants.model:x` the permission model:x. */
export const capabilityOf = (id: string): string | null => (id.startsWith('capabilities.') ? id.slice('capabilities.'.length) : null)

const POLICY = /^(security|data_protection)\./

/** The setting's name in words. A setting without a name yet (a newer service) reads as its id. */
export function nameOf(id: string): string {
  const key = `set.${id}`
  if (has(key)) return t(key)
  // The security policy and the profile, in a preview: a control, or the closest part that has a name.
  if (POLICY.test(id)) {
    const control = `ctl.${id.replace(POLICY, '')}`
    if (has(control)) return t(control)
    const parent = id.slice(0, id.lastIndexOf('.'))
    if (parent.includes('.')) return nameOf(parent)
  }
  const cap = capabilityOf(id)
  const said = cap ? `safe.${cap}` : ''
  if (has(said)) return t(said)
  const words = (cap ?? id.split('.').pop() ?? id).replace(/^.*:/, '').replace(/_/g, ' ')
  return words.charAt(0).toUpperCase() + words.slice(1)
}
export function helpOf(id: string): string {
  const key = `set.${id}.help`
  if (has(key)) return t(key)
  const cap = capabilityOf(id)
  for (const k of [`safex.${cap}`, `cap.${cap}`]) if (cap && has(k)) return t(k)
  return ''
}

const plain = (s: string): string =>
  s
    .toLowerCase()
    .normalize('NFD')
    .replace(/[̀-ͯ]/g, '')

/** Whether a setting answers a search: every word is in its name, its help or its id. */
export function matches(id: string, query: string): boolean {
  const text = plain(`${nameOf(id)} ${helpOf(id)} ${id} ${id.replace(/[._]/g, ' ')}`)
  return plain(query).split(/\s+/).filter(Boolean).every((w) => text.includes(w))
}

/** The groups in the order people meet them; a group of a newer service goes last. */
export const GROUPS = [
  'model', 'answers', 'files', 'knowledge', 'voice', 'capabilities',
  'region', 'retention', 'quality', 'costs', 'speech', 'grants',
] as const
export const groupName = (id: string): string => (has(`setg.${id}`) ? t(`setg.${id}` as TextKey) : id.charAt(0).toUpperCase() + id.slice(1))
export const groupHelp = (id: string): string => (has(`setg.${id}.help`) ? t(`setg.${id}.help` as TextKey) : '')

export function grouped<T>(rows: T[], groupOf: (r: T) => string): Array<[string, T[]]> {
  const by = new Map<string, T[]>()
  for (const r of rows) by.set(groupOf(r), [...(by.get(groupOf(r)) ?? []), r])
  const at = (g: string) => ((GROUPS as readonly string[]).indexOf(g) + 1 || GROUPS.length + 1)
  return [...by].sort(([a], [b]) => at(a) - at(b))
}

/** The settings most people look for; the others of a group are one click away. */
const FIRST = new Set([
  'model', 'fallbacks', 'max_output_tokens', 'max_tool_calls_per_turn', 'show_reasoning', 'show_tool_args',
  'client_tools.chart', 'client_tools.ask', 'client_tools.memory', 'client_tools.navigate.enabled', 'client_tools.components.enabled',
  'attachments.enabled', 'attachments.max_file_mb', 'code.enabled', 'code.files.enabled', 'knowledge.auto', 'knowledge.top_k',
  'memory.episodes', 'voice.prompt_rule', 'voice.voice_id', 'locale', 'timezone', 'currency', 'conversation_ttl_days', 'audit_ttl_days',
  'memory_mode', 'memory_ttl_days', 'tracing_content', 'redteam_gate', 'eval_on_save', 'cost_alert_thresholds', 'caps', 'speech_redaction',
])
/** A group this long, none of it common (the capabilities), starts folded. */
const MANY = 12
/** What a group shows at once and what is behind «more»: never the only settings of a group, never one changed here. */
export function split<T>(rows: T[], idOf: (r: T) => string, keep: (r: T) => boolean): [T[], T[]] {
  const main = rows.filter((r) => FIRST.has(idOf(r)) || keep(r))
  const hidden = rows.length - main.length
  if (hidden < 2 || (!main.length && rows.length <= MANY)) return [rows, []]
  return [main, rows.filter((r) => !main.includes(r))]
}

/** The settings of the application itself, not of its agents. */
export const APPLICATION_SETTINGS: ReadonlySet<string> = new Set([
  'locale', 'timezone', 'currency', 'exchange_rate', 'conversation_ttl_days', 'audit_ttl_days', 'security_event_ttl_days', 'memory_mode',
  'memory_ttl_days', 'tracing_content', 'redteam_gate', 'redteam_min_score', 'redteam_on_save', 'eval_on_save', 'unanswered_questions', 'improvements', 'promote_min_pass_rate', 'cost_alert_thresholds', 'caps',
  'speech_redaction', 'stt_filter',
])
/** The ids of the settings with a name (the capabilities and permissions are found on their pages). */
export const SETTING_IDS: readonly string[] = Object.keys(settingsEn)
  .filter((k) => k.startsWith('set.') && !/^set\.(security|data_protection)\./.test(k) && !k.endsWith('.help'))
  .map((k) => k.slice('set.'.length))
/** The page of the application that edits a setting, where there is one. */
export const PAGE_OF: Readonly<Record<string, Tab>> = {
  currency: 'limits',
  exchange_rate: 'limits',
  caps: 'limits',
  conversation_ttl_days: 'limits',
  cost_alert_thresholds: 'limits',
  eval_on_save: 'limits',
  unanswered_questions: 'limits',
  improvements: 'limits',
  promote_min_pass_rate: 'limits',
  memory_mode: 'privacy',
  memory_ttl_days: 'privacy',
  security_event_ttl_days: 'privacy',
  redteam_gate: 'security',
  redteam_min_score: 'security',
  redteam_on_save: 'security',
}

// ── in words ─────────────────────────────────────────────────────────────────────────────────────────────────────

/** Where a value comes from, read from the level the person is looking at. */
export const sourceText = (source: Source, here: Level | 'agent'): string => (source === here ? t('inh.src.here') : t(`inh.src.${source}`))

/** A source inside a sentence: «from the system», «Evokai's default». */
export const inWords = (s: string): string => (s.startsWith('Evokai') ? s : s.charAt(0).toLowerCase() + s.slice(1))

/** An option of a choice, in words when it has them. */
export const optionText = (id: string, option: string): string => (has(`seto.${id}.${option}`) ? t(`seto.${id}.${option}` as TextKey) : has(`seto.${option}`) ? t(`seto.${option}` as TextKey) : option)

export const unitText = (unit: string | undefined): string => (unit ? (has(`setu.${unit}`) ? t(`setu.${unit}` as TextKey) : unit) : '')

const LONG = 80
const short = (s: string): string => (s.length > LONG ? `${s.slice(0, LONG - 1).trimEnd()}…` : s)

/** A value as a person reads it, on one line. */
export function valueText(item: Pick<Item, 'id' | 'kind' | 'unit'> | undefined, v: unknown): string {
  if (unset(v) || v === '') return t('inh.v.none')
  if (typeof v === 'boolean') return t(v ? 'inh.v.on' : 'inh.v.off')
  if (typeof v === 'number') return [num(v), unitText(item?.unit)].filter(Boolean).join(' ')
  if (typeof v === 'string') return item?.id === 'model' ? modelName(v) : short(item ? optionText(item.id, v) : v)
  const isModel = item?.id === 'model' || item?.id === 'fallbacks'
  if (Array.isArray(v)) return v.length ? short(v.map((x) => (typeof x === 'object' ? JSON.stringify(x) : isModel ? modelName(String(x)) : optionText(item?.id ?? '', String(x)))).join(', ')) : t('inh.v.empty')
  const o = v as Record<string, unknown>
  if (item?.id === 'caps') {
    const rows = (['application', 'subject'] as const).flatMap((who) =>
      ((o[who] ?? []) as Array<{ period: string; amount: number }>).map((c) => `${t(who === 'application' ? 'limits.capApp' : 'limits.capUser')}, ${t(`limits.period.${c.period}` as TextKey)}: ${num(c.amount)}`),
    )
    return rows.length ? rows.join('; ') : t('inh.v.empty')
  }
  if (typeof o.enabled === 'boolean') {
    const n = Object.keys((o.config as Record<string, unknown> | undefined) ?? {}).length
    return o.enabled && n ? t('inh.v.onWith', { n }) : t(o.enabled ? 'inh.v.on' : 'inh.v.off')
  }
  const parts = Object.entries(o).filter(([, x]) => !unset(x))
  return parts.length ? short(parts.map(([k, x]) => `${k.replace(/_/g, ' ')}: ${typeof x === 'object' ? JSON.stringify(x) : String(x)}`).join(', ')) : t('inh.v.empty')
}

/** The changes of a preview, thing by thing: applications first, then agents, each once. */
export interface Changed extends Pick<Change, 'scope' | 'application' | 'name'> {
  changes: Change[]
}
export function byThing(changes: Change[]): Changed[] {
  const out: Changed[] = []
  for (const c of changes) {
    const found = out.find((x) => x.scope === c.scope && x.name === c.name && x.application === c.application)
    if (found) found.changes.push(c)
    else out.push({ scope: c.scope, application: c.application, name: c.name, changes: [c] })
  }
  return out.sort((a, b) => (a.scope === b.scope ? a.name.localeCompare(b.name) : a.scope === 'application' ? -1 : 1))
}
