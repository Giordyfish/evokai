/**
 * Today: what waits for a person (the approvals of the workflows, what stopped working, the caps about to be reached),
 * one item at a time in the middle, the agents at the right. With nothing waiting, the summary of the month.
 */
import { useState } from 'preact/hooks'

import type { ActivityItem, AgentItem, ConsoleApplication, ConsoleUsageRow, CostAlert, McpServerInfo, TraceSummary, UsageSummary, WorkflowApproval, WorkflowRun } from '@client/core/types'
import { describe, forApp } from '../api'
import { ALERTS_CHANGED, alertText } from '../costs'
import { ago, day, modelName, ms, sharePct } from '../format'
import { sparkle, toast } from '../magic'
import { Orb } from '../orb'
import { Back, Bars, Mark, Pane, Panes, Part, Row, useKeys } from '../panes'
import { appHref, setTitle, useConsole, useLoad } from '../state'
import { Btn, Tag } from '../ui'
import { num, t } from '../i18n'
import { runHref } from '../workflows'
import { Loads } from './common'
import { agentBefore, Decision, left } from './Decision'

export function ChannelTags({ channels }: { channels: string[] }) {
  return (
    <>
      {channels.map((c) => (
        <Tag key={c} tone={c === 'server' ? 'kserver' : 'vi'}>
          {c}
        </Tag>
      ))}{' '}
    </>
  )
}

function activityText(a: ActivityItem, keys: Map<string, string>): [string, string] {
  const by = a.by
    ? a.by === 'config'
      ? t('ov.byConfig')
      : a.by === 'operator'
        ? t('ov.byOperator')
        : keys.get(a.by)
          ? t('ov.byAdminKey', { prefix: keys.get(a.by) })
          : t('ov.byAdminKeyBare')
    : ''
  const when = ago(a.at)
  const withBy = (s: string) => (by ? `${s}, ${by}` : s)
  switch (a.kind) {
    case 'agent':
      return [t('ov.agentSaved', { name: a.name }), withBy(t('ov.agentSavedSub', { when, version: String(a.detail).slice(0, 7) }))]
    case 'key_created':
      return [t(a.detail === 'adm' ? 'ov.adminKeyCreated' : 'ov.serverKeyCreated', { name: a.name }), when]
    case 'key_revoked':
      return [t(a.detail === 'adm' ? 'ov.adminKeyRevoked' : 'ov.serverKeyRevoked', { name: a.name }), when]
    default: {
      const [kind, ...rest] = a.name.split(':')
      const name = rest.join(':')
      const title =
        a.detail === true ? t('ov.granted', { name }) : a.detail === false ? t('ov.revoked', { name }) : t('ov.setTo', { name, value: String(a.detail) })
      return [title, withBy(t('ov.permSub', { when, kind }))]
    }
  }
}

/** A person can act on it: one kind of item per thing that stops or waits. */
type Item =
  | { id: string; kind: 'approval'; a: WorkflowApproval }
  | { id: string; kind: 'mcp'; s: McpServerInfo }
  | { id: string; kind: 'run'; r: WorkflowRun }
  | { id: string; kind: 'cost'; c: CostAlert }

interface Data {
  approvals: WorkflowApproval[]
  servers: McpServerInfo[]
  failed: WorkflowRun[]
  costs: CostAlert[]
  agents: AgentItem[]
  traces: TraceSummary[]
  activity: ActivityItem[]
  keys: Map<string, string>
  days: ConsoleUsageRow[]
  summary: UsageSummary | null
}

/** Runs that failed in the last days, one per workflow (the latest): older ones are history, not something to fix. */
const RECENT = 3 * 86_400_000

/** What a part of the page needs, or its empty value: one refused read never hides the rest. */
const or = <T,>(p: Promise<T>, empty: T): Promise<T> => p.catch(() => empty)

const refused = (s: McpServerInfo): boolean => /\b40[13]\b|unauthor|forbidden/i.test(s.lastError ?? '')

