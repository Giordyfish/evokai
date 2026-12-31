/** The security policy as the console edits it: modes chosen per control, the rest as JSON settings. */
import type { GatewaySupervisor, SecurityMode, SecurityPiiType, SecurityPolicy } from '@client/core/types'

export const MODES: readonly SecurityMode[] = ['off', 'monitor', 'enforce'] as const
/** No choice here: the scope above (or the defaults) decides. */
export const INHERIT = 'default'
export type Choice = SecurityMode | typeof INHERIT

/** The policy without the modes and the locks (the settings edited as JSON). */
export function settingsOf(policy: SecurityPolicy): Record<string, unknown> {
  const { mode: _m, modes: _ms, locked: _l, ...rest } = policy as Record<string, unknown>
  return rest
}

/** The policy to save: the chosen modes and locks plus the settings, empty parts left out. */
export function policyFrom(base: Choice, modes: Record<string, Choice>, settings: Record<string, unknown>, locked: readonly string[] = []): SecurityPolicy {
  const set = Object.fromEntries(Object.entries(modes).filter(([, v]) => v !== INHERIT)) as Record<string, SecurityMode>
  const out: Record<string, unknown> = { ...settings }
  if (base !== INHERIT) out.mode = base
  if (Object.keys(set).length) out.modes = set
  if (locked.length) out.locked = [...locked]
  return out as SecurityPolicy
}

/** What `injection.classifier` may say (`true` and `false` are still read as `default` and `none`). */
export const CLASSIFIER_CHOICES = ['none', 'default', 'bedrock_guardrails', 'prompt_guard', 'azure_prompt_shields', 'model_armor', 'mistral_moderation', 'custom'] as const
export type ClassifierChoice = (typeof CLASSIFIER_CHOICES)[number]
/** No classifier chosen at this scope: the one above (or the defaults, none) decides. Not `default`, which is a choice. */
export const UNSET = 'inherit'

/** What a text the classifier could not check counts as (`injection.classifier_on_error`): left to the rules, or an attack. */
export const ON_ERROR = ['open', 'closed'] as const
export type OnError = (typeof ON_ERROR)[number]

