/**
 * The settings of the security policy as fields: the lists, limits and choices that used to be written as JSON. The
 * JSON stays the single value (`settingsOf`); a field reads and writes one path of it.
 */
import type { Item } from './settings'

type Json = Record<string, unknown>
type SecurityField = Pick<Item, 'id' | 'kind' | 'options' | 'min' | 'max' | 'unit'> & { path: [string, string] }

const field = (path: string, kind: Item['kind'], more: Partial<Item> = {}): SecurityField => ({ id: `security.${path}`, path: path.split('.') as [string, string], kind, ...more })

export const SECURITY_GROUPS = ['topics', 'links', 'tools', 'messages', 'users', 'attacks', 'personal'] as const
export type SecurityGroup = (typeof SECURITY_GROUPS)[number]

export const SECURITY_FIELDS: Record<SecurityGroup, SecurityField[]> = {
  topics: [field('scope.topics', 'list'), field('scope.deny', 'list'), field('scope.refusal', 'text')],
  links: [field('links.allow', 'list')],
  tools: [
    field('tools.commands', 'list'),
    field('tools.deny', 'list'),
    field('tools.allow', 'list'),
    field('tools.confirm', 'list'),
    field('tools.rate_per_minute', 'map'),
    field('tools.max_calls_per_turn', 'int', { min: 1, max: 100 }),
    field('tools.max_tokens_per_turn', 'int', { min: 100, unit: 'tokens' }),
    field('tools.loop_threshold', 'int', { min: 2, max: 20 }),
    field('tools.egress_allow', 'list'),
    field('tools.egress_tools', 'list'),
  ],
  messages: [
    field('input.max_chars', 'int', { min: 1, max: 1_000_000, unit: 'characters' }),
    field('input.max_run_chars', 'int', { min: 1, max: 5_000_000, unit: 'characters' }),
    field('untrusted.input', 'enum', { options: ['auto', 'trusted', 'untrusted'] }),
  ],
  users: [
    field('abuse.requests_per_minute', 'int', { min: 1 }),
    field('abuse.concurrent_turns', 'int', { min: 1 }),
    field('abuse.max_turns_per_conversation', 'int', { min: 1 }),
    field('abuse.runs_per_minute', 'int', { min: 1 }),
  ],
  attacks: [
    field('injection.threshold', 'int', { min: 1, max: 20 }),
    field('injection.classifier', 'enum', { options: ['none', 'default', 'bedrock_guardrails', 'prompt_guard', 'azure_prompt_shields', 'model_armor', 'mistral_moderation', 'custom'] }),
    field('injection.classifier_max_chars', 'int', { min: 0, max: 1_000_000, unit: 'characters' }),
    field('injection.classifier_on_error', 'enum', { options: ['open', 'closed'] }),
    field('moderation.classifier', 'enum', { options: ['none', 'azure_content_safety', 'openai_moderation', 'mistral_moderation', 'model_armor', 'llama_guard'] }),
    field('moderation.threshold', 'number', { min: 0.05, max: 1 }),
  ],
  personal: [
    field('pii.types', 'list', { options: ['codice_fiscale', 'partita_iva', 'iban', 'email', 'phone', 'card'] }),
    field('pii.allow', 'list'),
    field('pii.model_action', 'enum', { options: ['tokenize', 'mask'] }),
  ],
}

/** The value at a path of the settings (undefined when this level does not say). */
export function readSetting(settings: Json, [group, key]: [string, string]): unknown {
  const g = settings[group]
  return g && typeof g === 'object' ? ((g as Json)[key] ?? undefined) : undefined
}

/** The settings with one path changed; an empty value gives it back to the level above, and an empty group goes. */
export function writeSetting(settings: Json, [group, key]: [string, string], v: unknown): Json {
  const g = { ...((settings[group] as Json | undefined) ?? {}) }
  if (v === undefined || v === null) delete g[key]
  else g[key] = v
  const out = { ...settings }
  if (Object.keys(g).length) out[group] = g
  else delete out[group]
  return out
}

/** What a level starts from, setting by setting: the value and who gives it. */
export interface Above {
  settings: Json
  source: (path: string) => 'default' | 'system' | 'application'
}
/** The service's words for what the system and Evokai give an application (or the system itself). */
export interface AboveView {
  settings: Json
  sources: Record<string, 'system'>
}
export const aboveApplicationSettings = (above: AboveView | undefined): Above => ({ settings: above?.settings ?? {}, source: (path) => above?.sources[path] ?? 'default' })
/** What an agent starts from: the application's settings where it has its own, else what it inherits itself. */
export const aboveAgentSettings = (effective: Json, own: Json, above: AboveView | undefined): Above => ({
  settings: effective,
  source: (path) => (readSetting(own, path.split('.') as [string, string]) !== undefined ? 'application' : (above?.sources[path] ?? 'default')),
})

/** `{tool: calls}` as rows, `*` (every tool) first. */
export const rates = (v: unknown): Array<[string, number]> =>
  Object.entries(v && typeof v === 'object' ? (v as Record<string, number>) : {}).sort(([a], [b]) => (a === '*' ? -1 : b === '*' ? 1 : a.localeCompare(b)))
