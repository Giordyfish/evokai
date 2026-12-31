/**
 * Traces: every turn and server run with its spans (model calls, tools, guard decisions, speech), filtered by agent,
 * version, person, outcome, guard, thumbs, speed and errors; the one being read replays on its line of time; and the
 * versions of an agent side by side. Usage is a share of the cap, never an amount.
 */
import { useMemo, useState } from 'preact/hooks'

import type { ConsoleApplication, Environment, TraceDetail, TraceQuery, TraceSummary, VersionStats } from '@client/core/types'
import { Markdown } from '@ui/markdown'
import { describe, forApp } from '../api'
import { ago, dateTime, modelName, ms, sharePct } from '../format'
import { Empty, toast } from '../magic'
import { Orb } from '../orb'
import { Back, Pane, Panes, Part, Row, TopActions, useKeys } from '../panes'
import { Pick } from '../pop'
import { replayKeys, StepPanel, stepsOf, Timeline, useClock, useStep } from '../replay'
import { SourceCheckPart } from '../sourcecheck'
import { appHref, go, setTitle, useLoad } from '../state'
import { delta, labelText, METRICS, outcomeLabel, outcomeTone, paramsOf, queryOf, SLOW } from '../traces'
import { Btn, Field, Hero, Icon, Panel, Seg, Tag } from '../ui'
import { Loads } from './common'
import { EnvironmentPick, TestTag } from './Environments'
import { Filters } from './shared'
import { num, t, tn, type TextKey } from '../i18n'

const OUTCOMES = ['end_turn', 'confirm', 'ask', 'limit', 'guard', 'max_steps', 'max_tokens', 'cancelled', 'model', 'internal', 'failed'] as const

export function OutcomeTag({ x }: { x: Pick<TraceSummary, 'status' | 'reason' | 'error'> }) {
  return (
    <Tag tone={outcomeTone(x)} dot>
      {outcomeLabel(x)}
    </Tag>
  )
}

const href = (app: ConsoleApplication, q: TraceQuery & { view?: string; a?: string; b?: string }, id?: string) => {
  const p = paramsOf(q).toString()
  return `${appHref(app.slug, 'traces', id)}${p ? `?${p}` : ''}`
}

function Views({ app, q, view }: { app: ConsoleApplication; q: URLSearchParams; view: 'turns' | 'versions' }) {
  return (
    <TopActions>
      <span data-tour="traces-views">
        <Seg
          options={['turns', 'versions'] as const}
          value={view}
          labels={{ turns: t('tr.viewTurns'), versions: t('tr.viewVersions') }}
          onChange={(v) => go(v === 'versions' ? href(app, { view: 'versions', agent: q.get('agent') ?? undefined } as TraceQuery) : href(app, {}))}
        />
      </span>
    </TopActions>
  )
}

export function Traces({ app, id, q }: { app: ConsoleApplication; id: string | null; q: URLSearchParams }) {
  setTitle(t('tab.traces'), app.name)
  if (!id && q.get('view') === 'versions')
    return (
      <>
        <Views app={app} q={q} view="versions" />
        <Hero title={t('tr.viewVersions')} sub={t('ver.hint')} />
        <Versions app={app} q={q} />
      </>
    )
  return (
    <>
      <Views app={app} q={q} view="turns" />
      <TraceList app={app} id={id} q={q} />
    </>
  )
}

function useAgents(app: ConsoleApplication) {
  return useLoad(async () => (await forApp(app.id).admin.agents.list()).map((a) => a.name), [app.id])
}

