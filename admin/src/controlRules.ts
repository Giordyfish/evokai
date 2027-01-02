/** What a gateway's rules hold for the controls of what AI tools read, do and say, and how one level changes them. */
import type { GatewayRules, GatewaySupervisor, SecurityMode } from '@client/core/types'

import { t, type TextKey } from './i18n'

type ListKey = 'topics' | 'commands' | 'hosts' | 'links'
type NumberKey = 'max_chars' | 'requests_per_minute'
export interface Row {
  id: string
  list?: ListKey
  number?: NumberKey
}
export type ControlGroupId = 'reads' | 'does' | 'says' | 'limits'
/** By what they look at: what the model reads, what the tool does, what it answers, how much. */
export const CONTROL_ROWS: Record<ControlGroupId, readonly Row[]> = {
  reads: [{ id: 'input.unread' }, { id: 'untrusted.injection' }, { id: 'input.encoding' }, { id: 'scope', list: 'topics' }],
  does: [{ id: 'tools.policy', list: 'commands' }, { id: 'tools.egress', list: 'hosts' }, { id: 'tools.loop' }],
  says: [{ id: 'output.secrets' }, { id: 'output.links', list: 'links' }],
  limits: [
    { id: 'input.size', number: 'max_chars' },
    { id: 'abuse.rate', number: 'requests_per_minute' },
  ],
}
export const CONTROL_GROUPS = Object.keys(CONTROL_ROWS) as ControlGroupId[]
export const CONTROL_IDS: readonly string[] = Object.values(CONTROL_ROWS).flatMap((rows) => rows.map((r) => r.id))
export const controlName = (id: string): string => t(`gwc.${id}` as TextKey)

export interface RulesProps {
  /** What holds without `own`, everything said. */
  up: GatewayRules
  /** What this tool or person changes; null: `up` itself is edited. */
  own: GatewayRules | null
  /** The new `own`, whole; with `own` null, only what changes. */
  onChange: (next: GatewayRules) => void
  /** Where a value that is not chosen here comes from («same as every tool»). */
  from: string
  disabled?: boolean
  /** Texts change as they are written (a form with its own Save), not when the field is left. */
  live?: boolean
}

/** Rules without what is empty: nothing chosen is `{}`. */
export function tidyRules<T extends GatewayRules>(r: T): T {
  const out = Object.fromEntries(Object.entries(r).filter(([, v]) => v !== undefined)) as T
  if (out.controls && !Object.keys(out.controls).length) delete out.controls
  if (out.supervisor && !Object.keys(out.supervisor).length) delete out.supervisor
  return out
}

/** How many choices a tool or a person has of its own. */
export const ownCount = (r: GatewayRules | undefined): number => {
  const { controls, supervisor, ...rest } = tidyRules(r ?? {})
  return Object.keys(controls ?? {}).length + Object.keys(supervisor ?? {}).length + Object.keys(rest).length
}

/** How many controls of a group enforce, monitor and are off, for this tool: what its closed row says. */
export function groupCount(group: ControlGroupId, { up, own }: Pick<RulesProps, 'up' | 'own'>): Record<SecurityMode, number> {
  const n: Record<SecurityMode, number> = { enforce: 0, monitor: 0, off: 0 }
  for (const { id } of CONTROL_ROWS[group]) n[own?.controls?.[id] ?? up.controls?.[id] ?? 'off'] += 1
  return n
}

export const linesOf = (text: string): string[] => [...new Set(text.split('\n').map((x) => x.trim()).filter(Boolean))]

/** Reads and changes one level's rules. */
export function ruler({ up, own, onChange, from }: RulesProps) {
  const drop = (key: keyof GatewayRules) => {
    const { [key]: _, ...rest } = own ?? {}
    onChange(tidyRules(rest))
  }
  return {
    get: <K extends keyof GatewayRules>(key: K): GatewayRules[K] => own?.[key] ?? up[key],
    set: (patch: GatewayRules) => onChange(own ? tidyRules({ ...own, ...patch }) : patch),
    /** The texts of a row that can take its value from above. */
    row: (key: keyof GatewayRules) => (own ? { source: own[key] === undefined ? from : t('inh.src.here'), own: own[key] !== undefined, onInherit: () => drop(key) } : { source: null }),
  }
}

/** Reads and changes one level's supervisor, field by field. */
export function supervising({ up, own, onChange, from }: RulesProps) {
  const mine = own?.supervisor
  return {
    now: { mode: 'off', rules: '', when: 'risky', model: '', ...up.supervisor, ...mine } as Required<GatewaySupervisor>,
    set: (patch: GatewaySupervisor) => onChange(own ? tidyRules({ ...own, supervisor: { ...mine, ...patch } }) : { supervisor: patch }),
    row: (key: keyof GatewaySupervisor) => {
      if (!own) return { source: null }
      const { [key]: chosen, ...rest } = mine ?? {}
      return { source: chosen === undefined ? from : t('inh.src.here'), own: chosen !== undefined, onInherit: () => onChange(tidyRules({ ...own, supervisor: rest })) }
    },
  }
}
