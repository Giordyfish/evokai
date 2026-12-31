/** What answers in production and in test for an agent: promote, roll back, try. */
import { useState } from 'preact/hooks'
import type { ComponentChildren } from 'preact'

import type { ConsoleApplication, Environment } from '@client/core/types'
import { describe, forApp } from '../api'
import { heldBack, sharedLines } from '../environments'
import { ago, dateTime } from '../format'
import { done, toast } from '../magic'
import { appHref, go, useLoad } from '../state'
import { Btn, Panel, Tag } from '../ui'
import { Loads } from './common'
import { num, t } from '../i18n'

const short = (v: string) => v.slice(0, 7)

/** The mark of what comes from test (nothing for production). */
export const TestTag = ({ of }: { of?: Environment }) => (of === 'test' ? <Tag tone="warn">{t('env.test')}</Tag> : null)

/** Production, test or both, for a page of figures: shown once there is something in test. */
export function EnvironmentPick({ value, shown, onChange }: { value: Environment | 'all'; shown: boolean; onChange: (v: Environment | 'all') => void }) {
  if (!shown && value === 'production') return null
  return (
    <select class="in" style="width:auto;height:36px" value={value} aria-label={t('env.title')} onChange={(e) => onChange(e.currentTarget.value as Environment | 'all')}>
      <option value="production">{t('env.production')}</option>
      <option value="test">{t('env.test')}</option>
      <option value="all">{t('env.both')}</option>
    </select>
  )
}

export function Environments({ app, agent, label, onChanged }: { app: ConsoleApplication; agent: string; label: (version: string) => string; onChanged: () => Promise<void> }) {
  const api = forApp(app.id)
  const load = useLoad(() => api.admin.environments.get(agent), [app.id, agent])
  const [busy, setBusy] = useState(false)
  const act = async (e: Event, f: () => Promise<string>) => {
    const el = e.currentTarget as Element
    setBusy(true)
    try {
      const said = await f()
      done(el)
      toast(said, agent)
      await load.reload()
      await onChanged()
    } catch (err) {
      toast(t('env.notDone'), describe(err), null)
    } finally {
      setBusy(false)
    }
  }
  const row = (title: string, version: string, by: ComponentChildren, actions: ComponentChildren) => (
    <div class="opt" style="flex-wrap:wrap">
      <div class="t" style="flex:1 1 230px">
        <b>
          {title} <code>{version}</code>
        </b>
        <small>{by}</small>
      </div>
      <span class="flags" style="gap:6px">{actions}</span>
    </div>
  )
  const off = busy || app.role === 'viewer'
  return (
    <Loads load={load} what={t('what.environments')}>
      {(e) => {
        const { production, test, minPassRate } = e
        const held = heldBack(e)
        const shared = sharedLines(e)
        return (
          <Panel title={t('env.title')}>
            {row(
              t('env.production'),
              label(production.version),
              <span title={dateTime(production.updatedAt)}>{t('env.since', { when: ago(production.updatedAt) })}</span>,
              production.previousVersion ? (
                <Btn
                  sm
                  kind="ghost"
                  disabled={off}
                  onClick={(ev) => {
                    if (!confirm(t('env.confirmRollback', { version: label(production.previousVersion!) }))) return
                    void act(ev, async () => {
                      await api.admin.environments.rollback(agent)
                      return t('env.rolledBack')
                    })
                  }}
                >
                  {t('env.rollback', { version: label(production.previousVersion) })}
                </Btn>
              ) : null,
            )}
            {test
              ? row(
                  t('env.test'),
                  label(test.version),
                  <>
                    <span title={dateTime(test.updatedAt)}>{t('env.since', { when: ago(test.updatedAt) })}</span>
                    {test.tests.passRate != null ? `, ${t('env.passed', { rate: num(test.tests.passRate, { maximumFractionDigits: 1 }) })}` : ''}
                  </>,
                  <>
                    <Btn sm kind="ghost" href={`#/playground?app=${encodeURIComponent(app.slug)}&agent=${encodeURIComponent(agent)}&env=test`}>
                      {t('env.try')}
                    </Btn>
                    {test.tests.cases ? (
                      <Btn
                        sm
                        kind="ghost"
                        disabled={off}
                        onClick={(ev) =>
                          void act(ev, async () => {
                            const runId = await api.admin.evals.start(agent, { version: test.version, baseline: production.version })
                            go(`${appHref(app.slug, 'evals', agent)}?run=${runId}`)
                            return t('env.casesStarted')
                          })
                        }
                      >
                        {t('imp.try')}
                      </Btn>
                    ) : null}
                    <Btn
                      sm
                      kind="ghost"
                      disabled={off}
                      onClick={(ev) =>
                        void act(ev, async () => {
                          await api.admin.environments.clearTest(agent)
                          return t('env.cleared')
                        })
                      }
                    >
                      {t('env.clear')}
                    </Btn>
                    <Btn
                      sm
                      kind="pri"
                      disabled={off || held !== null}
                      onClick={(ev) => {
                        if (!confirm(t('env.confirmPromote', { version: label(test.version) }))) return
                        void act(ev, async () => {
                          const out = await api.admin.environments.promote(agent, test.version)
                          return t(out.published ? 'env.promoted' : 'imp.held')
                        })
                      }}
                    >
                      {t('env.promote')}
                    </Btn>
                  </>,
                )
              : null}
            <p class="hint">{held ?? (minPassRate != null ? t('env.condition', { min: num(minPassRate) }) : t('env.ready'))}</p>
            {test && test.version !== production.version && shared.length ? (
              <>
                <p class="hint">{t('env.sharedText')}</p>
                <ul class="notes">
                  {shared.map((x) => (
                    <li key={x}>
                      <small>{x}</small>
                    </li>
                  ))}
                </ul>
              </>
            ) : null}
            <p class="hint">
              {t('env.limits')} <a href={appHref(app.slug, 'limits')}>{t('env.setCondition')}</a>
            </p>
          </Panel>
        )
      }}
    </Loads>
  )
}

/** `v5` as the list of versions counts, or the start of the version when it is not there. */
export const versionLabel = (versions: Array<{ version: string }>, version: string): string => {
  const i = versions.findIndex((v) => v.version === version)
  return i < 0 ? short(version) : `v${versions.length - i}`
}
