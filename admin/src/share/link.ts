/**
 * A shared page and its service: `POST /v1/pages/*`. The link's secret is in the address's fragment, which the browser
 * never sends: it goes in the body of these requests only.
 */
import type { TokenInfo, TokenRequestContext } from '@client/browser/index'
import type { Theme } from '@ui/theme'

export interface PageLook {
  brand?: string
  accent?: string
  scheme?: 'auto' | 'light' | 'dark'
  logo?: string
}

export interface PageView {
  id: string
  title: string
  welcome: string
  look: PageLook
  noticeUrl: string | null
  signIn: { label: string | null; signedIn: boolean } | null
}

export class PageError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
  ) {
    super(code)
  }
}

/** The service of the page at `{base}/p/`. */
export const baseOf = (pathname: string): string => pathname.replace(/\/p\/?$/, '')

/** The secret in the address, or null when there is none that could be one. */
export function secretOf(hash: string): string | null {
  const s = hash.replace(/^#/, '')
  return /^[\w-]{20,100}$/.test(s) ? s : null
}

export class PageApi {
  constructor(
    readonly base: string,
    private readonly link: string,
    private readonly fetcher: typeof fetch = fetch.bind(globalThis),
  ) {}

  private async post<T>(path: string, body: Record<string, unknown> = {}): Promise<T> {
    const r = await this.fetcher(`${this.base}/v1/pages/${path}`, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ link: this.link, ...body }),
    })
    if (r.status === 204) return undefined as T
    const answer = (await r.json().catch(() => ({}))) as T & { error?: string }
    if (!r.ok) throw new PageError(r.status, answer.error ?? 'failed')
    return answer
  }

  view(): Promise<PageView> {
    return this.post('view')
  }

  session(ctx: TokenRequestContext, locale: string): Promise<TokenInfo> {
    return this.post('session', { locale, ...(ctx.conversationId ? { conversationId: ctx.conversationId } : {}) })
  }

  signIn(): Promise<{ url: string }> {
    return this.post('sign-in')
  }

  signOut(): Promise<void> {
    return this.post('sign-out')
  }
}

const channel = (hex: string, at: number): number => {
  const c = parseInt(hex.slice(at, at + 2), 16) / 255
  return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4
}

/** Black or white, whichever reads better on a colour (`#rrggbb`). */
export function inkOn(hex: string): string {
  const l = 0.2126 * channel(hex, 1) + 0.7152 * channel(hex, 3) + 0.0722 * channel(hex, 5)
  return 1.05 / (l + 0.05) >= (l + 0.05) / 0.05 ? '#ffffff' : '#000000'
}

/** The application's look as the chat's theme. */
export function themeOf(look: PageLook): Theme {
  const colours = {
    ...(look.brand ? { brand: look.brand, onBrand: inkOn(look.brand) } : {}),
    ...(look.accent ? { accent: look.accent } : {}),
  }
  return { scheme: look.scheme ?? 'auto', light: colours, dark: colours, ...(look.logo ? { logo: look.logo } : {}) }
}
