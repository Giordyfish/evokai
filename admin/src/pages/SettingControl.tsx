/**
 * The control of one setting, drawn from what the registry says about it (its kind, options and limits), the same at
 * every level: system, application and agent. A few settings have a control of their own: the models, the wait
 * phrases, the inline markup, and whatever comes with a schema (a capability, the model settings).
 */
import type { ComponentChildren } from 'preact'
import { createContext } from 'preact'
import { useContext, useId, useState } from 'preact/hooks'

import type { Application, WaitPhrases } from '@client/core/types'
import { type CapRow, type Caps, capsFrom, newRow, rowsFrom } from '../caps'
import { modelName } from '../format'
import { t, tn } from '../i18n'
import { markupForm, markupPatch, type MarkupForm } from '../markup'
import { type SchemaField, schemaFields, withKey } from '../schemaFields'
import { capabilityOf, type Item, nameOf, optionText, unitText } from '../settings'
import { Btn, Field, Icon, Seg, Switch } from '../ui'
import { type WaitInherited, WaitPhrasesForm } from '../waitPhrases'
import { CapsTable } from './CapsTable'
import { JsonBox } from './JsonBox'
import { MarkupFields } from './MarkupFields'

type Json = Record<string, unknown>
type MarkupDef = NonNullable<Application['markup']>
const object = (v: unknown): Json => (v && typeof v === 'object' && !Array.isArray(v) ? (v as Json) : {})

/** What a control may offer that the registry does not know: the models this level can use. */
export const Choices = createContext<{ models: string[]; fallbacks?: string[]; /** Any other model may be written by its id. */ other?: boolean }>({ models: [] })

export interface ControlProps {
  item: Pick<Item, 'id' | 'kind' | 'options' | 'min' | 'max' | 'unit' | 'schema'>
  value: unknown
  /** What the level above gives, for the settings that inherit part by part. */
  inherited?: unknown
  onChange: (v: unknown) => void
  disabled?: boolean
}

/** Whether the control needs the whole width of its row. */
export const wideControl = (i: Pick<Item, 'id' | 'kind'>): boolean =>
  i.kind === 'list' || i.kind === 'map' || i.id === 'voice.prompt_rule' || i.id === 'client_tools.navigate.path_pattern'

export function SettingControl(p: ControlProps) {
  const { item, value, onChange, disabled } = p
  const name = nameOf(item.id)
  if (item.id === 'model') return <ModelPick value={typeof value === 'string' ? value : ''} name={name} disabled={disabled} onChange={onChange} />
  if (item.id === 'fallbacks') return <ModelList value={Array.isArray(value) ? (value as string[]) : []} name={name} disabled={disabled} onChange={onChange} />
  if (item.id === 'caps') return <CapsControl value={value as Caps | null} disabled={disabled} onChange={onChange} />
  if (item.id === 'markup') return <Markup value={value as MarkupDef | null} disabled={disabled} onChange={onChange} />
  if (item.id.endsWith('wait_phrases'))
    return (
      <fieldset class="bare" disabled={disabled}>
        <WaitPhrasesForm level="agent" value={value as WaitPhrases | null} inherited={waits(p.inherited)} onChange={onChange} />
      </fieldset>
    )
  if (capabilityOf(item.id)) return <Capability {...p} name={name} />
  switch (item.kind) {
    case 'bool':
      return <Switch on={value === true} aria={name} label={t(value === true ? 'inh.v.on' : 'inh.v.off')} disabled={disabled} onChange={onChange} />
    case 'enum':
      return <Choice id={item.id} options={item.options ?? []} value={String(value ?? '')} name={name} disabled={disabled} onChange={onChange} />
    case 'int':
    case 'number':
      return <NumberInput item={item} value={value} name={name} disabled={disabled} onChange={onChange} />
    case 'list':
      return item.options ? (
        <Options id={item.id} options={item.options} value={Array.isArray(value) ? (value as string[]) : item.options} disabled={disabled} onChange={onChange} />
      ) : (
        <ListInput value={Array.isArray(value) ? value : []} numbers={item.unit === '%'} name={name} disabled={disabled} onChange={onChange} />
      )
    case 'map':
      return item.schema ? (
        <SchemaForm schema={item.schema} value={object(value)} disabled={disabled} onChange={onChange} />
      ) : (
        <JsonBox value={object(value)} onChange={onChange} disabled={disabled} />
      )
    default:
      return item.id === 'voice.prompt_rule' ? (
        <textarea class="in" aria-label={name} rows={4} readOnly={disabled} value={String(value ?? '')} onInput={(e) => onChange(e.currentTarget.value)} />
      ) : (
        <input class="in" aria-label={name} readOnly={disabled} value={String(value ?? '')} onInput={(e) => onChange(e.currentTarget.value)} />
      )
  }
}

