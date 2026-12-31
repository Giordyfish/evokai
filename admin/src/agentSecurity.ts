/**
 * The modes of the security controls at one level (an application, an agent), worked out in the browser so that a
 * choice shows its effect before it is saved: what the level inherits, what its own policy changes, and what a lock or
 * a system minimum holds back. The rules are the service's (`evokai.guard.config.resolve`): the level's mode for a
 * control, else its `mode`, else what the level above gives; a locked control and a minimum only let it be stricter.
 */
import type { SecurityControl, SecurityMode, SecurityPolicy, SecurityView } from '@client/core/types'
import { settingsOf } from './security'

/** Controls that only their own mode turns on, never a policy's `mode` (`evokai.guard.config.BY_NAME`). */
export const BY_NAME: ReadonlySet<string> = new Set(['tools.changes'])

export const RANK: Record<SecurityMode, number> = { off: 0, monitor: 1, enforce: 2 }
export const stricter = (a: SecurityMode, b: SecurityMode): SecurityMode => (RANK[a] >= RANK[b] ? a : b)

/** Where the mode of a control comes from: a level above, or this one's own choice. */
export type Origin = 'default' | 'system' | 'application' | 'own'

/** Every control locked at once (`locked: ["*"]`). */
export const EVERY = '*'

/** What a level starts from. */
export interface Inherited {
  modes: Record<string, SecurityMode>
  sources: Record<string, Exclude<Origin, 'own'>>
  floors: Record<string, SecurityMode>
  /** Controls this level may only make stricter. */
  locked: ReadonlySet<string>
}

/** The controls a list of locks names (`*` is every control). */
export const lockedSet = (locked: readonly string[] | null | undefined, controls: readonly { id: string }[]): Set<string> =>
  new Set(locked?.includes(EVERY) ? controls.map((c) => c.id) : (locked ?? []))

/** The locks a policy sets for the levels below. */
export const locksOf = (policy: SecurityPolicy | null | undefined): string[] => (policy as { locked?: string[] | null } | null | undefined)?.locked ?? []

/** What an application starts from: the defaults, raised to the system policy's minimums. */
export function aboveApplication(controls: readonly { id: string; default: SecurityMode }[], floors: Record<string, SecurityMode> = {}): Inherited {
  const up: Inherited = { modes: {}, sources: {}, floors, locked: new Set() }
  for (const c of controls) {
    const floor = floors[c.id]
    const raised = !!floor && RANK[floor] > RANK[c.default]
    up.modes[c.id] = raised ? floor : c.default
    up.sources[c.id] = raised ? 'system' : 'default'
  }
  return up
}

/** What the system starts from: no minimum at all. */
export const aboveSystem = (controls: readonly { id: string }[]): Inherited => ({
  modes: Object.fromEntries(controls.map((c) => [c.id, 'off' as SecurityMode])),
  sources: Object.fromEntries(controls.map((c) => [c.id, 'default' as const])),
  floors: {},
  locked: new Set(),
})

/**
 * What an application gives its agents. `policy` is the application's, as edited; `systemLocked` the controls the
 * system policy locks too.
 */
export function aboveAgent(
  controls: readonly { id: string; default: SecurityMode }[],
  floors: Record<string, SecurityMode> | undefined,
  policy: SecurityPolicy | null | undefined,
  systemLocked: Iterable<string> = [],
): Inherited {
  const app = aboveApplication(controls, floors)
  const up: Inherited = { modes: {}, sources: {}, floors: app.floors, locked: new Set([...lockedSet(locksOf(policy), controls), ...systemLocked]) }
  for (const c of controls) {
    const r = resolveControl(c.id, app, policy)
    up.modes[c.id] = r.mode
    up.sources[c.id] = r.source === 'own' ? 'application' : r.source
  }
  return up
}

/** The controls only the system policy locks, from the security view (one that both lock counts as the application's). */
export function systemLocks(view: SecurityView): string[] {
  const own = lockedSet(locksOf(view.policy), view.controls)
  return (view.effective.locked ?? []).filter((id) => !own.has(id))
}

/** The settings of an agent's saved policy that a lock leaves without effect, or not in full (`pii.allow`). */
export const idleSettings = (ignored: readonly string[] | undefined): string[] =>
  (ignored ?? []).filter((x) => x.startsWith('settings.')).map((x) => x.slice('settings.'.length))

