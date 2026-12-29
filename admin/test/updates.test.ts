import { describe, expect, test } from 'vitest'

import type { ServerUpdate, UpdatesView } from '@client/core/types'
import { errorText, failed, reasonText, running, STEPS, stepAt } from '../src/updates'

const update = (over: Partial<ServerUpdate> = {}): ServerUpdate => ({
  id: '0123456789abcdef',
  from: '0.20.0',
  to: '0.22.0',
  step: 'check',
  startedAt: null,
  finishedAt: null,
  outcome: null,
  error: null,
  ...over,
})
const view = (u: ServerUpdate | null, over: Partial<UpdatesView> = {}): UpdatesView => ({
  available: true,
  current: '0.20.0',
  check: { enabled: true, pinned: false, at: null },
  releases: [{ version: '0.22.0', publishedAt: null, notes: '', url: '' }],
  latest: '0.22.0',
  skipped: null,
  notice: true,
  guide: '',
  install: { ready: true, reason: null, update: u },
  ...over,
})

describe('updates', () => {
  test('one runs until it has an outcome', () => {
    expect(running(null)).toBe(false)
    expect(running(view(null))).toBe(false)
    expect(running(view(update()))).toBe(true)
    expect(running(view(update({ outcome: 'restored' })))).toBe(false)
    expect(running(view(null, { install: null }))).toBe(false)
  })

  test('the steps go forward, from the request to the end', () => {
    expect(stepAt(update({ step: 'asked' }))).toBe(0)
    expect(STEPS.map((step) => stepAt(update({ step })))).toEqual([0, 1, 2, 3, 4])
    expect(stepAt(update({ step: 'finish' }))).toBe(STEPS.length)
  })

  test('a failure is told while its version is still the news', () => {
    const bad = update({ outcome: 'restored', error: { code: 'health', detail: null } })
    expect(failed(view(bad))).toBe(bad)
    expect(failed(view(update({ outcome: 'installed' })))).toBeNull()
    expect(failed(view(bad, { notice: false }))).toBeNull()
    expect(failed(view(bad, { releases: [] }))).toBeNull()
    expect(failed(view(update()))).toBeNull()
  })

  test('a code this console does not know still reads as a sentence', () => {
    expect(errorText('health')).toBe('The service did not answer in time.')
    expect(errorText('from-the-future')).toBe(errorText(null))
    expect(reasonText('from-the-future')).toBe('The updater cannot update this install now.')
  })
})