/** One of a few choices side by side, or a list when they are many. */
function Choice(p: { id: string; options: string[]; value: string; name: string; disabled?: boolean; onChange: (v: string) => void }) {
  const labels = Object.fromEntries(p.options.map((o) => [o, optionText(p.id, o)]))
  if (p.options.length <= 4) return <Seg options={p.options} value={p.value} labels={labels} label={p.name} disabled={p.disabled} onChange={p.onChange} />
  return (
    <select class="in" aria-label={p.name} value={p.value} disabled={p.disabled} onChange={(e) => p.onChange(e.currentTarget.value)}>
      {p.options.map((o) => (
        <option key={o} value={o}>
          {labels[o]}
        </option>
      ))}
    </select>
  )
}

/** A number within its limits: what is typed is kept as typed, only a valid number becomes the value. */
export function NumberInput(p: { item: Pick<Item, 'kind' | 'min' | 'max' | 'unit'>; value: unknown; name: string; id?: string; disabled?: boolean; onChange: (v: number | null) => void }) {
  const { min, max, unit, kind } = p.item
  const shown = typeof p.value === 'number' ? String(p.value) : ''
  const [text, setText] = useState(shown)
  const parsed = text.trim() === '' ? null : Number(text.replace(',', '.'))
  const bad = parsed !== null && (!Number.isFinite(parsed) || (kind === 'int' && !Number.isInteger(parsed)) || (min !== undefined && parsed < min) || (max !== undefined && parsed > max))
  const now = !bad && parsed !== null && String(parsed) !== shown ? shown : text
  const error = useId()
  return (
    <span class="numin">
      <span class="affix">
        <input
          id={p.id}
          class="in num"
          inputMode={kind === 'int' ? 'numeric' : 'decimal'}
          aria-label={p.id ? undefined : p.name}
          aria-invalid={bad ? 'true' : undefined}
          aria-describedby={bad ? error : undefined}
          readOnly={p.disabled}
          value={now}
          onInput={(e) => {
            const s = e.currentTarget.value
            setText(s)
            const n = s.trim() === '' ? null : Number(s.replace(',', '.'))
            if (n === null) p.onChange(null)
            else if (Number.isFinite(n) && (kind !== 'int' || Number.isInteger(n)) && (min === undefined || n >= min) && (max === undefined || n <= max)) p.onChange(n)
          }}
          onBlur={() => bad && setText(shown)}
        />
        {unit ? <span>{unitText(unit)}</span> : null}
      </span>
      {bad ? (
        <span class="hint bad" id={error} role="alert">
          {min !== undefined && max !== undefined ? t('inh.between', { min, max }) : min !== undefined ? t('inh.atLeast', { min }) : t('inh.aNumber')}
        </span>
      ) : null}
    </span>
  )
}