export const inheritedOf = (view: SecurityView): Inherited => aboveAgent(view.controls, view.effective.floors, view.policy, systemLocks(view))

export interface Resolved {
  /** The mode that applies at this level. */
  mode: SecurityMode
  source: Origin
  /** What it would be without this level's own policy. */
  inherited: SecurityMode
  /** This level's own choice for this control (not its choice for every control). */
  own: SecurityMode | null
  /** The choice made here, for this control or for all, is not what applies: a lock or the system minimum holds it. */
  held: 'lock' | 'floor' | null
  /** Less strict than what it would inherit. */
  looser: boolean
  /** The least strict mode that may be chosen here, and what sets it. */
  least: { mode: SecurityMode; by: 'lock' | 'floor' } | null
}

export function resolveControl(id: string, up: Inherited, policy: SecurityPolicy | null | undefined): Resolved {
  const inherited = up.modes[id] ?? 'off'
  const own = policy?.modes?.[id] ?? null
  const asked = own ?? (BY_NAME.has(id) ? null : (policy?.mode ?? null))
  const floor = up.floors[id]
  const lock = up.locked.has(id) && inherited !== 'off'
  const least = lock ? { mode: inherited, by: 'lock' as const } : floor && floor !== 'off' ? { mode: floor, by: 'floor' as const } : null
  if (asked === null) return { mode: inherited, source: up.sources[id] ?? 'default', inherited, own, held: null, looser: false, least }
  const held = least && RANK[asked] < RANK[least.mode] ? least.by : null
  const mode = held ? least!.mode : asked
  return { mode, source: held === 'lock' ? (up.sources[id] ?? 'default') : held === 'floor' ? 'system' : 'own', inherited, own, held, looser: RANK[mode] < RANK[inherited], least }
}

/** The policy as kept: null when it says nothing. */
const kept = (p: Record<string, unknown>): SecurityPolicy | null => (Object.keys(p).length ? (p as SecurityPolicy) : null)

/** The policy with one control's mode chosen, or inherited again (`null`). Nothing else changes. */
export function withMode(policy: SecurityPolicy | null | undefined, id: string, mode: SecurityMode | null): SecurityPolicy | null {
  const { modes: old, ...rest } = (policy ?? {}) as Record<string, unknown> & { modes?: Record<string, SecurityMode> | null }
  const modes = { ...(old ?? {}) }
  if (mode === null) delete modes[id]
  else modes[id] = mode
  return kept({ ...rest, ...(Object.keys(modes).length ? { modes } : {}) })
}

/** The policy with a mode for every control it does not name (`null`: each one inherits). */
export function withBase(policy: SecurityPolicy | null | undefined, mode: SecurityMode | null): SecurityPolicy | null {
  const { mode: _m, ...rest } = (policy ?? {}) as Record<string, unknown>
  return kept(mode === null ? rest : { mode, ...rest })
}

/** The policy with other settings, its modes and locks untouched. */
export function withSettings(policy: SecurityPolicy | null | undefined, settings: Record<string, unknown>): SecurityPolicy | null {
  const p = (policy ?? {}) as Record<string, unknown>
  return kept({ ...(p.mode ? { mode: p.mode } : {}), ...(p.modes ? { modes: p.modes } : {}), ...(p.locked ? { locked: p.locked } : {}), ...settings })
}

/** A settings text as an object, or null when it is not one. */
export function parseSettings(text: string): Record<string, unknown> | null {
  try {
    const v = text.trim() ? (JSON.parse(text) as unknown) : {}
    return v && typeof v === 'object' && !Array.isArray(v) ? (v as Record<string, unknown>) : null
  } catch {
    return null
  }
}

/** The settings of a policy as the text people edit (empty when there is none). */
export const policyText = (policy: SecurityPolicy | null | undefined): string => {
  const s = settingsOf(policy ?? {})
  return Object.keys(s).length ? JSON.stringify(s, null, 2) : ''
}

export interface Difference extends Resolved {
  id: string
}