function TraceList({ app, id, q }: { app: ConsoleApplication; id: string | null; q: URLSearchParams }) {
  const api = forApp(app.id)
  const query = queryOf(q)
  const agents = useAgents(app)
  const [more, setMore] = useState<TraceSummary[]>([])
  const [next, setNext] = useState<string | null>(null)
  const set = (patch: Partial<TraceQuery>) => go(href(app, { ...query, ...patch }))
  const load = useLoad(async () => {
    const page = await api.admin.traces.list({ ...query, limit: 50 })
    setMore([])
    setNext(page.next)
    return page
  }, [app.id, q.toString()])
  const loadMore = async () => {
    if (!next) return
    try {
      const page = await api.admin.traces.list({ ...query, before: next, limit: 50 })
      setMore([...more, ...page.items])
      setNext(page.next)
    } catch (err) {
      toast(t('tr.notLoaded'), describe(err), null)
    }
  }
  const dateIn = (v: string | Date | undefined) => (typeof v === 'string' ? v.slice(0, 10) : '')
  const items = [...(load.data?.items ?? []), ...more]
  const now = id ?? items[0]?.id ?? null
  const one = (x: string) => href(app, query, x)
  const move = (n: number) => {
    const to = items[items.findIndex((x) => x.id === now) + n]
    if (to) go(one(to.id))
  }
  useKeys({ j: () => move(1), k: () => move(-1) })
  const { agent, outcome, feedback, ...rest } = query
  return (
    <Panes open={!!id}>
      <Pane
        kind="list"
        label={t('tab.traces')}
        tour="traces-list"
        head={
          <div class="fbar" data-tour="traces-filters">
            <Pick
              label={t('tr.agent')}
              value={agent ?? ''}
              options={[{ value: '', label: t('cv.allAgents') }, ...(agents.data ?? []).map((a) => ({ value: a, label: a, lead: <Orb name={a} size={18} /> }))]}
              onChange={(v) => set({ agent: v || undefined, version: undefined })}
            />
            <Pick
              label={t('tr.outcome')}
              value={outcome ?? ''}
              options={[{ value: '', label: t('tr.allOutcomes') }, ...OUTCOMES.map((o) => ({ value: o as string, label: outcomeLabel({ status: o, reason: o === 'failed' ? null : o }) }))]}
              onChange={(v) => set({ outcome: v || undefined })}
            />
            <Filters active={Object.keys(rest).length + (feedback ? 1 : 0)} onClear={() => go(href(app, { agent, outcome }))}>
              <Field label={t('tr.version')}>
                <input class="in mono" value={query.version ?? ''} placeholder={t('tr.any')} onChange={(e) => set({ version: e.currentTarget.value.trim() || undefined })} />
              </Field>
              <Field label={t('tr.subject')} hint={t('tr.subjectHint')}>
                <input class="in mono" value={query.subject ?? ''} placeholder={t('tr.any')} onChange={(e) => set({ subject: e.currentTarget.value.trim() || undefined })} />
              </Field>
              <Field label={t('env.title')}>
                <select class="in" value={query.environment ?? ''} onChange={(e) => set({ environment: (e.currentTarget.value || undefined) as Environment | undefined })}>
                  <option value="">{t('tr.any')}</option>
                  <option value="production">{t('env.production')}</option>
                  <option value="test">{t('env.test')}</option>
                </select>
              </Field>
              <Field label={t('tr.kind')}>
                <select class="in" value={query.kind ?? ''} onChange={(e) => set({ kind: (e.currentTarget.value || undefined) as TraceQuery['kind'] })}>
                  <option value="">{t('tr.any')}</option>
                  <option value="turn">{t('tr.kind.turn')}</option>
                  <option value="run">{t('tr.kind.run')}</option>
                  <option value="eval">{t('tr.kind.eval')}</option>
                  <option value="workflow">{t('tr.kind.workflow')}</option>
                </select>
              </Field>
              <Field label={t('tr.slow')}>
                <select class="in" value={String(query.minMs ?? 0)} onChange={(e) => set({ minMs: Number(e.currentTarget.value) || undefined })}>
                  {SLOW.map((v) => (
                    <option key={v} value={v}>
                      {v ? t('tr.slowOver', { s: num(v / 1000) }) : t('tr.any')}
                    </option>
                  ))}
                </select>
              </Field>
              <Field label={t('tr.from')}>
                <input class="in" type="date" value={dateIn(query.from)} onChange={(e) => set({ from: e.currentTarget.value || undefined })} />
              </Field>
              <Field label={t('tr.to')}>
                <input class="in" type="date" value={dateIn(query.to)} onChange={(e) => set({ to: e.currentTarget.value || undefined })} />
              </Field>
              <Field label={t('tr.feedback')}>
                <select class="in" value={query.feedback ?? ''} onChange={(e) => set({ feedback: (e.currentTarget.value || undefined) as TraceQuery['feedback'] })}>
                  <option value="">{t('tr.any')}</option>
                  <option value="down">{t('tr.fb.down')}</option>
                  <option value="up">{t('tr.fb.up')}</option>
                  <option value="any">{t('tr.fb.any')}</option>
                </select>
              </Field>
              <div class="flags">
                <label class="affix">
                  <input type="checkbox" checked={!!query.guard} onChange={(e) => set({ guard: e.currentTarget.checked || undefined })} />
                  <span>{t('tr.onlyGuard')}</span>
                </label>
                <label class="affix">
                  <input type="checkbox" checked={!!query.errors} onChange={(e) => set({ errors: e.currentTarget.checked || undefined })} />
                  <span>{t('tr.onlyErrors')}</span>
                </label>
              </div>
            </Filters>
          </div>
        }
      >
        <Loads load={load} what={t('what.traces')} panel={false}>
          {(page) => (
            <>
              {items.map((x) => (
                <Row
                  key={x.id}
                  on={x.id === now}
                  href={one(x.id)}
                  lead={<Orb name={x.agent} size={28} />}
                  top={`${x.agent}, ${t(`tr.kind.${x.kind}` as TextKey).toLowerCase()}`}
                  meta={
                    <>
                      <TestTag of={x.environment} />
                      {x.guardEvents ? <span class="warn">{Icon({ name: 'security' })}</span> : null}
                      {x.feedback != null ? <span class={x.feedback > 0 ? 'ok' : 'bad'}>{Icon({ name: x.feedback > 0 ? 'thumbup' : 'thumbdown' })}</span> : null}
                      <span title={dateTime(x.startedAt)}>{ago(x.startedAt)}</span>
                    </>
                  }
                >
                  <span class="rw-k">
                    <i class={`dot ${outcomeTone(x)}`} />
                    <span>{outcomeLabel(x)}</span>
                    <small>
                      {ms(x.durationMs)}
                      {x.toolCalls ? `, ${tn('cv.nTools', x.toolCalls)}` : ''}
                    </small>
                  </span>
                </Row>
              ))}
              {!items.length ? <p class="lgroup">{page.storage === 'external' ? t('tr.noneExternal') : t('tr.none')}</p> : null}
              {next ? (
                <p style="padding:10px;text-align:center">
                  <Btn sm onClick={() => void loadMore()}>
                    {t('audit.loadMore')}
                  </Btn>
                </p>
              ) : null}
            </>
          )}
        </Loads>
      </Pane>
      {now ? (
        <TraceView key={now} app={app} id={now} back={() => go(href(app, query))} />
      ) : (
        <Pane kind="main" label={t('tr.trace')}>
          {load.data ? (
            <Empty k="ember">
              <b>{t('tr.none')}</b>
              <br />
              {load.data.storage === 'external' ? t('tr.noneExternal') : t('tr.noneText')}
            </Empty>
          ) : null}
        </Pane>
      )}
    </Panes>
  )
}

