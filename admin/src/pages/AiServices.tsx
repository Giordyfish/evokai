/**
 * The AI services of the catalogue, each with what it is for and who runs it, and what blocks them: everything, a kind,
 * a part of the world, or one by one. The same list on the Gateway proxy page and on a gateway's Rules page (drafts,
 * saved with a button) and on Evokai Desktop's Protection page (each change holds at once).
 */
import { useMemo, useState } from 'preact/hooks'

import type { AiBlocks, AiCatalogue, AiService } from '@client/core/types'
import { flip, found, type InUse, isBlocked, isException, noException, openWhy, readIn, sameChoice, toggled } from '../aiServices'
import { consoleJson, describe } from '../api'
import { intlTag, num, t, type TextKey, tn } from '../i18n'
import { sparkle, toast } from '../magic'
import { useLoad } from '../state'
import { Btn, Icon, Panel, Switch, Tag } from '../ui'
import { useUnsaved } from '../unsaved'
import { Loads } from './common'

interface ListProps {
  choice: AiBlocks
  onChange: (c: AiBlocks) => void
  use: InUse
  /** Why a group leaves the services in use open: on a person's computer Evokai can protect them, else a gateway enables them. */
  spares: 'computer' | 'gateway'
  disabled?: boolean
  /** Attempts of the last 7 days, by service. */
  attempts?: Record<string, number>
  /** What a company blocks on this computer: it cannot be opened here. */
  above?: { name: string; choice: AiBlocks; use: InUse } | null
}

export function AiServices(p: ListProps) {
  const load = useLoad(() => consoleJson<AiCatalogue>('GET', '/v1/admin/ai-services'), [])
  return (
    <Loads load={load} what={t('ai.what')} panel={false}>
      {(c) => <List c={c} {...p} />}
    </Loads>
  )
}

const kindName = (k: string): string => t(`ai.kind.${k}` as TextKey)

