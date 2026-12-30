/**
 * The security controls of one level (the system, an application, a gateway, an agent), by what they protect: for each
 * one the mode that applies, where it comes from, the level's own choice and, where the level has some below it, the
 * lock that lets them only be stricter. It edits a policy; the page around it saves.
 */
import type { SecurityControl, SecurityMode, SecurityPolicy } from '@client/core/types'
import { EVERY, grouped, type Inherited, lockedSet, locksOf, RANK, type Resolved, resolveControl, withBase, withLock, withLocks, withMode } from '../agentSecurity'
import { has, t, type TextKey } from '../i18n'
import { type Choice, INHERIT, MODES } from '../security'
import { Seg, type Tone } from '../ui'
import { inWords, sourceText } from '../settings'
import { InheritRow } from './InheritRow'

export type Level = 'system' | 'application' | 'agent'

/** A mode in words: what a control does (`off`, `monitor`, `enforce` are its values in the API and the files). */
export const modeName = (m: SecurityMode): string => t(`mode.${m}`)
export const modeTone = (m: SecurityMode): Tone => (m === 'enforce' ? 'ok' : m === 'monitor' ? 'gold' : '')
/** A control's label or enforce text in the console's language; the service's English for a control it does not know yet. */
export const controlText = (kind: 'ctl' | 'ctlx', id: string, fallback: string): string => {
  const key = `${kind}.${id}`
  return has(key) ? t(key) : fallback
}

/** Where the mode that applies comes from, in the words of every other setting. */
const origin = (r: Resolved, level: Level): string => (r.source === 'own' ? t(r.own ? 'inh.src.here' : 'asec.from.all') : sourceText(r.source, level))

export function SecurityControls(p: {
  controls: readonly SecurityControl[]
  /** What this level starts from (`aboveApplication`, `aboveAgent`). */
  up: Inherited
  policy: SecurityPolicy | null
  onChange: (policy: SecurityPolicy | null) => void
  level: Level
  readOnly?: boolean
  /** Whether this level locks controls for the ones below, and those a level above already locks. */
  locks?: { above?: Iterable<string> }
  /** Other words for a control where it works on something else (a gateway: the actions of a coding tool). */
  words?: (id: string) => { name: string; help: string } | null
  /** Other words for a mode (at the system level `off` is no minimum). */
  labels?: Partial<Record<SecurityMode, string>>
}) {
  const { policy, up } = p
  const labels = { off: modeName('off'), monitor: modeName('monitor'), enforce: modeName('enforce'), ...p.labels }
  const name = (m: SecurityMode) => labels[m]
  const base = (policy?.mode ?? INHERIT) as Choice
  const locked = locksOf(policy)
  const own = lockedSet(locked, p.controls)
  const above = new Set(p.locks?.above ?? [])
  const lockAll = own.size > 0 && p.controls.every((c) => own.has(c.id))
  const lockLabel = t(p.level === 'system' ? 'asec.lockApps' : 'asec.lock')

  /** What the control would be without the choice made here. */
  const without = (r: Resolved, id: string): string | undefined => {
    const same = r.mode === r.inherited
    // «Chosen here for all controls» says it once: a control repeats it only when something changes.
    if (same && !r.own) return undefined
    if (p.level === 'agent') return same ? undefined : t('inh.appHas', { value: name(r.inherited) })
    const source = inWords(sourceText(up.sources[id] ?? 'default', p.level))
    return same ? t('inh.sameWithout', { source }) : t('inh.without', { value: name(r.inherited), source })
  }

  const row = (c: SecurityControl) => {
    const r = resolveControl(c.id, up, policy)
    const least = r.least
    const why = least ? t(least.by === 'lock' ? 'asec.least.lock' : 'asec.least.floor', { mode: name(least.mode) }) : undefined
    const off = least ? (Object.fromEntries(MODES.filter((m) => RANK[m] < RANK[least.mode]).map((m) => [m, why!])) as Partial<Record<SecurityMode, string>>) : undefined
    const words = p.words?.(c.id)
    const label = words?.name ?? controlText('ctl', c.id, c.label)
    const choose = (m: SecurityMode | null) => p.onChange(withMode(policy, c.id, m))
    return (
      <InheritRow
        key={c.id}
        name={label}
        code={[c.id, ...c.owasp].join(' · ')}
        help={words?.help ?? t('sec.enforceWith', { how: controlText('ctlx', c.id, c.enforce) })}
        source={p.level === 'agent' && r.own && r.source === 'own' && r.mode === r.inherited ? t('inh.sameAsApp') : origin(r, p.level)}
        own={r.own !== null}
        above={r.source === 'own' ? without(r, c.id) : undefined}
        warn={r.looser && p.level !== 'system' ? t(p.level === 'agent' ? 'asec.looser.agent' : 'asec.looser.application') : null}
        ignored={r.held ? t(r.held === 'lock' ? 'asec.held.lock' : 'asec.held.floor', { mode: name(r.own ?? policy?.mode ?? r.mode) }) : null}
        reason={why}
        onInherit={p.readOnly ? undefined : () => choose(null)}
        lock={
          p.locks
            ? {
                on: own.has(c.id) || above.has(c.id),
                label: above.has(c.id) ? t('asec.lockAbove') : lockLabel,
                disabled: p.readOnly || above.has(c.id),
                onChange: (on) => p.onChange(withLocks(policy, withLock(locked, p.controls, c.id, on))),
              }
            : undefined
        }
      >
        <Seg options={MODES} labels={labels} value={r.mode} off={off} soft={r.source !== 'own'} label={label} disabled={p.readOnly} onChange={choose} />
      </InheritRow>
    )
  }
  return (
    <div class="ctls">
      <InheritRow
        name={t('asec.all')}
        help={t('asec.allHint')}
        source={policy?.mode ? t('inh.src.here') : t('asec.eachInherits')}
        own={!!policy?.mode}
        onInherit={p.readOnly ? undefined : () => p.onChange(withBase(policy, null))}
        lock={
          p.locks
            ? {
                on: lockAll,
                label: t(p.level === 'system' ? 'asec.lockAllApps' : 'asec.lockAll'),
                disabled: p.readOnly,
                onChange: (on) => p.onChange(withLocks(policy, on ? [EVERY] : [])),
              }
            : undefined
        }
      >
        <Seg
          options={[INHERIT, ...MODES] as const}
          value={base}
          labels={{ ...labels, [INHERIT]: t('sec.inherit') }}
          label={t('asec.all')}
          disabled={p.readOnly}
          onChange={(v) => p.onChange(withBase(policy, v === INHERIT ? null : v))}
        />
      </InheritRow>
      {grouped(p.controls).map(([g, list]) => (
        <section key={g}>
          <h4>{t(`asec.g.${g}` as TextKey)}</h4>
          {list.map(row)}
        </section>
      ))}
    </div>
  )
}
