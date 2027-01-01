/** The frame around every page: sidebar (brand, application switcher, sections), top bar, breadcrumbs, palette. */
import type { ComponentChildren } from 'preact'
import { useEffect, useRef, useState } from 'preact/hooks'

import type { ConsoleApplication, ConsoleMe, CostAlert } from '@client/core/types'
import { forApp, root } from './api'
import { useAssistantState } from './assistant/active'
import { assistantActive } from './assistant/choice'
import { AssistantLauncher } from './assistant/Panel'
import { followPanel, onPageScroll, scrollPage } from './beside'
import { ALERTS_CHANGED, alertText, bannerAlert } from './costs'
import { BrandMark } from './magic'
import { Access } from './pages/Access'
import { SystemPolicy } from './pages/SystemPolicy'
import { AiUsePage } from './pages/AiUse'
import { Gateways } from './pages/Gateways'
import { Proxy } from './pages/Proxy'
import { Agents } from './pages/Agents'
import { AgentEditor } from './pages/AgentEditor'
import { Apps } from './pages/Apps'
import { Assistant } from './pages/Assistant'
import { Audit } from './pages/Audit'
import { Health } from './pages/Health'
import { Keys } from './pages/Keys'
import { Limits } from './pages/Limits'
import { Mcp } from './pages/Mcp'
import { ModuleOff, Modules } from './pages/Modules'
import { Connections } from './pages/Connections'
import { Channels } from './pages/Channels'
import { NotFound } from './pages/NotFound'
import { General } from './pages/General'
import { Defaults } from './pages/Defaults'
import { DesktopDataPage } from './pages/DataDoor'
import { DesktopActivityPage, DesktopAgentsOff, DesktopProgramPage, DesktopProtectionPage, UpdateNotice } from './pages/Desktop'
import { Overview } from './pages/Overview'
import { Permissions } from './pages/Permissions'
import { Evals } from './pages/Evals'
import { Playground } from './pages/Playground'
import { Preferences } from './pages/Preferences'
import { Privacy } from './pages/Privacy'
import { Providers } from './pages/Providers'
import { Compliance } from './pages/Compliance'
import { Security } from './pages/Security'
import { Questions } from './pages/Questions'
import { Traces } from './pages/Traces'
import { Conversations } from './pages/Conversations'
import { Setup } from './pages/Setup'
import { Skills } from './pages/Skills'
import { Prompts } from './pages/Prompts'
import { Knowledge } from './pages/Knowledge'
import { Workflows } from './pages/Workflows'
import { Approvals } from './pages/Approvals'
import { States } from './pages/States'
import { AppUsage, AllUsage } from './pages/Usage'
import { moduleOf, moduleOn, proxyReader } from './moduleSwitch'
import { appHref, go, type Route, type Tab, useConsole } from './state'
import { adminLabel, adminPages, areaLabel, areaOf, AREAS, type AreaId, isAdmin, LISTED, SETTINGS, tabCounts, tabLabel, workspace } from './nav'
import { t, tn } from './i18n'
import { toggleTheme, useDark } from './theme'
import { useUpdateMark } from './updatesLive'
import { AppAvatar, Btn, Icon, type IconName } from './ui'
import { Menu, type MenuItem, Tip, TipGroup } from './pop'
import { GuidesMenu, TourInvite, TourOverlay } from './tours/Tour'
import { setTourEnv } from './tours/run'
import { LeaveDialog, UnsavedBar, whenLeaving } from './unsaved'
import { Palette } from './palette'

