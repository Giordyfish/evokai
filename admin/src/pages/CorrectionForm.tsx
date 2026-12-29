/**
 * The approver's correction of an agent's proposal, as a form generated from the agent's output schema: a choice is a
 * select, a short text an input, a long one a text area, a number a number input, a yes/no a switch, an object its own
 * group of fields, anything else JSON. Fields outside `fields` are shown but not editable; a text answer is one text
 * area. Each field shows the service's problem with it, if any.
 */
import type { ComponentChildren } from 'preact'
import { useState } from 'preact/hooks'

import { fieldControl, isText, labelsOf, nullable, propsOf, readJson, readNumber, shownValue, type Change } from '../correction'
import { Field, Switch } from '../ui'
import { t } from '../i18n'

type Json = Record<string, unknown>

const isObj = (v: unknown): v is Json => typeof v === 'object' && v !== null && !Array.isArray(v)

/** The service's problems (`path: message`) of one field, or of everything for a text answer. */
const problemOf = (problems: string[], path: string): string | null =>
  problems
    .filter((p) => p.startsWith(`${path}:`) || p.startsWith(`${path}.`))
    .map((p) => p.slice(p.indexOf(':') + 1).trim())
    .join('. ') || null

export function CorrectionForm(p: {
  schema: unknown
  fields: string[] | null
  proposal: unknown
  value: unknown
  onChange: (v: unknown) => void
  problems: string[]
  idPrefix: string
  /** Told when a field holds what cannot be sent (a cleared required number, JSON that does not parse). */
  onValidity: (path: string, ok: boolean) => void
}) {
  if (isText(p.schema)) {
    const id = `${p.idPrefix}-text`
    return (
      <Field label={<code>text</code>} id={id} changed={p.value !== p.proposal} error={problemOf(p.problems, 'text')}>
        <textarea id={id} class="in prose" rows={8} value={typeof p.value === 'string' ? p.value : ''} onInput={(e) => p.onChange(e.currentTarget.value)} />
      </Field>
    )
  }
  return (
    <Group
      schema={p.schema}
      editable={(name) => p.fields === null || p.fields.includes(name)}
      proposal={isObj(p.proposal) ? p.proposal : {}}
      value={isObj(p.value) ? p.value : {}}
      onChange={p.onChange}
      problems={p.problems}
      path=""
      idPrefix={p.idPrefix}
      onValidity={p.onValidity}
    />
  )
}

function Group(p: {
  schema: unknown
  editable: (name: string) => boolean
  proposal: Json
  value: Json
  onChange: (v: Json) => void
  problems: string[]
  path: string
  idPrefix: string
  onValidity: (path: string, ok: boolean) => void
}) {
  const set = (name: string, v: unknown) => p.onChange({ ...p.value, [name]: v })
  const labels = labelsOf(p.schema)
  return (
    <div class="corr">
      {propsOf(p.schema).map(([name, prop]) => {
        const path = p.path ? `${p.path}.${name}` : name
        const id = `${p.idPrefix}-${path.replace(/\./g, '-')}`
        const value = p.value[name]
        const before = p.proposal[name]
        const label = labels[name] ?? <code>{name}</code>
        const hint = typeof prop.description === 'string' ? prop.description : undefined
        const changed = JSON.stringify(value) !== JSON.stringify(before)
        const error = problemOf(p.problems, path)
        if (!p.editable(name))
          return (
            <Field key={name} label={label} hint={t('ap.readOnly')}>
              <span class="corr-ro">{shownValue(value) || t('ap.emptyValue')}</span>
            </Field>
          )
        const control = fieldControl(prop)
        if (control === 'group')
          return (
            <Field key={name} label={label} hint={hint} changed={changed} error={error}>
              <Group
                schema={prop}
                editable={() => true}
                proposal={isObj(before) ? before : {}}
                value={isObj(value) ? value : {}}
                onChange={(v) => set(name, v)}
                problems={p.problems}
                path={path}
                idPrefix={p.idPrefix}
                onValidity={p.onValidity}
              />
            </Field>
          )
        if (control === 'switch')
          return (
            <Field key={name} label={label} hint={hint} changed={changed} error={error}>
              <Switch on={value === true} onChange={(v) => set(name, v)} aria={labels[name] ?? name} />
            </Field>
          )
        if (control === 'select') {
          const options = (Array.isArray(prop.enum) ? prop.enum : []).filter((o) => o !== null)
          return (
            <Field key={name} label={label} id={id} hint={hint} changed={changed} error={error}>
              <select
                id={id}
                class="in"
                value={value === null || value === undefined ? '' : JSON.stringify(value)}
                onChange={(e) => set(name, e.currentTarget.value === '' ? null : JSON.parse(e.currentTarget.value))}
              >
                {nullable(prop) || value === undefined || value === null ? <option value="">{t('ap.emptyValue')}</option> : null}
                {options.map((o) => (
                  <option key={JSON.stringify(o)} value={JSON.stringify(o)}>
                    {String(o)}
                  </option>
                ))}
              </select>
            </Field>
          )
        }
        if (control === 'number')
          return (
            <NumberField
              key={name}
              id={id}
              label={label}
              hint={hint}
              value={value}
              integer={prop.type === 'integer' || (Array.isArray(prop.type) && prop.type.includes('integer'))}
              nullable={nullable(prop)}
              changed={changed}
              error={error}
              onChange={(v) => set(name, v)}
              onValidity={(ok) => p.onValidity(path, ok)}
            />
          )
        if (control === 'text' || control === 'textarea') {
          const text = typeof value === 'string' ? value : ''
          const onInput = (v: string) => set(name, v === '' && nullable(prop) ? null : v)
          return (
            <Field key={name} label={label} id={id} hint={hint} changed={changed} error={error}>
              {control === 'text' ? (
                <input id={id} class="in" value={text} maxLength={typeof prop.maxLength === 'number' ? prop.maxLength : undefined} onInput={(e) => onInput(e.currentTarget.value)} />
              ) : (
                <textarea id={id} class="in prose" rows={5} value={text} onInput={(e) => onInput(e.currentTarget.value)} />
              )}
            </Field>
          )
        }
        return <JsonField key={name} id={id} label={label} hint={hint} value={value} changed={changed} error={error} onChange={(v) => set(name, v)} onValidity={(ok) => p.onValidity(path, ok)} />
      })}
    </div>
  )
}

