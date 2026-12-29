/** Correcting an agent's proposal before approving: the control of each field, what changed, what is sent. */
import { changedValues, diffValues, fieldControl, labelsOf, nullable, readJson, readNumber } from '../src/correction'

describe('fieldControl', () => {
  it('maps each schema to its control', () => {
    expect(fieldControl({ enum: ['order', 'technical'] })).toBe('select')
    expect(fieldControl({ type: 'string', enum: ['a'] })).toBe('select')
    expect(fieldControl({ type: 'string' })).toBe('text')
    expect(fieldControl({ type: 'string', maxLength: 500 })).toBe('textarea')
    expect(fieldControl({ type: 'string', maxLength: 499 })).toBe('text')
    expect(fieldControl({ type: 'string', format: 'textarea' })).toBe('textarea')
    expect(fieldControl({ type: 'integer' })).toBe('number')
    expect(fieldControl({ type: 'number' })).toBe('number')
    expect(fieldControl({ type: 'boolean' })).toBe('switch')
    expect(fieldControl({ type: 'object', properties: {} })).toBe('group')
    expect(fieldControl({ type: 'array' })).toBe('json')
    expect(fieldControl({})).toBe('json')
  })

  it('reads a type list with null as the type plus an empty choice', () => {
    expect(fieldControl({ type: ['integer', 'null'] })).toBe('number')
    expect(nullable({ type: ['integer', 'null'] })).toBe(true)
    expect(nullable({ type: 'integer' })).toBe(false)
    expect(nullable({ enum: ['a', null] })).toBe(true)
  })
})

describe('diffValues', () => {
  it('lists the top-level fields that changed', () => {
    expect(diffValues({ a: 1, b: 2 }, { a: 1, b: 3 })).toEqual([{ field: 'b', before: 2, after: 3 }])
    expect(diffValues({ a: { x: 1 } }, { a: { x: 1 } })).toEqual([])
    expect(diffValues({ a: 1 }, { a: 1, c: null })).toEqual([{ field: 'c', before: undefined, after: null }])
  })

  it('calls a text answer text', () => {
    expect(diffValues('x', 'y')).toEqual([{ field: 'text', before: 'x', after: 'y' }])
    expect(diffValues('x', 'x')).toEqual([])
  })
})

describe('changedValues', () => {
  it('sends only the changed fields, or the whole text', () => {
    expect(changedValues({ a: 1, b: 2 }, { a: 1, b: 3 })).toEqual({ b: 3 })
    expect(changedValues('Hi', 'Hello')).toBe('Hello')
  })
})

describe('readNumber', () => {
  it('reads a number, and an empty field as null only when the field is nullable', () => {
    expect(readNumber('4', false)).toEqual({ ok: true, value: 4 })
    expect(readNumber('-1.5', false)).toEqual({ ok: true, value: -1.5 })
    expect(readNumber('', true)).toEqual({ ok: true, value: null })
    // a required number cleared (or a browser's "" for "-" or "1e") is invalid, never undefined
    expect(readNumber('', false)).toEqual({ ok: false })
    expect(readNumber('  ', false)).toEqual({ ok: false })
  })
})

describe('readJson', () => {
  it('reads JSON, and refuses what does not parse instead of keeping the last value', () => {
    expect(readJson('["a","c"]')).toEqual({ ok: true, value: ['a', 'c'] })
    expect(readJson('["a","c"')).toEqual({ ok: false })
    expect(readJson('')).toEqual({ ok: false })
  })
})

describe('labelsOf', () => {
  it('names a field as its schema does', () => {
    const schema = { type: 'object', properties: { kind: { type: 'string', title: 'Tipo' }, x: { type: 'string' } } }
    expect(labelsOf(schema)).toEqual({ kind: 'Tipo' })
    expect(labelsOf(null)).toEqual({})
  })
})