function page(route: Route, app: ConsoleApplication | null, me: ConsoleMe): ComponentChildren {
  // A page of a module that is off: its routes answer module_disabled, the page says why.
  const module = moduleOf(route)
  if (me.desktop && module === 'applications' && !moduleOn(me, module)) return <DesktopAgentsOff />
  if (module && !moduleOn(me, module)) return <ModuleOff module={module} />
  if (route.view === 'app') {
    if (!app) return <NotFound />
    const id = route.id
    switch (route.tab) {
      case 'overview':
        return <Overview app={app} />
      case 'general':
        return <General app={app} />
      case 'agents':
        return id ? <AgentEditor app={app} name={id} /> : <Agents app={app} />
      case 'evals':
        return <Evals app={app} id={id} q={route.q} />
      case 'perms':
        return <Permissions app={app} />
      case 'mcp':
        return <Mcp app={app} id={id} />
      case 'connections':
        return <Connections app={app} />
      case 'channels':
        return <Channels app={app} />
      case 'skills':
        return <Skills app={app} id={id} />
      case 'prompts':
        return <Prompts app={app} id={id} />
      case 'knowledge':
        return <Knowledge app={app} id={id} />
      case 'workflows':
        return <Workflows app={app} id={id} q={route.q} />
      case 'approvals':
        return <Approvals app={app} />
      case 'keys':
        return <Keys app={app} />
      case 'defaults':
        return <Defaults app={app} q={route.q} />
      case 'limits':
        return <Limits app={app} />
      case 'usage':
        return <AppUsage app={app} />
      case 'traces':
        return <Traces app={app} id={id} q={route.q} />
      case 'questions':
        return <Questions app={app} id={id} q={route.q} />
      case 'conversations':
        return <Conversations app={app} id={id} q={route.q} />
      case 'security':
        return <Security app={app} />
      case 'providers':
        return <Providers app={app} />
      case 'privacy':
        return <Privacy app={app} />
      case 'compliance':
        return <Compliance app={app} />
      case 'audit':
        return <Audit app={app} />
    }
  }
  if (route.view === 'gateways') return <Gateways gateway={route.gateway} tab={route.tab} />
  switch (route.view) {
    case 'ai-use':
      return <AiUsePage />
    case 'apps':
      return <Apps />
    case 'setup':
      return <Setup />
    case 'playground':
      return <Playground q={route.q} />
    case 'usage':
      return <AllUsage />
    case 'health':
      return <Health />
    case 'access':
      return <Access />
    case 'policy':
      return <SystemPolicy q={route.q} />
    case 'modules':
      return me.deploymentOwner ? <Modules /> : <NotFound />
    case 'proxy':
      return proxyReader(me) ? <Proxy /> : <NotFound />
    case 'assistant':
      return <Assistant />
    case 'protection':
      return me.desktop ? <DesktopProtectionPage q={route.q} /> : <NotFound />
    case 'activity':
      return me.desktop ? <DesktopActivityPage /> : <NotFound />
    case 'data':
      return me.desktop ? <DesktopDataPage /> : <NotFound />
    case 'program':
      return me.desktop ? <DesktopProgramPage /> : <NotFound />
    case 'preferences':
      return <Preferences q={route.q} />
    case 'states':
      return import.meta.env.DEV ? <States /> : <NotFound />
    default:
      return <NotFound />
  }
}

const AREA_ICON: Record<AreaId, IconName> = {
  today: 'today',
  conversations: 'conversations',
  agents: 'agents',
  workflows: 'workflows',
  resources: 'resources',
  usage: 'usage',
  settings: 'settings',
}

const RAIL = 'evokai-console-rail'
/** The sidebar the person chose: open, folded to its icons, or none yet (then the page decides). */
const railChoice = (): 'open' | 'rail' | null => {
  try {
    const v = localStorage.getItem(RAIL)
    return v === 'open' || v === 'rail' ? v : null
  } catch {
    return null
  }
}
const LAST = 'evokai-console-app'
const lastApp = (): string | null => {
  try {
    return sessionStorage.getItem(LAST)
  } catch {
    return null
  }
}

/** The sidebar folded to its icons or not, and its toggle (also Ctrl B). */
function useRail(dense: boolean): [boolean, () => void] {
  const [choice, setChoice] = useState(railChoice)
  const [mid, setMid] = useState(() => matchMedia('(max-width:1180px)').matches)
  useEffect(() => {
    const m = matchMedia('(max-width:1180px)')
    const on = () => setMid(m.matches)
    m.addEventListener('change', on)
    return () => m.removeEventListener('change', on)
  }, [])
  const rail = choice ? choice === 'rail' : dense || mid
  const flip = () => {
    const next = rail ? 'open' : 'rail'
    setChoice(next)
    try {
      localStorage.setItem(RAIL, next)
    } catch {
      // Private mode: the choice lasts until the page is reloaded.
    }
  }
  return [rail, flip]
}

