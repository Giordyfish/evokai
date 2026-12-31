/** Fields in the conversation's language: texts, numbers, days and times, choices, and what is wrong in them. */
import type { ComponentChildren, VNode } from 'preact'
import { useId, useRef, useState } from 'preact/hooks'

import { isoDay, readDay, readTime, type Format } from './format'
import { fill, Ic, useKit, type Kit } from './kit'
import { Month } from './month'

export type FieldType = 'text' | 'long_text' | 'email' | 'tel' | 'url' | 'number' | 'date' | 'time' | 'datetime' | 'choice' | 'choices' | 'checkbox'
export type Value = string | string[] | boolean

export interface FieldSpec {
  name: string
  label: string
  type: FieldType
  required?: boolean
  value?: unknown
  options?: string[]
  min?: string | number | null
  max?: string | number | null
  hint?: string
  max_length?: number
}

/** What a field starts with, as it is edited: a day and a time stay as the service wrote them. */
export function initial(s: FieldSpec, f: Format): Value {
  const v = s.value
  if (s.type === 'checkbox') return v === true
  if (s.type === 'choices') return Array.isArray(v) ? v.map(String) : []
  if (v === null || v === undefined) return ''
  return s.type === 'number' && typeof v === 'number' ? f.plain(v) : String(v)
}

const ISO_DAY = /^\d{4}-\d\d-\d\d$/
const ISO_TIME = /^\d\d:\d\d$/
const EXAMPLE = '2027-01-08'
const LETTERS = { d: 0, m: 1, y: 2 } as const

const bounds = (s: FieldSpec, v: string | number, say: (x: string | number) => string, { w }: Kit): string => {
  if (s.min !== null && s.min !== undefined && s.min !== '' && v < s.min) return fill(w.atLeast, { min: say(s.min) })
  if (s.max !== null && s.max !== undefined && s.max !== '' && v > s.max) return fill(w.atMost, { max: say(s.max) })
  return ''
}

/** What is wrong in a field, in words, or an empty text. */
export function problem(s: FieldSpec, v: Value, kit: Kit): string {
  const { w, f } = kit
  if (typeof v === 'boolean') return s.required && !v ? w.required : ''
  if (Array.isArray(v)) return s.required && !v.length ? w.atLeastOne : ''
  const t = v.trim()
  if (!t || t === 'T') return s.required ? w.required : ''
  switch (s.type) {
    case 'email':
      return /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(t) ? '' : w.badEmail
    case 'url':
      return /^https?:\/\/[^\s/]+\.[^\s]+$/i.test(t) ? '' : w.badUrl
    case 'number': {
      const n = f.read(t)
      return n === null ? w.badNumber : bounds(s, n, (x) => f.num(Number(x)), kit)
    }
    case 'date':
      return ISO_DAY.test(t) ? bounds(s, t, (x) => f.short(String(x)), kit) : fill(w.badDate, { example: f.digits(EXAMPLE) })
    case 'time':
      return ISO_TIME.test(t) ? bounds(s, t, (x) => f.time(String(x)), kit) : fill(w.badTime, { example: f.time('15:30') })
    case 'datetime': {
      const [d = '', h = ''] = t.split('T')
      if (!ISO_DAY.test(d)) return fill(w.badDate, { example: f.digits(EXAMPLE) })
      if (!ISO_TIME.test(h)) return fill(w.badTime, { example: f.time('15:30') })
      return bounds(s, t, (x) => f.short(String(x)), kit)
    }
    default:
      return ''
  }
}

/**
 * A field's answer in words, as the person's message has it; empty when there is nothing to say: what was proposed and the
 * person unticked or cleared is said too.
 */
export function spoken(s: FieldSpec, v: Value, { w, f }: Kit): string {
  const start = initial(s, f)
  if (typeof v === 'boolean') return v ? w.yes : s.required || start === true ? w.no : ''
  if (Array.isArray(v)) return v.join(', ') || (start as string[]).length ? v.join(', ') || w.emptied : ''
  const t = v.trim()
  if (!t || t === 'T') return start ? w.emptied : ''
  if (s.type === 'date') return f.long(t)
  if (s.type === 'time') return f.time(t)
  if (s.type === 'datetime') {
    const [d = '', h = ''] = t.split('T')
    return `${f.long(d)}, ${f.time(h)}`
  }
  if (s.type === 'number') {
    const n = f.read(t)
    return n === null ? t : f.plain(n)
  }
  return t
}

interface Input {
  id: string
  value: string
  onValue: (v: string) => void
  onBlur?: (() => void) | undefined
  bad?: boolean | undefined
  about?: string | undefined
  disabled?: boolean | undefined
  required?: boolean | undefined
}

const common = (p: Input) => ({
  id: p.id,
  disabled: p.disabled,
  ...(p.bad ? { 'aria-invalid': 'true' as const } : {}),
  ...(p.about ? { 'aria-describedby': p.about } : {}),
  ...(p.required ? { 'aria-required': 'true' as const } : {}),
})