export function Overview({ app }: { app: ConsoleApplication }) {
  setTitle(t('tab.overview'), app.name)
  const api = forApp(app.id)
  const c = useConsole()
  const load = useLoad(async (): Promise<Data> => {
    const [approvals, servers, runs, costs, agents, traces, activity, keys, usage, summary] = await Promise.all([
      or(api.admin.workflows.approvals({ status: 'pending' }), []),
      or(api.admin.mcpServers.list(), []),
      or(api.admin.workflows.runs({ status: 'failed', limit: 20 }).then((r) => r.items), []),
      or(api.admin.costs.alerts({ open: true }), []),
      api.admin.agents.list(),
      or(api.admin.traces.list({ limit: 100 }).then((r) => r.items), []),
      or(api.admin.activity({ limit: 8 }), []),
      or(api.admin.keys.list(), []),
      or(api.consoleUsage({ groupBy: 'day' }).then((r) => r.rows), []),
      or(api.admin.usageSummary(), null),
    ])
    const failed = runs.filter((r, i) => Date.now() - new Date(r.startedAt ?? 0).getTime() < RECENT && runs.findIndex((x) => x.workflow === r.workflow) === i)
    return { approvals, servers, failed, costs: costs.filter((x) => !x.acknowledgedAt), agents, traces, activity, keys: new Map(keys.map((k) => [k.id, k.prefix])), days: usage, summary }
  }, [app.id])
  const [picked, setPicked] = useState<string | null>(null)
  // On a phone the item opens over the list.
  const [open, setOpen] = useState(false)
  const again = async () => {
    await Promise.all([load.reload(), c.reloadApps()])
  }
  return (
    <Loads load={load} what={t('what.today')} panel={false}>
      {(d) => (
        <Today
          app={app}
          d={d}
          picked={picked}
          open={open}
          pick={(id) => {
            setPicked(id)
            setOpen(true)
          }}
          close={() => setOpen(false)}
          again={again}
        />
      )}
    </Loads>
  )
}

function Today({ app, d, picked, open, pick, close, again }: { app: ConsoleApplication; d: Data; picked: string | null; open: boolean; pick: (id: string) => void; close: () => void; again: () => Promise<void> }) {
  const decide: Item[] = d.approvals.map((a) => ({ id: a.id, kind: 'approval', a }))
  const fix: Item[] = [
    ...d.servers.filter((s) => s.status === 'down').map((s): Item => ({ id: `mcp:${s.name}`, kind: 'mcp', s })),
    ...d.failed.map((r): Item => ({ id: `run:${r.id}`, kind: 'run', r })),
    ...d.costs.map((x): Item => ({ id: `cost:${x.id}`, kind: 'cost', c: x })),
  ]
  const items = [...decide, ...fix]
  const at = picked === 'summary' ? -1 : Math.max(items.length ? 0 : -1, items.findIndex((x) => x.id === picked))
  const now = items[at] ?? null
  const move = (n: number) => {
    const to = Math.max(-1, Math.min(items.length - 1, at + n))
    pick(to < 0 ? 'summary' : items[to]!.id)
  }
  useKeys({ j: () => move(1), ArrowDown: () => move(1), k: () => move(-1), ArrowUp: () => move(-1) })
  const done = async () => {
    // The next item takes the place of the one that is done.
    pick(items[at + 1]?.id ?? items[at - 1]?.id ?? 'summary')
    close()
    await again()
  }
  const row = (x: Item) => {
    const on = x.id === now?.id
    if (x.kind === 'approval') {
      const l = left(x.a.expiresAt)
      return (
        <Row key={x.id} on={on} onClick={() => pick(x.id)} lead={<Orb name={agentBefore(x.a)} size={30} state="waiting" />} top={x.a.workflow} meta={l?.text} metaTone={l?.soon ? 'warn' : undefined}>
          {x.a.question}
        </Row>
      )
    }
    if (x.kind === 'mcp')
      return (
        <Row key={x.id} on={on} onClick={() => pick(x.id)} lead={<Mark icon="mcp" tone="bad" size={30} />} top={t('td.mcpTop')} meta={x.s.checkedAt ? ago(x.s.checkedAt) : undefined}>
          {t(refused(x.s) ? 'td.mcpRefused' : 'td.mcpDown', { name: x.s.name })}
        </Row>
      )
    if (x.kind === 'run')
      return (
        <Row key={x.id} on={on} onClick={() => pick(x.id)} lead={<Mark icon="workflows" tone="bad" size={30} />} top={t('td.runTop')} meta={x.r.startedAt ? ago(x.r.startedAt) : undefined}>
          {t('td.runFailed', { name: x.r.workflow })}
        </Row>
      )
    return (
      <Row key={x.id} on={on} onClick={() => pick(x.id)} lead={<Mark icon="limits" tone="warn" size={30} />} top={t('td.costTop')} meta={ago(x.c.firedAt)}>
        {alertText(x.c)}
      </Row>
    )
  }
  return (
    <Panes open={open}>
      <Pane
        kind="list"
        label={t('area.today')}
        foot={
          <>
            <kbd>J</kbd> <kbd>K</kbd> {t('td.keys')}
          </>
        }
      >
        <Row on={!now} onClick={() => pick('summary')} lead={<Mark icon="overview" tone="vi" size={30} />} top={app.name}>
          {t('td.summary')}
        </Row>
        {decide.length ? <h3 class="lgroup">{t('td.decide')}</h3> : null}
        {decide.map(row)}
        {fix.length ? <h3 class="lgroup">{t('td.fix')}</h3> : null}
        {fix.map(row)}
        {!items.length ? <p class="lgroup">{t('td.nothing')}</p> : null}
      </Pane>
      {now?.kind === 'approval' ? (
        <Decision key={now.id} app={app} a={now.a} onDecided={() => void done()} back={close} />
      ) : (
        <Pane kind="main" label={now ? t('td.fix') : t('td.summary')}>
          <div class="sheet" key={now?.id ?? 'summary'}>
            <Back onClick={close} label={t('td.back')} />
            {!now ? <Situation app={app} d={d} /> : now.kind === 'mcp' ? <Server app={app} s={now.s} done={done} /> : now.kind === 'run' ? <Stopped app={app} r={now.r} done={done} /> : <Cap app={app} c={now.c} done={done} />}
          </div>
        </Pane>
      )}
      <Pane kind="side" label={t('tab.agents')}>
        <Part title={t('tab.agents')}>
          <AgentList app={app} d={d} />
        </Part>
        <Part title={t('td.changes')}>
          <Changes d={d} />
        </Part>
      </Pane>
    </Panes>
  )
}

