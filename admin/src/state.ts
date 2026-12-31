/** Routes (in the URL hash, so the page path stays `{base}/admin/`), the console's shared state and data loading. */
import { createContext } from 'preact'
import { useCallback, useContext, useEffect, useRef, useState } from 'preact/hooks'

import type { ConsoleApplication, ConsoleMe } from '@client/core/types'
import { loggedOut } from './api'
import { GW_TABS, type GwTab } from './gateway'
import { progress } from './magic'
import { t } from './i18n'

export type Tab =
  | 'overview' | 'general' | 'defaults' | 'agents' | 'evals' | 'perms' | 'mcp' | 'connections' | 'channels' | 'skills' | 'prompts' | 'knowledge' | 'workflows' | 'approvals' | 'keys' | 'limits'
  | 'usage' | 'traces' | 'conversations' | 'questions' | 'security' | 'privacy' | 'providers' | 'compliance' | 'audit'
export type Route =
  | { view: 'app'; app: string; tab: Tab; id: string | null; q: URLSearchParams }
  | { view: 'gateways'; gateway: string | null; tab: GwTab; q: URLSearchParams }
  | { view: 'apps' | 'setup' | 'playground' | 'usage' | 'health' | 'access' | 'policy' | 'modules' | 'proxy' | 'ai-use' | 'assistant' | 'preferences' | 'protection' | 'activity' | 'data' | 'program' | 'login' | 'states' | 'missing'; q: URLSearchParams }

const TABS: Tab[] = ['overview', 'general', 'defaults', 'agents', 'evals', 'perms', 'mcp', 'connections', 'channels', 'skills', 'prompts', 'knowledge', 'workflows', 'approvals', 'keys', 'limits', 'usage', 'traces', 'conversations', 'questions', 'security', 'privacy', 'providers', 'compliance', 'audit']

export function parseRoute(hash = location.hash): Route {
  const [path = '', query = ''] = hash.replace(/^#\/?/, '').split('?')
  const q = new URLSearchParams(query)
  const p = (path || 'apps').split('/').map(decodeURIComponent)
  if (p[0] === 'apps' && p[1]) {
    const tab = (p[2] || 'overview') as Tab
    if (!TABS.includes(tab)) return { view: 'missing', q }
    return { view: 'app', app: p[1], tab, id: p[3] ?? null, q }
  }
  if (p[0] === 'gateways') {
    const tab = (p[2] || 'people') as GwTab
    if (!GW_TABS.includes(tab)) return { view: 'missing', q }
    return { view: 'gateways', gateway: p[1] || null, tab, q }
  }
  const view = p[0] as Route['view']
  if (p[0] === 'me') return { view: 'preferences', q }
  if (['apps', 'setup', 'playground', 'usage', 'health', 'access', 'policy', 'modules', 'proxy', 'ai-use', 'assistant', 'preferences', 'protection', 'activity', 'data', 'program', 'login'].includes(view)) return { view, q } as Route
  if (view === 'states' && import.meta.env.DEV) return { view, q }
  return { view: 'missing', q }
}

let byCode = false

/**
 * Navigation the console does itself, after an action (a save, a delete, a pick): never held by unsaved changes
 * (src/unsaved.tsx). Navigation the person starts (a link, Back) goes through the hash change alone and is.
 */
export const go = (hash: string): void => {
  byCode = true
  if (location.hash === hash) dispatchEvent(new HashChangeEvent('hashchange'))
  else location.hash = hash
}

/** Whether the hash change being handled came from `go` (read once per change). */
export const takeByCode = (): boolean => {
  const was = byCode
  byCode = false
  return was
}

export const appHref = (slug: string, tab: Tab = 'overview', id?: string): string =>
  `#/apps/${encodeURIComponent(slug)}${tab === 'overview' && !id ? '' : `/${tab}`}${id ? `/${encodeURIComponent(id)}` : ''}`

export interface Console {
  me: ConsoleMe
  /** The applications the console lists (not the assistant's own while the assistant is off). */
  apps: ConsoleApplication[]
  /** Every application of this login, the hidden ones too (the Assistant page reads its own role there). */
  allApps: ConsoleApplication[]
  canCreate: boolean
  reloadApps: () => Promise<void>
  /** Read who is logged in again (the modules changed). */
  reloadMe: () => Promise<void>
  /** The login ended: back to sign in. */
  signedOut: (why?: string) => void
}

export const ConsoleCtx = createContext<Console | null>(null)

export function useConsole(): Console {
  const c = useContext(ConsoleCtx)
  if (!c) throw new Error('outside the console')
  return c
}

export interface Loaded<T> {
  data: T | undefined
  error: unknown
  loading: boolean
  reload: () => Promise<void>
  set: (v: T) => void
}

/** Load data for a view: the top progress line runs meanwhile; a lost login goes back to sign in. */
export function useLoad<T>(fn: () => Promise<T>, deps: unknown[]): Loaded<T> {
  const ctx = useContext(ConsoleCtx)
  const [data, setData] = useState<T | undefined>(undefined)
  const [error, setError] = useState<unknown>(undefined)
  const [loading, setLoading] = useState(true)
  const seq = useRef(0)
  const run = useCallback(async () => {
    const n = ++seq.current
    setLoading(true)
    setError(undefined)
    progress('run')
    try {
      const v = await fn()
      if (n === seq.current) setData(v)
    } catch (e) {
      if (loggedOut(e)) ctx?.signedOut(t('common.sessionEnded'))
      if (n === seq.current) setError(e)
    } finally {
      progress('done')
      if (n === seq.current) setLoading(false)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps)
  useEffect(() => {
    setData(undefined)
    void run()
  }, [run])
  return { data, error, loading, reload: run, set: setData }
}

/** The page title: `Permissions, Inkwell Books | Evokai Console`. */
export function setTitle(...parts: Array<string | null | undefined>): void {
  document.title = `${parts.filter(Boolean).join(', ')} | Evokai Console`
}