/** One trace: its figures, what came in and went out, its steps on the line of time, the step being read. */
function TraceView({ app, id, back }: { app: ConsoleApplication; id: string; back: () => void }) {
  const load = useLoad(() => forApp(app.id).admin.traces.get(id), [app.id, id])
  const x = load.data
  if (!x)
    return (
      <Pane kind="main" label={t('tr.trace')}>
        <Loads load={load} what={t('what.trace')} panel={false}>
          {() => null}
        </Loads>
      </Pane>
    )
  return <OneTrace app={app} x={x} back={back} />
}

/** The last thing said in a kept content: the person's message, the agent's answer. */
function lastText(v: unknown): string {
  if (typeof v === 'string') return v
  if (Array.isArray(v)) return lastText(v[v.length - 1])
  if (v && typeof v === 'object') {
    const o = v as Record<string, unknown>
    return lastText(o.text ?? o.content ?? o.parts ?? '')
  }
  return ''
}

function OneTrace({ app, x, back }: { app: ConsoleApplication; x: TraceDetail; back: () => void }) {
  const steps = useMemo(() => stepsOf(x), [x])
  const clock = useClock(Math.max(1, x.durationMs, ...steps.map((s) => s.span.start + s.span.ms)), x.id)
  const { step, pick } = useStep(steps, clock, x.id)
  useKeys(replayKeys(clock))
  const root = x.spans.find((s) => !s.parent) ?? x.spans[0]
  const input = lastText(root?.content?.input)
  const output = lastText(root?.content?.output)
  return (
    <>
      <Pane kind="main" label={t('tr.trace')} cls="replay" foot={steps.length ? <Timeline clock={clock} spans={steps} selected={step?.id ?? null} onSelect={pick} /> : null}>
        <div class="sheet">
          <Back onClick={back} label={t('td.back')} />
          <div class="sheet-h">
            <Orb name={x.agent} size={36} state={clock.over ? 'idle' : 'working'} />
            <span>
              <b>{x.agent}</b>
              {t(`tr.kind.${x.kind}` as TextKey)}, {x.version.slice(0, 7)}, {dateTime(x.startedAt)}
            </span>
            <span class="x">
              <OutcomeTag x={x} />
            </span>
          </div>
          {input || output ? (
            <div class="turn on" style="margin-top:22px">
              {input ? <p class="said">{input}</p> : null}
              {output ? (
                <div class="reply">
                  <Orb name={x.agent} size={28} />
                  <div>
                    <Markdown text={output} />
                  </div>
                </div>
              ) : null}
            </div>
          ) : null}
          <Part title={t('gen.facts')}>
            <dl class="vals card">
              <div>
                <dt>{t('tr.duration')}</dt>
                <dd>
                  {ms(x.durationMs)}
                  <small>{t('tr.firstTokenIn', { t: x.firstTokenMs == null ? '-' : ms(x.firstTokenMs) })}</small>
                </dd>
              </div>
              <div>
                <dt>{t('tr.model')}</dt>
                <dd>
                  {x.model ? modelName(x.model) : '-'}
                  {x.fallback ? <small>{t('tr.fallback')}</small> : null}
                </dd>
              </div>
              <div>
                <dt>{t('tr.tokens')}</dt>
                <dd>
                  {num(x.inputTokens + x.outputTokens)}
                  <small>{t('tr.tokensSplit', { input: num(x.inputTokens), output: num(x.outputTokens), cached: num(x.cacheReadTokens) })}</small>
                </dd>
              </div>
              <div>
                <dt>{t('tr.capShare')}</dt>
                <dd>
                  {sharePct(x.capPct)}
                  <small>{t('tr.modelCalls', { n: x.modelCalls, tools: x.toolCalls })}</small>
                </dd>
              </div>
              <div>
                <dt>{t('tr.person')}</dt>
                <dd title={t('tr.subjectKeyTitle')}>
                  <code>{x.subjectKey}</code>
                </dd>
              </div>
            </dl>
          </Part>
          <SourceCheckPart x={x.sourceCheck} />
          {x.notes.length ? (
            <Part title={t('cv.notes')}>
              <ul class="notes">
                {x.notes.map((n) => (
                  <li key={n.id}>
                    <p>
                      {n.label ? <Tag tone="vi">{labelText(n.label)}</Tag> : null} {n.note}
                    </p>
                    <small>{n.author}</small>
                  </li>
                ))}
              </ul>
            </Part>
          ) : null}
          <p class="hint" style="margin-top:14px">
            {x.content === 'none' ? t('tr.contentNone') : x.content === 'full' ? t('tr.contentFull') : t('tr.contentMasked')}
          </p>
          {x.conversation?.readable ? (
            <div class="links" style="margin-top:12px">
              <a class="lnk" href={`${appHref(app.slug, 'conversations', x.conversation.id)}?turn=${encodeURIComponent(x.id)}`}>
                {t('tr.openConversation')}
                <Icon name="chev" />
              </a>
            </div>
          ) : null}
        </div>
      </Pane>
      <Pane kind="side" label={t('tr.waterfall')}>
        {step ? <StepPanel span={step} /> : <p class="hint">{t('tr.contentNone')}</p>}
      </Pane>
    </>
  )
}

