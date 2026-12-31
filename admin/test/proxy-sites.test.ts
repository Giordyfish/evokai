/** The Gateway proxy page's site list: how sites compare. */
import { siteKey } from '../src/sites'

describe('the site list', () => {
  it('compares sites as the service does: trimmed, lowercase, no trailing dot', () => {
    expect(siteKey('  Chat.Example.COM. ')).toBe('chat.example.com')
    expect(siteKey('*.Example.org')).toBe('*.example.org')
  })
})
