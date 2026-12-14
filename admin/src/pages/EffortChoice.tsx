/**
 * The lightest reasoning effort that passes, on an agent's Evals page: its eval cases run on its own model at each
 * chosen effort the model takes. Per effort: pass rate, mean score, latency of a turn (median and p90), output tokens
 * and the share of the eval budget it used (never an amount). An effort passes when its pass rate stays within the
 * tolerance of the best one; the lightest that passes is recommended.
 */
import { useEffect, useState } from 'preact/hooks'

import type { ConsoleApplication, ReasoningEffort } from '@client/core/types'
import { describe, EvokaiError, forApp } from '../api'
import { wholePct } from '../costs'
import { effortName, effortRows, EFFORTS, pickedEfforts, scoreText, skippedLines } from '../evals'
import { ago, modelName, ms, sharePct } from '../format'
import { num, t, tn } from '../i18n'
import { sparkle, toast } from '../magic'
import { useLoad } from '../state'
import { Btn, Panel, Tag } from '../ui'
import { Loads } from './common'
import { statusTag } from './run-status'

const DEFAULT_TOLERANCE = 5

export function EffortChoice(p: { app: ConsoleApplication; agent: string; hasCases: boolean }) {
  const { app, agent } = p
  const api = forApp(app.id)
  const [tolerance, setTolerance] = useState(String(DEFAULT_TOLERANCE))
  const [picked, setPicked] = useState<Set<ReasoningEffort>>(() => new Set(EFFORTS))
  const [starting, setStarting] = useState(false)
  const load = useLoad(() => api.admin.costs.effortRecommendations(agent), [app.id, agent])
  const running = load.data?.latest?.status === 'running'
  useEffect(() => {
    if (!running) return
    const timer = setInterval(() => void load.reload(), 2000)
    return () => clearInterval(timer)
  }, [running])

  const toggle = (e: ReasoningEffort) => {
    const next = new Set(picked)
    if (next.has(e)) next.delete(e)
    else next.add(e)
    setPicked(next)
  }

  const start = async (ev: Event, available: ReasoningEffort[]) => {
    const el = ev.currentTarget as Element
    const tol = Number(tolerance.replace(',', '.'))
    if (tolerance.trim() === '' || Number.isNaN(tol) || tol < 0 || tol > 50) return toast(t('costs.cmp.notStarted'), t('costs.cmp.tolRange'), null)
    const efforts = pickedEfforts(available, picked)
    if (!efforts.length) return toast(t('costs.cmp.notStarted'), t('costs.eff.pickOne'), null)
    setStarting(true)
    try {
      const r = await api.admin.costs.compareEfforts(agent, { efforts, tolerance: tol })
      sparkle(el)
      toast(t('costs.cmp.started'), tn('costs.eff.startedSub', r.efforts.length))
      await load.reload()
    } catch (err) {
      const code = err instanceof EvokaiError ? err.code : ''
      if (code === 'comparison_running') {
        toast(t('costs.cmp.already'), t('costs.cmp.alreadySub'), null)
        await load.reload()
      } else toast(t('costs.cmp.notStarted'), code === 'no_cases' ? t('costs.cmp.noCases') : code === 'no_efforts' ? t('costs.eff.noEfforts') : describe(err), null)
    } finally {
      setStarting(false)
    }
  }

  return (
    <Loads load={load} what={t('what.efforts')}>
      {(rec) => {
        const latest = rec.latest
        const rows = latest ? effortRows(latest.efforts) : []
        const best = latest?.recommended ? rows.find((r) => r.effort === latest.recommended) : undefined
        return (
          <Panel
            title={t('costs.eff.title')}
            actions={
              <span style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
                <label class="affix" title={t('costs.eff.tolHint')}>
                  <span>{t('costs.cmp.tolerance')}</span>
                  <input class="in num" style="width:64px;height:32px" inputMode="decimal" value={tolerance} onInput={(e) => setTolerance(e.currentTarget.value)} />
                  <span>{t('costs.cmp.pts')}</span>
                </label>
                <Btn
                  sm
                  kind="pri"
                  disabled={!p.hasCases || !rec.efforts.length}
                  busy={starting ? t('evals.starting') : running ? t('evals.running') : false}
                  onClick={(e) => void start(e, rec.efforts)}
                >
                  {t('costs.eff.run')}
                </Btn>
              </span>
            }
          >
            <p class="hint" style="margin:0 0 12px">
              {t('costs.eff.sub')}
            </p>
            <div class="mcnow">
              <span>
                {t('costs.eff.on')} <b title={rec.model}>{modelName(rec.model)}</b>
                {', '}
                {rec.current ? t('costs.eff.asks', { effort: effortName(rec.current) }) : t('costs.eff.default')}
              </span>
            </div>
            {rec.efforts.length ? (
              <fieldset class="chips" style="border:0;padding:0;margin:8px 0;display:flex;gap:10px;flex-wrap:wrap">
                <legend class="lbl">{t('costs.eff.pick')}</legend>
                {rec.efforts.map((e) => (
                  <label key={e} style="display:inline-flex;gap:4px;align-items:center">
                    <input type="checkbox" checked={picked.has(e)} onChange={() => toggle(e)} />
                    <code>{effortName(e)}</code>
                  </label>
                ))}
              </fieldset>
            ) : (
              <p class="hint">{t('costs.eff.noEfforts')}</p>
            )}
            {skippedLines(rec.skipped).map((line) => (
              <p key={line} class="hint">
                {line}
              </p>
            ))}
            {!p.hasCases ? <p class="hint">{t('costs.cmp.needsCases')}</p> : null}
            {!latest ? (
              <p class="hint">{t('costs.cmp.never')}</p>
            ) : (
              <>
                <p class="hint" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
                  {statusTag(latest.status)}
                  {t('costs.cmp.lastRun', { when: ago(latest.startedAt), tol: num(latest.tolerance) })}
                  {latest.cases != null ? ` ${tn('costs.cmp.cases', latest.cases)}` : ''}
                </p>
                {latest.model && latest.model !== rec.model ? (
                  <p class="hint">{t('costs.cmp.stale', { then: modelName(latest.model), now: modelName(rec.model) })}</p>
                ) : null}
                {best ? (
                  <div class="callout ok">
                    <span>{t('costs.eff.verdict', { effort: effortName(best.effort), rate: wholePct(best.passRate) })}</span>
                  </div>
                ) : null}
                {rows.length ? (
                  <div class="wx">
                    <table class="tbl">
                      <thead>
                        <tr>
                          <th>{t('costs.eff.effort')}</th>
                          <th class="r">{t('evals.passRate')}</th>
                          <th class="r" title={t('evals.scaleHint')}>
                            {t('evals.meanScore')}
                          </th>
                          <th class="r">{t('costs.eff.median')}</th>
                          <th class="r">{t('costs.eff.p90')}</th>
                          <th class="r">{t('costs.eff.outTokens')}</th>
                          <th class="r">{t('costs.eff.budget')}</th>
                          <th>{t('costs.cmp.passes')}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {rows.map((r) => (
                          <tr key={r.effort} aria-current={r.recommended ? 'true' : undefined}>
                            <td>
                              <code>{effortName(r.effort)}</code> {r.current ? <Tag>{t('costs.cmp.currentTag')}</Tag> : null}
                              {r.recommended ? (
                                <Tag tone="ok" dot>
                                  {t('costs.cmp.recommended')}
                                </Tag>
                              ) : null}
                              {r.errors ? <div class="s">{tn('costs.cmp.errors', r.errors)}</div> : null}
                            </td>
                            <td class="num">{wholePct(r.passRate)}</td>
                            <td class="num">{scoreText(r.meanScore)}</td>
                            <td class="num">{ms(r.latencyMs)}</td>
                            <td class="num">{ms(r.latencyP90Ms)}</td>
                            <td class="num">{num(r.outputTokens)}</td>
                            <td class="num">{sharePct(r.budgetPct)}</td>
                            <td>
                              {r.passes ? (
                                <Tag tone="ok" dot>
                                  {t('costs.cmp.yes')}
                                </Tag>
                              ) : (
                                <Tag tone="bad" dot>
                                  {t('costs.cmp.no')}
                                </Tag>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : null}
              </>
            )}
          </Panel>
        )
      }}
    </Loads>
  )
}