/**
 * A day, written in the order of the conversation's language or picked from a month under the field. A browser's own
 * date field follows the browser's language instead.
 */
export function DayInput(p: Input & { min?: string | undefined; max?: string | undefined }): VNode {
  const { w, f } = useKit()
  const say = (v: string) => (ISO_DAY.test(v) ? f.digits(v) : v)
  const [text, setText] = useState(say(p.value))
  const [last, setLast] = useState(p.value)
  const [open, setOpen] = useState(false)
  const button = useRef<HTMLButtonElement>(null)
  // Changed from outside (not by what was just typed here).
  if (p.value !== last) {
    setLast(p.value)
    setText(say(p.value))
  }
  const put = (v: string) => {
    setLast(v)
    p.onValue(v)
  }
  const month = ISO_DAY.test(p.value) ? p.value : p.min && p.min > isoDay(new Date()) ? p.min : isoDay(new Date())
  const [at, setAt] = useState(month)
  const close = () => {
    setOpen(false)
    button.current?.focus()
  }
  const example = f.order
    .split('')
    .map((k) => w.dmy[LETTERS[k as 'd' | 'm' | 'y']])
    .join(f.digits(EXAMPLE).replace(/\d/g, '').trim()[0] ?? '/')
  return (
    <div
      class="c-day-in"
      onKeyDown={(e) => {
        if (e.key !== 'Escape' || !open) return
        e.preventDefault()
        e.stopPropagation()
        close()
      }}
    >
      <span class="c-combo">
        <input
          {...common(p)}
          class="c-input c-num"
          type="text"
          inputMode="numeric"
          autocomplete="off"
          placeholder={example}
          value={text}
          onInput={(e) => {
            const v = e.currentTarget.value
            setText(v)
            put(readDay(v, f) ?? v)
          }}
          onBlur={() => {
            if (ISO_DAY.test(p.value)) setText(f.digits(p.value))
            p.onBlur?.()
          }}
        />
        <button
          ref={button}
          type="button"
          class="c-ib"
          disabled={p.disabled}
          aria-label={w.openCalendar}
          aria-expanded={open}
          onClick={() => {
            setAt(month)
            setOpen(!open)
          }}
        >
          <Ic d="calendar" />
        </button>
      </span>
      {open ? (
        <Month
          value={at}
          onValue={setAt}
          min={p.min}
          max={p.max}
          focus
          onPick={(iso) => {
            setText(f.digits(iso))
            put(iso)
            close()
          }}
        />
      ) : null}
    </div>
  )
}

/** A time, written as people write it (`9`, `9:30`, `3 pm`) and shown as the language does. */
export function TimeInput(p: Input): VNode {
  const { f } = useKit()
  const say = (v: string) => (ISO_TIME.test(v) ? f.time(v) : v)
  const [text, setText] = useState(say(p.value))
  const [last, setLast] = useState(p.value)
  if (p.value !== last) {
    setLast(p.value)
    setText(say(p.value))
  }
  return (
    <input
      {...common(p)}
      class="c-input c-num"
      type="text"
      autocomplete="off"
      placeholder={f.time('09:30')}
      value={text}
      onInput={(e) => {
        const v = e.currentTarget.value
        const read = readTime(v) ?? v
        setText(v)
        setLast(read)
        p.onValue(read)
      }}
      onBlur={() => {
        setText(say(p.value))
        p.onBlur?.()
      }}
    />
  )
}

export interface Choice {
  label: string
  detail?: string
  note?: string
}

/** Options to choose, one (`radio`) or several (`checkbox`). */
export function Options({ items, value, onValue, type, disabled, name }: { items: Choice[]; value: string[]; onValue: (v: string[]) => void; type: 'radio' | 'checkbox'; disabled?: boolean | undefined; name: string }): VNode {
  return (
    <div class="c-opts">
      {items.map((x) => {
        const on = value.includes(x.label)
        return (
          <label key={x.label} class="c-opt">
            <input
              type={type}
              name={name}
              checked={on}
              disabled={disabled}
              onChange={() => onValue(type === 'radio' ? [x.label] : on ? value.filter((v) => v !== x.label) : [...value, x.label])}
            />
            <i class={type === 'checkbox' ? 'box' : ''}>
              <Ic d="check" size={12} />
            </i>
            <span>
              {x.label}
              {x.detail ? <small>{x.detail}</small> : null}
            </span>
            {x.note ? <span class="c-s c-num">{x.note}</span> : null}
          </label>
        )
      })}
    </div>
  )
}

