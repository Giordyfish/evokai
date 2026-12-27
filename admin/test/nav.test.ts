import type { ConsoleMe } from '@client/core/types'
import { SETTINGS, AREAS, LISTED, TAB_ORDER, adminPages, areaLabel, areaOf, tabLabel, workspace } from '../src/nav'
import { setLocale } from '../src/i18n'
import type { Route } from '../src/state'

afterEach(() => setLocale('en'))

const app = (tab: string, id: string | null = null, q = ''): Route => ({ view: 'app', app: 'bookshop', tab, id, q: new URLSearchParams(q) }) as unknown as Route

test('every page belongs to one area, and the settings column lists the whole settings area', () => {
  expect(new Set(TAB_ORDER).size).toBe(TAB_ORDER.length)
  for (const a of AREAS) for (const tab of a.tabs) expect(areaOf(tab)).toBe(a)
  expect(SETTINGS.flatMap((g) => g.tabs)).toEqual(AREAS.find((a) => a.id === 'settings')!.tabs)
  for (const tab of LISTED) expect(TAB_ORDER).toContain(tab)
})

test('areas and pages are named in both languages', () => {
  for (const lang of ['en', 'it'] as const) {
    setLocale(lang)
    for (const a of AREAS) expect(areaLabel(a.id)).not.toMatch(/^area\./)
    for (const tab of TAB_ORDER) expect(tabLabel(tab)).not.toMatch(/^tab\./)
  }
})

test('the rules of the server are listed for its owners only', () => {
  const views = (me: Partial<ConsoleMe>) => adminPages(me as ConsoleMe).flatMap((g) => g.views)
  expect(views({ deploymentOwner: true })).toEqual(['health', 'usage', 'assistant', 'access', 'policy', 'modules'])
  expect(views({ deploymentOwner: false })).toEqual(['health', 'usage', 'assistant'])
})

test('a workspace fills the window, a document scrolls', () => {
  expect(workspace(app('overview'))).toBe('yes')
  expect(workspace(app('conversations'))).toBe('dense')
  expect(workspace(app('agents'))).toBe('no')
  expect(workspace(app('agents', 'ada'))).toBe('dense')
  expect(workspace(app('traces', null, 'view=versions'))).toBe('no')
  expect(workspace(app('limits'))).toBe('no')
})