function List({ c, choice, onChange, use, spares, disabled, attempts, above }: ListProps & { c: AiCatalogue }) {
  const [query, setQuery] = useState('')
  const country = useMemo(() => {
    const names = new Intl.DisplayNames([intlTag()], { type: 'region' })
    return (s: AiService) => names.of(s.country) ?? s.country
  }, [])
  const sorted = useMemo(() => [...c.items].sort((a, b) => a.name.localeCompare(b.name)), [c])
  const shown = found(sorted, query, (s) => `${country(s)} ${s.kinds.map(kindName).join(' ')}`)
  const byAbove = (s: AiService): boolean => !!above && isBlocked(above.choice, s, above.use)
  const closed = (s: AiService): boolean => byAbove(s) || isBlocked(choice, s, use)
  // Everything is blocked: the groups below have nothing left to say.
  const every = choice.all || !!above?.choice.all
  const row = (s: AiService) => {
    const why = byAbove(s) ? null : openWhy(choice, s, use)
    const reads = byAbove(s) || why === 'read' ? [] : readIn(s, use)
    const n = attempts?.[s.id] ?? 0
    return (
      <li key={s.id}>
        <div>
          <b>{s.name}</b>
          <span class="dkline">
            {s.kinds.map(kindName).join(', ')} · {s.company}
            {s.region === s.country.toLowerCase() ? '' : `, ${country(s)}`}
          </span>
          {why ? <span class="dkline">{t(why === 'spare' ? `ai.open.spare.${spares}` : `ai.open.${why}`)}</span> : null}
          {reads.length ? <span class="dkline">{t('ai.open.part', { hosts: reads.join(', ') })}</span> : null}
          {isException(choice, s) && !byAbove(s) ? (
            <span class="dkline">
              {t('ai.exception')}{' '}
              {disabled ? null : (
                <button
                  type="button"
                  class="btn ghost sm"
                  aria-label={t('ai.exceptionUndoOf', { name: s.name })}
                  onClick={(e) => {
                    // The button goes away with the exception: the keyboard stays on the row.
                    e.currentTarget.closest('li')?.querySelector<HTMLElement>('[role="switch"]')?.focus()
                    onChange(noException(choice, s))
                  }}
                >
                  {t('ai.exceptionUndo')}
                </button>
              )}
            </span>
          ) : null}
        </div>
        {n ? <Tag>{tn('ai.attempts', n)}</Tag> : null}
        {byAbove(s) ? <Tag>{t('ai.above', { company: above?.name ?? '' })}</Tag> : null}
        <Switch on={closed(s)} aria={t('ai.block', { name: s.name })} disabled={disabled || byAbove(s) || why === 'read'} onChange={(on) => onChange(flip(choice, s, on, use))} />
      </li>
    )
  }
  return (
    <div class="ais">
      <div class="dkswitch">
        <Switch on={every} disabled={disabled || !!above?.choice.all} aria={t('ai.all')} onChange={(all) => onChange({ ...choice, all })} />
        <div>
          <b>{t('ai.all')}</b>
          <p class="hint">{t(`ai.allHint.${spares}`)}</p>
        </div>
      </div>
      <div class="aikinds" role="group" aria-label={t('ai.byKind')}>
        <span class="s">{t('ai.byKind')}</span>
        {c.kinds.map((k) => {
          const held = (every && k !== 'developer') || !!above?.choice.kinds.includes(k)
          const on = held || choice.kinds.includes(k)
          return (
            <button key={k} type="button" class={`btn sm ${on ? 'pri' : ''}`} aria-pressed={on} disabled={disabled || held} onClick={() => onChange({ ...choice, kinds: toggled(choice.kinds, k, !on) })}>
              {kindName(k)}
            </button>
          )
        })}
      </div>
      <input class="in" type="search" value={query} placeholder={t('ai.find')} aria-label={t('ai.find')} onInput={(e) => setQuery(e.currentTarget.value)} />
      <div class="airegions">
        {c.regions.map((r) => {
          const mine = shown.filter((s) => s.region === r)
          if (!mine.length) return null
          const held = every || !!above?.choice.regions.includes(r)
          const on = held || choice.regions.includes(r)
          const name = t(`ai.region.${r}`)
          return (
            <details key={`${r}${query ? ':q' : ''}`} class="acc" open={!!query}>
              <summary class="item">
                <div class="t">
                  <span class="cv">
                    <Icon name="chev" />
                  </span>
                  <div>
                    <b>{name}</b>
                    <small>{t('ai.count', { n: mine.filter(closed).length, total: mine.length })}</small>
                  </div>
                </div>
                <div class="prov" />
                <div class="ctl" onClick={(e) => e.preventDefault()}>
                  <Switch on={on} aria={t('ai.block', { name })} disabled={disabled || held} onChange={(v) => onChange({ ...choice, regions: toggled(choice.regions, r, v) })} />
                </div>
              </summary>
              <ul class="dktools">{mine.map(row)}</ul>
            </details>
          )
        })}
        {shown.length ? null : <p class="s aino">{t('ai.none')}</p>}
      </div>
      <p class="hint">{t('ai.where', { n: num(c.items.length) })}</p>
    </div>
  )
}

/** The list as a draft: changed until it is saved, or discarded. */
export function AiServicesPanel(p: Omit<ListProps, 'choice' | 'onChange' | 'disabled' | 'above'> & { title: string; sub: string; saved: AiBlocks; edit: boolean; save: (c: AiBlocks) => Promise<void>; done: string; tour?: string }) {
  const [choice, setChoice] = useState(p.saved)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const changed = p.edit && !sameChoice(choice, p.saved)
  const discard = () => {
    setChoice(p.saved)
    setError(null)
  }
  const save = async (e?: Event): Promise<boolean> => {
    const btn = e?.currentTarget as Element | undefined
    setBusy(true)
    setError(null)
    try {
      await p.save(choice)
      sparkle(btn)
      toast(t('ai.saved'), p.done, null)
      return true
    } catch (err) {
      setError(describe(err))
      return false
    } finally {
      setBusy(false)
    }
  }
  useUnsaved(changed, { label: p.title, save: () => save(), discard })
  return (
    <Panel
      title={p.title}
      changed={changed}
      style="margin-bottom:16px"
      tour={p.tour}
      actions={
        p.edit ? (
          <Btn sm kind="pri" check busy={busy ? t('common.saving') : false} disabled={!changed} onClick={(e) => void save(e)}>
            {t('common.save')}
          </Btn>
        ) : null
      }
    >
      <p class="hint">{p.sub}</p>
      <AiServices choice={choice} onChange={setChoice} use={p.use} spares={p.spares} attempts={p.attempts} disabled={!p.edit} />
      {error ? (
        <p class="callout bad" role="alert">
          <span>{error}</span>
        </p>
      ) : null}
    </Panel>
  )
}
