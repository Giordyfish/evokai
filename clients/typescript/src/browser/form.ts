/**
 * A form of the page, filled by the person and the agent together (the agent's `client_tools.forms`).
 *
 * The form is sent with each message; the agent proposes values, which are written in the page where the person sees
 * and corrects them. A field the person is typing in, or changed after the agent last read it, is left as it is. The
 * agent never submits: that is the person's.
 */

export type FormValue = string | number | boolean | string[] | null

export type FormFieldType =
  | 'text'
  | 'long_text'
  | 'email'
  | 'phone'
  | 'url'
  | 'number'
  | 'date'
  | 'time'
  | 'datetime'
  | 'boolean'
  | 'choice'
  | 'choices'

/** A field as the agent sees it. Dates are `2027-01-31`, times `09:30`, dates with a time `2027-01-31T09:30`. */
export interface FormField {
  name: string
  label?: string
  type?: FormFieldType
  value?: FormValue
  /** The agent may write it (default true); false: it only reads it. */
  write?: boolean
  required?: boolean
  hint?: string
  options?: Array<{ value: string; label?: string }>
  min?: number | string
  max?: number | string
  max_length?: number
}

/** The form as it is now. At most 100 fields and 32 KB. */
export interface FormState {
  id?: string
  title?: string
  fields: FormField[]
}

/** A form of the page the agent can help with (`EvokaiSession.setForm`); `bindForm` makes one from a `<form>`. */
export interface PageForm {
  /** The form now; null while it is not on the page. */
  read(): FormState | null
  /** Write the values the agent proposes (only fields the person is not busy with). */
  write(values: Record<string, FormValue>): void | Promise<void>
  /** The field the person is typing in, if any. */
  editing?(): string | null | undefined
}

/** What a write did, as the agent is told. */
export interface FormWrite {
  written: string[]
  /** Fields left as the person has them: `typing` in it now, or `changed` since the agent last read it. */
  kept: Array<{ name: string; why: 'typing' | 'changed' }>
  values: Record<string, FormValue>
}

/** What the forms' fields hold, by name. */
export const formValues = (s: FormState): Record<string, FormValue> => Object.fromEntries(s.fields.map((f) => [f.name, f.value ?? null]))

const same = (a: FormValue | undefined, b: FormValue | undefined): boolean => JSON.stringify(a ?? null) === JSON.stringify(b ?? null) || String(a ?? '') === String(b ?? '')

/**
 * Write the agent's values where the person is not: `told` is what the agent last read. Returns what was written and
 * what was left, with what the form holds now.
 */
export async function fillForm(form: PageForm, values: Record<string, FormValue>, told: Record<string, FormValue>): Promise<FormWrite> {
  const before = form.read()
  if (!before) throw new Error('No form is open on the page.')
  const now = formValues(before)
  const may = new Set(before.fields.filter((f) => f.write !== false).map((f) => f.name))
  const typing = form.editing?.() ?? null
  const kept: FormWrite['kept'] = []
  const put: Record<string, FormValue> = {}
  for (const [name, v] of Object.entries(values)) {
    if (!may.has(name)) throw new Error(`The form has no field ${name} to write.`)
    if (same(now[name], v)) continue
    if (name === typing) kept.push({ name, why: 'typing' })
    else if (name in told && !same(now[name], told[name])) kept.push({ name, why: 'changed' })
    else put[name] = v
  }
  if (Object.keys(put).length) await form.write(put)
  const after = form.read()
  return { written: Object.keys(put), kept, values: after ? formValues(after) : now }
}

export interface BindFormOptions {
  /** What the form is about, for the agent (default: its label, legend or first heading). */
  title?: string
  /** Which fields the agent sees, and whether it may write them: `false` hides one, `'read'` lets it only read it. */
  fields?: (name: string, element: HTMLElement) => boolean | 'read'
}

type Control = HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement

