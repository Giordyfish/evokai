/**
 * New versions, on the Health page of a deployment owner: what is new, the choice to skip a version, and on an install
 * with an updater the button that installs it, its progress and how it ended. Release notes are remote text: shown as
 * plain text, never as markup, and the only link is the release's page.
 */
import { useEffect, useRef, useState } from 'preact/hooks'

import type { ServerUpdate, UpdatesView } from '@client/core/types'
import { consoleJson, describe } from '../api'
import { ago, day } from '../format'
import { t } from '../i18n'
import { Ring, toast } from '../magic'
import { Btn, Icon, Panel, Switch } from '../ui'
import { errorText, failed, reasonText, running, STEPS, stepAt } from '../updates'
import { UPDATES } from '../updatesLive'

type Props = { view: UpdatesView; set: (v: UpdatesView) => void }

function Out({ href, children }: { href: string; children: string }) {
  return (
    <a class="btn sm" href={href} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  )
}

/** The panel over the checks: nothing when there is nothing to say. */
export function UpdatePanel({ view, away, set }: Props & { away: boolean }) {
  const [asking, setAsking] = useState(false)
  const [busy, setBusy] = useState<'skip' | 'install' | null>(null)
  const [error, setError] = useState<string | null>(null)
  const update = view.install?.update ?? null
  const going = running(view)
  // The outcome is told by the version that runs now, to a page loaded from the one before.
  const watched = useRef(false)
  const [installed, setInstalled] = useState<string | null>(null)
  useEffect(() => {
    if (going) watched.current = true
    else if (watched.current && update) {
      watched.current = false
      if (update.outcome === 'installed') {
        setInstalled(update.to)
        toast(t('updates.installed', { version: update.to }), t('updates.reloadSub'), 'embers')
      } else toast(t('updates.notInstalled', { version: update.to }), errorText(update.error?.code), null)
    }
  }, [going, update?.outcome])

  if (going && update) return <Progress update={update} away={away} silent={view.install?.reason === 'silent'} />
  if (installed)
    return (
      <Panel title={t('updates.installed', { version: installed })} cls="upd">
        <p>{t('updates.reloadHint')}</p>
        <p class="acts">
          <Btn kind="pri" onClick={() => location.reload()}>
            {t('updates.reload')}
          </Btn>
        </p>
      </Panel>
    )
  if (!view.notice || !view.latest) return null

  const act = async (what: 'skip' | 'install', run: () => Promise<UpdatesView>) => {
    setBusy(what)
    setError(null)
    try {
      set(await run())
      setAsking(false)
    } catch (e) {
      setError(describe(e))
    } finally {
      setBusy(null)
    }
  }
  const skip = () => act('skip', () => consoleJson<UpdatesView>('PUT', UPDATES, { skip: view.latest }))
  const install = () => act('install', () => consoleJson<UpdatesView>('POST', `${UPDATES}/install`, { version: view.latest, confirm: true }))
  const bad = failed(view)
  const ready = view.install?.ready
  return (
    <Panel title={t('updates.title', { version: view.latest })} cls="upd">
      {bad ? <Failure update={bad} /> : null}
      <p>{t(view.install ? 'updates.leadButton' : 'updates.leadGuide', { current: view.current })}</p>
      <details class="more" open={!bad}>
        <summary>{t('updates.whatsNew')}</summary>
        {/* One scrolling box, reachable from the keyboard: long notes do not push the checks away. */}
        <div class="notes" role="region" aria-label={t('updates.whatsNew')} tabIndex={0}>
        {view.releases.map((r) => (
          <section key={r.version}>
            <h4>
              {r.version}
              {r.publishedAt ? <small>{day(r.publishedAt, true)}</small> : null}
              <a href={r.url} target="_blank" rel="noopener noreferrer">
                {t('updates.page')}
              </a>
            </h4>
            <p>{r.notes || t('updates.noNotes')}</p>
          </section>
        ))}
        </div>
      </details>
      {view.install && !ready ? <p class="hint">{reasonText(view.install.reason)}</p> : null}
      {error ? (
        <p class="hint bad" role="alert">
          {error}
        </p>
      ) : null}
      {asking ? (
        <div class="banner" role="alertdialog" aria-label={t('updates.confirmTitle', { version: view.latest })}>
          <span class="bt">
            <b>{t('updates.confirmTitle', { version: view.latest })}</b>
            <span class="s"> {t('updates.confirmBody')}</span>
          </span>
          <span class="x">
            <Btn sm kind="ghost" onClick={() => setAsking(false)}>
              {t('common.cancel')}
            </Btn>
            <Btn sm kind="pri" busy={busy === 'install' ? t('updates.asking') : false} onClick={() => void install()}>
              {t('updates.confirm')}
            </Btn>
          </span>
        </div>
      ) : (
        <p class="acts">
          {view.install ? (
            <Btn kind="pri" disabled={!ready} onClick={() => setAsking(true)}>
              {t(bad ? 'common.tryAgain' : 'updates.install')}
            </Btn>
          ) : null}
          {ready ? null : <Out href={view.guide}>{t('updates.guide')}</Out>}
          <Btn sm kind="ghost" busy={busy === 'skip' ? t('common.saving') : false} onClick={() => void skip()}>
            {t('updates.skip')}
          </Btn>
        </p>
      )}
    </Panel>
  )
}

