/**
 * The Gateway proxy page's site list: how sites compare, what the suggestions still offer, and that no suggestion is
 * a host of the proxy's catalogue (the service would refuse it).
 */
import { siteKey, SUGGESTED_SITES, unlisted } from '../src/sites'

/** The catalogue's domains (src/evokai/gateway/proxy/catalogue.py): a suggestion under one would be refused. */
const CATALOGUE = ['anthropic.com', 'claude.ai', 'claude.com', 'claudeusercontent.com', 'chatgpt.com', 'openai.com', 'githubcopilot.com', 'githubusercontent.com', 'github.com', 'evokai.check']

describe('the site list', () => {
  it('compares sites as the service does: trimmed, lowercase, no trailing dot', () => {
    expect(siteKey('  Chat.Example.COM. ')).toBe('chat.example.com')
    expect(siteKey('*.Example.org')).toBe('*.example.org')
  })

  it('offers only the suggestions not listed yet', () => {
    expect(unlisted(['a.example.com', '*.example.org', 'b.example.net'], [{ host: 'A.example.com' }, { host: '*.example.org.' }])).toEqual(['b.example.net'])
  })

  it('suggests AI services outside the catalogue, each once', () => {
    expect(SUGGESTED_SITES.length).toBeGreaterThan(5)
    expect(new Set(SUGGESTED_SITES.map(siteKey)).size).toBe(SUGGESTED_SITES.length)
    for (const h of SUGGESTED_SITES) {
      const name = h.replace(/^\*\./, '')
      expect(CATALOGUE.some((c) => name === c || name.endsWith(`.${c}`) || c.endsWith(`.${name}`))).toBe(false)
      expect(h).toMatch(/^(\*\.)?[a-z0-9-]+(\.[a-z0-9-]+)+$/)
    }
  })
})
