/**
 * The settings of one level (the system or an application). As a page: search, only what was changed here, the groups
 * by what people want to do, the common choices first. As a panel: a few settings inside another page. Saving shows
 * first which applications and agents change.
 */
import type { ComponentChildren } from 'preact'
import { useState } from 'preact/hooks'

import { describe } from '../api'
import { modelIds } from '../grants'
import { t, tn } from '../i18n'
import { Empty, toast } from '../magic'
import { bodyOf, choose, dirty, type Draft, grouped, groupHelp, groupName, type Item, type Level, lock, matches, NO_DRAFT, type Row, rowOf, type SettingsApi, type SettingsView, split } from '../settings'
import { useLoad } from '../state'
import { Panel, Seg } from '../ui'
import { useUnsaved } from '../unsaved'
import { Loads } from './common'
import { usePreview } from './PreviewDialog'
import { Choices } from './SettingControl'
import { LevelRow, type Upstairs } from './SettingRow'

export interface BoardProps {
  level: Level
  api: SettingsApi
  up: Upstairs
  readOnly?: boolean
  /** The page that already edits a setting, when it is not this one. */
  elsewhere?: (id: string) => { href: string; label: string } | undefined
  /** What the page is called in the unsaved bar. */
  label: string
  onSaved?: () => void
}
type Loaded = { view: SettingsView; onView: (v: SettingsView) => void }

/** The draft of some settings: their rows, how each is drawn, and the save with its preview. */
function useSettingsDraft(p: BoardProps & Loaded, items: Item[]) {
  const { view, level } = p
  const [draft, setDraft] = useState<Draft>(NO_DRAFT)
  const [error, setError] = useState<string | null>(null)
  const preview = usePreview(view.items)
  const save = async (): Promise<boolean> => {
    setError(null)
    try {
      const body = bodyOf(draft)
      const ok = await preview.confirm(p.api.preview(body))
      if (!ok) return false
      const v = await p.api.put({ ...body, note: ok.note })
      setDraft(NO_DRAFT)
      toast(t('inh.saved'), t(level === 'system' ? 'inh.savedSystem' : 'inh.savedApp'))
      p.onView(v)
      p.onSaved?.()
      return true
    } catch (err) {
      setError(describe(err))
      return false
    }
  }
  const discard = () => {
    setDraft(NO_DRAFT)
    setError(null)
  }
  useUnsaved(dirty(draft), { label: p.label, save, discard })
  const draw = (r: Row) => (
    <LevelRow
      key={r.item.id}
      row={r}
      level={level}
      up={p.up}
      readOnly={p.readOnly}
      elsewhere={p.elsewhere?.(r.item.id)}
      onChoose={(v) => setDraft((d) => choose(d, r.item, level, v))}
      onLock={(on) => setDraft((d) => lock(d, view, r.item.id, on))}
    />
  )
  const above = (
    <>
      {preview.dialog}
      {error ? (
        <p class="hint bad" role="alert">
          {error}
        </p>
      ) : null}
    </>
  )
  return { rows: items.map((i) => rowOf(i, view, level, draft)), draw, above, changed: dirty(draft) }
}

/** A few settings of an application inside the page they belong to. */
export function SettingsPanel(p: BoardProps & Loaded & { ids: string[]; title: string; hint?: ComponentChildren; children?: ComponentChildren }) {
  const d = useSettingsDraft(p, p.ids.flatMap((id) => p.view.items.filter((i) => i.id === id)))
  return (
    <Panel title={p.title} changed={d.changed}>
      {p.hint ? <p class="hint">{p.hint}</p> : null}
      {d.above}
      <div class="inhs">{d.rows.map(d.draw)}</div>
      {p.children}
    </Panel>
  )
}

interface PageProps extends BoardProps {
  scope: Item['scope']
  /** A search the page opens with (a link from «Go to»). */
  find?: string
  intro?: ComponentChildren
}

export function SettingsBoard(p: PageProps & { deps: unknown[] }) {
  const load = useLoad(() => p.api.get(), p.deps)
  return (
    <Loads load={load} what={p.label}>
      {(view) => (
        // No permission narrows the models here: every known one is offered, and any other by its id.
        <Choices.Provider value={{ models: modelIds(view.models ?? []), other: true }}>
          <Board key={`${p.scope}${p.find ?? ''}`} {...p} view={view} onView={load.set} />
        </Choices.Provider>
      )}
    </Loads>
  )
}

export function Board(p: PageProps & Loaded) {
  const { view, level } = p
  const [query, setQuery] = useState(p.find ?? '')
  const [only, setOnly] = useState<'all' | 'here'>('all')
  const { rows, draw, above } = useSettingsDraft(p, view.items.filter((i) => i.scope === p.scope))
  const here = (r: Row) => r.own || r.locked || r.changed
  const shown = rows.filter((r) => (only === 'all' || here(r)) && (!query.trim() || matches(r.item.id, query)))
  const narrowed = only === 'here' || !!query.trim()
  const count = rows.filter(here).length
  const nothingHere = only === 'here' && !query.trim()
  return (
    <>
      {p.intro}
      {above}
      <div class="setbar" data-tour="set-bar">
        <input class="in" type="search" value={query} placeholder={t('inh.search')} aria-label={t('inh.search')} onInput={(e) => setQuery(e.currentTarget.value)} />
        <Seg options={['all', 'here'] as const} value={only} label={t('inh.show')} labels={{ all: t('inh.showAll'), here: t('inh.showHere', { n: count }) }} onChange={setOnly} />
      </div>
      <p class="sr" role="status" aria-live="polite">
        {narrowed ? tn('inh.found', shown.length) : ''}
      </p>
      {shown.length ? (
        <div class="grid">
          {grouped(shown, (r) => r.item.group).map(([g, list]) => (
            <Group key={g} id={g} rows={list} open={narrowed} keep={here} draw={draw} />
          ))}
        </div>
      ) : (
        <Empty size={64}>
          <b>{t(nothingHere ? 'inh.nothingHere' : 'inh.nothingFound')}</b>
          <br />
          {t(nothingHere ? (level === 'system' ? 'inh.nothingHereSystem' : 'inh.nothingHereApp') : 'inh.nothingFoundSub')}
        </Empty>
      )}
    </>
  )
}

function Group(p: { id: string; rows: Row[]; open: boolean; keep: (r: Row) => boolean; draw: (r: Row) => ComponentChildren }) {
  const help = groupHelp(p.id)
  return (
    <Panel title={groupName(p.id)} tour="set-group">
      {help ? <p class="hint setg">{help}</p> : null}
      <FewFirst rows={p.rows} idOf={(r) => r.item.id} keep={p.keep} open={p.open} draw={p.draw} />
    </Panel>
  )
}

/** The common settings of a list, the others one click away. */
export function FewFirst<T>(p: { rows: T[]; idOf: (r: T) => string; keep: (r: T) => boolean; open?: boolean; draw: (r: T) => ComponentChildren }) {
  // Which settings are behind «more» is settled when the page opens: a row never moves under the person's hands.
  const [first] = useState(() => new Set(split(p.rows, p.idOf, p.keep)[0].map(p.idOf)))
  const main = p.open ? p.rows : p.rows.filter((r) => first.has(p.idOf(r)))
  const more = p.open ? [] : p.rows.filter((r) => !first.has(p.idOf(r)))
  return (
    <div class="inhs">
      {main.map(p.draw)}
      {more.length ? (
        <details class="more">
          <summary>{tn('inh.more', more.length)}</summary>
          {more.map(p.draw)}
        </details>
      ) : null}
    </div>
  )
}