/** Any number of a few known values (file kinds, personal data types). */
export function Options(p: { id: string; options: string[]; value: string[]; disabled?: boolean; onChange: (v: string[]) => void }) {
  return (
    <div class="flags">
      {p.options.map((o) => (
        <Switch
          key={o}
          label={optionText(p.id, o)}
          on={p.value.includes(o)}
          disabled={p.disabled}
          onChange={(on) => p.onChange(p.options.filter((x) => (x === o ? on : p.value.includes(x))))}
        />
      ))}
    </div>
  )
}

/** A list written one entry at a time: Enter or a comma adds what is typed, the cross removes. */
export function ListInput(p: { value: unknown[]; name: string; id?: string; placeholder?: string; numbers?: boolean; disabled?: boolean; onChange: (v: unknown[]) => void }) {
  const [text, setText] = useState('')
  const add = () => {
    const more = text
      .split(/[,\n]/)
      .map((x) => x.trim())
      .filter(Boolean)
      .map((x) => (p.numbers ? Number(x.replace('%', '')) : x))
      .filter((x) => !(typeof x === 'number' && Number.isNaN(x)) && !p.value.includes(x))
    if (more.length) p.onChange([...p.value, ...new Set(more)])
    setText('')
  }
  return (
    <div class="listin">
      {p.value.length ? (
        <ul class="chips" aria-label={p.name}>
          {p.value.map((x) => (
            <li key={String(x)} class="tag">
              <span>{String(x)}</span>
              {p.disabled ? null : (
                <button type="button" aria-label={t('inh.removeX', { name: String(x) })} onClick={() => p.onChange(p.value.filter((y) => y !== x))}>
                  <Icon name="x" />
                </button>
              )}
            </li>
          ))}
        </ul>
      ) : p.disabled ? (
        <span class="hint">{t('inh.v.empty')}</span>
      ) : null}
      {p.disabled ? null : (
        <div class="affix">
          <input
            id={p.id}
            class="in"
            aria-label={p.id ? undefined : p.name}
            value={text}
            placeholder={p.placeholder ?? t('inh.listPh')}
            autocomplete="off"
            spellcheck={false}
            onInput={(e) => setText(e.currentTarget.value)}
            onBlur={add}
            onKeyDown={(e) => {
              if (e.key !== 'Enter' && e.key !== ',') return
              e.preventDefault()
              add()
            }}
          />
          <Btn sm disabled={!text.trim()} onClick={add}>
            {t('inh.add')}
          </Btn>
        </div>
      )}
    </div>
  )
}

const OTHER = '…'
/** One of the known models; where the level allows it, any other one by its id. */
export function ModelSelect(p: { value: string; models: string[]; label: string; empty: string; disabled?: boolean; onPick: (v: string) => void }) {
  const { other } = useContext(Choices)
  const [typing, setTyping] = useState(false)
  const [text, setText] = useState('')
  const done = () => {
    if (text.trim()) p.onPick(text.trim())
    setText('')
    setTyping(false)
  }
  if (typing || !p.models.length)
    return (
      <span class="affix">
        <input
          class="in mono"
          aria-label={p.label}
          readOnly={p.disabled}
          value={typing ? text : text || p.value}
          placeholder={t('inh.modelPh')}
          ref={(el) => {
            if (typing) el?.focus()
          }}
          onInput={(e) => setText(e.currentTarget.value)}
          onBlur={done}
          onKeyDown={(e) => e.key === 'Enter' && (e.preventDefault(), done())}
        />
      </span>
    )
  const all = !p.value || p.models.includes(p.value) ? p.models : [p.value, ...p.models]
  return (
    <select class="in" aria-label={p.label} value={p.value} disabled={p.disabled} onChange={(e) => (e.currentTarget.value === OTHER ? setTyping(true) : p.onPick(e.currentTarget.value))}>
      {p.value ? null : <option value="">{p.empty}</option>}
      {all.map((m) => (
        <option key={m} value={m}>
          {modelName(m)}
        </option>
      ))}
      {other ? <option value={OTHER}>{t('inh.otherModel')}</option> : null}
    </select>
  )
}