export function Shell({ route }: { route: Route }) {
  const c = useConsole()
  const appsOn = moduleOn(c.me, 'applications')
  const gatewayOn = moduleOn(c.me, 'gateway')
  const app = route.view === 'app' ? (c.apps.find((a) => a.slug === route.app) ?? null) : null
  const [open, setOpen] = useState(false)
  const [pal, setPal] = useState(false)
  const dark = useDark()
  const alerts = useCostAlerts(app)
  const newVersion = useUpdateMark(!!c.me.deploymentOwner)
  const updateMark = newVersion ? <span class="updmark" role="img" aria-label={t('updates.mark')} title={t('updates.mark')} /> : null
  const assistant = useAssistantState(route.view === 'assistant')
  const assistantOn = assistantActive(assistant)
  const ws = app || route.view === 'playground' ? workspace(route) : 'no'
  const [rail, flipRail] = useRail(ws === 'dense')
  const flip = useRef(flipRail)
  flip.current = flipRail
  // The application the menu shows: the page's own, the playground's, or the last one opened (from a server page).
  const slug = route.view === 'app' ? route.app : route.view === 'playground' ? (route.q.get('app') ?? lastApp()) : route.view === 'apps' ? null : lastApp()
  const navApp = appsOn ? (c.apps.find((a) => a.slug === slug) ?? null) : null
  // The guided tours show the applications this person sees, with their rights.
  setTourEnv({ slugs: c.apps.map((a) => a.slug), canCreate: c.canCreate, owner: !!c.me.deploymentOwner })

  useEffect(() => {
    if (!app) return
    try {
      sessionStorage.setItem(LAST, app.slug)
    } catch {
      // Private mode: the server pages show no application menu.
    }
  }, [app?.slug])
  // Before the page's own effects: the column scrolls from the first render beside the panel.
  useEffect(followPanel, [])
  useEffect(() => {
    setOpen(false)
    scrollPage(0)
  }, [route.view, route.view === 'app' ? `${route.app}/${route.tab}/${route.id}` : ''])
  // With the applications module off, the home page is the gateways.
  useEffect(() => {
    if (route.view === 'apps' && !appsOn && gatewayOn && !c.me.desktop) go('#/gateways')
    // Evokai Desktop opens on the protection; its agents have their own entry.
    if (c.me.desktop && /^#?\/?$/.test(location.hash)) go('#/protection')
  }, [route, appsOn, gatewayOn])
  useEffect(() => {
    const k = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey) {
        const key = e.key.toLowerCase()
        if (key === 'k') {
          e.preventDefault()
          setPal(true)
        }
        // In a text field Ctrl B stays the browser's.
        if (key === 'b' && !(e.target as Element).closest?.('input,textarea,[contenteditable]')) {
          e.preventDefault()
          flip.current()
        }
      }
      if (e.key === 'Escape' && !e.defaultPrevented) setOpen(false)
    }
    addEventListener('keydown', k)
    return () => removeEventListener('keydown', k)
  }, [])

  const nav = (href: string, label: string, icon: IconName, current: boolean, badge?: ComponentChildren) => (
    <Tip key={label} label={label} side="right" off={!rail}>
      <a href={href} aria-current={current ? 'page' : undefined}>
        <Icon name={icon} />
        <span class="lb">{label}</span>
        {badge}
      </a>
    </Tip>
  )
  const area = route.view === 'app' ? areaOf(route.tab) : null
  const counts = navApp ? tabCounts(navApp) : {}
  const badge = (id: AreaId): ComponentChildren => {
    if (id === 'today')
      return counts.approvals ? (
        <span class="due" title={tn('shell.due', counts.approvals)}>
          {counts.approvals}
        </span>
      ) : null
    const n = id === 'agents' ? counts.agents : id === 'workflows' ? counts.workflows : null
    return n ? <span class="ct">{n}</span> : null
  }
  const admin = isAdmin(route.view, c.me.desktop)

  const signOut = () => whenLeaving(() => void signOutNow())
  const signOutNow = async () => {
    try {
      await root.logout()
    } finally {
      c.signedOut()
    }
  }
  const who =
    c.me.kind === 'op'
      ? t('shell.operator')
      : c.me.kind === 'sso'
        ? (c.me.name || c.me.email || t('shell.signedIn'))
        : t('shell.admin', { prefix: (c.me.keyPrefix ?? '').slice(0, 6) }).trim()
  const readOnly = app?.role === 'viewer'
  const switcher: MenuItem[] = [
    ...c.apps.map((x) => ({ key: x.id, label: x.name, lead: <AppAvatar slug={x.slug} name={x.name} />, href: appHref(x.slug), checked: x.slug === navApp?.slug })),
    ...(c.apps.length ? (['-'] as MenuItem[]) : []),
    { label: t('shell.allApplications'), icon: 'apps', href: '#/apps' },
    ...(c.canCreate ? [{ label: t('shell.newApp'), icon: 'plus' as IconName, href: '#/setup' }] : []),
  ]
  const account: MenuItem[] = [
    { label: t('shell.yourAccount'), icon: 'access', href: '#/preferences?s=account' },
    '-',
    { label: t('shell.signOut'), icon: 'out', onClick: signOut },
  ]
  const themeTo = t(dark ? 'shell.themeLight' : 'shell.themeDark')
  // A page with its list beside the item keeps the list when another item is opened.
  const listed = route.view === 'app' && LISTED.has(route.tab)
  const key = route.view === 'app' ? `${route.app}/${route.tab}/${listed ? '' : route.id}` : route.view

  const sub =
    area?.id === 'settings' && app ? (
      <nav class="subnav" aria-label={t('area.settings')}>
        {SETTINGS.map((g) => [
          <h6 key={g.id}>{t(`set.${g.id}`)}</h6>,
          ...g.tabs.map((k) => [
            <a key={k} href={appHref(app.slug, k)} aria-current={route.view === 'app' && route.tab === k ? 'page' : undefined}>
              {tabLabel(k)}
              {counts[k] ? (
                <span class="ct" title={k === 'perms' ? t('shell.overrides') : undefined}>
                  {counts[k]}
                </span>
              ) : null}
            </a>,
            route.view === 'app' && route.tab === k ? <PageParts key={`${k}-parts`} of={key} /> : null,
          ]),
        ])}
      </nav>
    ) : admin ? (
      <nav class="subnav" aria-label={t(c.me.desktop ? 'admin.computer' : 'admin.title')}>
        {adminPages(c.me).map((g) => [
          <h6 key={g.id}>{t(`admin.${g.id}`)}</h6>,
          ...g.views.map((v) => [
            <a key={v} href={`#/${v}`} aria-current={route.view === v ? 'page' : undefined}>
              {adminLabel(v)}
              {v === 'health' ? updateMark : null}
            </a>,
            route.view === v ? <PageParts key={`${v}-parts`} of={key} /> : null,
          ]),
        ])}
      </nav>
    ) : null

  return (
    <TipGroup>
      <div class={`shell ${open ? 'open' : ''} ${rail ? 'rail' : ''}`}>
        <aside class="side" aria-label={t('shell.navigation')}>
          <a class="brand" href={c.me.desktop ? '#/protection' : '#/apps'} title={t('shell.home')} aria-label={t('shell.homeLabel')}>
            <BrandMark assistantActive={assistantOn} />
            <b>Evokai</b>
          </a>
          {appsOn ? (
            <div class="switchbox">
              <Menu
                align="start"
                width={228}
                items={switcher}
                trigger={
                  <button class="switch" type="button">
                    {navApp ? <AppAvatar slug={navApp.slug} name={navApp.name} /> : <span class="av all">E</span>}
                    <span class="nm">{navApp ? navApp.name : t('shell.allApplications')}</span>
                    <span class="chev">
                      <Icon name="down" />
                    </span>
                  </button>
                }
              />
            </div>
          ) : null}
          <nav class="navs" aria-label={navApp?.name ?? t('shell.console')}>
            {c.me.desktop ? nav('#/protection', t('page.protection'), 'security', route.view === 'protection') : null}
            {c.me.desktop ? nav('#/activity', t('page.activity'), 'usage', route.view === 'activity') : null}
            {c.me.desktop ? nav('#/data', t('page.data'), 'knowledge', route.view === 'data') : null}
            {c.me.desktop && !navApp ? nav('#/apps', t('page.myAgents'), 'agents', route.view === 'apps' || route.view === 'setup') : null}
            {navApp
              ? AREAS.map((a) => [
                  nav(appHref(navApp.slug, a.tabs[0]), areaLabel(a.id), AREA_ICON[a.id], route.view === 'app' && area?.id === a.id, badge(a.id)),
                  a.id === 'workflows'
                    ? nav(`#/playground?app=${encodeURIComponent(navApp.slug)}`, t('page.playground'), 'play', route.view === 'playground')
                    : null,
                ])
              : null}
            {navApp ? <span class="grow" /> : null}
            {appsOn && !navApp && !c.me.desktop ? nav('#/apps', t('page.applications'), 'apps', route.view === 'apps' || route.view === 'setup') : null}
            {appsOn && !navApp ? nav('#/playground', t('page.playground'), 'play', route.view === 'playground') : null}
            {gatewayOn && !c.me.desktop ? nav('#/gateways', t('page.gateways'), 'connections', route.view === 'gateways' || route.view === 'proxy' || route.view === 'ai-use') : null}
            {c.me.desktop ? null : nav('#/health', t('admin.title'), 'admin', admin, updateMark)}
          </nav>
          <div class="foot">
            <div class="look navs">
              {c.me.desktop
                ? nav('#/program', t(navApp ? 'admin.computerOf' : 'admin.computer'), 'settings', admin, updateMark)
                : nav('#/preferences', t('page.preferences'), 'settings', route.view === 'preferences')}
              <Tip label={themeTo} side={rail ? 'right' : 'top'}>
                <button class="btn ic sm ghost" type="button" aria-label={themeTo} onClick={() => toggleTheme()}>
                  <Icon name={dark ? 'sun' : 'moon'} />
                </button>
              </Tip>
            </div>
            {c.me.desktop ? null : <Menu
              align="start"
              side="top"
              items={account}
              trigger={
                <button class="me" type="button" title={t('shell.yourAccount')}>
                  <i>{c.me.kind === 'op' ? 'OP' : c.me.kind === 'sso' ? (c.me.name || c.me.email || '?').slice(0, 2).toUpperCase() : 'AD'}</i>
                  <span>
                    {who}
                    <small>{app?.role ?? (c.me.deploymentOwner ? 'owner' : t('shell.account'))}</small>
                  </span>
                </button>
              }
            />}
          </div>
        </aside>
        <button class="veil" type="button" hidden={!open} aria-label={t('common.close')} onClick={() => setOpen(false)} />
        <div class={`content ${assistantOn ? 'withassistant' : ''}`}>
          <div class="topbar">
            <Btn kind="ic sm ghost mbar" label={t('shell.menu')} onClick={() => setOpen(!open)}>
              <Icon name="menu" />
            </Btn>
            <Tip label={`${t(rail ? 'shell.expand' : 'shell.collapse')} (Ctrl B)`}>
              <button type="button" class="btn ic sm ghost railb" aria-label={t(rail ? 'shell.expand' : 'shell.collapse')} aria-expanded={!rail} onClick={flipRail}>
                <Icon name="rail" />
              </button>
            </Tip>
            <Crumbs route={route} app={app} gatewayPages={gatewayOn && proxyReader(c.me)} desktop={!!c.me.desktop} />
            <span class="topslot" id="top-info" />
            <span class="sp" />
            <button class="cmdk" onClick={() => setPal(true)} aria-label={t('shell.goTo')}>
              <Icon name="search" />
              <span>{t('shell.goTo')}</span>
              <kbd>Ctrl K</kbd>
            </button>
            {c.me.desktop && !appsOn ? null : <GuidesMenu />}
            <span class="topslot" id="top-actions" />
          </div>
          <div class={sub ? 'withsub' : 'nosub'}>
            {sub}
            <main class={`enter ${ws === 'no' ? 'page' : 'ws'} ${readOnly ? 'ro' : ''}`} key={key}>
              {c.me.desktop && route.view !== 'program' ? <UpdateNotice /> : null}
              {c.me.desktop && !appsOn ? null : <TourInvite />}
              {readOnly ? (
                <p class="hint rob" role="status">
                  {t('shell.readOnly', { app: app!.name })}
                </p>
              ) : null}
              {app && alerts.length ? <CostBanner app={app} alerts={alerts} /> : null}
              {page(route, app, c.me)}
              <UnsavedBar />
            </main>
          </div>
        </div>
        {pal ? <Palette apps={c.apps} me={c.me} current={navApp?.slug ?? null} onClose={() => setPal(false)} /> : null}
        <LeaveDialog />
        {appsOn ? <AssistantLauncher state={assistant} dark={dark} /> : null}
        <TourOverlay />
      </div>
    </TipGroup>
  )
}