// versions

function metricText(v: VersionStats, kind: 'count' | 'ms' | 'pct', key: keyof VersionStats): string {
  const value = v[key] as number | null
  if (value == null) return '-'
  return kind === 'ms' ? ms(value) : kind === 'pct' ? `${num(value, { maximumFractionDigits: 1 })}%` : num(value)
}

function Versions({ app, q }: { app: ConsoleApplication; q: URLSearchParams }) {
  const agents = useAgents(app)
  const agent = q.get('agent') ?? agents.data?.[0] ?? ''
  const [environment, setEnvironment] = useState<Environment | 'all'>('production')
  const load = useLoad(async () => (agent ? forApp(app.id).admin.traces.versions(agent, { environment }) : null), [app.id, agent, environment])
  const nav = (patch: Record<string, string | undefined>) => {
    const p = new URLSearchParams(q)
    p.set('view', 'versions')
    for (const [k, v] of Object.entries(patch)) (v ? p.set(k, v) : p.delete(k))
    go(`${appHref(app.slug, 'traces')}?${p.toString()}`)
  }
  return (
    <div class="grid" style="gap:16px">
      <Panel>
        <div class="grid g3" style="gap:0 14px">
          <Field label={t('tr.agent')}>
            <select class="in" value={agent} onChange={(e) => nav({ agent: e.currentTarget.value, a: undefined, b: undefined })}>
              {(agents.data ?? []).map((a) => (
                <option key={a} value={a}>
                  {a}
                </option>
              ))}
            </select>
          </Field>
          {load.data?.testTurns || environment !== 'production' ? (
            <Field label={t('env.title')}>
              <EnvironmentPick value={environment} shown onChange={setEnvironment} />
            </Field>
          ) : null}
        </div>
      </Panel>
      <Loads load={load} what={t('what.versions')}>
        {(data) => {
          if (!data || !data.items.length)
            return (
              <Empty k="ember">
                <b>{t('ver.none')}</b>
              </Empty>
            )
          const withTurns = data.items.filter((v) => v.turns)
          const a = data.items.find((v) => v.version === q.get('a')) ?? withTurns[1] ?? data.items[1] ?? data.items[0]!
          const b = data.items.find((v) => v.version === q.get('b')) ?? withTurns[0] ?? data.items[0]!
          return (
            <>
              <Panel cls="flat" title={undefined}>
                <div class="wx">
                  <table class="tbl">
                    <thead>
                      <tr>
                        <th>{t('tr.version')}</th>
                        {METRICS.map((m) => (
                          <th key={m.key} class="r">
                            {t(`ver.m.${m.key}` as TextKey)}
                          </th>
                        ))}
                        <th />
                      </tr>
                    </thead>
                    <tbody>
                      {data.items.map((v) => (
                        <tr key={v.version}>
                          <td>
                            <code>{v.version}</code> {v.active ? <Tag tone="ok">{t('ver.active')}</Tag> : null}
                            {v.createdAt ? <div class="s">{ago(v.createdAt)}</div> : null}
                          </td>
                          {METRICS.map((m) => (
                            <td key={m.key} class="num">
                              {metricText(v, m.kind, m.key)}
                            </td>
                          ))}
                          <td>
                            <span style="display:flex;gap:4px">
                              <Btn sm kind={v.version === a.version ? 'pri' : 'ghost'} onClick={() => nav({ a: v.version })} label={t('ver.pickA', { v: v.version })}>
                                A
                              </Btn>
                              <Btn sm kind={v.version === b.version ? 'pri' : 'ghost'} onClick={() => nav({ b: v.version })} label={t('ver.pickB', { v: v.version })}>
                                B
                              </Btn>
                              <Btn sm kind="ghost" href={href(app, { agent: data.agent, version: v.version })}>
                                {t('ver.turns')}
                              </Btn>
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </Panel>
              <Panel title={t('ver.sideBySide', { a: a.version, b: b.version })}>
                <table class="tbl">
                  <thead>
                    <tr>
                      <th />
                      <th class="r">A · {a.version}</th>
                      <th class="r">B · {b.version}</th>
                      <th class="r">{t('ver.change')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {METRICS.map((m) => {
                      const d = delta(a[m.key] as number | null, b[m.key] as number | null, m.higher)
                      const sign = d && d.diff > 0 ? '+' : ''
                      const diffText = !d ? '-' : m.kind === 'ms' ? `${sign}${ms(d.diff)}` : m.kind === 'pct' ? `${sign}${num(d.diff, { maximumFractionDigits: 1 })}` : `${sign}${num(d.diff)}`
                      return (
                        <tr key={m.key}>
                          <td>{t(`ver.m.${m.key}` as TextKey)}</td>
                          <td class="num">{metricText(a, m.kind, m.key)}</td>
                          <td class="num">{metricText(b, m.kind, m.key)}</td>
                          <td class="num">{d && d.diff !== 0 && m.key !== 'turns' && m.key !== 'usageShare' ? <Tag tone={d.better ? 'ok' : 'bad'}>{diffText}</Tag> : diffText}</td>
                        </tr>
                      )
                    })}
                    <tr>
                      <td>{t('ver.outcomes')}</td>
                      <td class="s r">{outcomesText(a)}</td>
                      <td class="s r">{outcomesText(b)}</td>
                      <td />
                    </tr>
                  </tbody>
                </table>
                <p class="hint">{t('ver.deltaHint')}</p>
              </Panel>
            </>
          )
        }}
      </Loads>
    </div>
  )
}

function outcomesText(v: VersionStats): string {
  const parts = Object.entries(v.outcomes)
    .sort((x, y) => y[1] - x[1])
    .map(([k, n]) => `${outcomeLabel({ status: k, reason: k })} ${num(n)}`)
  return parts.join(', ') || '-'
}
