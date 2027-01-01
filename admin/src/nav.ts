/**
 * How the console is organised: an application is seven areas, each with its pages side by side; the server has the
 * applications, the gateways, the assistant and its administration. The addresses do not follow the areas (a page
 * keeps its own), so a link saved before keeps working wherever its page is listed.
 */
import type { ConsoleApplication, ConsoleMe } from '@client/core/types'
import { t, type TextKey } from './i18n'
import { moduleOn } from './moduleSwitch'
import type { Route, Tab } from './state'

export type AreaId = 'today' | 'conversations' | 'agents' | 'workflows' | 'resources' | 'usage' | 'settings'

export interface Area {
  id: AreaId
  /** The pages of the area; the first is where the area opens. */
  tabs: Tab[]
}

export const AREAS: Area[] = [
  { id: 'today', tabs: ['overview', 'approvals'] },
  { id: 'conversations', tabs: ['conversations', 'questions', 'traces'] },
  { id: 'agents', tabs: ['agents', 'evals'] },
  { id: 'workflows', tabs: ['workflows'] },
  { id: 'resources', tabs: ['knowledge', 'mcp', 'skills', 'prompts'] },
  { id: 'usage', tabs: ['usage'] },
  { id: 'settings', tabs: ['general', 'channels', 'connections', 'keys', 'defaults', 'perms', 'limits', 'security', 'privacy', 'providers', 'compliance', 'audit'] },
]

/** The settings of an application, grouped in their own column. */
export const SETTINGS: Array<{ id: 'app' | 'rules' | 'safety'; tabs: Tab[] }> = [
  { id: 'app', tabs: ['general', 'channels', 'connections', 'keys'] },
  { id: 'rules', tabs: ['defaults', 'perms', 'limits'] },
  { id: 'safety', tabs: ['security', 'privacy', 'providers', 'compliance', 'audit'] },
]

/** Every page of an application, area by area; the label is read in the current language with `tabLabel`. */
export const TAB_ORDER: Tab[] = AREAS.flatMap((a) => a.tabs)

export const areaOf = (tab: Tab): Area => AREAS.find((a) => a.tabs.includes(tab)) ?? AREAS[0]!

export const areaLabel = (id: AreaId): string => t(`area.${id}`)

export const tabLabel = (tab: Tab): string => t(`tab.${tab}`)

/** The sections with their labels, in the current language. */
export const tabs = (): Array<[Tab, string]> => TAB_ORDER.map((k) => [k, tabLabel(k)])

export type AdminView = 'health' | 'usage' | 'access' | 'policy' | 'modules' | 'assistant' | 'program' | 'preferences'

export const adminLabel = (v: AdminView): string =>
  t(({ health: 'page.health', usage: 'page.usage', access: 'page.access', policy: 'page.systemPolicy', modules: 'page.modules', assistant: 'page.assistant', program: 'page.program', preferences: 'page.preferences' } as Record<AdminView, TextKey>)[v])

/** The administration pages this login may open, in groups. */
export function adminPages(me: ConsoleMe): Array<{ id: 'server' | 'rules' | 'computer'; views: AdminView[] }> {
  const apps = moduleOn(me, 'applications')
  // One person's computer: no other people, no policy above theirs, and every setting in one place.
  if (me.desktop) return [{ id: 'computer', views: ['program', 'preferences', 'modules', 'health', ...(apps ? (['usage', 'assistant'] as AdminView[]) : [])] }]
  const server: AdminView[] = ['health', ...(apps ? (['usage', 'assistant'] as AdminView[]) : [])]
  const rules: AdminView[] = me.deploymentOwner ? ['access', 'policy', 'modules'] : []
  return [{ id: 'server' as const, views: server }, ...(rules.length ? [{ id: 'rules' as const, views: rules }] : [])]
}

const ADMIN: string[] = ['health', 'usage', 'access', 'policy', 'modules', 'assistant']
/** Whether a page is listed with the administration; on one person's computer, with the settings. */
export const isAdmin = (view: string, desktop = false): view is AdminView => ADMIN.includes(view) || (desktop && (view === 'program' || view === 'preferences'))

/** Pages that keep their list beside the item: opening another item does not load the page again. */
export const LISTED: ReadonlySet<Tab> = new Set<Tab>(['conversations', 'questions', 'traces', 'workflows', 'evals', 'knowledge', 'mcp', 'skills', 'prompts'])

/**
 * Whether a page is a workspace: panes that fill the window and scroll on their own, instead of one page that
 * scrolls. The sidebar folds to its icons on the densest ones unless the person chose otherwise.
 */
export function workspace(r: Route): 'no' | 'yes' | 'dense' {
  if (r.view === 'playground') return 'yes'
  if (r.view !== 'app') return 'no'
  if (r.tab === 'overview' || r.tab === 'approvals') return 'yes'
  if (r.tab === 'conversations' || r.tab === 'questions') return 'dense'
  if (r.tab === 'traces') return r.id || r.q.get('view') !== 'versions' ? 'dense' : 'no'
  if (r.tab === 'agents') return r.id ? 'dense' : 'no'
  if (r.tab === 'workflows') return 'dense'
  if (LISTED.has(r.tab)) return 'yes'
  return 'no'
}

export function voiceLabel(a: ConsoleApplication): string {
  const v = a.grants.voice
  return t(v.browser && v.server ? 'voice.both' : v.browser ? 'voice.browser' : v.server ? 'voice.server' : 'voice.none')
}

export function tabCounts(a: ConsoleApplication): Partial<Record<Tab, number>> {
  return {
    agents: a.counts.agents,
    mcp: a.counts.mcpServers,
    skills: a.counts.skills,
    keys: a.counts.keys,
    perms: a.counts.overrides,
    workflows: a.counts.workflows,
    approvals: a.counts.approvals || undefined,
  }
}
