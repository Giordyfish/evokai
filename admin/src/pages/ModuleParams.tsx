/**
 * Values as a form, generated from their JSON Schema: the parameters of a prompt module, the input of a run, the
 * options of a workflow. A choice is a select, a yes/no a switch, a short text an input with its limit, a long one a
 * text area, a number a number input, a multi-choice a row of switches, a list of objects a table of rows to add and
 * remove. A property outside the subset is not rendered: the page shows the service's check instead.
 */
import { choices, controlFor, propsOf, unsupportedParams } from '../modules'
import { Btn, Field, Icon, Switch } from '../ui'
import { t } from '../i18n'

type Values = Record<string, unknown>

/** The text of a default, as the form shows it next to an empty control. */
const shown = (v: unknown): string => (Array.isArray(v) ? v.join(', ') : v === true ? t('mod.yes') : v === false ? t('mod.no') : String(v ?? ''))

interface Props {
  schema: unknown
  values: Values
  onChange: (v: Values) => void
  disabled?: boolean
  idPrefix?: string
  /** What is wrong with the value at a path (`offices[1].address`). */
  problem?: (path: string) => string | null
  /** Where these values are, in the paths `problem` reads. */
  path?: string
  /** What to say of the properties no control can hold (default: a module may not declare them). */
  others?: (names: string) => string
}

export function ParamsForm(p: Props) {
  const set = (name: string, v: unknown) => {
    const next = { ...p.values }
    if (v === undefined || v === '') delete next[name]
    else next[name] = v
    p.onChange(next)
  }
  const bad = unsupportedParams(p.schema)
  const props = propsOf(p.schema)
  if (!props.length) return <p class="hint">{t('mod.noParams')}</p>
  return (
    <div class="grid g2" style="gap:0 14px">
      {props.map(([name, prop]) => {
        const control = controlFor(prop)
        if (!control) return null
        const id = `${p.idPrefix ?? 'mp'}-${name}`
        const value = p.values[name]
        const def = prop.default
        const title = typeof prop.title === 'string' && prop.title ? prop.title : null
        const at = p.path ? `${p.path}.${name}` : name
        const common = {
          label: title ?? <code>{name}</code>,
          hint: [typeof prop.description === 'string' ? prop.description : '', def !== undefined ? t('mod.default', { value: shown(def) }) : ''].filter(Boolean).join(', ') || undefined,
          error: p.problem?.(at) ?? null,
        }
        const maxLength = typeof prop.maxLength === 'number' ? prop.maxLength : undefined
        if (control === 'rows') return <Rows key={name} form={p} id={id} at={at} title={title ?? name} hint={common.hint} error={common.error} prop={prop} value={value} onChange={(v) => set(name, v)} />
        if (control === 'select')
          return (
            <Field key={name} {...common} id={id}>
              <select id={id} class="in" value={typeof value === 'string' ? value : ''} disabled={p.disabled} onChange={(e) => set(name, e.currentTarget.value)}>
                <option value="">{t('mod.useDefault')}</option>
                {choices(prop).map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </Field>
          )
        if (control === 'switch')
          return (
            <Field key={name} {...common}>
              <Switch on={value === undefined ? def === true : value === true} disabled={p.disabled} onChange={(v) => set(name, v)} aria={title ?? name} />
            </Field>
          )
        if (control === 'number')
          return (
            <Field key={name} {...common} id={id}>
              <input
                id={id}
                class="in"
                type="number"
                min={typeof prop.minimum === 'number' ? prop.minimum : undefined}
                max={typeof prop.maximum === 'number' ? prop.maximum : undefined}
                step={prop.type === 'integer' ? 1 : 'any'}
                value={typeof value === 'number' ? String(value) : ''}
                disabled={p.disabled}
                onInput={(e) => set(name, e.currentTarget.value === '' ? undefined : Number(e.currentTarget.value))}
              />
            </Field>
          )
        if (control === 'multi') {
          const picked = Array.isArray(value) ? (value as string[]) : Array.isArray(def) ? (def as string[]) : []
          return (
            <Field key={name} {...common}>
              <div class="flags">
                {choices(prop).map((c) => (
                  <Switch
                    key={c}
                    label={c}
                    on={picked.includes(c)}
                    disabled={p.disabled}
                    onChange={(on) => set(name, on ? [...picked, c] : picked.filter((x) => x !== c))}
                  />
                ))}
              </div>
            </Field>
          )
        }
        const text = { id, maxLength, value: typeof value === 'string' ? value : '', disabled: p.disabled }
        return (
          <div key={name} class={control === 'area' && !p.path?.endsWith(']') ? 'span2' : undefined}>
            <Field {...common} id={id}>
              {control === 'area' ? (
                <textarea {...text} class={p.path?.endsWith(']') ? 'in' : 'in prose'} rows={p.path?.endsWith(']') ? 1 : 4} onInput={(e) => set(name, e.currentTarget.value)} />
              ) : (
                <input {...text} class="in" onInput={(e) => set(name, e.currentTarget.value)} />
              )}
            </Field>
          </div>
        )
      })}
      {bad.length ? <p class="hint">{(p.others ?? ((names) => t('mod.unsupported', { names })))(bad.join(', '))}</p> : null}
    </div>
  )
}

/** A list of objects: a card for each row, with the row's own fields. */
function Rows(p: {
  form: Props
  id: string
  at: string
  title: string
  hint?: string
  error: string | null
  prop: Record<string, unknown>
  value: unknown
  onChange: (rows: Values[]) => void
}) {
  const rows = Array.isArray(p.value) ? (p.value as Values[]) : []
  const max = typeof p.prop.maxItems === 'number' ? p.prop.maxItems : Infinity
  // A row is called by its first text (`name`, as a rule), or by its number.
  const first = propsOf(p.prop.items)[0]?.[0] ?? ''
  const nameOf = (row: Values, i: number) => (typeof row[first] === 'string' && row[first] ? String(row[first]) : t('mod.row', { n: i + 1 }))
  return (
    <section class="prows span2" aria-labelledby={`${p.id}-t`}>
      <h3 id={`${p.id}-t`}>{p.title}</h3>
      {p.hint ? <p class="hint">{p.hint}</p> : null}
      {p.error ? (
        <p class="hint bad" role="alert">
          {p.error}
        </p>
      ) : null}
      {rows.map((row, i) => (
        <div key={i} class="card pad prow" role="group" aria-label={nameOf(row, i)}>
          <ParamsForm
            schema={p.prop.items}
            values={row}
            onChange={(v) => p.onChange(rows.map((x, n) => (n === i ? v : x)))}
            disabled={p.form.disabled}
            idPrefix={`${p.id}-${i}`}
            problem={p.form.problem}
            path={`${p.at}[${i}]`}
          />
          {p.form.disabled ? null : (
            <button type="button" class="btn sq sm ghost prow-x" aria-label={t('mod.removeRow', { name: nameOf(row, i) })} title={t('mod.removeRow', { name: nameOf(row, i) })} onClick={() => p.onChange(rows.filter((_, n) => n !== i))}>
              <Icon name="trash" />
            </button>
          )}
        </div>
      ))}
      {p.form.disabled || rows.length >= max ? null : (
        <Btn sm onClick={() => p.onChange([...rows, {}])}>
          <Icon name="add" />
          {t('mod.addRow')}
        </Btn>
      )}
    </section>
  )
}
