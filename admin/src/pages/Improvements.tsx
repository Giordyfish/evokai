/**
 * Changes to an agent proposed from what went wrong: each as a difference, with its reason and the cases behind it.
 * The person ticks the ones to keep, runs the test cases on them, and applies them or not.
 */
import { useEffect, useState } from 'preact/hooks'

import type { ConsoleApplication, Improvement, ImprovementChange } from '@client/core/types'
import { describe, forApp } from '../api'
import { wordDiff } from '../diff'
import { ago, dateTime } from '../format'
import { done, toast } from '../magic'
import { changesCount, droppedLines, reasonText, sides, triedOn, verdict } from '../improvements'
import { appHref, useLoad } from '../state'
import { Btn, Panel, Tag } from '../ui'
import { Loads } from './common'
import { t, type TextKey } from '../i18n'

const POLL_MS = 3_000

export function Improvements({ app, agent, onApplied }: { app: ConsoleApplication; agent: string; onApplied: () => void }) {
  const api = forApp(app.id)
  const load = useLoad(() => api.admin.improvements.list(agent), [app.id, agent])
  const drafting = load.data?.items[0]?.status === 'drafting'
  useEffect(() => {
    if (!drafting) return
    const timer = setInterval(() => void load.reload(), POLL_MS)
    return () => clearInterval(timer)
  }, [drafting])
  const start = async () => {
    try {
      await api.admin.improvements.start(agent)
      await load.reload()
    } catch (err) {
      toast(t('imp.notStarted'), describe(err), null)
    }
  }
  return (
    <Loads load={load} what={t('what.improvements')}>
      {(data) => {
        const [last, ...older] = data.items
        const closed = older.filter((x) => x.status === 'applied' || x.status === 'dismissed')
        return (
          <Panel
            title={t('imp.title')}
            actions={
              data.enabled ? (
                <Btn sm disabled={app.role === 'viewer'} busy={drafting ? t('imp.drafting') : false} onClick={() => void start()}>
                  {t('imp.ask')}
                </Btn>
              ) : null
            }
          >
            <p class="hint">
              {t('imp.hint')}{' '}
              {data.enabled ? null : (
                <>
                  {t('imp.off')} <a href={appHref(app.slug, 'limits')}>{t('uq.turnOn')}</a>
                </>
              )}
            </p>
            {last && !drafting ? (
              <Proposal
                key={last.id}
                app={app}
                x={last}
                outdated={last.status === 'ready' && last.baseVersion !== data.version}
                testCases={data.testCases}
                enabled={data.enabled}
                reload={load.reload}
                onApplied={onApplied}
              />
            ) : null}
            {closed.length ? (
              <ul class="notes" style="margin-top:12px">
                {closed.slice(0, 5).map((x) => (
                  <li key={x.id}>
                    <small>
                      {t(`imp.st.${x.status}` as TextKey)}, {changesCount(x.status === 'applied' ? x.chosen.length : x.changes.length)}, {x.decidedBy}, {ago(x.decidedAt ?? x.createdAt)}
                    </small>
                  </li>
                ))}
              </ul>
            ) : null}
          </Panel>
        )
      }}
    </Loads>
  )
}

