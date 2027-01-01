/**
 * «Go to»: one search box for the console's pages and settings and for what the service finds by name (agents, tools,
 * knowledge, keys...). A modal dialog with a combobox and its listbox: arrows move, Home and End jump, Enter opens,
 * Escape closes and gives the focus back to what opened it.
 */
import { useEffect, useMemo, useRef, useState } from 'preact/hooks'

import type { ConsoleApplication, ConsoleMe } from '@client/core/types'
import { consoleJson } from './api'
import { locale, t, tn } from './i18n'
import { Empty, Ring } from './magic'
import { moduleOn, proxyReader } from './moduleSwitch'
import { tabs } from './nav'
import { hitDetail, hitHref, hitKind, hitWhere, moveHighlight, type SearchHit } from './search'
import { APPLICATION_SETTINGS, helpOf, matches, nameOf, PAGE_OF, SETTING_IDS } from './settings'
import { appHref, go } from './state'
import { Modal } from './ui'
import { whenLeaving } from './unsaved'

/** A row of the list: what it reads, where it opens, its kind, where it lives and other words that find it. */
type Row = { key: string; label: string; detail: string; href: string; kind: string; where: string | null; words?: string }

/** The sections of «Look and language» the palette can open directly. */
const PREF_SECTIONS = (): Array<[string, string]> => [
  ['language', t('prefs.language')],
  ['appearance', t('prefs.appearance')],
  ['a11y', t('prefs.a11y')],
  ['keys', t('prefs.keyboard')],
]

function pages(apps: ConsoleApplication[], me: ConsoleMe): Row[] {
  const page = (label: string, href: string, where: string | null = null, kind = t('shell.kindPage')): Row => ({
    key: href,
    label,
    detail: '',
    href,
    kind,
    where,
  })
  return [
    ...(me.desktop ? [page(t('page.protection'), '#/protection'), page(t('page.activity'), '#/activity'), page(t('page.data'), '#/data'), page(`${t('admin.computer')}: ${t('page.program')}`, '#/program')] : []),
    ...(moduleOn(me, 'applications')
      ? [page(t('page.applications'), '#/apps'), page(t('page.playground'), '#/playground'), page(t('page.usage'), '#/usage')]
      : []),
    ...(moduleOn(me, 'gateway') ? [page(t('page.gateways'), '#/gateways'), page(t('page.aiUse'), '#/ai-use')] : []),
    ...(moduleOn(me, 'gateway') && proxyReader(me) ? [page(t('page.proxy'), '#/proxy')] : []),
    page(t('page.health'), '#/health'),
    ...(me.deploymentOwner ? [page(t('page.modules'), '#/modules')] : []),
    { ...page(t('page.preferences'), '#/preferences'), words: t('prefs.words') },
    ...PREF_SECTIONS().map(([k, l]) => page(`${t('page.preferences')}: ${l}`, `#/preferences?s=${k}`)),
    ...apps.flatMap((a) => [
      page(a.name, appHref(a.slug), null, t('shell.kindApplication')),
      ...tabs()
        .slice(1)
        .map(([k, l]) => page(l, appHref(a.slug, k), a.name)),
    ]),
  ]
}

/** The settings that go down from the system to applications and agents, by name: each opens where it is changed. */
function settingRows(q: string, apps: ConsoleApplication[], me: ConsoleMe, current: string | null): Row[] {
  if (q.length < 2 || !moduleOn(me, 'applications')) return []
  const app = apps.find((a) => a.slug === current) ?? apps[0]
  return SETTING_IDS.filter((id) => matches(id, q)).slice(0, 6).flatMap((id) => {
    const own = APPLICATION_SETTINGS.has(id)
    const find = encodeURIComponent(id)
    const row = (href: string, where: string): Row => ({ key: href, label: nameOf(id), detail: helpOf(id), href, kind: t('inh.kind'), where })
    const page = PAGE_OF[id]
    return [
      ...(app ? [row(page ? `${appHref(app.slug, page)}?setting=${find}` : `${appHref(app.slug, 'defaults')}?${own ? 's=own&' : ''}find=${find}`, app.name)] : []),
      ...(me.deploymentOwner ? [row(`#/policy?s=${own ? 'apps' : 'agents'}&find=${find}`, t('page.systemPolicy'))] : []),
    ]
  })
}

/** Pages whose name (or application) holds every word of the query. */
const matching = (rows: Row[], q: string): Row[] => {
  const words = q.toLowerCase().split(/\s+/).filter(Boolean)
  if (!words.length) return rows
  return rows.filter((r) => {
    const text = `${r.label} ${r.where ?? ''} ${r.words ?? ''}`.toLowerCase()
    return words.every((w) => text.includes(w))
  })
}

