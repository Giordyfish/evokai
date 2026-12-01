import { setLocale } from '../src/i18n'
import { hitDetail, hitHref, hitKind, hitWhere, moveHighlight, type SearchHit } from '../src/search'

afterEach(() => setLocale('en'))

const shop = { slug: 'shop', name: 'Shop' }
const hit = (h: Partial<SearchHit> & Pick<SearchHit, 'kind' | 'name'>): SearchHit => ({ title: '', ...h })

describe('a search result', () => {
  it('opens the page of its kind, in its application', () => {
    expect(hitHref(hit({ kind: 'agent', name: 'agostino', application: shop }), null, null)).toBe('#/apps/shop/agents/agostino')
    expect(hitHref(hit({ kind: 'mcp', name: 'crm tools', application: shop }), null, null)).toBe('#/apps/shop/mcp/crm%20tools')
    expect(hitHref(hit({ kind: 'workflow', name: 'refunds', application: shop }), null, null)).toBe('#/apps/shop/workflows/refunds')
    expect(hitHref(hit({ kind: 'eval', name: 'greets', agent: 'agostino', application: shop }), null, null)).toBe('#/apps/shop/evals/agostino')
    expect(hitHref(hit({ kind: 'channel', name: 'support', application: shop }), null, null)).toBe('#/apps/shop/channels')
    expect(hitHref(hit({ kind: 'key', name: 'backend', application: shop }), null, null)).toBe('#/apps/shop/keys')
    expect(hitHref(hit({ kind: 'gateway', name: 'dev', gateway: { slug: 'dev', name: 'Development' } }), null, null)).toBe('#/gateways/dev')
    expect(hitHref(hit({ kind: 'site', name: 'chat.example.com' }), null, null)).toBe('#/proxy')
  })

  it('opens a voice in the application in view, else the first one, else nowhere', () => {
    const v = hit({ kind: 'voice', name: 'Bianca' })
    expect(hitHref(v, 'shop', 'acme')).toBe('#/apps/shop/perms')
    expect(hitHref(v, null, 'acme')).toBe('#/apps/acme/perms')
    expect(hitHref(v, null, null)).toBeNull()
  })

  it('says its kind, where it lives and what tells it apart', () => {
    setLocale('it')
    expect(hitKind(hit({ kind: 'prompt', name: 'tone', module: true }))).toBe('Modulo di prompt')
    expect(hitKind(hit({ kind: 'knowledge', name: 'faq' }))).toBe('Base di conoscenza')
    setLocale('en')
    expect(hitWhere(hit({ kind: 'agent', name: 'a', application: shop }))).toBe('Shop')
    expect(hitDetail(hit({ kind: 'agent', name: 'agostino', title: 'Front desk' }))).toBe('Front desk')
    expect(hitDetail(hit({ kind: 'agent', name: 'agostino', title: 'agostino' }))).toBe('')
    expect(hitDetail(hit({ kind: 'eval', name: 'greets', agent: 'agostino' }))).toBe('Agent agostino')
  })
})

describe('moving through the results', () => {
  it('wraps at both ends and starts from the right end', () => {
    expect(moveHighlight(0, 1, 3)).toBe(1)
    expect(moveHighlight(2, 1, 3)).toBe(0)
    expect(moveHighlight(0, -1, 3)).toBe(2)
    expect(moveHighlight(-1, 1, 3)).toBe(0)
    expect(moveHighlight(-1, -1, 3)).toBe(2)
    expect(moveHighlight(0, 1, 0)).toBe(-1)
  })
})