/** The words of a heading without the tags after them. */
const firstText = (el: Node): string => {
  for (const n of el.childNodes) {
    const v = n.nodeType === Node.TEXT_NODE ? (n.textContent ?? '').trim() : firstText(n)
    if (v) return v
  }
  return ''
}

/**
 * The sections of the settings page being read, under its name in the column: a long page is a click from any of its
 * parts. They are the titles of its panels, read again when the page changes.
 */
function PageParts({ of }: { of: string }) {
  const [parts, setParts] = useState<Array<{ text: string; el: HTMLElement }>>([])
  const [at, setAt] = useState(0)
  useEffect(() => {
    const main = document.querySelector<HTMLElement>('main.page')
    if (!main) return
    const read = () => {
      const found = [...main.querySelectorAll<HTMLElement>('.panel > h3')]
        .filter((h) => !h.parentElement!.parentElement!.closest('.panel') && h.offsetParent)
        .map((el) => ({ el, text: firstText(el) }))
        .filter((x) => x.text)
      setParts((now) => (now.length === found.length && now.every((x, i) => x.el === found[i]!.el && x.text === found[i]!.text) ? now : found))
    }
    let due = 0
    const seen = new MutationObserver(() => {
      clearTimeout(due)
      due = window.setTimeout(read, 120)
    })
    seen.observe(main, { childList: true, subtree: true })
    read()
    return () => {
      seen.disconnect()
      clearTimeout(due)
    }
  }, [of])
  useEffect(() => {
    const on = () => setAt(Math.max(0, parts.filter((x) => x.el.getBoundingClientRect().top < 160).length - 1))
    on()
    return onPageScroll(on)
  }, [parts])
  if (parts.length < 4) return null
  return (
    <div class="parts">
      {parts.map((x, i) => (
        <button key={i} type="button" aria-current={i === at ? 'true' : undefined} onClick={() => x.el.scrollIntoView({ block: 'start', behavior: matchMedia('(prefers-reduced-motion:reduce)').matches ? 'auto' : 'smooth' })}>
          {x.text}
        </button>
      ))}
    </div>
  )
}