function Failure({ update }: { update: ServerUpdate }) {
  const broken = update.outcome === 'broken'
  return (
    <div class="updbad" role="status">
      <b>{t('updates.notInstalled', { version: update.to })}</b>
      <span>
        {errorText(update.error?.code)} {t(broken ? 'updates.broken' : update.outcome === 'restored' ? 'updates.restored' : 'updates.refused')}
      </span>
      {update.error?.detail ? <code>{update.error.detail}</code> : null}
      {update.finishedAt ? <small>{ago(update.finishedAt)}</small> : null}
    </div>
  )
}

function Progress({ update, away, silent }: { update: ServerUpdate; away: boolean; silent: boolean }) {
  const undo = update.step === 'undo'
  const at = stepAt(update)
  // While the service is down the page only knows the last step it read.
  const now = away ? Math.max(at, STEPS.indexOf('backup')) : at
  return (
    <Panel title={t('updates.running', { version: update.to })} cls="upd">
      <p role="status">{away ? t('updates.away') : silent ? reasonText('silent') : t(undo ? 'updates.undoing' : 'updates.runningSub')}</p>
      {undo ? null : (
        <ol class="updsteps">
          {STEPS.map((s, i) => (
            <li key={s} class={i < now ? 'past' : i === now ? 'now' : ''} aria-current={i === now ? 'step' : undefined}>
              <i aria-hidden="true">{i < now ? <Icon name="check" /> : i === now ? <Ring /> : null}</i>
              {t(`updates.step.${s}`)}
            </li>
          ))}
        </ol>
      )}
    </Panel>
  )
}

/** In the build card: when the service last looked, and the choice to look at all. */
export function UpdateCheck({ view, set }: Props) {
  const [busy, setBusy] = useState(false)
  const put = async (body: { check?: boolean; skip?: string }) => {
    setBusy(true)
    try {
      set(await consoleJson<UpdatesView>('PUT', UPDATES, body))
    } catch (e) {
      toast(t('updates.notSaved'), describe(e), null)
    } finally {
      setBusy(false)
    }
  }
  const { enabled, pinned, at } = view.check
  const last = view.install?.update
  const skipping = !!view.latest && !view.notice
  return (
    <div class="updcheck">
      <Switch on={enabled} disabled={pinned || busy} label={t('updates.check')} onChange={(v) => void put({ check: v })} />
      <p class="hint">
        {pinned ? `${t('updates.pinned')} ` : ''}
        {!enabled
          ? t('updates.checkOff')
          : !at
            ? t('updates.notYet')
            : skipping
              ? t('updates.skipped', { version: view.latest })
              : view.latest
                ? t('updates.found', { version: view.latest, when: ago(at) })
                : t('updates.upToDate', { when: ago(at) })}
        {last?.outcome === 'installed' && last.to === view.current && last.finishedAt ? ` ${t('updates.last', { from: last.from, when: ago(last.finishedAt) })}` : ''}
      </p>
      {skipping ? (
        <Btn sm kind="ghost" onClick={() => void put({ skip: '' })}>
          {t('updates.unskip')}
        </Btn>
      ) : null}
    </div>
  )
}