/** The month so far: turns, people, the first word, the share of the cap, the calls day by day. */
function Situation({ app, d }: { app: ConsoleApplication; d: Data }) {
  const byDay = new Map(d.days.map((r) => [r.day, r.calls]))
  const today = new Date()
  const bars = Array.from({ length: today.getDate() }, (_, i) => {
    const at = new Date(Date.UTC(today.getFullYear(), today.getMonth(), i + 1))
    const v = byDay.get(at.toISOString().slice(0, 10)) ?? 0
    return { label: day(at), value: v, text: num(v) }
  })
  return (
    <>
      <h2 style="margin-top:0">{t('td.summary')}</h2>
      <Part title={t('ov.thisMonth')}>
        <dl class="vals big card">
          <div>
            <dt>{t('td.turns')}</dt>
            <dd>{num(app.turnsMonth)}</dd>
          </div>
          <div>
            <dt>{t('td.subjects')}</dt>
            <dd>{num(app.subjectsMonth)}</dd>
          </div>
          <div>
            <dt>{t('td.firstWord')}</dt>
            <dd>{ms(d.summary?.medianFirstTokenMs)}</dd>
          </div>
          <div>
            <dt>{t('td.cap')}</dt>
            <dd>{sharePct(app.usage.monthPct, t('apps.noCap'))}</dd>
          </div>
        </dl>
      </Part>
      <Part title={t('td.calls')} aside={<a class="lnk" href={appHref(app.slug, 'usage')}>{t('td.openUsage')}</a>}>
        <div class="card pad" style="overflow:visible">
          <Bars data={bars} label={t('td.calls')} height={150} />
        </div>
      </Part>
    </>
  )
}

function Server({ app, s, done }: { app: ConsoleApplication; s: McpServerInfo; done: () => Promise<void> }) {
  const [busy, setBusy] = useState(false)
  const check = async () => {
    setBusy(true)
    try {
      await forApp(app.id).admin.mcpServers.test(s.name)
      toast(t('td.backUp'), s.name)
      await done()
    } catch (e) {
      toast(t('td.stillDown'), describe(e), null)
    } finally {
      setBusy(false)
    }
  }
  return (
    <>
      <div class="sheet-h">
        <Mark icon="mcp" tone="bad" size={36} />
        <span>
          <b>{s.name}</b>
          {t('td.mcpTop')}
        </span>
        <span class="x">
          <Tag tone="bad" dot>
            {t('common.down')}
          </Tag>
        </span>
      </div>
      <h2>{t(refused(s) ? 'td.mcpRefused' : 'td.mcpDown', { name: s.name })}</h2>
      <p class="lead">{t('td.mcpText')}</p>
      <Part title={t('gen.facts')}>
        <dl class="vals card">
          <div>
            <dt>{t('td.lastError')}</dt>
            <dd>{s.lastError || t('common.none')}</dd>
          </div>
          <div>
            <dt>{t('td.checked')}</dt>
            <dd>{ago(s.checkedAt)}</dd>
          </div>
          <div>
            <dt>{t('td.address')}</dt>
            <dd>{s.url}</dd>
          </div>
        </dl>
      </Part>
      {s.tools?.length ? (
        <Part title={t('td.mcpTools')}>
          <div class="caps" style="margin:0">
            {s.tools.map((x) => (
              <Tag key={x.name}>
                <code>{x.name}</code>
              </Tag>
            ))}
          </div>
        </Part>
      ) : null}
      <div class="links" style="gap:8px">
        <Btn kind="pri" href={appHref(app.slug, 'mcp', s.name)}>
          {t('td.openServer')}
        </Btn>
        <Btn busy={busy ? t('td.checking') : false} onClick={() => void check()}>
          {t('td.tryAgain')}
        </Btn>
      </div>
    </>
  )
}