/** Short choices side by side. */
export function Chips({ items, value, onValue, name, label, disabled }: { items: Array<{ label: string; value: string; taken?: boolean }>; value: string; onValue: (v: string) => void; name: string; label: string; disabled?: boolean | undefined }): VNode {
  const { w } = useKit()
  return (
    <fieldset>
      <legend>{label}</legend>
      <div class="c-chips">
        {items.map((x) => (
          <label key={x.value}>
            <input type="radio" name={name} checked={x.value === value} disabled={disabled || x.taken} {...(x.taken ? { 'aria-label': `${x.label}, ${w.taken}` } : {})} onChange={() => onValue(x.value)} />
            <span class="c-num">{x.label}</span>
          </label>
        ))}
      </div>
    </fieldset>
  )
}

/** A group's name, its content and what is wrong. */
function Group({ label, id, error, children }: { label: ComponentChildren; id: string; error: string; children: ComponentChildren }): VNode {
  return (
    <fieldset {...(error ? { 'aria-describedby': id } : {})}>
      <legend>{label}</legend>
      {children}
      {error ? (
        <p class="c-h bad" id={id}>
          {error}
        </p>
      ) : null}
    </fieldset>
  )
}

export interface FieldProps {
  spec: FieldSpec
  value: Value
  onValue: (v: Value) => void
  error?: string | undefined
  onBlur?: (() => void) | undefined
  disabled?: boolean | undefined
}

/** One field with its label, its hint and its error. `data-field` finds it to give it the focus. */
export function Field({ spec: s, value, onValue, error = '', onBlur, disabled }: FieldProps): VNode {
  const { w } = useKit()
  const id = useId()
  const note = error || s.hint
  const about = note || s.max_length ? `${id}h` : undefined
  const text = typeof value === 'string' ? value : ''
  const optional = s.required === false && s.type !== 'checkbox' ? <span class="c-s"> ({w.optional})</span> : null
  const input: Input = { id, value: text, onValue, onBlur, bad: !!error, about, disabled, required: !!s.required }
  if (s.type === 'choices' || s.type === 'checkbox') {
    const one = s.type === 'checkbox'
    const list = Array.isArray(value) ? value : []
    return (
      <div class="c-f" data-field={s.name}>
        <Group label={one ? <span class="c-sr">{s.label}</span> : [s.label, optional]} id={`${id}h`} error={error}>
          <Options
            items={(one ? [s.label] : (s.options ?? [])).map((label) => ({ label }))}
            value={one ? (value === true ? [s.label] : []) : list}
            onValue={(v) => onValue(one ? v.length > 0 : v)}
            type="checkbox"
            name={id}
            disabled={disabled}
          />
        </Group>
        {s.hint && !error ? <p class="c-h">{s.hint}</p> : null}
      </div>
    )
  }
  const plain = {
    ...common(input),
    value: text,
    maxLength: s.max_length,
    onInput: (e: { currentTarget: { value: string } }) => onValue(e.currentTarget.value),
    onBlur,
  }
  const [d = '', h = ''] = text.split('T')
  const lo = s.min ? String(s.min).slice(0, 10) : undefined
  const hi = s.max ? String(s.max).slice(0, 10) : undefined
  const control =
    s.type === 'long_text' ? (
      <textarea {...plain} class="c-input" />
    ) : s.type === 'choice' ? (
      <select {...common(input)} class="c-input" value={text} onChange={(e) => onValue(e.currentTarget.value)} onBlur={onBlur}>
        {text && s.required ? null : <option value="">{w.choose}</option>}
        {(s.options ?? []).map((o) => (
          <option key={o} value={o}>
            {o}
          </option>
        ))}
      </select>
    ) : s.type === 'date' ? (
      <DayInput {...input} min={lo} max={hi} />
    ) : s.type === 'time' ? (
      <TimeInput {...input} />
    ) : s.type === 'datetime' ? (
      <span class="c-two">
        <DayInput {...input} value={d} onValue={(v) => onValue(v || h ? `${v}T${h}` : '')} min={lo} max={hi} />
        <span role="group" aria-label={`${s.label}, ${w.time}`}>
          <TimeInput {...input} id={`${id}t`} value={h} onValue={(v) => onValue(d || v ? `${d}T${v}` : '')} />
        </span>
      </span>
    ) : (
      <input {...plain} class={s.type === 'number' ? 'c-input c-num' : 'c-input'} {...({ type: s.type === 'number' ? 'text' : s.type, ...(s.type === 'number' ? { inputMode: 'decimal' } : {}) } as { type: 'text' })} autocomplete="off" />
    )
  return (
    <div class="c-f" data-field={s.name}>
      <label for={id}>
        {s.label}
        {optional}
      </label>
      {control}
      {about ? (
        <p class={error ? 'c-h bad' : 'c-h'} id={about}>
          <span>{note}</span>
          {!error && s.max_length && s.type !== 'number' ? <span class="c-num">{`${fill(w.characters, { n: String(text.length), max: String(s.max_length) })}`}</span> : null}
        </p>
      ) : null}
    </div>
  )
}

/** The focus on the first field with something wrong. */
export function focusField(root: HTMLElement | null, name: string): void {
  root?.querySelector<HTMLElement>(`[data-field="${CSS.escape(name)}"] :is(input,textarea,select)`)?.focus()
}

