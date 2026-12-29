/** One setting of the registry in the shared row (InheritRow): its words, its control, its source and its lock. */
import type { ComponentChildren } from 'preact'

import type { ConsoleApplication, ConsoleMe } from '@client/core/types'
import type { AgentRow } from '../agentSettings'
import { describe } from '../api'
import { rich, t } from '../i18n'
import { toast } from '../magic'
import { helpOf, inWords, type Item, type Level, nameOf, NO_DRAFT, type Row, rowOf, type SettingsView, sourceText, valueText } from '../settings'
import { appSettings } from '../settingsApi'
import { ChangedMark, Icon } from '../ui'
import { InheritRow } from './InheritRow'
import { usePreview } from './PreviewDialog'
import { SettingControl, wideControl } from './SettingControl'

/** Where the levels above are changed, for the links of a row (null when this login cannot open them). */
export interface Upstairs {
  system: string | null
  application?: string | null
}

/** The system page that changes a setting, for the deployment's owners: nobody else may open it. */
export const systemUp = (me: ConsoleMe, part: 'agents' | 'apps' | 'security'): string | null => (me.deploymentOwner ? `#/policy${part === 'agents' ? '' : `?s=${part}`}` : null)

const link = (text: string, href: string | null | undefined): ComponentChildren => (href ? <a href={href}>{text}</a> : text)

/** What a lock leaves to the levels below, by the kind of the setting. */
const lockRule = (i: Pick<Item, 'lock' | 'kind' | 'id'>): 'fixed' | 'lower' | 'off' | 'strict' | 'less' => {
  if (i.lock !== 'lower') return 'fixed'
  if (i.kind === 'bool' || i.id.startsWith('capabilities.')) return 'off'
  return i.kind === 'enum' ? 'strict' : i.kind === 'list' ? 'less' : 'lower'
}

const heldText = (item: Pick<Item, 'lock' | 'kind' | 'id'>, by: 'system' | 'application', up: Upstairs): ComponentChildren =>
  rich(`inh.held.${lockRule(item)}`, { who: link(t(by === 'system' ? 'inh.who.system' : 'inh.who.application'), up[by]) })

/** What is said of a choice a lock holds: the setting's own, or other fields that decide the same thing. */
const ignoredText = (ignored: boolean, held: readonly string[] | undefined, key: 'inh.heldAgent' | 'inh.heldHere'): ComponentChildren =>
  ignored ? t('inh.ignored') : held?.length ? rich(key, { fields: <code>{held.join(', ')}</code> }) : undefined

const lockText = (item: Item, level: Level): string => {
  const who = item.scope === 'application' ? 'apps' : level === 'system' ? 'all' : 'agents'
  return t(`inh.lock.${lockRule(item)}.${who}`)
}

const name = (id: string, changed: boolean): ComponentChildren => (
  <>
    {nameOf(id)}
    {changed ? <ChangedMark /> : null}
  </>
)

/** A setting at the system or application level. `elsewhere` is the page that already edits it: the row links there. */
export function LevelRow(p: {
  row: Row
  level: Level
  up: Upstairs
  readOnly?: boolean
  elsewhere?: { href: string; label: string }
  onChoose: (v: unknown) => void
  onLock: (on: boolean) => void
}) {
  const { row, level } = p
  const { item } = row
  const fixed = !!row.heldBy && item.lock !== 'lower'
  return (
    <InheritRow
      name={name(item.id, row.changed)}
      code={item.id}
      help={helpOf(item.id) || undefined}
      own={row.own}
      wide={!p.elsewhere && wideControl(item)}
      source={row.source === level ? sourceText(row.source, level) : link(sourceText(row.source, level), row.source === 'system' ? p.up.system : null)}
      above={row.own ? t('inh.without', { value: valueText(item, row.inherited), source: inWords(sourceText(row.from, level)) }) : undefined}
      onInherit={p.readOnly ? undefined : () => p.onChoose(null)}
      ignored={ignoredText(row.ignored, item.held, 'inh.heldHere')}
      reason={row.heldBy ? heldText(item, row.heldBy, p.up) : undefined}
      lock={item.lock === 'none' || (level === 'application' && item.scope === 'application') ? undefined : { on: row.locked, label: lockText(item, level), onChange: p.readOnly || fixed ? undefined : p.onLock }}
    >
      {p.elsewhere ? (
        <span class="inh-v">
          <b>{valueText(item, row.value)}</b> <a href={p.elsewhere.href}>{t('inh.changeIn', { page: p.elsewhere.label })}</a>
        </span>
      ) : (
        <SettingControl item={item} value={row.value} inherited={row.inherited} disabled={p.readOnly || fixed} onChange={p.onChoose} />
      )}
    </InheritRow>
  )
}