type FieldProps = {
  id: string
  label: ComponentChildren
  hint?: string
  value: unknown
  changed: boolean
  error: string | null
  onChange: (v: unknown) => void
  onValidity: (ok: boolean) => void
}

/** A number: what is typed stays as typed; a cleared required number blocks the approval instead of vanishing. */
function NumberField(p: FieldProps & { integer: boolean; nullable: boolean }) {
  const [text, setText] = useState(() => (typeof p.value === 'number' ? String(p.value) : ''))
  const [bad, setBad] = useState(false)
  return (
    <Field label={p.label} id={p.id} hint={p.hint} changed={p.changed} error={bad ? t('ap.enterNumber') : p.error}>
      <input
        id={p.id}
        class="in"
        type="number"
        step={p.integer ? 1 : 'any'}
        value={text}
        placeholder={p.nullable ? t('ap.emptyValue') : undefined}
        onInput={(e) => {
          const raw = e.currentTarget.value
          setText(raw)
          const read = readNumber(raw, p.nullable)
          if (read.ok) p.onChange(read.value)
          setBad(!read.ok)
          p.onValidity(read.ok)
        }}
      />
    </Field>
  )
}

/** A field edited as JSON: what is typed stays as typed; while it does not parse, the approval waits. */
function JsonField(p: FieldProps) {
  const [text, setText] = useState(() => (p.value === undefined ? '' : JSON.stringify(p.value, null, 2)))
  const [bad, setBad] = useState(false)
  return (
    <Field label={p.label} id={p.id} hint={p.hint} changed={p.changed} error={bad ? t('ap.invalidJson') : p.error}>
      <textarea
        id={p.id}
        class="in corr-json"
        rows={4}
        value={text}
        onInput={(e) => {
          const raw = e.currentTarget.value
          setText(raw)
          const read = readJson(raw)
          if (read.ok) p.onChange(read.value)
          setBad(!read.ok)
          p.onValidity(read.ok)
        }}
      />
    </Field>
  )
}

/** The changes, before and after, as the approver sees them before deciding and on a decided approval. */
export function Changes({ changes, schema }: { changes: Change[]; schema?: unknown }) {
  const labels = labelsOf(schema)
  if (!changes.length) return <p class="hint">{t('ap.noChanges')}</p>
  return (
    <>
      <p class="hint">{t('ap.changes')}</p>
      <dl class="apdet corr-diff">
        {changes.map((c) => [
          <dt key={`k${c.field}`}>
            {labels[c.field] ?? <code>{c.field}</code>}
          </dt>,
          <dd key={`v${c.field}`}>
            <del>{shownValue(c.before) || t('ap.emptyValue')}</del> <ins>{shownValue(c.after) || t('ap.emptyValue')}</ins>
          </dd>,
        ])}
      </dl>
    </>
  )
}