function ModelPick(p: { value: string; name: string; disabled?: boolean; onChange: (v: string) => void }) {
  const { models } = useContext(Choices)
  return <ModelSelect value={p.value} models={models} label={p.name} empty={t('ag.choosePrimary')} disabled={p.disabled} onPick={p.onChange} />
}

/** The models tried in order when the first does not answer. */
function ModelList(p: { value: string[]; name: string; disabled?: boolean; onChange: (v: string[]) => void }) {
  const c = useContext(Choices)
  const models = c.fallbacks ?? c.models
  const left = models.filter((m) => !p.value.includes(m))
  const move = (i: number) => p.onChange(p.value.map((m, k) => (k === i - 1 ? p.value[i]! : k === i ? p.value[i - 1]! : m)))
  return (
    <div class="listin">
      {p.value.length ? (
        <ol class="chain">
          {p.value.map((m, i) => (
            <li key={m}>
              <span class="ord">{i + 1}</span>
              <b style="flex:1;min-width:0">{modelName(m)}</b>
              {p.disabled ? null : (
                <span class="grip">
                  <button type="button" aria-label={`${t('ag.moveUp')}: ${modelName(m)}`} disabled={i === 0} onClick={() => move(i)}>
                    ↑
                  </button>
                  <button type="button" aria-label={t('inh.removeX', { name: modelName(m) })} onClick={() => p.onChange(p.value.filter((x) => x !== m))}>
                    ×
                  </button>
                </span>
              )}
            </li>
          ))}
        </ol>
      ) : null}
      {p.disabled || (models.length && !left.length && !c.other) ? null : (
        <ModelSelect value="" models={left} label={t('ag.addFallback')} empty={t('ag.addFallback')} onPick={(v) => v && !p.value.includes(v) && p.onChange([...p.value, v])} />
      )}
    </div>
  )
}

const NO_WAIT: WaitInherited = { enabled: false, answer_after_ms: 0, tool_after_ms: 0, repeat_ms: 0, quiet_ms: 0, phrases: {} }
const waits = (v: unknown): WaitInherited => {
  const o = object(v)
  const set = Object.fromEntries(Object.entries(o).filter(([, x]) => x != null))
  return { ...NO_WAIT, ...set, phrases: (o.phrases as Record<string, string[]> | null) ?? {} }
}

function Markup(p: { value: MarkupDef | null; disabled?: boolean; onChange: (v: unknown) => void }) {
  const [form, setForm] = useState<MarkupForm>(() => markupForm(p.value))
  const [error, setError] = useState<string | null>(null)
  const set = (next: MarkupForm) => {
    setForm(next)
    const r = markupPatch(next)
    setError(r.ok ? null : t(r.error))
    if (r.ok) p.onChange(r.markup)
  }
  return (
    <fieldset class="bare" disabled={p.disabled}>
      <MarkupFields form={form} onChange={set} />
      {error ? <p class="hint bad">{error}</p> : null}
    </fieldset>
  )
}

/** The caps an application has until it sets its own. */
function CapsControl(p: { value: Caps | null; disabled?: boolean; onChange: (v: unknown) => void }) {
  const [rows, setRows] = useState<CapRow[]>(() => rowsFrom(p.value))
  const read = capsFrom(rows)
  const set = (next: CapRow[]) => {
    setRows(next)
    const r = capsFrom(next)
    if (r.ok) p.onChange(next.length ? r.caps : null)
  }
  return (
    <fieldset class="bare" disabled={p.disabled}>
      {rows.length ? <CapsTable rows={rows} setRows={set} currency={t('inh.capsCurrency')} /> : null}
      {read.ok ? null : <p class="hint bad">{t(read.error)}</p>}
      {p.disabled ? null : (
        <Btn sm onClick={() => set([...rows, newRow(rows, rows.length ? 'subject' : 'application')])}>
          {t('limits.addCap')}
        </Btn>
      )}
    </fieldset>
  )
}

