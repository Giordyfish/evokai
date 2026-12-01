/**
 * The console's search («Go to»): the pages and settings the console lists itself, plus what the service finds by name,
 * title or description (`GET /v1/console/search`): agents, MCP servers, skills, prompts, knowledge bases, workflows,
 * channels, eval cases, keys, voices, gateways, gateway people and the proxy's sites. Pure helpers here (where a result
 * opens, how it reads); the palette is in `src/palette.tsx`.
 */
import { t, type TextKey } from './i18n'

export type HitKind =
  | 'agent'
  | 'mcp'
  | 'skill'
  | 'prompt'
  | 'knowledge'
  | 'workflow'
  | 'channel'
  | 'eval'
  | 'key'
  | 'voice'
  | 'gateway'
  | 'person'
  | 'site'

/** A result of the service's search. */
export interface SearchHit {
  kind: HitKind
  name: string
  title: string
  application?: { slug: string; name: string } | null
  gateway?: { slug: string; name: string } | null
  /** An eval case's agent, a channel's agent. */
  agent?: string
  /** A prompt that is a module. */
  module?: boolean
  channel?: string
  prefix?: string
  keyKind?: string
  action?: string
  provider?: string
  voiceId?: string
  language?: string
}

// The same addresses as `appHref` (state.ts) and `gwHref` (gateway.ts), kept here so this module stays pure.
const app = (slug: string, tab: string, id?: string): string =>
  `#/apps/${encodeURIComponent(slug)}/${tab}${id ? `/${encodeURIComponent(id)}` : ''}`
const gw = (slug: string, tab?: string): string => `#/gateways/${encodeURIComponent(slug)}${tab ? `/${tab}` : ''}`

/**
 * The page a result opens. A voice is the deployment's, not one application's: it opens the Permissions page of the
 * application in view, else of the first one the login sees.
 *
 * @returns The address, or null when there is nowhere to open it.
 */
export function hitHref(h: SearchHit, current: string | null, first: string | null): string | null {
  const slug = h.application?.slug
  switch (h.kind) {
    case 'agent':
      return slug ? app(slug, 'agents', h.name) : null
    case 'mcp':
      return slug ? app(slug, 'mcp', h.name) : null
    case 'skill':
      return slug ? app(slug, 'skills', h.name) : null
    case 'prompt':
      return slug ? app(slug, 'prompts', h.name) : null
    case 'knowledge':
      return slug ? app(slug, 'knowledge', h.name) : null
    case 'workflow':
      return slug ? app(slug, 'workflows', h.name) : null
    case 'channel':
      return slug ? app(slug, 'channels') : null
    case 'eval':
      return slug && h.agent ? app(slug, 'evals', h.agent) : null
    case 'key':
      return slug ? app(slug, 'keys') : null
    case 'voice': {
      const where = current ?? first
      return where ? app(where, 'perms') : null
    }
    case 'gateway':
      return h.gateway ? gw(h.gateway.slug) : null
    case 'person':
      return h.gateway ? gw(h.gateway.slug) : null
    case 'site':
      return '#/proxy'
  }
}

/** What kind of thing a result is, in words. */
export function hitKind(h: SearchHit): string {
  if (h.kind === 'prompt' && h.module) return t('search.kind.module')
  return t(`search.kind.${h.kind}` as TextKey)
}

/** Where a result lives (its application or gateway), when it lives in one. */
export const hitWhere = (h: SearchHit): string | null => h.application?.name ?? h.gateway?.name ?? null

/** The second line of a result: its title when it differs from its name, else what tells it apart. */
export function hitDetail(h: SearchHit): string {
  if (h.title && h.title !== h.name) return h.title
  if (h.kind === 'eval' && h.agent) return t('search.ofAgent', { agent: h.agent })
  if (h.kind === 'channel' && h.agent) return t('search.answeredBy', { agent: h.agent })
  if (h.kind === 'key' && h.prefix) return h.prefix
  if (h.kind === 'voice') return [h.provider, h.language].filter(Boolean).join(', ')
  return ''
}

/** Moves the highlighted row by `step`, wrapping at both ends; with no rows, nothing is highlighted. */
export function moveHighlight(now: number, step: number, count: number): number {
  if (count <= 0) return -1
  if (now < 0) return step > 0 ? 0 : count - 1
  return (((now + step) % count) + count) % count
}
