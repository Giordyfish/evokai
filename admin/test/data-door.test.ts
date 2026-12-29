import { describe, expect, it, vi } from 'vitest'

vi.stubGlobal('location', { origin: 'https://evokai.example', pathname: '/agent/admin/' })

const { askOf, claudeDoor, codexDoor, onTheWeb, toolFor } = await import('../src/dataDoor')

describe('what a gateway shares', () => {
  it('asks before a tool that may change data, unless an owner wrote that it runs', () => {
    expect(toolFor('off', true)).toBeUndefined()
    expect(toolFor('person', true)).toEqual({ changes: true, confirm: 'person' })
    expect(toolFor('manager', false)).toEqual({ changes: true, confirm: 'manager' })
    expect(toolFor('now', true)).toEqual({ changes: true, confirm: 'none' })
  })

  it('leaves a reading tool to its server: it asks the day it says that it changes data', () => {
    const tool = toolFor('now', false)
    expect(tool).toEqual({ changes: false, confirm: null })
    expect(askOf(tool, false)).toBe('now')
    expect(askOf(tool, true)).toBe('person')
  })

  it('reads back every choice as it was made', () => {
    for (const mutating of [true, false])
      for (const ask of ['off', 'now', 'person', 'manager'] as const) expect(askOf(toolFor(ask, mutating), mutating)).toBe(ask)
  })
})

describe('the snippets', () => {
  const at = 'https://evokai.example.com/mcp/data'
  it('keep the key out of files when it is not this computer', () => {
    expect(claudeDoor(at)).toContain('--header "x-evokai-key: ')
    expect(claudeDoor(at, null)).toBe(`claude mcp add --transport http --scope user company-data ${at}`)
    expect(codexDoor(at)).toContain('env_http_headers = { "x-evokai-key" = "EVOKAI_GATEWAY_KEY" }')
    expect(codexDoor(at, 'evk_gw_x')).toContain('http_headers = { "x-evokai-key" = "evk_gw_x" }')
  })

  it('know which address the web apps can reach', () => {
    expect(onTheWeb(at)).toBe(true)
    for (const x of ['http://evokai.example.com/mcp/data', 'https://localhost/mcp/data', 'http://127.0.0.1:18787/mcp/data', 'https://192.168.1.4/x', '?']) expect(onTheWeb(x)).toBe(false)
  })
})