/** The classifier part of the settings JSON, or null when the JSON is not valid. */
export function classifierIn(
  json: string,
): { choice: ClassifierChoice | typeof UNSET; maxChars: number | null; onError: OnError | typeof UNSET } | null {
  let parsed: unknown
  try {
    parsed = json.trim() ? JSON.parse(json) : {}
  } catch {
    return null
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return null
  const inj = (parsed as { injection?: { classifier?: unknown; classifier_max_chars?: unknown; classifier_on_error?: unknown } }).injection ?? {}
  const raw = inj.classifier === true ? 'default' : inj.classifier === false ? 'none' : inj.classifier
  const choice = (CLASSIFIER_CHOICES as readonly unknown[]).includes(raw) ? (raw as ClassifierChoice) : UNSET
  const maxChars = typeof inj.classifier_max_chars === 'number' ? inj.classifier_max_chars : null
  const onError = (ON_ERROR as readonly unknown[]).includes(inj.classifier_on_error) ? (inj.classifier_on_error as OnError) : UNSET
  return { choice, maxChars, onError }
}

/** The settings JSON with the classifier choice (its per-turn characters, what a failure counts as) changed; null when the JSON is not valid. */
export function withClassifier(
  json: string,
  patch: { choice?: ClassifierChoice | typeof UNSET; maxChars?: number | null; onError?: OnError | typeof UNSET },
): string | null {
  if (classifierIn(json) === null) return null
  const settings = (json.trim() ? JSON.parse(json) : {}) as Record<string, unknown>
  const inj = { ...((settings.injection as Record<string, unknown> | undefined) ?? {}) }
  if (patch.choice !== undefined) {
    if (patch.choice === UNSET) delete inj.classifier
    else inj.classifier = patch.choice
  }
  if (patch.maxChars !== undefined) {
    if (patch.maxChars === null) delete inj.classifier_max_chars
    else inj.classifier_max_chars = patch.maxChars
  }
  if (patch.onError !== undefined) {
    if (patch.onError === UNSET) delete inj.classifier_on_error
    else inj.classifier_on_error = patch.onError
  }
  const out = { ...settings }
  if (Object.keys(inj).length) out.injection = inj
  else delete out.injection
  return JSON.stringify(out, null, 2)
}

/** What a gateway does with an enforced `input.secrets` or `pii.model` finding (`gateway.action`). */
export const GATEWAY_ACTIONS = ['refuse', 'mask'] as const
export type GatewayAction = (typeof GATEWAY_ACTIONS)[number]

/** The gateway action in the settings JSON (UNSET when it says none), or null when the JSON is not valid. */
export function gatewayActionIn(json: string): GatewayAction | typeof UNSET | null {
  let parsed: unknown
  try {
    parsed = json.trim() ? JSON.parse(json) : {}
  } catch {
    return null
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return null
  const raw = (parsed as { gateway?: { action?: unknown } }).gateway?.action
  return (GATEWAY_ACTIONS as readonly unknown[]).includes(raw) ? (raw as GatewayAction) : UNSET
}

/** The settings JSON with the gateway action changed (UNSET removes it); null when the JSON is not valid. */
export function withGatewayAction(json: string, choice: GatewayAction | typeof UNSET): string | null {
  if (gatewayActionIn(json) === null) return null
  const settings = (json.trim() ? JSON.parse(json) : {}) as Record<string, unknown>
  const gw = { ...((settings.gateway as Record<string, unknown> | undefined) ?? {}) }
  if (choice === UNSET) delete gw.action
  else gw.action = choice
  const out = { ...settings }
  if (Object.keys(gw).length) out.gateway = gw
  else delete out.gateway
  return JSON.stringify(out, null, 2)
}

/** The instructions a gateway adds to every conversation (`gateway.instructions`); valid JSON only. */
export function instructionsIn(json: string): string {
  const parsed = (json.trim() ? JSON.parse(json) : {}) as { gateway?: { instructions?: unknown } }
  const text = parsed.gateway?.instructions
  return typeof text === 'string' ? text : ''
}

/** The settings JSON with other instructions (an empty text removes them). */
export function withInstructions(json: string, text: string): string {
  const settings = (json.trim() ? JSON.parse(json) : {}) as Record<string, unknown>
  const { instructions: _, ...rest } = (settings.gateway as Record<string, unknown> | undefined) ?? {}
  const gateway = text.trim() ? { ...rest, instructions: text } : rest
  const { gateway: __, ...out } = settings
  return JSON.stringify(Object.keys(gateway).length ? { ...out, gateway } : out, null, 2)
}

/** The supervisor of a gateway's policy (`gateway.supervisor`); valid JSON only. */
export function supervisorIn(json: string): GatewaySupervisor {
  const parsed = (json.trim() ? JSON.parse(json) : {}) as { gateway?: { supervisor?: GatewaySupervisor } }
  return parsed.gateway?.supervisor ?? {}
}

/** The settings JSON with some of the supervisor's fields changed. */
export function withSupervisor(json: string, patch: GatewaySupervisor): string {
  const settings = (json.trim() ? JSON.parse(json) : {}) as Record<string, unknown>
  const gateway = (settings.gateway as Record<string, unknown> | undefined) ?? {}
  return JSON.stringify({ ...settings, gateway: { ...gateway, supervisor: { ...supervisorIn(json), ...patch } } }, null, 2)
}

/** How much personal data `pii.model` hides from the model provider (`pii.model.level`). */
export const PII_LEVELS = ['basic', 'light', 'strong'] as const
export type PiiLevel = (typeof PII_LEVELS)[number]
/** In `pii.model.fields`: the field is left as written. */
export const FIELD_AS_WRITTEN = 'none'

/** The `pii.model` settings as set at one scope: what is null is not set there. */
export interface PiiModelSettings {
  level: PiiLevel | null
  types: string[] | null
  fields: Record<string, string>
  keep: string[]
  onError: OnError | null
  pictures: boolean | null
}

const record = (v: unknown): Record<string, unknown> => (v && typeof v === 'object' && !Array.isArray(v) ? (v as Record<string, unknown>) : {})
const texts = (v: unknown): string[] => (Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string') : [])

/** The `pii.model` part of a policy's settings. */
export function piiModelOf(settings: Record<string, unknown>): PiiModelSettings {
  const m = record(record(settings.pii).model)
  return {
    level: (PII_LEVELS as readonly unknown[]).includes(m.level) ? (m.level as PiiLevel) : null,
    types: Array.isArray(m.types) ? texts(m.types) : null,
    fields: Object.fromEntries(Object.entries(record(m.fields)).filter((e): e is [string, string] => typeof e[1] === 'string')),
    keep: texts(m.keep),
    onError: (ON_ERROR as readonly unknown[]).includes(m.on_error) ? (m.on_error as OnError) : null,
    pictures: typeof m.pictures === 'boolean' ? m.pictures : null,
  }
}

/** The `pii.model` part of the settings JSON, or null when the JSON is not valid. */
export function piiModelIn(json: string): PiiModelSettings | null {
  let parsed: unknown
  try {
    parsed = json.trim() ? JSON.parse(json) : {}
  } catch {
    return null
  }
  return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? piiModelOf(parsed as Record<string, unknown>) : null
}

/** The settings JSON with parts of `pii.model` changed (null or empty: not set here); null when the JSON is not valid. */
export function withPiiModel(json: string, patch: Partial<PiiModelSettings>): string | null {
  if (piiModelIn(json) === null) return null
  const settings = (json.trim() ? JSON.parse(json) : {}) as Record<string, unknown>
  const pii = { ...record(settings.pii) }
  const model = { ...record(pii.model) }
  const put = (key: string, value: unknown, unset: boolean) => {
    if (unset) delete model[key]
    else model[key] = value
  }
  if (patch.level !== undefined) put('level', patch.level, patch.level === null)
  if (patch.types !== undefined) put('types', patch.types, patch.types === null)
  if (patch.fields !== undefined) put('fields', patch.fields, !Object.keys(patch.fields).length)
  if (patch.keep !== undefined) put('keep', patch.keep, !patch.keep.length)
  if (patch.onError !== undefined) put('on_error', patch.onError, patch.onError === null)
  if (patch.pictures !== undefined) put('pictures', patch.pictures, patch.pictures === null)
  const out = { ...settings }
  if (Object.keys(model).length) pii.model = model
  else delete pii.model
  if (Object.keys(pii).length) out.pii = pii
  else delete out.pii
  return JSON.stringify(out, null, 2)
}

/** The types a level looks for when none is named. */
export function defaultPiiTypes(extra: SecurityPiiType[], level: PiiLevel): string[] {
  if (level === 'basic') return []
  return extra.filter((x) => !x.optIn && (level === 'strong' || !x.strongOnly)).map((x) => x.id)
}
