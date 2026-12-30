import { describe, expect, it, vi } from 'vitest'

vi.stubGlobal('location', { origin: 'https://evokai.example', pathname: '/agent/admin/' })

import { CONTROL_IDS, linesOf, ownCount, ruler, tidyRules } from '../src/controlRules'
import { instructionsIn, withInstructions } from '../src/security'
import type { GatewayRules } from '@client/core/types'

describe('the rules of a tool', () => {
  it('names only controls a gateway runs', async () => {
    const { GATEWAY_CONTROLS } = await import('../src/gateway')
    expect(CONTROL_IDS.filter((id) => !(GATEWAY_CONTROLS as readonly string[]).includes(id))).toEqual([])
  })

  it('counts each choice once, an empty one too', () => {
    expect(ownCount({})).toBe(0)
    expect(ownCount({ controls: {} })).toBe(0)
    expect(ownCount({ controls: { 'tools.policy': 'off', scope: 'enforce' }, commands: [], instructions: '' })).toBe(4)
    expect(tidyRules({ controls: {}, level: undefined })).toEqual({})
  })

  it('gives a tool whole rules, and every tool only what changes', () => {
    const said: GatewayRules[] = []
    const up: GatewayRules = { level: 'light', commands: ['a'] }
    const tool = ruler({ up, own: { level: 'basic' }, from: 'above', onChange: (r) => said.push(r) })
    expect([tool.get('level'), tool.get('commands')]).toEqual(['basic', ['a']])
    tool.set({ commands: [] })
    tool.row('level').onInherit?.()
    ruler({ up, own: null, from: 'above', onChange: (r) => said.push(r) }).set({ commands: ['b'] })
    expect(said).toEqual([{ level: 'basic', commands: [] }, {}, { commands: ['b'] }])
  })

  it('reads a list a line at a time', () => {
    expect(linesOf(' *.env \n\n*.env\nrm -rf *')).toEqual(['*.env', 'rm -rf *'])
  })
})

it('keeps the other settings of the gateway when the instructions change', () => {
  const json = JSON.stringify({ gateway: { action: 'mask' }, pii: { types: ['email'] } })
  const next = withInstructions(json, 'Be brief.')
  expect(instructionsIn(next)).toBe('Be brief.')
  expect(JSON.parse(withInstructions(next, ' '))).toEqual(JSON.parse(json))
  expect(JSON.parse(withInstructions(withInstructions('', 'x'), ''))).toEqual({})
})