/** A setting in the agent editor. */
export function AgentSettingRow(p: {
  row: AgentRow
  up: Upstairs
  readOnly?: boolean
  changed?: boolean
  /** The application is not given this: why, with a link to Permissions. */
  blocked?: ComponentChildren
  /** Other fields of the saved agent that decide the same thing and do not count, because of a lock. */
  held?: readonly string[]
  /** A caution about the value. */
  warn?: ComponentChildren
  onChoose: (v: unknown) => void
  onFollow: () => void
}) {
  const { row } = p
  const { item } = row
  const fixed = !!row.heldBy && item.lock !== 'lower'
  return (
    <InheritRow
      name={name(item.id, !!p.changed)}
      code={item.id}
      help={helpOf(item.id) || undefined}
      own={row.own}
      quiet={!row.differs}
      wide={wideControl(item)}
      warn={p.warn}
      source={row.source === 'agent' ? (row.differs || !row.own ? sourceText('agent', 'agent') : t('inh.sameAsApp')) : link(sourceText(row.source, 'agent'), row.source === 'application' ? p.up.application : row.source === 'system' ? p.up.system : null)}
      above={item.id === 'model' && row.inherited == null ? t('inh.appNoModel') : row.own && row.differs ? t('inh.appHas', { value: valueText(item, row.inherited) }) : undefined}
      onInherit={p.readOnly ? undefined : p.onFollow}
      ignored={ignoredText(row.ignored, p.held, 'inh.heldAgent')}
      reason={p.blocked ?? (row.heldBy ? heldText(item, row.heldBy, p.up) : undefined)}
    >
      <SettingControl item={item} value={row.value} inherited={row.inherited} disabled={p.readOnly || fixed || !!p.blocked} onChange={p.onChoose} />
    </InheritRow>
  )
}

/**
 * Where the settings of a form come from, under the fields that change them, with the way back to what the system
 * gives. The way back is saved by itself: it waits for the form's own changes to be saved or dropped.
 */
export function SourceNote(p: { app: ConsoleApplication; view: SettingsView; up: Upstairs; ids: string[]; disabled?: boolean; onDone: () => Promise<void> }) {
  const preview = usePreview(p.view.items)
  const rows = p.ids.flatMap((id) => p.view.items.filter((i) => i.id === id)).map((i) => rowOf(i, p.view, 'application', NO_DRAFT))
  const row = rows[0]
  if (!row) return null
  const api = appSettings(p.app.id)
  const reset = async () => {
    const values = Object.fromEntries(p.ids.map((id) => [id, null]))
    try {
      const ok = await preview.confirm(api.preview({ values }))
      if (!ok) return
      await api.put({ values, note: ok.note })
      toast(t('inh.saved'), nameOf(row.item.id))
      await p.onDone()
    } catch (err) {
      toast(t('limits.notSaved'), describe(err), null)
    }
  }
  return (
    <>
      {preview.dialog}
      <p class="inh-s note">
        <b>{nameOf(row.item.id)}</b>
        <span>{row.source === 'system' ? link(sourceText('system', 'application'), p.up.system) : sourceText(row.source, 'application')}</span>
        {row.own ? <span>{t('inh.without', { value: valueText(row.item, row.inherited), source: inWords(sourceText(row.from, 'application')) })}</span> : null}
        {row.own && p.app.role === 'owner' ? (
          <button type="button" class="lnk" disabled={p.disabled} title={p.disabled ? t('note.saveFirst') : undefined} onClick={() => void reset()}>
            <Icon name="undo" /> {t('inh.back')}
          </button>
        ) : null}
        {row.heldBy ? (
          <span class="inh-l">
            <Icon name="lock" /> <span>{heldText(row.item, row.heldBy, p.up)}</span>
          </span>
        ) : null}
      </p>
    </>
  )
}
