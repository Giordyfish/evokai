/**
 * The controls a gateway applies to what AI tools read, do and say, for every tool or for one tool or person that
 * takes them from above: Evokai Desktop's Protection page and a gateway's rules show the same rows.
 */
import type { SecurityMode } from '@client/core/types'
import type { ComponentChildren } from 'preact'
import { useEffect, useRef, useState } from 'preact/hooks'

import { CONTROL_GROUPS, CONTROL_ROWS, type ControlGroupId, controlName, linesOf, ruler, supervising, tidyRules, type Row, type RulesProps } from '../controlRules'
import { t, type TextKey } from '../i18n'
import { MODES } from '../security'
import { Seg } from '../ui'
import { InheritRow } from './InheritRow'
import { NumberInput } from './SettingControl'
import { modeName } from './SecurityControls'

/** A text kept while it is written, and given when the field is left (or at each key, `live`). */
export function Draft({ value, onValue, live, ...rest }: { value: string; onValue: (v: string) => void; live?: boolean; class: string; rows: number; label: string; placeholder?: string; disabled?: boolean; maxLength?: number }) {
  const [text, setText] = useState(value)
  const writing = useRef(false)
  // Saved elsewhere, or tidied by the service: shown unless the person is writing.
  useEffect(() => {
    if (!writing.current) setText(value)
  }, [value])
  return (
    <textarea
      class={rest.class}
      rows={rest.rows}
      aria-label={rest.label}
      placeholder={rest.placeholder}
      disabled={rest.disabled}
      maxLength={rest.maxLength}
      value={text}
      onFocus={() => (writing.current = true)}
      onInput={(e) => {
        setText(e.currentTarget.value)
        if (live) onValue(e.currentTarget.value)
      }}
      onBlur={() => {
        writing.current = false
        if (!live && text !== value) onValue(text)
      }}
    />
  )
}

function ControlRow({ p, row }: { p: RulesProps; row: Row }) {
  const mine = p.own?.controls?.[row.id]
  const mode = mine ?? p.up.controls?.[row.id] ?? 'off'
  const name = controlName(row.id)
  const r = ruler(p)
  const choose = (m: SecurityMode | null) => {
    if (!p.own) return m && p.onChange({ controls: { [row.id]: m } })
    const controls = { ...p.own.controls }
    if (m) controls[row.id] = m
    else delete controls[row.id]
    p.onChange(tidyRules({ ...p.own, controls }))
  }
  const about = (key: string) => t(`gwc.${key}` as TextKey)
  return (
    <>
      <InheritRow name={name} code={row.id} help={about(`${row.id}.d`)} source={!p.own ? null : mine ? t('inh.src.here') : p.from} own={!!mine} onInherit={() => choose(null)}>
        <Seg options={MODES} labels={{ off: modeName('off'), monitor: modeName('monitor'), enforce: modeName('enforce') }} value={mode} soft={!!p.own && !mine} label={name} disabled={p.disabled} onChange={choose} />
      </InheritRow>
      {row.list && mode !== 'off' ? (
        <InheritRow wide name={about(`list.${row.list}`)} help={about(`list.${row.list}.d`)} {...r.row(row.list)}>
          <Draft
            class="in mono"
            rows={3}
            label={about(`list.${row.list}`)}
            placeholder={about(`list.${row.list}.ex`)}
            disabled={p.disabled}
            live={p.live}
            value={(r.get(row.list) ?? []).join('\n')}
            onValue={(text) => r.set({ [row.list!]: linesOf(text) })}
          />
        </InheritRow>
      ) : null}
      {row.number && mode !== 'off' ? (
        <InheritRow name={about(`n.${row.number}`)} {...r.row(row.number)}>
          <NumberInput item={{ kind: 'int', min: 1, max: row.number === 'max_chars' ? 1_000_000 : 100_000 }} name={about(`n.${row.number}`)} value={r.get(row.number)} disabled={p.disabled} onChange={(v) => v && r.set({ [row.number!]: v })} />
        </InheritRow>
      ) : null}
    </>
  )
}

/** The controls of one group. */
export function ControlGroup({ group, ...p }: RulesProps & { group: ControlGroupId }) {
  return CONTROL_ROWS[group].map((row) => <ControlRow key={row.id} p={p} row={row} />)
}

/** Every control, by what it looks at. */
export function ControlRules(p: RulesProps) {
  return (
    <div class="ctls">
      {CONTROL_GROUPS.map((group) => (
        <section key={group}>
          <h4>{t(`gwc.g.${group}`)}</h4>
          <ControlGroup group={group} {...p} />
        </section>
      ))}
    </div>
  )
}

/** The instructions added to every conversation. */
export function Instructions(p: RulesProps) {
  const r = ruler(p)
  return (
    <div class="inhs">
      <InheritRow wide name={t('gwc.notes')} help={t('gwc.notes.d')} {...r.row('instructions')}>
        <Draft class="in prose" rows={4} label={t('gwc.notes')} placeholder={t('gwc.notes.ex')} maxLength={8000} disabled={p.disabled} live={p.live} value={r.get('instructions') ?? ''} onValue={(instructions) => r.set({ instructions })} />
      </InheritRow>
    </div>
  )
}

/** A model asked about the actions the controls let through; `model` is the field that chooses it. */
export function Supervisor({ model, ...p }: RulesProps & { model: (value: string, set: (v: string) => void) => ComponentChildren }) {
  const s = supervising(p)
  const { mode, rules, when } = s.now
  const soft = (key: 'mode' | 'when') => !!p.own && p.own.supervisor?.[key] === undefined
  return (
    <div class="inhs">
      <InheritRow name={t('gwc.sup.mode')} help={t(`gwc.sup.mode.${mode}`)} {...s.row('mode')}>
        <Seg options={MODES} labels={{ off: modeName('off'), monitor: modeName('monitor'), enforce: modeName('enforce') }} value={mode} soft={soft('mode')} label={t('gwc.sup.mode')} disabled={p.disabled} onChange={(v) => s.set({ mode: v })} />
      </InheritRow>
      {mode === 'off' ? null : (
        <>
          <InheritRow wide name={t('gwc.sup.rules')} help={t('gwc.sup.rules.d')} {...s.row('rules')}>
            <Draft class="in prose" rows={4} label={t('gwc.sup.rules')} placeholder={t('gwc.sup.rules.ex')} maxLength={4000} disabled={p.disabled} live={p.live} value={rules} onValue={(v) => s.set({ rules: v })} />
          </InheritRow>
          <InheritRow name={t('gwc.sup.when')} help={t(`gwc.sup.when.${when}.d`)} {...s.row('when')}>
            <Seg options={['risky', 'every'] as const} labels={{ risky: t('gwc.sup.when.risky'), every: t('gwc.sup.when.every') }} value={when} soft={soft('when')} label={t('gwc.sup.when')} disabled={p.disabled} onChange={(v) => s.set({ when: v })} />
          </InheritRow>
          <InheritRow wide name={t('gwc.sup.model')} help={s.now.model ? undefined : t('gwc.sup.model.none')} {...s.row('model')}>
            {model(s.now.model, (v) => s.set({ model: v }))}
          </InheritRow>
        </>
      )}
    </div>
  )
}
