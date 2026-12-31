/** Pages shared with a link: what the console sends and shows (`/v1/admin/shared-pages`). */
export interface SharedPage {
  id: string
  agent: string
  status: 'open' | 'expired' | 'revoked'
  title: string
  welcome: string
  look: { brand?: string; accent?: string; scheme?: 'auto' | 'light' | 'dark'; logo?: string }
  noticeUrl: string | null
  signIn: boolean
  changes: boolean
  messagesPerVisitor: number
  messagesPerAddress: number
  messagesPerDay: number
  expiresAt: string | null
  createdAt: string
  createdBy: string
}

export interface SharedPages {
  items: SharedPage[]
  granted: boolean
  sso: boolean
}

export interface Draft {
  agent: string
  title: string
  welcome: string
  brand: string
  accent: string
  scheme: 'auto' | 'light' | 'dark'
  logo: string
  noticeUrl: string
  signIn: boolean
  changes: boolean
  messagesPerVisitor: string
  messagesPerAddress: string
  messagesPerDay: string
  /** The last day the link works, `YYYY-MM-DD`; empty: no end. */
  until: string
}

export const MAX_LOGO_BYTES = 140_000
export const LOGO_TYPES = ['image/png', 'image/jpeg', 'image/webp', 'image/gif', 'image/svg+xml']

const two = (n: number) => String(n).padStart(2, '0')
const dayOf = (iso: string): string => {
  const d = new Date(iso)
  return `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}`
}

export const draftOf = (p: SharedPage | null, agent: string): Draft => ({
  agent: p?.agent ?? agent,
  title: p?.title ?? '',
  welcome: p?.welcome ?? '',
  brand: p?.look.brand ?? '',
  accent: p?.look.accent ?? '',
  scheme: p?.look.scheme ?? 'auto',
  logo: p?.look.logo ?? '',
  noticeUrl: p?.noticeUrl ?? '',
  signIn: p?.signIn ?? false,
  changes: p?.changes ?? false,
  messagesPerVisitor: String(p?.messagesPerVisitor ?? 20),
  messagesPerAddress: String(p?.messagesPerAddress ?? 100),
  messagesPerDay: String(p?.messagesPerDay ?? 500),
  until: p?.expiresAt ? dayOf(p.expiresAt) : '',
})

export type Problem = 'colour' | 'notice' | 'visitor' | 'address' | 'day' | 'until'

const whole = (v: string, max: number): boolean => /^\d+$/.test(v) && Number(v) >= 1 && Number(v) <= max

/** What is wrong with a draft, by field. */
export function problems(d: Draft, now = new Date()): Set<Problem> {
  const out = new Set<Problem>()
  if ([d.brand, d.accent].some((c) => c && !/^#[0-9a-f]{6}$/i.test(c))) out.add('colour')
  if (d.noticeUrl && !/^https:\/\/[^\s"'<>\\]+$/.test(d.noticeUrl)) out.add('notice')
  if (!whole(d.messagesPerVisitor, 500)) out.add('visitor')
  if (!whole(d.messagesPerAddress, 100_000)) out.add('address')
  if (!whole(d.messagesPerDay, 100_000)) out.add('day')
  if (d.until && endOf(d.until) <= now) out.add('until')
  return out
}

/** The end of a day, where the person is. */
const endOf = (day: string): Date => new Date(`${day}T23:59:59`)

/** The body of the request. `agent` is only for a new page. */
export function bodyOf(d: Draft, isNew: boolean): Record<string, unknown> {
  return {
    ...(isNew ? { agent: d.agent } : {}),
    title: d.title.trim(),
    welcome: d.welcome.trim(),
    look: {
      scheme: d.scheme,
      ...(d.brand ? { brand: d.brand } : {}),
      ...(d.accent ? { accent: d.accent } : {}),
      ...(d.logo ? { logo: d.logo } : {}),
    },
    noticeUrl: d.noticeUrl.trim() || null,
    signIn: d.signIn,
    changes: d.changes,
    messagesPerVisitor: Number(d.messagesPerVisitor),
    messagesPerAddress: Number(d.messagesPerAddress),
    messagesPerDay: Number(d.messagesPerDay),
    expiresAt: d.until ? endOf(d.until).toISOString() : null,
  }
}