const NEVER = new Set(['password', 'hidden', 'file', 'submit', 'button', 'reset', 'image', 'color'])
const PRIVATE = /(^|\s)(cc-|one-time-code|current-password|new-password)/
const TYPES: Record<string, FormFieldType> = {
  tel: 'phone',
  email: 'email',
  url: 'url',
  number: 'number',
  range: 'number',
  date: 'date',
  time: 'time',
  'datetime-local': 'datetime',
}
const MAX_VALUE = 4000
const MAX_FIELDS = 100

const clip = (s: string | null | undefined, n: number): string => (s ?? '').replace(/\s+/g, ' ').trim().slice(0, n)

function byIds(el: Element, attribute: string): string {
  const ids = el.getAttribute(attribute)?.split(/\s+/) ?? []
  const root = el.getRootNode() as Document | ShadowRoot
  return ids.map((id) => root.getElementById?.(id)?.textContent ?? '').join(' ')
}

/** A label's own words, without the control inside it. */
function labelOf(el: HTMLElement): string {
  const label = (el as HTMLInputElement).labels?.[0]
  let text = ''
  if (label) {
    const copy = label.cloneNode(true) as HTMLElement
    for (const x of copy.querySelectorAll('input,select,textarea,button')) x.remove()
    text = copy.textContent ?? ''
  }
  return clip(text || el.getAttribute('aria-label') || byIds(el, 'aria-labelledby') || el.getAttribute('placeholder'), 200)
}

const groupLabel = (el: Element): string => clip(el.closest('fieldset')?.querySelector('legend')?.textContent ?? byIds(el.closest('[role=group],[role=radiogroup]') ?? el, 'aria-labelledby'), 200)

const num = (s: string): number | string => (s.trim() !== '' && Number.isFinite(Number(s)) ? Number(s) : s)

/**
 * Bind a `<form>` of the page: its named controls become the agent's fields, with their labels, limits and options.
 * Never sent: passwords, hidden and file fields, payment cards and one-time codes (`autocomplete`), disabled fields and
 * what has `data-evokai-ignore`; a read-only field, or one with `data-evokai-read`, is only read. A value the agent
 * writes fires `input` and `change` like typing (React and the others see it), and marks the control with
 * `data-evokai-filled` until the person changes it.
 */
