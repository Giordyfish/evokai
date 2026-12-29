/**
 * A JSON Schema as the fields of a form: the settings of a capability or of a model, as the service describes them.
 * A property that a form cannot hold (nested objects, a choice of shapes) is named apart and stays under the JSON.
 */
import { propsOf } from './modules'
import type { Item, Kind } from './settings'

type Json = Record<string, unknown>
const isObj = (v: unknown): v is Json => typeof v === 'object' && v !== null && !Array.isArray(v)

export interface SchemaField extends Pick<Item, 'id' | 'kind' | 'options' | 'min' | 'max' | 'default'> {
  name: string
  help: string
  required: boolean
}

/** The one shape of a property: `anyOf [x, null]` is x, a `$ref` is what it points to. */
function shape(prop: Json, defs: Json, depth = 0): Json | null {
  if (depth > 4) return null
  if (typeof prop.$ref === 'string') {
    const target = defs[prop.$ref.split('/').pop() ?? '']
    return isObj(target) ? shape({ ...target, ...(prop.description ? { description: prop.description } : {}) }, defs, depth + 1) : null
  }
  const any = prop.anyOf ?? prop.oneOf
  if (Array.isArray(any)) {
    const real = any.filter((x) => isObj(x) && x.type !== 'null') as Json[]
    if (real.length !== 1) return null
    const { anyOf: _a, oneOf: _o, ...rest } = prop
    return shape({ ...real[0], ...rest }, defs, depth + 1)
  }
  return prop
}

function kindOf(p: Json): Pick<SchemaField, 'kind' | 'options'> | null {
  if (Array.isArray(p.enum) && p.enum.every((x) => typeof x === 'string')) return { kind: 'enum', options: p.enum as string[] }
  const simple: Record<string, Kind> = { boolean: 'bool', integer: 'int', number: 'number', string: 'text' }
  if (typeof p.type === 'string' && simple[p.type]) return { kind: simple[p.type]! }
  if (p.type === 'array' && isObj(p.items) && p.items.type === 'string') {
    const options = Array.isArray(p.items.enum) ? (p.items.enum as string[]) : undefined
    return options ? { kind: 'list', options } : { kind: 'list' }
  }
  return null
}

const words = (name: string): string => {
  const s = name.replace(/_/g, ' ')
  return s.charAt(0).toUpperCase() + s.slice(1)
}

/** The fields of a schema, and the names of the properties no field can hold. */
export function schemaFields(schema: unknown): { fields: SchemaField[]; rest: string[] } {
  const defs = isObj(schema) && isObj(schema.$defs) ? schema.$defs : {}
  const required = isObj(schema) && Array.isArray(schema.required) ? (schema.required as string[]) : []
  const fields: SchemaField[] = []
  const rest: string[] = []
  for (const [name, raw] of propsOf(schema)) {
    const p = shape(raw, defs)
    const kind = p && kindOf(p)
    if (!p || !kind) {
      rest.push(name)
      continue
    }
    fields.push({
      id: name,
      name: typeof p.title === 'string' && p.title.toLowerCase() !== name.replace(/_/g, ' ').toLowerCase() ? p.title : words(name),
      help: typeof p.description === 'string' ? p.description : '',
      required: required.includes(name),
      default: raw.default ?? p.default,
      ...(typeof p.minimum === 'number' ? { min: p.minimum } : {}),
      ...(typeof p.maximum === 'number' ? { max: p.maximum } : {}),
      ...kind,
    })
  }
  return { fields, rest }
}

/** The object with one key set, or without it when the value is empty. */
export function withKey(o: Json, key: string, v: unknown): Json {
  const out = { ...o }
  if (v === undefined || v === null || v === '') delete out[key]
  else out[key] = v
  return out
}