/** Where the page is: its area with the area's other pages beside it, or the way back from one item to its list. */
function Crumbs({ route, app, gatewayPages, desktop }: { route: Route; app: ConsoleApplication | null; gatewayPages: boolean; desktop: boolean }) {
  const path: Array<[string, string?]> = []
  let tabs: Array<{ label: string; href: string; on: boolean; n?: number }> = []
  if (route.view === 'app') {
    const area = areaOf(route.tab)
    if (!app) path.push([t('page.notFound')])
    else if (route.id && !LISTED.has(route.tab)) {
      path.push([tabLabel(route.tab), appHref(app.slug, route.tab)])
      path.push([
        route.id === 'new'
          ? t('common.new')
          : route.tab === 'workflows' && route.id.startsWith('run:')
            ? t('wf.runCrumb', { id: route.id.slice(4, 12) })
            : route.id,
      ])
    } else if (area.id === 'settings') path.push([t('area.settings')])
    else {
      path.push([areaLabel(area.id)])
      const counts = tabCounts(app)
      if (area.tabs.length > 1) tabs = area.tabs.map((k) => ({ label: k === 'overview' ? t('td.tab') : tabLabel(k), href: appHref(app.slug, k), on: k === route.tab, n: k === 'overview' ? undefined : counts[k] }))
    }
  } else if (route.view === 'gateways' && route.gateway) path.push([t('page.gateways'), '#/gateways'], [route.gateway])
  else if (route.view === 'gateways' || route.view === 'proxy' || route.view === 'ai-use') {
    path.push([t('page.gateways')])
    tabs = [
      { label: t('page.gateways'), href: '#/gateways', on: route.view === 'gateways' },
      { label: t('page.aiUse'), href: '#/ai-use', on: route.view === 'ai-use' },
      ...(gatewayPages ? [{ label: t('page.proxy'), href: '#/proxy', on: route.view === 'proxy' }] : []),
    ]
  } else if (route.view === 'setup') path.push([t('page.applications'), '#/apps'], [t('page.setup')])
  else if (isAdmin(route.view, desktop)) path.push([t(desktop ? 'admin.computer' : 'admin.title')])
  else path.push([({ apps: t('page.applications'), playground: t('page.playground'), preferences: t('page.preferences'), protection: t('page.protection'), activity: t('page.activity'), data: t('page.data') } as Record<string, string>)[route.view] ?? t('page.notFound')])
  return (
    <>
      <nav class="crumbs" aria-label={t('shell.breadcrumb')}>
        {path.map(([label, href], i) => [
          i ? <Icon key={`c${i}`} name="chev" /> : null,
          href && i < path.length - 1 ? (
            <a key={label} href={href}>
              {label}
            </a>
          ) : (
            <b key={label}>{label}</b>
          ),
        ])}
      </nav>
      {tabs.length ? (
        <nav class="areatabs" aria-label={path[0]![0]}>
          {tabs.map((x) => (
            <a key={x.href} href={x.href} aria-current={x.on ? 'page' : undefined}>
              {x.label}
              {x.n != null ? <span class="n">{x.n}</span> : null}
            </a>
          ))}
        </nav>
      ) : null}
    </>
  )
}