export function bindForm(form: HTMLFormElement, options: BindFormOptions = {}): PageForm {
  let writing = false
  const touched = (e: Event) => {
    if (!writing) (e.target as Element).removeAttribute?.('data-evokai-filled')
  }
  form.addEventListener('input', touched)
  form.addEventListener('change', touched)

  const controls = (): Map<string, Control[]> => {
    const out = new Map<string, Control[]>()
    for (const el of Array.from(form.elements) as Control[]) {
      if (!el.name || !('value' in el) || el.tagName === 'BUTTON' || el.tagName === 'OUTPUT' || NEVER.has(el.type) || el.matches(':disabled')) continue
      if (PRIVATE.test(el.getAttribute('autocomplete') ?? '') || el.closest('[data-evokai-ignore]') || /[\s"'<>|]/.test(el.name) || el.name.length > 100) continue
      if (options.fields?.(el.name, el) === false) continue
      out.set(el.name, [...(out.get(el.name) ?? []), el])
      if (out.size > MAX_FIELDS) {
        out.delete(el.name)
        break
      }
    }
    return out
  }

  const field = (name: string, els: Control[]): FormField => {
    const el = els[0] as Control
    const only = options.fields?.(name, el) === 'read' || !!(el as HTMLInputElement).readOnly || !!el.closest('[data-evokai-read]')
    const shared: FormField = { name, write: !only, ...(el.required ? { required: true } : {}) }
    const hint = clip(byIds(el, 'aria-describedby') || el.getAttribute('title'), 300)
    if (hint) shared.hint = hint
    if (el.type === 'radio' || (el.type === 'checkbox' && els.length > 1)) {
      const on = els.filter((x) => (x as HTMLInputElement).checked).map((x) => x.value)
      return {
        ...shared,
        type: el.type === 'radio' ? 'choice' : 'choices',
        label: groupLabel(el) || name,
        options: els.slice(0, 200).map((x) => ({ value: x.value.slice(0, 200), label: labelOf(x) || x.value.slice(0, 200) })),
        value: el.type === 'radio' ? (on[0] ?? null) : on,
      }
    }
    const label = labelOf(el) || name
    if (el.type === 'checkbox') return { ...shared, label, type: 'boolean', value: (el as HTMLInputElement).checked }
    if (el instanceof HTMLSelectElement) {
      const listed = Array.from(el.options).filter((o) => o.value !== '' && !o.disabled)
      return {
        ...shared,
        label,
        type: el.multiple ? 'choices' : 'choice',
        // More than the agent can be given: it may not choose among the ones it does not see.
        write: !only && listed.length <= 200,
        options: listed.slice(0, 200).map((o) => ({ value: o.value.slice(0, 200), label: clip(o.label, 200) })),
        value: el.multiple ? Array.from(el.selectedOptions).map((o) => o.value) : el.value || null,
      }
    }
    const type = TYPES[el.type] ?? (el.tagName === 'TEXTAREA' ? 'long_text' : 'text')
    const long = el.value.length > MAX_VALUE
    const { min, max } = el as HTMLInputElement
    return {
      ...shared,
      label,
      type,
      ...(long ? { write: false } : {}),
      ...(el.maxLength > 0 ? { max_length: el.maxLength } : {}),
      ...(min ? { min: num(min) } : {}),
      ...(max ? { max: num(max) } : {}),
      value: el.value === '' ? null : type === 'number' ? num(el.value) : el.value.slice(0, MAX_VALUE),
    }
  }

  const set = (el: Control, v: string) => {
    // Through the element's own setter: React keeps a copy of the value on the instance and would miss it.
    const proto = Object.getPrototypeOf(el) as object
    const own = Object.getOwnPropertyDescriptor(proto, 'value')?.set
    if (own) own.call(el, v)
    else el.value = v
    el.dispatchEvent(new Event('input', { bubbles: true, composed: true }))
    el.dispatchEvent(new Event('change', { bubbles: true, composed: true }))
  }

  return {
    read() {
      if (!form.isConnected) return null
      const fields = [...controls()].map(([name, els]) => field(name, els))
      if (!fields.length) return null
      const title = clip(
        options.title ?? (form.getAttribute('aria-label') || byIds(form, 'aria-labelledby') || form.querySelector('h1,h2,h3,h4,legend')?.textContent),
        200,
      )
      return { id: clip(form.getAttribute('id') || form.getAttribute('name'), 100) || 'form', ...(title ? { title } : {}), fields }
    },
    write(values) {
      const now = controls()
      writing = true
      try {
        for (const [name, v] of Object.entries(values)) {
          const els = now.get(name) ?? []
          const el = els[0]
          if (!el) continue
          if (el.type === 'radio' || el.type === 'checkbox') {
            const wanted = (x: Control) => (els.length === 1 && el.type === 'checkbox' ? v === true : Array.isArray(v) ? v.includes(x.value) : x.value === v)
            for (const x of els as HTMLInputElement[]) {
              if (x.checked === wanted(x)) continue
              // A radio is never pressed off: emptying a group has no press of its own.
              if (x.type === 'radio' && !wanted(x)) {
                if (v === null) x.checked = false
              } else x.click()
              x.setAttribute('data-evokai-filled', '')
            }
            continue
          }
          if (el instanceof HTMLSelectElement && el.multiple) {
            for (const o of Array.from(el.options)) o.selected = Array.isArray(v) && v.includes(o.value)
            el.dispatchEvent(new Event('input', { bubbles: true, composed: true }))
            el.dispatchEvent(new Event('change', { bubbles: true, composed: true }))
          } else set(el, v === null ? '' : String(v))
          el.setAttribute('data-evokai-filled', '')
        }
      } finally {
        writing = false
      }
    },
    editing() {
      const at = (form.getRootNode() as Document | ShadowRoot).activeElement as Control | null
      return at && at !== (document.body as unknown) && form.contains(at) && at.name ? at.name : null
    },
  }
}