function Stopped({ app, r, done }: { app: ConsoleApplication; r: WorkflowRun; done: () => Promise<void> }) {
  const [busy, setBusy] = useState(false)
  const retry = async (e: Event) => {
    const el = e.currentTarget as Element
    setBusy(true)
    try {
      await forApp(app.id).admin.workflows.retry(r.id)
      sparkle(el)
      toast(t('td.retried'), r.workflow)
      await done()
    } catch (err) {
      toast(t('common.nothingChanged'), describe(err), null)
    } finally {
      setBusy(false)
    }
  }
  return (
    <>
      <div class="sheet-h">
        <Mark icon="workflows" tone="bad" size={36} />
        <span>
          <b>{r.workflow}</b>
          {t('td.runTop')}
        </span>
        <span class="x">{r.startedAt ? ago(r.startedAt) : null}</span>
      </div>
      <h2>{t('td.runFailed', { name: r.workflow })}</h2>
      <p class="lead">{t('td.runText')}</p>
      {r.error || r.reason ? (
        <Part title={t('td.lastError')}>
          <div class="card pad">{r.error || r.reason}</div>
        </Part>
      ) : null}
      <div class="links" style="gap:8px">
        <Btn kind="pri" busy={busy ? t('td.retrying') : false} onClick={(e) => void retry(e)}>
          {t('td.retry')}
        </Btn>
        <Btn href={runHref(app.slug, r.id)}>{t('ap.openRun')}</Btn>
      </div>
    </>
  )
}

function Cap({ app, c, done }: { app: ConsoleApplication; c: CostAlert; done: () => Promise<void> }) {
  const seen = async () => {
    try {
      await forApp(app.id).admin.costs.acknowledge(c.id)
      dispatchEvent(new CustomEvent(ALERTS_CHANGED, { detail: { app: app.id, from: 'today' } }))
      await done()
    } catch (e) {
      toast(t('common.nothingChanged'), describe(e), null)
    }
  }
  return (
    <>
      <div class="sheet-h">
        <Mark icon="limits" tone="warn" size={36} />
        <span>
          <b>{app.name}</b>
          {t('td.costTop')}
        </span>
        <span class="x">{ago(c.firedAt)}</span>
      </div>
      <h2>{alertText(c)}</h2>
      <p class="lead">{t('td.costText')}</p>
      <div class="links" style="gap:8px">
        <Btn kind="pri" href={appHref(app.slug, 'usage')}>
          {t('td.openUsage')}
        </Btn>
        <Btn onClick={() => void seen()}>{t('td.seen')}</Btn>
      </div>
    </>
  )
}

function AgentList({ app, d }: { app: ConsoleApplication; d: Data }) {
  if (!d.agents.length)
    return (
      <p class="hint">
        <a class="lnk" href={appHref(app.slug, 'agents')}>
          {t('td.noAgents')}
        </a>
      </p>
    )
  const waits = new Set(d.approvals.map(agentBefore))
  return (
    <ul class="mini">
      {d.agents.map((g) => {
        const last = d.traces.find((x) => x.agent === g.name)
        const wait = waits.has(g.name)
        const say = wait ? t('td.agentWaits') : last?.error ? t('td.agentError') : last ? t('td.agentLast', { when: ago(last.startedAt) }) : t('td.agentIdle')
        return (
          <li key={g.name}>
            <a href={appHref(app.slug, 'agents', g.name)} title={modelName(g.model)}>
              <Orb name={g.name} size={30} state={wait ? 'waiting' : 'idle'} />
              <span class="t">
                <b>{g.title || g.name}</b>
                <small class={wait ? 'warn' : last?.error ? 'bad' : ''}>{say}</small>
              </span>
            </a>
          </li>
        )
      })}
    </ul>
  )
}

function Changes({ d }: { d: Data }) {
  if (!d.activity.length) return <p class="hint">{t('ov.nothingYet')}</p>
  return (
    <ul class="mini">
      {d.activity.slice(0, 6).map((a) => {
        const [title, s] = activityText(a, d.keys)
        return (
          <li key={`${a.at}${a.name}`}>
            <span>
              <span class="t">
                <b title={title}>{title}</b>
                <small>{s}</small>
              </span>
            </span>
          </li>
        )
      })}
    </ul>
  )
}