function Proposal(p: {
  app: ConsoleApplication
  x: Improvement
  outdated: boolean
  testCases: number
  enabled: boolean
  reload: () => Promise<void>
  onApplied: () => void
}) {
  const { app, x } = p
  const api = forApp(app.id)
  const [picked, setPicked] = useState<ReadonlySet<number>>(() => new Set(x.chosen.length ? x.chosen : x.changes.map((c) => c.id)))
  const [busy, setBusy] = useState<'try' | 'apply' | null>(null)
  const run = useLoad(() => (x.evalRunId ? api.admin.evals.run(x.evalRunId) : Promise.resolve(null)), [app.id, x.evalRunId])
  const running = run.data?.status === 'running'
  useEffect(() => {
    if (!running) return
    const timer = setInterval(() => void run.reload(), POLL_MS)
    return () => clearInterval(timer)
  }, [running])
  const open = x.status === 'ready'
  const canPick = open && app.role !== 'viewer' && p.enabled && !p.outdated && !running
  const off = !canPick || !picked.size
  const ran = run.data ?? null
  const tested = triedOn(x, picked, ran)
  const said = verdict(ran)
  const act = async (what: 'try' | 'apply', e: Event, f: () => Promise<void>) => {
    const el = e.currentTarget as Element
    setBusy(what)
    try {
      await f()
      done(el)
    } catch (err) {
      toast(t(what === 'try' ? 'imp.notTried' : 'imp.notApplied'), describe(err), null)
    } finally {
      setBusy(null)
    }
  }
  const ids = [...picked]
  const attempt = (e: Event) =>
    act('try', e, async () => {
      await api.admin.improvements.try(x.id, ids)
      await p.reload()
    })
  const apply = (e: Event) => {
    const untested = p.testCases > 0 && !tested
    if (untested && !confirm(t('imp.confirmUntested'))) return
    void act('apply', e, async () => {
      const out = await api.admin.improvements.apply(x.id, { changes: ids, untested })
      toast(t(out.publishState === 'pending' ? 'imp.held' : 'imp.applied'), out.version)
      await p.reload()
      p.onApplied()
    })
  }
  const dismiss = async () => {
    try {
      await api.admin.improvements.dismiss(x.id)
      await p.reload()
    } catch (err) {
      toast(t('imp.notApplied'), describe(err), null)
    }
  }
  const toggle = (id: number) => {
    const next = new Set(picked)
    if (!next.delete(id)) next.add(id)
    setPicked(next)
  }
  const left = droppedLines(x)
  return (
    <div style="margin-top:12px">
      <p class="s">
        <Tag tone={x.status === 'applied' ? 'ok' : x.status === 'failed' ? 'bad' : undefined}>{t(`imp.st.${x.status}` as TextKey)}</Tag> {dateTime(x.createdAt)}
        {x.model ? `, ${x.model}` : ''}
      </p>
      {x.status === 'failed' || x.status === 'empty' ? <p>{reasonText(x.reason)}</p> : null}
      {p.outdated ? <p class="hint bad">{t('imp.outdated')}</p> : null}
      {x.changes.map((c) => (
        <Change key={c.id} app={app} x={x} c={c} on={picked.has(c.id)} toggle={canPick ? () => toggle(c.id) : undefined} />
      ))}
      {left.length ? <p class="hint">{t('imp.dropped', { list: left.join(', ') })}</p> : null}
      {open ? (
        <>
          <p class="hint">{t('imp.read')}</p>
          {running ? <p>{t('imp.running')}</p> : null}
          {said ? (
            <p>
              <Tag tone={said.tone}>{said.text}</Tag> {tested ? null : t('imp.otherChanges')}
            </p>
          ) : ran && !running ? (
            <p class="hint bad">{t('imp.notFinished')}</p>
          ) : null}
          {p.testCases ? null : <p class="hint">{t('imp.noCases')}</p>}
          <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:12px">
            <Btn sm kind="ghost danger" disabled={app.role === 'viewer'} onClick={() => void dismiss()}>
              {t('imp.dismiss')}
            </Btn>
            <span style="flex:1" />
            {p.testCases ? (
              <Btn sm kind={tested ? undefined : 'pri'} disabled={off} busy={busy === 'try' || running ? t('evals.running') : false} onClick={(e) => void attempt(e)}>
                {t('imp.try')}
              </Btn>
            ) : null}
            <Btn sm kind={tested || !p.testCases ? 'pri' : undefined} check disabled={off} busy={busy === 'apply' ? t('common.saving') : false} onClick={apply}>
              {t('imp.apply')}
            </Btn>
          </div>
        </>
      ) : null}
    </div>
  )
}

function Change({ app, x, c, on, toggle }: { app: ConsoleApplication; x: Improvement; c: ImprovementChange; on: boolean; toggle?: () => void }) {
  const [before, after] = sides(c)
  const behind = x.cases.filter((k) => c.cases.includes(k.key))
  return (
    <article class="panel flat" style="margin-top:10px">
      <label class="affix">
        <input type="checkbox" checked={on} disabled={!toggle} onChange={toggle} />
        <b>{t(`imp.f.${c.field}` as TextKey, { name: c.name ?? '' })}</b>
        {c.removes ? <Tag tone="warn">{t('imp.removes')}</Tag> : null}
      </label>
      <div class="evdiff" aria-label={t('evals.diffLabel')}>
        {wordDiff(before, after).map((d, i) => (d.kind === 'same' ? <span key={i}>{d.text}</span> : d.kind === 'add' ? <ins key={i}>{d.text}</ins> : <del key={i}>{d.text}</del>))}
      </div>
      <p>{c.why}</p>
      <ul class="notes">
        {behind.map((k) => (
          <li key={k.key}>
            <small>
              {t(`imp.c.${k.kind}` as TextKey)}{' '}
              {k.kind === 'eval' ? (
                <code>{k.ref}</code>
              ) : (
                <a class="lnk" href={appHref(app.slug, k.kind === 'question' ? 'questions' : 'conversations', k.ref)}>
                  {k.question || t(k.kind === 'question' ? 'imp.openQuestion' : 'uq.openConversation')}
                </a>
              )}
            </small>
          </li>
        ))}
      </ul>
    </article>
  )
}
