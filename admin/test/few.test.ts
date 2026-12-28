import { describe, expect, it } from 'vitest'
import { few } from '../src/format'

describe('the names on an agent card', () => {
  it('shows a short list whole', () => {
    expect(few([])).toBe('')
    expect(few(['orders'])).toBe('orders')
    expect(few(['a', 'b', 'c', 'd'])).toBe('a, b, c, d')
  })
  it('counts what a long one leaves out', () => {
    expect(few(['a', 'b', 'c', 'd', 'e'])).toBe('a, b, c +2')
  })
})
