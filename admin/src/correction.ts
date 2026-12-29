/**
 * Correcting an agent's proposal before approving it (an approval step with `edit`): the control each field of the
 * agent's output schema gets, what the approver changed, and what the decision sends (the changed fields only, or the
 * whole text of an agent that answers text).
 */

type Json = Record<string, unknown>

export type FieldControl = 'select' | 'text' | 'textarea' | 'number' | 'switch' | 'group' | 'json'

export interface Change {
  field: string
  before: unknown
  after: unknown
}

const isObj = (v: unknown): v is Json => typeof v === 'object' && v !== null && !Array.isArray(v)

/** A string at least this long is edited in a text area. */
export const LONG_TEXT = 500

/** The schema's types, without `null`. */
const types = (prop: Json): string[] => (Array.isArray(prop.type) ? prop.type : [prop.type]).filter((x): x is string => typeof x === 'string' && x !== 'null')

/** Whether a field may be emptied (`null` among its types or its choices). */
export const nullable = (prop: unknown): boolean =>
  isObj(prop) && ((Array.isArray(prop.type) && prop.type.includes('null')) || prop.type === 'null' || (Array.isArray(prop.enum) && prop.enum.includes(null)))

/** The control of a field of the schema; anything without a simpler control is edited as JSON. */
export function fieldControl(prop: unknown): FieldControl {
  if (!isObj(prop)) return 'json'
  if (Array.isArray(prop.enum)) return 'select'
  const [type] = types(prop)
  if (type === 'string') return prop.format === 'textarea' || (typeof prop.maxLength === 'number' && prop.maxLength >= LONG_TEXT) ? 'textarea' : 'text'
  if (type === 'integer' || type === 'number') return 'number'
  if (type === 'boolean') return 'switch'
  if (type === 'object' && isObj(prop.properties)) return 'group'
  return 'json'
}

/** The properties of an object schema, in order. */
export const propsOf = (schema: unknown): Array<[string, Json]> =>
  isObj(schema) && isObj(schema.properties) ? Object.entries(schema.properties).filter((e): e is [string, Json] => isObj(e[1])) : []

/** The names a schema gives its fields (`title`), for who reads them; a field without one keeps its own name. */
export const labelsOf = (schema: unknown): Record<string, string> =>
  Object.fromEntries(propsOf(schema).flatMap(([name, prop]) => (typeof prop.title === 'string' && prop.title ? [[name, prop.title]] : [])))

/** Whether the schema is a text answer's (`{ type: 'string' }`). */
export const isText = (schema: unknown): boolean => isObj(schema) && schema.type === 'string'

const same = (a: unknown, b: unknown): boolean => JSON.stringify(a) === JSON.stringify(b)

/** The top-level fields that changed between the proposal and the correction (`text` for a text answer). */
export function diffValues(before: unknown, after: unknown): Change[] {
  if (!isObj(before) || !isObj(after)) return same(before, after) ? [] : [{ field: 'text', before, after }]
  const keys = [...Object.keys(before), ...Object.keys(after).filter((k) => !(k in before))]
  return keys.filter((k) => !same(before[k], after[k])).map((field) => ({ field, before: before[field], after: after[field] }))
}

/** What the decision sends: the changed fields only, or the whole text. */
export function changedValues(before: unknown, after: unknown): Json | string {
  if (typeof after === 'string') return after
  return Object.fromEntries(diffValues(before, after).map((c) => [c.field, c.after]))
}

/** A value as the list of changes shows it. */
export const shownValue = (v: unknown): string => (v === undefined ? '' : typeof v === 'string' ? v : JSON.stringify(v))

/** What a field's input reads: a value to put in the draft, or `ok: false` when it cannot go to the service. */
export type Read = { ok: true; value: unknown } | { ok: false }

/** A number input: empty is null on a nullable field and invalid otherwise (never `undefined`, which JSON drops). */
export function readNumber(raw: string, isNullable: boolean): Read {
  if (raw.trim() === '') return isNullable ? { ok: true, value: null } : { ok: false }
  const n = Number(raw)
  return Number.isFinite(n) ? { ok: true, value: n } : { ok: false }
}

/** A JSON field: what does not parse is invalid, so the last value that did is never sent in its place. */
export function readJson(raw: string): Read {
  try {
    return { ok: true, value: JSON.parse(raw) }
  } catch {
    return { ok: false }
  }
}