export function Palette({ apps, me, current, onClose }: { apps: ConsoleApplication[]; me: ConsoleMe; current: string | null; onClose: () => void }) {
  const [q, setQ] = useState('')
  const [hl, setHl] = useState(0)
  const [found, setFound] = useState<{ q: string; hits: SearchHit[] } | null>(null)
  const [state, setState] = useState<'idle' | 'busy' | 'failed'>('idle')
  const list = useRef<HTMLUListElement>(null)
  const all = useMemo(() => pages(apps, me), [apps, me, locale()])
  const query = q.trim()

  // The service is asked once the typing pauses; an answer to an older query is dropped.
  useEffect(() => {
    if (query.length < 2) {
      setFound(null)
      setState('idle')
      return
    }
    let live = true
    setState('busy')
    const timer = setTimeout(() => {
      consoleJson<{ items: SearchHit[] }>('GET', `/v1/console/search?q=${encodeURIComponent(query)}&limit=30`)
        .then((r) => {
          if (!live) return
          setFound({ q: query, hits: r.items })
          setState('idle')
        })
        .catch(() => live && setState('failed'))
    }, 180)
    return () => {
      live = false
      clearTimeout(timer)
    }
  }, [query])

  const first = apps[0]?.slug ?? null
  const hits: Row[] = (found && found.q === query ? found.hits : []).flatMap((h) => {
    const href = hitHref(h, current, first)
    return href ? [{ key: `${h.kind}:${hitWhere(h) ?? ''}:${h.name}`, label: h.name, detail: hitDetail(h), href, kind: hitKind(h), where: hitWhere(h) }] : []
  })
  const shown = matching(all, query)
  const rows = [...(query ? shown.slice(0, 8) : shown), ...settingRows(query, apps, me, current), ...hits]
  const at = Math.min(hl, rows.length - 1)

  useEffect(() => {
    list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: 'nearest' })
  }, [at])

  const pick = (href: string) => {
    onClose()
    whenLeaving(() => go(href))
  }
  const key = (e: KeyboardEvent) => {
    const step = (n: number) => {
      e.preventDefault()
      setHl(moveHighlight(at, n, rows.length))
    }
    if (e.key === 'ArrowDown') step(1)
    else if (e.key === 'ArrowUp') step(-1)
    else if ((e.key === 'Home' || e.key === 'End') && e.ctrlKey && rows.length) {
      e.preventDefault()
      setHl(e.key === 'Home' ? 0 : rows.length - 1)
    } else if (e.key === 'Enter' && rows[at]) {
      e.preventDefault()
      pick(rows[at]!.href)
    }
  }
  const optionId = (i: number) => `pal-opt-${i}`
  return (
    <Modal label={t('shell.goTo')} onClose={onClose} cls="pal">
      <div class="palin">
        <input
          data-autofocus
          role="combobox"
          aria-label={t('shell.goTo')}
          aria-expanded="true"
          aria-controls="pal-list"
          aria-autocomplete="list"
          aria-activedescendant={rows[at] ? optionId(at) : undefined}
          aria-describedby="pal-keys"
          value={q}
          placeholder={t('shell.goToPlaceholder')}
          autocomplete="off"
          spellcheck={false}
          onInput={(e) => {
            setQ(e.currentTarget.value)
            setHl(0)
          }}
          onKeyDown={key}
        />
        {state === 'busy' ? (
          <span class="palbusy" aria-hidden="true">
            <Ring />
          </span>
        ) : null}
      </div>
      <ul id="pal-list" role="listbox" aria-label={t('search.results')} ref={list}>
        {rows.map((r, i) => (
          <li
            key={r.key}
            id={optionId(i)}
            role="option"
            aria-selected={i === at}
            class={i === at ? 'hl' : ''}
            onMouseMove={() => i !== at && setHl(i)}
            onClick={() => pick(r.href)}
          >
            <span class="pt">
              <b>{r.label}</b>
              {r.detail ? <small>{r.detail}</small> : null}
            </span>
            <span class="pk">
              {r.kind}
              {r.where ? <small>{t('search.in', { where: r.where })}</small> : null}
            </span>
          </li>
        ))}
        {!rows.length && state !== 'busy' ? (
          <li role="presentation" style="display:block;cursor:default">
            <Empty size={64}>
              <b>{t('shell.nothingMatches')}</b>
              <br />
              {t('shell.tryName')}
            </Empty>
          </li>
        ) : null}
      </ul>
      <p class="palfoot" id="pal-keys">
        {state === 'failed' ? t('search.failed') : t('search.keys')}
      </p>
      <p class="sr" role="status" aria-live="polite">
        {query.length >= 2 && state !== 'busy' ? tn('search.count', rows.length) : ''}
      </p>
    </Modal>
  )
}
