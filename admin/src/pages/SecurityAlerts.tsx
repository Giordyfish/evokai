/** Security alerts: when the events become a message, where it goes, and how the last ones went. */
import { useState } from 'preact/hooks'

import type { SecurityAlertDelivery, SecurityAlertsView } from '@client/core/types'
import { describe, forApp } from '../api'
import { ago, dateTime } from '../format'
import { done, sparkle, toast } from '../magic'
import { type AlertRow, blankRow, fine, problemsOf, ruleOf, toRow, unknownControls } from '../securityAlerts'
import { useLoad } from '../state'
import { Btn, Field, Panel, ReadOnly, Seg, Switch, Tag, type Tone } from '../ui'
import { useUnsaved } from '../unsaved'
import { Loads } from './common'
import type { PolicyOwner } from './Security'
import { num, t, tn } from '../i18n'

const TONES: Record<SecurityAlertDelivery['state'], Tone> = { sent: 'ok', pending: 'warn', failed: 'bad' }
const place = (d: { kind: string; name: string }): string => (d.kind === 'webhook' ? t('sal.webhook') : `${d.kind === 'slack' ? 'Slack' : 'Teams'}: ${d.name}`)

export function SecurityAlerts({ app, gateway = false }: { app: PolicyOwner; gateway?: boolean }) {
  const api = forApp(app.id)
  const load = useLoad(async () => {
    const [view, security] = await Promise.all([api.admin.security.alerts(), api.admin.security.get()])
    return { view, ids: security.controls.map((c) => c.id) }
  }, [app.id])
  return (
    <div style="margin-top:16px">
      <Loads load={load} what={t('sal.title')}>
        {({ view, ids }) => <Alerts key={JSON.stringify([view.settings, view.hasSecret])} app={app} gateway={gateway} view={view} ids={ids} onSaved={(v) => load.set({ view: v, ids })} />}
      </Loads>
    </div>
  )
}

