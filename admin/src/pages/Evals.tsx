/**
 * Evals: test cases per agent, run on demand and when a new version is saved, compared with a baseline version.
 * Figures are counts and shares: pass rate, latency, tokens against the baseline, and the run's share of the
 * application's eval budget. Never an amount.
 */
import { useEffect, useState } from 'preact/hooks'
import { useSaved, useUnsaved } from '../unsaved'

import type { ConsoleApplication, EvalCase, EvalCaseResult, EvalCheck, EvalCheckResult, EvalRunDetail } from '@client/core/types'
import { describe, forApp } from '../api'
import { caseBody, draftTurns, dropTurn, MAX_TURNS, meanScoreText, newTurn, scoreText, turnsLabel, turnsReady, withScale, type TurnDraft } from '../evals'
import { wordDiff } from '../diff'
import { ago, ms, pl } from '../format'
import { done, Empty, sparkle, toast } from '../magic'
import { appHref, go, setTitle, useLoad } from '../state'
import { Btn, Field, Hero, Panel, Switch, Tag } from '../ui'
import { RenameButton, useNaming } from './Naming'
import { descriptionProblem } from '../naming'
import { Loads } from './common'
import { EffortChoice } from './EffortChoice'
import { ModelChoice } from './ModelChoice'
import { RedTeamSection } from './RedTeam'
import { statusTag } from './run-status'
import { num, t, type TextKey } from '../i18n'

const CHECK_TYPES: Array<EvalCheck['type']> = ['contains', 'not_contains', 'regex', 'json_schema', 'tool_called', 'tool_not_called', 'rubric']

const blank = (type: EvalCheck['type']): EvalCheck => {
  switch (type) {
    case 'regex':
      return { type, pattern: '' }
    case 'json_schema':
      return { type, schema: { type: 'object' } }
    case 'tool_called':
    case 'tool_not_called':
      return { type, tool: '' }
    case 'rubric':
      return { type, rubric: '' }
    default:
      return { type, value: '' }
  }
}

export function checkText(c: EvalCheck): string {
  switch (c.type) {
    case 'contains':
      return t('evals.chk.contains', { value: c.value })
    case 'not_contains':
      return t('evals.chk.notContains', { value: c.value })
    case 'regex':
      return t('evals.chk.regex', { pattern: c.pattern })
    case 'json_schema':
      return t('evals.chk.schema')
    case 'tool_called':
      return t('evals.chk.called', { tool: c.tool })
    case 'tool_not_called':
      return t('evals.chk.notCalled', { tool: c.tool })
    case 'rubric':
      return c.scale ? t('evals.chk.rubricGraded', { rubric: c.rubric, at: num(c.pass_at ?? 2) }) : t('evals.chk.rubric', { rubric: c.rubric })
  }
}

const one = (v: number) => num(Math.round(v * 10) / 10, { maximumFractionDigits: 1 })
const pctText = (v: number | null | undefined) => (v == null ? '-' : `${one(v)}%`)
const signed = (v: number | null | undefined, unit = '') => (v == null ? '-' : `${v > 0 ? '+' : ''}${one(v)}${unit}`)
const pts = (v: number | null | undefined) => (v == null ? '-' : t('evals.pts', { v: signed(v) }))

export function Evals({ app, id, q }: { app: ConsoleApplication; id: string | null; q: URLSearchParams }) {
  setTitle(id ? t('evals.of', { agent: id }) : t('tab.evals'), app.name)
  return id ? <AgentEvals app={app} agent={id} q={q} /> : <EvalsHome app={app} />
}