export interface AgentSummary {
  /** Controls whose mode is not the application's. */
  differences: Difference[]
  /** How many of them are less strict. */
  looser: number
  /** Choices that do not apply (a lock, a system minimum). */
  held: string[]
  /** The settings groups the agent sets for itself (`links`, `pii`...). */
  settings: string[]
  count: Record<SecurityMode, number>
}

/** How a level differs from the one above, in what really applies. */
export function summarise(controls: readonly { id: string }[], up: Inherited, policy: SecurityPolicy | null | undefined): AgentSummary {
  const all = controls.map((c) => ({ id: c.id, ...resolveControl(c.id, up, policy) }))
  const differences = all.filter((r) => r.mode !== r.inherited)
  const count: Record<SecurityMode, number> = { off: 0, monitor: 0, enforce: 0 }
  for (const r of all) count[r.mode]++
  return {
    differences,
    looser: differences.filter((r) => r.looser).length,
    held: all.filter((r) => r.held).map((r) => r.id),
    settings: Object.keys(settingsOf(policy ?? {})),
    count,
  }
}

/** What an agent's own security would become if it followed the application: each choice that changes something. */
export function securityReturn(controls: readonly { id: string }[], up: Inherited, policy: SecurityPolicy | null | undefined, above: Record<string, unknown>): Array<{ id: string; before: unknown; after: unknown }> {
  const modes = summarise(controls, up, policy).differences.map((r) => ({ id: `security.${r.id}`, before: r.mode, after: r.inherited }))
  const own = settingsOf(policy ?? {}) as Record<string, Record<string, unknown>>
  const settings = Object.entries(own).flatMap(([group, part]) =>
    Object.entries(part ?? {}).map(([key, v]) => ({ id: `security.${group}.${key}`, before: v, after: (above[group] as Record<string, unknown> | undefined)?.[key] ?? null })),
  )
  return [...modes, ...settings.filter((x) => JSON.stringify(x.before) !== JSON.stringify(x.after))]
}

export const GROUPS = ['messages', 'content', 'personal', 'answers', 'tools', 'limits', 'other'] as const
export type GroupId = (typeof GROUPS)[number]
const PREFIXES: Array<[string, GroupId]> = [
  ['input.', 'messages'],
  ['scope', 'messages'],
  ['untrusted.', 'content'],
  ['pii.', 'personal'],
  ['output.', 'answers'],
  ['memory.', 'answers'],
  ['tools.', 'tools'],
  ['turn.', 'limits'],
  ['abuse.', 'limits'],
]

/** The controls by what they protect, in the order of the page (a control of a newer service goes under `other`). */
export function grouped(controls: readonly SecurityControl[]): Array<[GroupId, SecurityControl[]]> {
  const of = (id: string): GroupId => PREFIXES.find(([p]) => id.startsWith(p))?.[1] ?? 'other'
  return GROUPS.map((g): [GroupId, SecurityControl[]] => [g, controls.filter((c) => of(c.id) === g)]).filter(([, list]) => list.length)
}

/** The policy with other locks. */
export function withLocks(policy: SecurityPolicy | null | undefined, locked: readonly string[]): SecurityPolicy | null {
  const { locked: _l, ...rest } = (policy ?? {}) as Record<string, unknown>
  return kept({ ...rest, ...(locked.length ? { locked: [...locked] } : {}) })
}

/** Lock or unlock one control in a list of locks (`*` is spelled out when one of its controls is freed). */
export function withLock(locked: readonly string[], controls: readonly { id: string }[], id: string, on: boolean): string[] {
  const now = lockedSet(locked, controls)
  if (on) now.add(id)
  else now.delete(id)
  return now.size === controls.length && locked.includes(EVERY) ? [EVERY] : controls.map((c) => c.id).filter((x) => now.has(x))
}

/** The same value whatever the order of its keys (a choice made and undone is no change). */
export function sameJson(a: unknown, b: unknown): boolean {
  const sorted = (v: unknown): unknown =>
    Array.isArray(v)
      ? v.map(sorted)
      : v && typeof v === 'object'
        ? Object.fromEntries(Object.entries(v).sort(([x], [y]) => (x < y ? -1 : 1)).map(([k, x]) => [k, sorted(x)]))
        : (v ?? null)
  return JSON.stringify(sorted(a)) === JSON.stringify(sorted(b))
}