function Alerts({ app, gateway, view, ids, onSaved }: { app: PolicyOwner; gateway: boolean; view: SecurityAlertsView; ids: string[]; onSaved: (v: SecurityAlertsView) => void }) {
  const api = forApp(app.id)
  const owner = app.role === 'owner'
  const start = view.settings.rules.map(toRow)
  const [rows, setRows] = useState<AlertRow[]>(start)
  const [webhook, setWebhook] = useState(view.settings.webhook ?? '')
  const [secret, setSecret] = useState('')
  const [busy, setBusy] = useState<'save' | 'test' | null>(null)
  const changed = JSON.stringify(rows) !== JSON.stringify(start) || webhook.trim() !== (view.settings.webhook ?? '') || secret !== ''
  const ok = rows.every((r) => fine(r) && !unknownControls(r.controls, ids).length)
  const put = (i: number, patch: Partial<AlertRow>) => setRows(rows.map((r, k) => (k === i ? { ...r, ...patch } : r)))

  const save = async (e?: Event): Promise<boolean> => {
    const btn = e?.currentTarget as Element | undefined
    if (!ok) return false
    setBusy('save')
    try {
      const v = await api.admin.security.putAlerts({ rules: rows.map(ruleOf), webhook: webhook.trim() || null, ...(secret ? { secret } : {}) })
      sparkle(btn)
      done(btn)
      toast(t('sal.saved'), app.name)
      onSaved(v)
      return true
    } catch (err) {
      toast(t('sal.notSaved'), describe(err), null)
      return false
    } finally {
      setBusy(null)
    }
  }
  const discard = () => {
    setRows(start)
    setWebhook(view.settings.webhook ?? '')
    setSecret('')
  }
  useUnsaved(changed, { label: t('sal.title'), save: () => save(), discard })
  const test = async () => {
    setBusy('test')
    try {
      const items = await api.admin.security.testAlerts()
      toast(t(items.every((x) => x.ok) ? 'sal.testOk' : 'sal.testBad'), items.map((x) => `${place(x)} (${x.status})`).join(', '), null)
    } catch (err) {
      toast(t('sal.testBad'), describe(err), null)
    } finally {
      setBusy(null)
    }
  }

  return (
    <Panel
      title={t('sal.title')}
      actions={
        owner ? (
          <span style="display:flex;gap:8px">
            {view.destinations.length ? (
              <Btn sm disabled={changed} busy={busy === 'test' ? t('sal.test') : false} label={t('sal.testHint')} onClick={() => void test()}>
                {t('sal.test')}
              </Btn>
            ) : null}
            <Btn sm kind="pri" check disabled={!changed || !ok} busy={busy === 'save' ? t('common.saving') : false} onClick={(e) => void save(e)}>
              {t('common.save')}
            </Btn>
          </span>
        ) : undefined
      }
    >
      <p class="hint">{t('sal.sub')}</p>
      <ReadOnly when={!owner}>
        {rows.length ? null : <p class="hint">{t('sal.none')}</p>}
        {rows.map((r, i) => {
          const id = `sal-${i}`
          const bad = problemsOf(r)
          const unknown = unknownControls(r.controls, ids)
          return (
            <div key={r.id} style="border-top:1px solid var(--hair);padding:12px 0">
              <div style="display:flex;align-items:center;gap:10px;margin-bottom:6px">
                <Switch on={r.enabled} aria={t('sal.on')} onChange={(v) => put(i, { enabled: v })} />
                <b>{r.name}</b>
                <span style="flex:1" />
                <Btn sm onClick={() => setRows(rows.filter((_, k) => k !== i))}>
                  {t('sal.remove')}
                </Btn>
              </div>
              <div class="grid g2" style="gap:0 14px">
                <Field label={t('sal.name')} id={`${id}-name`} hint={t('sal.nameHint')}>
                  <input id={`${id}-name`} class="in" maxLength={80} aria-invalid={bad.name} value={r.name} onInput={(e) => put(i, { name: e.currentTarget.value })} />
                </Field>
                <Field label={t('sal.controls')} id={`${id}-ctl`} hint={unknown.length ? t('sal.unknown', { ids: unknown.join(', ') }) : t('sal.controlsHint')}>
                  <input id={`${id}-ctl`} class="in mono" spellcheck={false} aria-invalid={unknown.length > 0} value={r.controls} onInput={(e) => put(i, { controls: e.currentTarget.value })} />
                </Field>
                <Field label={t('sal.severity')}>
                  <Seg options={['low', 'medium', 'high'] as const} labels={{ low: t('sec.s.low'), medium: t('sec.s.medium'), high: t('sec.s.high') }} value={r.severity} onChange={(v) => put(i, { severity: v })} />
                </Field>
                <Field label={t('sal.stopped')} hint={t('sal.stoppedHint')}>
                  <Switch on={r.stopped_only} aria={t('sal.stopped')} onChange={(v) => put(i, { stopped_only: v })} />
                </Field>
                <Field label={t('sal.threshold')} id={`${id}-n`}>
                  <input id={`${id}-n`} class="in num" inputMode="numeric" aria-invalid={bad.threshold} value={r.threshold} onInput={(e) => put(i, { threshold: e.currentTarget.value })} />
                </Field>
                <Field label={t('sal.window')} id={`${id}-w`}>
                  <input id={`${id}-w`} class="in num" inputMode="numeric" aria-invalid={bad.window} value={r.window} onInput={(e) => put(i, { window: e.currentTarget.value })} />
                </Field>
                <Field label={t('sal.quiet')} id={`${id}-q`} hint={t('sal.quietHint')}>
                  <div class="affix">
                    <input id={`${id}-q`} class="in num" inputMode="numeric" aria-invalid={bad.quiet} value={r.quiet} onInput={(e) => put(i, { quiet: e.currentTarget.value })} />
                    <span>{t('sal.minutes')}</span>
                  </div>
                </Field>
              </div>
            </div>
          )
        })}
        {rows.length < 20 ? (
          <Btn sm onClick={() => setRows([...rows, blankRow(rows, t('sal.newName'))])}>
            {t('sal.add')}
          </Btn>
        ) : null}
        <div class="grid g2" style="gap:0 14px;margin-top:14px">
          <Field label={t('sal.webhook')} id="sal-hook" hint={t('sal.webhookHint')}>
            <input id="sal-hook" class="in mono" spellcheck={false} placeholder="https://" value={webhook} onInput={(e) => setWebhook(e.currentTarget.value)} />
          </Field>
          <Field label={t('sal.secret')} id="sal-secret" hint={t(view.hasSecret ? 'sal.secretKept' : 'sal.secretNew')}>
            <input id="sal-secret" class="in mono" type="password" autocomplete="off" value={secret} onInput={(e) => setSecret(e.currentTarget.value)} />
          </Field>
        </div>
      </ReadOnly>
      <p class="hint">{view.destinations.length ? t('sal.places', { places: view.destinations.map(place).join(', ') }) : t(gateway ? 'sal.noPlaceGateway' : 'sal.noPlace')}</p>
      {view.items.length ? (
        <>
          <h4 style="margin:14px 0 4px">{t('sal.last')}</h4>
          <div class="wx">
            <table class="tbl">
              <thead>
                <tr>
                  <th>{t('sal.when')}</th>
                  <th>{t('sal.name')}</th>
                  <th>{t('sal.events')}</th>
                  <th>{t('sal.delivery')}</th>
                </tr>
              </thead>
              <tbody>
                {view.items.map((x) => (
                  <tr key={x.id}>
                    <td title={dateTime(x.at)}>{ago(x.at)}</td>
                    <td>{x.rule}</td>
                    <td>
                      {t('sal.eventsOf', { n: num(x.count), stopped: num(x.stopped) })}
                      <div class="s">{Object.entries(x.controls).map(([c, n]) => `${c} (${num(n)})`).join(', ')}</div>
                    </td>
                    <td>
                      {x.deliveries.length ? null : <span class="s">{t('sal.onlyHere')}</span>}
                      {x.deliveries.map((d) => (
                        <div key={`${d.kind}/${d.name}`}>
                          <Tag tone={TONES[d.state]} dot>
                            {place(d)}, {t(`sal.st.${d.state}`)}
                          </Tag>
                          {d.state === 'sent' ? null : (
                            <div class="s">
                              {tn('sal.attempts', d.attempts)}
                              {d.status ? `, ${d.status}` : ''}
                            </div>
                          )}
                        </div>
                      ))}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      ) : null}
    </Panel>
  )
}