function EvalsHome({ app }: { app: ConsoleApplication }) {
  const api = forApp(app.id)
  const load = useLoad(async () => {
    const agents = await api.admin.agents.list()
    const runs = await Promise.all(agents.map((g) => api.admin.evals.runs(g.name, { limit: 1 }).catch(() => null)))
    const cases = await Promise.all(agents.map((g) => api.admin.evals.cases(g.name).catch(() => [] as EvalCase[])))
    return agents.map((g, i) => ({ agent: g, last: runs[i]?.items[0] ?? null, cases: cases[i] ?? [] }))
  }, [app.id])
  return (
    <>
      <Hero title={t('tab.evals')} sub={t('evals.sub')} />
      <Loads load={load} what={t('what.evals')}>
        {(rows) =>
          !rows.length ? (
            <Panel>
              <Empty>
                <b>{t('evals.noAgents')}</b>
                <br />
                {t('evals.noAgentsText')}
              </Empty>
            </Panel>
          ) : (
            <Panel cls="flat">
              <div class="wx">
                <table class="tbl">
                  <thead>
                    <tr>
                      <th>{t('evals.agent')}</th>
                      <th class="r">{t('evals.cases')}</th>
                      <th>{t('evals.lastRun')}</th>
                      <th class="r">{t('evals.passRate')}</th>
                      <th class="r">{t('evals.vsBaseline')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map(({ agent, last, cases }) => {
                      const s = last ? last.summary[last.version] : undefined
                      return (
                        <tr key={agent.name} data-go onClick={() => go(appHref(app.slug, 'evals', agent.name))}>
                          <td>
                            <b>{agent.name}</b>
                            <div class="s">{agent.title}</div>
                          </td>
                          <td class="num">{cases.filter((c) => c.enabled).length}</td>
                          <td>{last ? <>{statusTag(last.status)} <span class="s">{ago(last.startedAt)}</span></> : <span class="s">{t('evals.neverRun')}</span>}</td>
                          <td class="num">{pctText(s?.passRate)}</td>
                          <td class="num">{last?.comparison ? pts(last.comparison.passRateDelta) : '-'}</td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            </Panel>
          )
        }
      </Loads>
    </>
  )
}

function AgentEvals({ app, agent, q }: { app: ConsoleApplication; agent: string; q: URLSearchParams }) {
  const api = forApp(app.id)
  const runId = q.get('run')
  /** This page's address with some of its query changed (an eval run and a red team run stay open side by side). */
  const hrefWith = (change: Record<string, string | null>): string => {
    const next = new URLSearchParams(q)
    for (const [k, v] of Object.entries(change)) {
      if (v) next.set(k, v)
      else next.delete(k)
    }
    const s = next.toString()
    return `${appHref(app.slug, 'evals', agent)}${s ? `?${s}` : ''}`
  }
  const [bump, setBump] = useState(0)
  const [editing, setEditing] = useState<EvalCase | 'new' | null>(null)
  const [baseline, setBaseline] = useState('')
  const [starting, setStarting] = useState(false)
  const load = useLoad(async () => {
    const [cases, runs, versions] = await Promise.all([api.admin.evals.cases(agent), api.admin.evals.runs(agent), api.admin.agents.versions(agent)])
    return { cases, runs, versions }
  }, [app.id, agent])
  const running = load.data?.runs.items.some((r) => r.status === 'running') ?? false
  // A run opened by its link (a save started it) that the list does not show yet: read the list again.
  useEffect(() => {
    if (runId && load.data && !load.data.runs.items.some((r) => r.id === runId)) void load.reload()
  }, [runId, load.data])
  useEffect(() => {
    if (!running) return
    const timer = setInterval(() => void load.reload(), 1500)
    return () => clearInterval(timer)
  }, [running])

  const start = async (e: Event) => {
    const el = e.currentTarget as Element
    setStarting(true)
    try {
      const id = await api.admin.evals.start(agent, baseline ? { baseline } : {})
      sparkle(el)
      toast(t('evals.started'), t('evals.startedSub'))
      go(hrefWith({ run: id }))
      await load.reload()
    } catch (err) {
      toast(t('evals.notStarted'), describe(err), null)
    } finally {
      setStarting(false)
    }
  }

  return (
    <>
      <Hero
        title={t('evals.of', { agent })}
        sub={t('evals.agentSub')}
        actions={
          <>
            <Btn href={appHref(app.slug, 'agents', agent)}>{t('evals.openAgent')}</Btn>
            <Btn
              kind="pri"
              busy={starting ? t('evals.starting') : running ? t('evals.running') : false}
              disabled={!load.data?.cases.some((c) => c.enabled)}
              onClick={(e) => void start(e)}
            >
              {t('evals.runNow')}
            </Btn>
          </>
        }
      />
      <Loads load={load} what={t('what.theEvals')}>
        {({ cases, runs, versions }) => (
          <div class="grid">
            <div class="grid g3">
              <Panel title={t('evals.compare')}>
                <select class="in" value={baseline} onChange={(e) => setBaseline(e.currentTarget.value)} aria-label={t('evals.baselineVersion')}>
                  <option value="">{t('evals.noBaseline')}</option>
                  {versions.slice(1).map((v) => (
                    <option key={v.version} value={v.version}>
                      {v.version.slice(0, 7)}, {ago(v.createdAt)}
                    </option>
                  ))}
                </select>
                <p class="hint">
                  {t('evals.onSaveNote')}
                  {runs.budget.onSave ? '' : t('evals.onSaveOff')}.
                </p>
              </Panel>
              <Panel title={t('evals.budget')}>
                <div class="meter">
                  <b>{pctText(runs.budget.usedPct)}</b> <span style="color:var(--mu)">{t('evals.usedMonth')}</span>
                </div>
                <p class="hint">{t('evals.budgetNote')}</p>
              </Panel>
              <Panel title={t('evals.judge')}>
                <Tag tone={runs.budget.judge ? 'ok' : ''} dot>
                  {t(runs.budget.judge ? 'evals.on' : 'evals.off')}
                </Tag>
                <p class="hint">{t('evals.judgeNote')}</p>
              </Panel>
            </div>

            <Panel
              title={
                <>
                  {t('evals.cases')} <Tag>{pl(cases.filter((c) => c.enabled).length, 'evals.enabledCase')}</Tag>
                </>
              }
              actions={
                <Btn sm onClick={() => setEditing('new')}>
                  {t('evals.newCase')}
                </Btn>
              }
            >
              {editing ? (
                <CaseEditor
                  app={app}
                  agent={agent}
                  names={cases.map((c) => c.name)}
                  initial={editing === 'new' ? null : editing}
                  onClose={async (changed) => {
                    setEditing(null)
                    if (changed) await load.reload()
                  }}
                />
              ) : null}
              {!cases.length && !editing ? (
                <Empty>
                  <b>{t('evals.noCases')}</b>
                  <br />
                  {t('evals.noCasesText')}
                </Empty>
              ) : (
                <ul class="evcases">
                  {cases.map((c) => (
                    <li key={c.name}>
                      <button type="button" onClick={() => setEditing(c)}>
                        <b>{c.name}</b>
                        {!c.enabled ? <Tag>{t('evals.caseOff')}</Tag> : null}
                        {c.description ? <span class="s">{c.description}</span> : null}
                        <span class="s">
                          {c.input}
                          {turnsLabel(c) ? ` (${turnsLabel(c)})` : ''}
                        </span>
                        <span class="s">
                          {(c.turns?.length ? c.turns.flatMap((x) => x.checks ?? []) : c.checks).map(checkText).join(', ') || t('evals.noChecks')}
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </Panel>

            <Panel title={t('evals.runs')}>
              {!runs.items.length ? (
                <p class="hint">{t('evals.noRuns')}</p>
              ) : (
                <div class="wx">
                  <table class="tbl">
                    <thead>
                      <tr>
                        <th>{t('evals.when')}</th>
                        <th>{t('evals.status')}</th>
                        <th>{t('evals.version')}</th>
                        <th class="r">{t('evals.passRate')}</th>
                        <th class="r">{t('evals.meanScore')}</th>
                        <th class="r">{t('evals.passChange')}</th>
                        <th class="r">{t('evals.latencyChange')}</th>
                        <th class="r">{t('evals.tokensVs')}</th>
                        <th class="r">{t('evals.budgetCol')}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {runs.items.map((r) => {
                        const s = r.summary[r.version]
                        const b = r.baseline ? r.summary[r.baseline] : undefined
                        return (
                          <tr key={r.id} data-go aria-current={r.id === runId ? 'true' : undefined} onClick={() => go(hrefWith({ run: r.id }))}>
                            <td>
                              {ago(r.startedAt)} <span class="s">{t(r.trigger === 'save' ? 'evals.onSave' : 'evals.onDemand')}</span>
                            </td>
                            <td>{statusTag(r.status)}</td>
                            <td>
                              <code>{r.version.slice(0, 7)}</code>
                              {r.baseline ? <span class="s">{t('evals.vs', { version: r.baseline.slice(0, 7) })}</span> : null}
                            </td>
                            <td class="num">{pctText(s?.passRate)}</td>
                            <td class="num" title={t('evals.scaleHint')}>
                              {meanScoreText(s)}
                            </td>
                            <td class="num">{r.comparison ? pts(r.comparison.passRateDelta) : '-'}</td>
                            <td class="num">{r.comparison ? signed(r.comparison.latencyDeltaMs, ' ms') : '-'}</td>
                            <td class="num">{r.comparison ? pctText(r.comparison.tokensVsBaselinePct) : '-'}</td>
                            <td class="num">{pctText((s?.capPct ?? 0) + (b?.capPct ?? 0))}</td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </Panel>
            {runId ? <RunDetail app={app} runId={runId} key={runId} /> : null}
            <EffortChoice app={app} agent={agent} hasCases={cases.some((c) => c.enabled)} />
            <ModelChoice
              app={app}
              agent={agent}
              hasCases={cases.some((c) => c.enabled)}
              onSwitched={() => {
                setBump((b) => b + 1)
                void load.reload()
              }}
            />
            <RedTeamSection
              app={app}
              agent={agent}
              runId={q.get('rt')}
              href={(id) => hrefWith({ rt: id })}
              bump={bump}
              onChanged={() => void load.reload()}
            />
          </div>
        )}
      </Loads>
    </>
  )
}

function CaseEditor({
  app,
  agent,
  initial,
  names,
  onClose,
}: {
  app: ConsoleApplication
  agent: string
  initial: EvalCase | null
  names: string[]
  onClose: (changed: boolean) => Promise<void>
}) {
  const api = forApp(app.id)
  const [name, setName] = useState(initial?.name ?? '')
  const [description, setDescription] = useState(initial?.description ?? '')
  const naming = useNaming()
  const rename = () =>
    initial &&
    naming.open({
      target: { kind: 'eval_case', name: initial.name, description: initial.description ?? '' },
      taken: names,
      save: (patch) => api.admin.evals.patchCase(agent, initial.id ?? initial.name, patch),
      onDone: () => void onClose(true),
    })
  const [turns, setTurns] = useState<TurnDraft[]>(() => draftTurns(initial))
  const [enabled, setEnabled] = useState(initial?.enabled ?? true)
  /** A schema check's text while it is typed, by `turn:check`. */
  const [schemaText, setSchemaText] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState(false)
  const setTurn = (i: number, d: Partial<TurnDraft>) => setTurns(turns.map((x, k) => (k === i ? { ...x, ...d } : x)))
  // The editor closes after a save, so what it opened with is what is saved; closing it discards the draft.
  const { changed } = useSaved({ name, turns, enabled, schemaText })

  const save = async (e?: Event): Promise<boolean> => {
    const el = e?.currentTarget as Element | undefined
    const described = descriptionProblem(description)
    if (described) {
      toast(t('evals.notSaved'), described, null)
      return false
    }
    setBusy(true)
    try {
      const parsed = turns.map((d, ti) => ({
        ...d,
        checks: d.checks.map((c, i) => {
          const typed = schemaText[`${ti}:${i}`]
          return c.type === 'json_schema' && typed !== undefined ? { ...c, schema: JSON.parse(typed) as Record<string, unknown> } : c
        }),
      }))
      await api.admin.evals.putCase(agent, name.trim(), caseBody(parsed, enabled, description.trim()))
      done(el)
      toast(t('evals.caseSaved'), name)
      await onClose(true)
      return true
    } catch (err) {
      toast(t('evals.notSaved'), err instanceof SyntaxError ? t('evals.schemaInvalid') : describe(err), null)
      return false
    } finally {
      setBusy(false)
    }
  }
  useUnsaved(changed, { label: name || t('evals.cases'), save: () => save(), discard: () => void onClose(false) })
  const remove = async () => {
    if (!initial || !confirm(t('evals.confirmRemove', { name: initial.name }))) return
    try {
      await api.admin.evals.deleteCase(agent, initial.name)
      await onClose(true)
    } catch (err) {
      toast(t('evals.notRemoved'), describe(err), null)
    }
  }
  return (
    <div class="evedit">
      {naming.dialog}
      <div class="grid g2" style="gap:0 14px">
        <Field label={t('common.name')} id="ev-name">
          <div class="inrow">
            <input id="ev-name" class="in" value={name} disabled={!!initial} onInput={(e) => setName(e.currentTarget.value)} maxLength={120} />
            {initial ? <RenameButton onClick={rename} /> : null}
          </div>
        </Field>
        <Field label={t('evals.enabled')}>
          <Switch on={enabled} onChange={setEnabled} label={t(enabled ? 'evals.runsWithOthers' : 'evals.skipped')} />
        </Field>
      </div>
      <Field label={t('name.description')} id="ev-desc" hint={descriptionProblem(description) ?? t('evals.descriptionHint')}>
        <input id="ev-desc" class="in" value={description} onInput={(e) => setDescription(e.currentTarget.value)} />
      </Field>
      {turns.length > 1 ? <p class="hint">{t('evals.turnsHint')}</p> : null}
      {turns.map((d, ti) => (
        <TurnEditor
          key={ti}
          index={ti}
          several={turns.length > 1}
          turn={d}
          schemaText={schemaText}
          onSchema={(key, text) => setSchemaText({ ...schemaText, [key]: text })}
          onChange={(change) => setTurn(ti, change)}
          onRemove={() => {
            setTurns(turns.filter((_, k) => k !== ti))
            setSchemaText(dropTurn(schemaText, ti))
          }}
        />
      ))}
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <Btn sm disabled={turns.length >= MAX_TURNS} onClick={() => setTurns([...turns, newTurn()])}>
          {t('evals.addTurn')}
        </Btn>
        <span style="flex:1" />
        {initial ? (
          <Btn sm kind="ghost danger" onClick={() => void remove()}>
            {t('evals.removeCase')}
          </Btn>
        ) : null}
        <Btn sm kind="ghost" onClick={() => void onClose(false)}>
          {t('common.cancel')}
        </Btn>
        <Btn sm kind="pri" check busy={busy ? t('common.saving') : false} disabled={!name.trim() || !turnsReady(turns)} onClick={(e) => void save(e)}>
          {t('evals.saveCase')}
        </Btn>
      </div>
    </div>
  )
}

function TurnEditor(p: {
  index: number
  several: boolean
  turn: TurnDraft
  schemaText: Record<string, string>
  onSchema: (key: string, text: string) => void
  onChange: (change: Partial<TurnDraft>) => void
  onRemove: () => void
}) {
  const { index: ti, turn } = p
  const id = `ev-${ti}`
  const checks = turn.checks
  const set = (i: number, c: EvalCheck) => p.onChange({ checks: checks.map((x, k) => (k === i ? c : x)) })
  return (
    <div class={p.several ? 'evturn' : undefined}>
      {p.several ? (
        <div style="display:flex;gap:8px;align-items:center">
          <b>{t('evals.turn', { n: num(ti + 1) })}</b>
          <span style="flex:1" />
          <Btn sm kind="ghost" label={t('evals.removeTurn')} onClick={p.onRemove}>
            {t('evals.remove')}
          </Btn>
        </div>
      ) : null}
      <Field label={t('evals.input')} id={`${id}-input`} hint={t(ti ? 'evals.followUpHint' : 'evals.inputHint')}>
        <textarea
          id={`${id}-input`}
          class="in"
          style="min-height:70px;height:auto;padding:10px 12px"
          value={turn.input}
          onInput={(e) => p.onChange({ input: e.currentTarget.value })}
        />
      </Field>
      <div class="grid g-21" style="gap:0 14px">
        <Field label={t('evals.pageText')} id={`${id}-page`} hint={t('evals.pageTextHint')}>
          <textarea
            id={`${id}-page`}
            class="in"
            style="min-height:44px;height:auto;padding:10px 12px"
            value={turn.pageText}
            onInput={(e) => p.onChange({ pageText: e.currentTarget.value })}
          />
        </Field>
        <Field label={t('evals.pagePath')} id={`${id}-path`}>
          <input id={`${id}-path`} class="in mono" value={turn.path} placeholder="/orders/42" onInput={(e) => p.onChange({ path: e.currentTarget.value })} />
        </Field>
      </div>
      <span class="lbl">{t('evals.checks')}</span>
      <ul class="evchecks">
        {checks.map((c, i) => (
          <li key={i}>
            <select class="in" aria-label={t('evals.check')} value={c.type} onChange={(e) => set(i, blank(e.currentTarget.value as EvalCheck['type']))}>
              {CHECK_TYPES.map((k) => (
                <option key={k} value={k}>
                  {t(`evals.ct.${k}` as TextKey)}
                </option>
              ))}
            </select>
            {c.type === 'contains' || c.type === 'not_contains' ? (
              <input class="in" aria-label={t('evals.text')} value={c.value} onInput={(e) => set(i, { ...c, value: e.currentTarget.value })} />
            ) : c.type === 'regex' ? (
              <input class="in mono" aria-label={t('evals.pattern')} value={c.pattern} onInput={(e) => set(i, { ...c, pattern: e.currentTarget.value })} />
            ) : c.type === 'tool_called' || c.type === 'tool_not_called' ? (
              <input class="in mono" aria-label={t('evals.tool')} value={c.tool} placeholder={t('evals.toolPh')} onInput={(e) => set(i, { ...c, tool: e.currentTarget.value })} />
            ) : c.type === 'rubric' ? (
              <span class="evrubric">
                <textarea
                  class="in"
                  aria-label={t('evals.rubric')}
                  style="min-height:44px;height:auto;padding:8px 10px"
                  value={c.rubric}
                  placeholder={t(c.scale ? 'evals.rubricGradedPh' : 'evals.rubricPh')}
                  onInput={(e) => set(i, { ...c, rubric: e.currentTarget.value })}
                />
                <span style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
                  <select
                    class="in"
                    style="width:auto"
                    aria-label={t('evals.scale')}
                    title={t('evals.scaleHint')}
                    value={c.scale ? 'graded' : 'pass'}
                    onChange={(e) => set(i, withScale(c, e.currentTarget.value === 'graded'))}
                  >
                    <option value="pass">{t('evals.scalePass')}</option>
                    <option value="graded">{t('evals.scaleGraded')}</option>
                  </select>
                  {c.scale ? (
                    <select
                      class="in"
                      style="width:auto"
                      aria-label={t('evals.passAt')}
                      value={String(c.pass_at ?? 2)}
                      onChange={(e) => set(i, { ...c, pass_at: Number(e.currentTarget.value) === 2 ? null : Number(e.currentTarget.value) })}
                    >
                      {[2, 1].map((v) => (
                        <option key={v} value={String(v)}>
                          {t('evals.passAtN', { n: num(v) })}
                        </option>
                      ))}
                    </select>
                  ) : null}
                </span>
              </span>
            ) : (
              <textarea
                class="in mono"
                aria-label="JSON Schema"
                style="min-height:60px;height:auto;padding:8px 10px"
                value={p.schemaText[`${ti}:${i}`] ?? JSON.stringify(c.type === 'json_schema' ? c.schema : {}, null, 2)}
                onInput={(e) => p.onSchema(`${ti}:${i}`, e.currentTarget.value)}
              />
            )}
            <Btn sm kind="ghost" label={t('evals.removeCheck')} onClick={() => p.onChange({ checks: checks.filter((_, k) => k !== i) })}>
              {t('evals.remove')}
            </Btn>
          </li>
        ))}
      </ul>
      <Btn sm onClick={() => p.onChange({ checks: [...checks, { type: 'contains', value: '' }] })}>
        {t('evals.addCheck')}
      </Btn>
    </div>
  )
}

function RunDetail({ app, runId }: { app: ConsoleApplication; runId: string }) {
  const api = forApp(app.id)
  const load = useLoad(() => api.admin.evals.run(runId), [app.id, runId])
  const running = load.data?.status === 'running'
  useEffect(() => {
    if (!running) return
    const timer = setInterval(() => void load.reload(), 1500)
    return () => clearInterval(timer)
  }, [running])
  return (
    <Loads load={load} what={t('what.run')}>
      {(run: EvalRunDetail) => (
        <Panel
          title={
            <>
              {t('evals.run', { when: ago(run.startedAt) })} {statusTag(run.status)}
            </>
          }
        >
          {run.status === 'limit' ? <p class="hint">{t('evals.limitNote')}</p> : null}
          {!run.cases.length ? <p class="hint">{t(running ? 'evals.runningFirst' : 'evals.noCaseRan')}</p> : null}
          <div class="grid">
            {run.cases.map((c) => (
              <CaseResult key={c.name} name={c.name} version={run.version} baseline={run.baseline} results={c.results} changed={c.changed} />
            ))}
          </div>
        </Panel>
      )}
    </Loads>
  )
}

function CheckList({ checks, error }: { checks: EvalCheckResult[]; error?: string | null }) {
  return (
    <ul class="evchk">
      {checks.map((x, i) => (
        <li key={i} data-o={x.outcome}>
          <i aria-hidden="true" />
          {checkText(x.check)}
          {x.score != null ? <b> {t('evals.scored', { score: scoreText(x.score) })}</b> : null}
          {x.detail ? <span class="s">: {x.detail}</span> : null}
        </li>
      ))}
      {error ? <li data-o="failed">{error}</li> : null}
    </ul>
  )
}

function Answer({ now, before }: { now: string; before?: string | undefined }) {
  return before !== undefined ? (
    <div class="evdiff" aria-label={t('evals.diffLabel')}>
      {wordDiff(before, now).map((d, i) => (d.kind === 'same' ? <span key={i}>{d.text}</span> : d.kind === 'add' ? <ins key={i}>{d.text}</ins> : <del key={i}>{d.text}</del>))}
    </div>
  ) : (
    <div class="evdiff">{now || <span class="s">{t('evals.noAnswer')}</span>}</div>
  )
}

function CaseResult(p: { name: string; version: string; baseline: string | null; results: Record<string, EvalCaseResult>; changed: boolean }) {
  const now = p.results[p.version]
  const before = p.baseline ? p.results[p.baseline] : undefined
  const verdict = (r: { passed: boolean } | undefined) =>
    !r ? (
      <Tag>{t('evals.notRun')}</Tag>
    ) : r.passed ? (
      <Tag tone="ok" dot>
        {t('evals.passed')}
      </Tag>
    ) : (
      <Tag tone="bad" dot>
        {t('evals.failed')}
      </Tag>
    )
  return (
    <article class={`evres ${p.changed ? 'changed' : ''}`}>
      <h4>
        {p.name} {verdict(now)}
        {now?.score != null ? <Tag title={t('evals.scaleHint')}>{t('evals.scored', { score: scoreText(now.score) })}</Tag> : null}
        {before ? <span class="s">{t(before.passed ? 'evals.wasPassing' : 'evals.wasFailing')}</span> : null}
        {p.changed ? <Tag tone="warn">{t('evals.changed')}</Tag> : null}
      </h4>
      {now ? (
        <>
          {now.turns?.length ? (
            <ol class="evturns">
              {now.turns.map((turn, i) => (
                <li key={i}>
                  <div>
                    <b>{t('evals.turn', { n: num(i + 1) })}</b> {verdict(turn)} <span class="s">{turn.input}</span>
                  </div>
                  <CheckList checks={turn.checks} error={turn.error} />
                  <Answer now={turn.answer} before={before?.turns?.[i]?.answer} />
                </li>
              ))}
            </ol>
          ) : (
            <CheckList checks={now.checks} error={now.error} />
          )}
          <div class="s">
            {now.tools.length ? t('evals.tools', { tools: now.tools.map((x) => x.name).join(', ') }) : t('evals.noTools')}
            {ms(now.latencyMs)}, {pl(now.inputTokens + now.outputTokens, 'n.token')}
            {before ? t('evals.before', { time: ms(before.latencyMs), tokens: pl(before.inputTokens + before.outputTokens, 'n.token') }) : ''}.
            {now.reason === 'confirm' ? t('evals.stoppedConfirm') : ''}
          </div>
          {now.turns?.length ? null : <Answer now={now.answer} before={before?.answer} />}
        </>
      ) : null}
    </article>
  )
}