/** A capability: on or off, and its settings folded under it. */
function Capability(p: ControlProps & { name: string }) {
  const use = object(p.value)
  const on = use.enabled === true
  const config = object(use.config)
  const { fields, rest } = schemaFields(p.item.schema)
  const set = Object.keys(config).length
  return (
    <div class="capc">
      <Switch on={on} aria={p.name} label={t(on ? 'inh.v.on' : 'inh.v.off')} disabled={p.disabled} onChange={(v) => p.onChange({ ...use, enabled: v, config })} />
      {on && (fields.length || rest.length || set) ? (
        <details class="more">
          <summary>{set ? tn('inh.capSet', set) : t('inh.capSettings')}</summary>
          <SchemaForm schema={p.item.schema} value={config} disabled={p.disabled} onChange={(v) => p.onChange({ ...use, enabled: true, config: v })} />
        </details>
      ) : null}
    </div>
  )
}

/** A form from a schema. What a form cannot hold is edited in the JSON under «Advanced», which always shows it all. */
export function SchemaForm(p: { schema: unknown; value: Json; onChange: (v: Json) => void; disabled?: boolean }) {
  const { fields, rest } = schemaFields(p.schema)
  const id = useId()
  const hint = (f: SchemaField): ComponentChildren =>
    [f.help, f.default !== undefined && f.default !== null && f.default !== '' ? t('mod.default', { value: String(typeof f.default === 'boolean' ? t(f.default ? 'inh.v.on' : 'inh.v.off') : f.default) }) : ''].filter(Boolean).join(' ')
  return (
    <div class="schema">
      <div class="grid g2" style="gap:0 18px">
        {fields.map((f) => {
          const v = p.value[f.id]
          const put = (x: unknown) => p.onChange(withKey(p.value, f.id, x))
          const fid = `${id}-${f.id}`
          return (
            <Field key={f.id} label={f.required ? `${f.name} (${t('inh.required')})` : f.name} hint={hint(f) || undefined} id={f.kind === 'bool' || f.kind === 'list' || f.kind === 'enum' ? undefined : fid}>
              {f.kind === 'bool' ? (
                <Switch on={(v ?? f.default) === true} aria={f.name} label={t((v ?? f.default) === true ? 'inh.v.on' : 'inh.v.off')} disabled={p.disabled} onChange={put} />
              ) : f.kind === 'enum' ? (
                <select class="in" value={typeof v === 'string' ? v : ''} disabled={p.disabled} onChange={(e) => put(e.currentTarget.value)}>
                  <option value="">{t('mod.useDefault')}</option>
                  {f.options!.map((o) => (
                    <option key={o} value={o}>
                      {o}
                    </option>
                  ))}
                </select>
              ) : f.kind === 'int' || f.kind === 'number' ? (
                <NumberInput id={fid} item={f} name={f.name} value={v} disabled={p.disabled} onChange={put} />
              ) : f.kind === 'list' ? (
                f.options ? (
                  <Options id={f.id} options={f.options} value={Array.isArray(v) ? (v as string[]) : Array.isArray(f.default) ? (f.default as string[]) : []} disabled={p.disabled} onChange={put} />
                ) : (
                  <ListInput name={f.name} value={Array.isArray(v) ? v : []} disabled={p.disabled} onChange={(x) => put(x.length ? x : undefined)} />
                )
              ) : (
                <input id={fid} class="in" value={typeof v === 'string' ? v : ''} readOnly={p.disabled} onInput={(e) => put(e.currentTarget.value)} />
              )}
            </Field>
          )
        })}
      </div>
      {rest.length ? <p class="hint">{t('inh.onlyJson', { names: rest.join(', ') })}</p> : null}
      <JsonBox value={p.value} onChange={p.onChange} disabled={p.disabled} />
    </div>
  )
}
