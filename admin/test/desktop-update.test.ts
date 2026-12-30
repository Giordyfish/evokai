import { expect, test } from 'vitest'
import type { DesktopProgram } from '@client/core/types'
import { proposes } from '../src/updates'

const program = (over: Partial<DesktopProgram> = {}): DesktopProgram => ({
  window: true,
  version: '0.22.0',
  folder: '/home/alex/evokai',
  autostart: true,
  updates: 'ask',
  update: { state: 'available', version: '0.23.0' },
  managed: null,
  ...over,
})

test('a new version is proposed once, and only when the person decides', () => {
  expect(proposes(program(), '')).toBe(true)
  expect(proposes(program(), '0.22.1')).toBe(true) // «not now» was about another version
  expect(proposes(program(), '0.23.0')).toBe(false)
  expect(proposes(program({ updates: 'auto' }), '')).toBe(false)
  expect(proposes(program({ managed: 'Example Ltd' }), '')).toBe(false)
  expect(proposes(program({ window: false }), '')).toBe(false)
  expect(proposes(program({ update: { state: 'none' } }), '')).toBe(false)
  expect(proposes(null, '')).toBe(false)
})
