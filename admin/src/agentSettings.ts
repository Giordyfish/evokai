/**
 * What an agent takes from its application and what it decides for itself. An agent follows the settings its
 * `inherit` list names (`*` is all of them, `!id` next to it an exception); for the others its own field applies. A few fields have always meant
 * «inherit» when empty: they follow without being listed.
 */
import type { AgentDef } from '@client/core/types'

import { capabilityOf, equal, type Item, looser, type Source } from './settings'

type Def = AgentDef & { inherit?: string[] | null }
type Json = Record<string, unknown>

/** Every setting at once. */
export const ALL = '*'
/** Next to `*`: every setting but this one. A setting added later is still followed. */
const except = (id: string): string => `!${id}`
/** Empty means «as the application» for these, listed or not. */
export const SELF_INHERITING: ReadonlySet<string> = new Set(['max_output_tokens', 'markup', 'voice.wait_phrases'])

const pathOf = (id: string): string[] => {
  const cap = capabilityOf(id)
  return cap ? ['capabilities', cap] : id.split('.')
}

/** The agent's own field for a setting (undefined when it has none). */
export function ownValue(def: AgentDef, id: string): unknown {
  let at: unknown = def
  for (const k of pathOf(id)) {
    if (!at || typeof at !== 'object') return undefined
    at = (at as Json)[k]
  }
  return at ?? undefined
}

function write(o: Json | null | undefined, path: string[], v: unknown): Json {
  const [k, ...rest] = path as [string, ...string[]]
  const out = { ...(o ?? {}) }
  if (rest.length) out[k] = write(out[k] as Json | undefined, rest, v)
  else if (v === undefined) delete out[k]
  else out[k] = v
  return out
}

/** The agent-level settings of the registry. */
export const agentItems = (items: Item[]): Item[] => items.filter((i) => i.scope === 'agent')

export function follows(def: AgentDef, id: string): boolean {
  const list = (def as Def).inherit ?? []
  if (list.includes(id) || (list.includes(ALL) && !list.includes(except(id)))) return true
  return SELF_INHERITING.has(id) && ownValue(def, id) === undefined
}

export interface AgentRow {
  item: Item
  value: unknown
  source: Source
  own: boolean
  /** What the application gives, and where it has it from. */
  inherited: unknown
  from: Source
  /** The application or the system does not let agents choose. */
  heldBy: 'system' | 'application' | null
  /** The agent's choice is not what applies. */
  ignored: boolean
  /** Its own choice, and not the same as the application's. */
  differs: boolean
}

const isMap = (v: unknown): v is Json => !!v && typeof v === 'object' && !Array.isArray(v) && Object.values(v).some((x) => x != null)
const known = (o: Json): Json => Object.fromEntries(Object.entries(o).filter(([, x]) => x != null))

export function agentRow(item: Item, def: AgentDef): AgentRow {
  const following = follows(def, item.id)
  const field = ownValue(def, item.id)
  const inherited = item.effective
  // The model of an agent whose application gives none is always the agent's own.
  if (item.id === 'model' && inherited == null) return { item, value: field, source: 'agent', own: false, inherited: null, from: item.source, heldBy: null, ignored: false, differs: false }
  // A map adds to what it inherits, key by key.
  const adds = item.merge === 'merge' && isMap(field) && (following || SELF_INHERITING.has(item.id))
  const own = !following || adds
  const mine = adds ? { ...(isMap(inherited) ? inherited : {}), ...known(field) } : field === undefined ? item.default : field
  const heldBy = item.lockedBy ?? null
  const ignored = own && !!heldBy && (item.lock === 'lower' ? looser(item, mine, item.effective) : !equal(mine, item.effective))
  const value = own && !ignored ? mine : item.effective
  return { item, value, source: own && !ignored ? 'agent' : item.source, own, inherited: item.effective, from: item.source, heldBy, ignored, differs: own && !equal(value, item.effective) }
}

/** The agent with its own value for a setting. The rest keeps following as before. */
export function decide<T extends AgentDef>(def: T, id: string, value: unknown, items: Item[]): T {
  const list = (def as Def).inherit ?? []
  // Nothing to follow: the agent gives its model and keeps following the rest.
  if (id === 'model' && items.find((i) => i.id === id)?.effective == null) return write(def as unknown as Json, pathOf(id), value ?? '') as unknown as T
  const inherit = list.includes(ALL) ? [ALL, ...[...new Set([...list.filter((x) => x !== ALL), except(id)])].sort()] : list.filter((x) => x !== id)
  const out = write(def as unknown as Json, pathOf(id), value ?? null)
  // No list at all is how an agent that decides everything is stored: it keeps its version.
  if (list.length) out.inherit = inherit
  return out as unknown as T
}

/** The agent following its application for these settings. */
export function follow<T extends AgentDef>(def: T, ids: string[], items: Item[]): T {
  const all = agentItems(items).map((i) => i.id)
  let out = def as unknown as Json
  const every = ids.includes(ALL)
  for (const i of agentItems(items)) {
    if (!every && !ids.includes(i.id)) continue
    // These apply on top of what is inherited while they hold something.
    if (SELF_INHERITING.has(i.id)) out = write(out, pathOf(i.id), null)
    else if (i.merge === 'merge') out = write(out, pathOf(i.id), {})
  }
  const list = (def as Def).inherit ?? []
  const now = new Set([...list, ...ids])
  out = { ...out }
  if (every || all.every((id) => now.has(id))) out.inherit = [ALL]
  else if (list.includes(ALL)) out.inherit = list.filter((x) => !ids.some((id) => except(id) === x))
  else out.inherit = all.filter((id) => now.has(id))
  return out as unknown as T
}

export interface Summary {
  /** Its own choices that change something. */
  different: AgentRow[]
  /** Its own choices that say the same as the application today: they stay if the application changes. */
  sameNow: AgentRow[]
  following: number
}

export function summary(items: Item[], def: AgentDef): Summary {
  const rows = agentItems(items).map((i) => agentRow(i, def))
  const own = rows.filter((r) => r.own)
  return { different: own.filter((r) => r.differs || r.ignored), sameNow: own.filter((r) => !r.differs && !r.ignored), following: rows.length - own.length }
}