/**
 * The open cost alerts of the selected application, read when the application changes (and when a page says they
 * changed), never on every render. A failure only hides the banner.
 */
function useCostAlerts(app: ConsoleApplication | null): CostAlert[] {
  const [state, setState] = useState<{ app: string; items: CostAlert[] } | null>(null)
  const id = app?.id ?? null
  useEffect(() => {
    if (!id) return
    let live = true
    const read = () =>
      forApp(id)
        .admin.costs.alerts({ open: true })
        .then((items) => live && setState({ app: id, items }))
        .catch(() => live && setState({ app: id, items: [] }))
    void read()
    const again = (e: Event) => {
      const d = (e as CustomEvent<{ app?: string }>).detail
      if (!d?.app || d.app === id) void read()
    }
    addEventListener(ALERTS_CHANGED, again)
    return () => {
      live = false
      removeEventListener(ALERTS_CHANGED, again)
    }
  }, [id])
  return state && state.app === id ? state.items : []
}

/** The banner of the open cost alerts: the most important one, a link to the forecast, and acknowledging them all. */
function CostBanner({ app, alerts }: { app: ConsoleApplication; alerts: CostAlert[] }) {
  const [busy, setBusy] = useState(false)
  const top = bannerAlert(alerts)
  if (!top) return null
  const open = alerts.filter((a) => !a.acknowledgedAt)
  const ack = async () => {
    setBusy(true)
    try {
      await Promise.all(open.map((a) => forApp(app.id).admin.costs.acknowledge(a.id)))
    } catch {
      // What was acknowledged stays so; the banner reads the alerts again either way.
    } finally {
      setBusy(false)
      dispatchEvent(new CustomEvent(ALERTS_CHANGED, { detail: { app: app.id, from: 'banner' } }))
    }
  }
  return (
    <div class="banner" role="status">
      <span class="bi" aria-hidden="true">
        !
      </span>
      <span class="bt">
        <b>{alertText(top)}</b>
        {open.length > 1 ? <span class="s"> {tn('costs.banner.more', open.length - 1)}</span> : null}
      </span>
      <span class="x">
        <Btn sm kind="ghost" href={appHref(app.slug, 'usage')}>
          {t('costs.banner.see')}
        </Btn>
        {app.role !== 'viewer' ? (
          <Btn sm busy={busy ? t('costs.acking') : false} onClick={() => void ack()}>
            {t(open.length > 1 ? 'costs.banner.ackAll' : 'costs.ack')}
          </Btn>
        ) : null}
      </span>
    </div>
  )
}

