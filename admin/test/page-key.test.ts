import { expect, test } from 'vitest'
import { readPageKey } from '../src/page-key'

test('a page keeps its value, and makes one alone without a storage', () => {
  const kept = new Map<string, string>()
  const storage = { getItem: (k: string) => kept.get(k) ?? null, setItem: (k: string, v: string) => void kept.set(k, v) } as unknown as Storage
  const first = readPageKey(() => storage)
  expect(first).toMatch(/^[0-9a-f]{64}$/)
  expect(readPageKey(() => storage)).toBe(first)
  const alone = () => {
    throw new Error('no storage')
  }
  expect(readPageKey(alone)).not.toBe(readPageKey(alone))
})
