/**
 * Workflows: the list at the left, the workflow as a drawing in the middle (or as its YAML or JSON), the step being
 * read or changed at the right with the latest runs. A run is the same drawing with what each step did; every run is
 * in the table of `?view=runs`.
 */
import { useEffect, useMemo, useRef, useState } from 'preact/hooks'
import { DiscardBtn, useUnsaved } from '../unsaved'

import type {
  AgentItem,
  ConsoleApplication,
  McpServerInfo,
  WorkflowApproval,
  WorkflowDefinition,
  WorkflowDetail,
  WorkflowOutlineStep,
  WorkflowProblem,
  WorkflowRun,
  WorkflowRunDetail,
  WorkflowStepState,
  WorkflowSummary,
} from '@client/core/types'
import { describe, forApp } from '../api'
import { ago, copy, dateTime, modelName, ms, sharePct } from '../format'
import { addStep, cronText, draw, dropStep, END, NEW_KINDS, type NewKind, NODE_H, NODE_W, patchStep, START, stepIn } from '../graph'
import { mailboxText, skippedText } from '../mailbox'
import { done, Empty, Motes, sparkle, toast } from '../magic'
import { Orb } from '../orb'
import { Back, Mark, Pane, Panes, Part, Row, StepMark, TopActions, TopInfo, useKeys } from '../panes'
import { Menu, type MenuItem, Pick } from '../pop'
import { appHref, go, setTitle, useConsole, useLoad } from '../state'
import { Btn, Field, Icon, type IconName, Modal, Panel, Seg, Switch, Tag } from '../ui'
import { blank, canCancel, canRetry, hasOptions, ordered, problemLines, problemText, RETRIED, RUN_STATUSES, RUN_TONE, type RunFilter, runHref, stepDetail, toYaml, viewOf, workflowHref } from '../workflows'
import { Loads } from './common'
import { ParamsForm } from './ModuleParams'
import { Desc, useNaming } from './Naming'
import { NewWorkflow } from './WorkflowNew'
import { Triggers } from './WorkflowTriggers'
import { num, t, type TextKey } from '../i18n'

const runStatus = (s: string): string => t(`wf.status.${s}` as TextKey)
const stepStatus = (s: string): string => t(`wf.stepStatus.${s}` as TextKey)
const kindLabel = (k: string): string => (['agent', 'tool', 'approval', 'condition', 'wait', 'notify', 'parallel'].includes(k) ? t(`wf.kind.${k}` as TextKey) : k)
const triggerLabel = (k: string): string => t(`wf.trigger.${k}` as TextKey)
const KIND_ICON: Record<string, IconName> = { agent: 'agents', tool: 'mcp', approval: 'person', condition: 'fork', wait: 'clock', notify: 'out', parallel: 'split' }

/** How a workflow starts, in words. */
function startText(triggers: WorkflowSummary['triggers']): string {
  const parts = triggers.map((x) =>
    x.kind === 'schedule' ? cronText(x.cron) : x.kind === 'mail' ? t('wf.onMail', { folder: x.folder, server: x.server }) : x.kind === 'webhook' ? t('wf.onHook') : x.agent ? t('wf.onEventOf', { agent: x.agent }) : t('wf.onEvent'),
  )
  return parts.join(', ') || t('wf.byHand')
}

/** Whether a mailbox the workflow watches cannot be read. */
const unread = (w: WorkflowSummary): boolean => w.triggers.some((x) => x.mailbox?.status === 'error')

export function Workflows({ app, id, q }: { app: ConsoleApplication; id: string | null; q: URLSearchParams }) {
  setTitle(t('tab.workflows'), app.name)
  const api = forApp(app.id)
  const view = viewOf(id)
  const list = useLoad(() => api.admin.workflows.list(), [app.id])
  const items = list.data?.items ?? []
  // The run being read says which workflow it belongs to once it is loaded.
  const [ofRun, setOfRun] = useState<string | null>(null)
  const name = view.kind === 'edit' ? view.name : view.kind === 'run' ? ofRun : view.kind === 'new' || view.kind === 'blank' ? null : (items[0]?.name ?? null)
  const all = view.kind === 'list' && q.get('view') === 'runs'
  const move = (n: number) => {
    const to = items[items.findIndex((w) => w.name === name) + n]
    if (to) go(workflowHref(app.slug, to.name))
  }
  useKeys(all ? {} : { j: () => move(1), k: () => move(-1) })
  const views = (
    <Seg
      options={['flow', 'runs'] as const}
      value={all ? 'runs' : 'flow'}
      labels={{ flow: t('tab.workflows'), runs: t('wf.runs') }}
      onChange={(v) => go(`${appHref(app.slug, 'workflows')}${v === 'runs' ? '?view=runs' : ''}`)}
    />
  )
  const add = (
    <Btn kind="pri" href={appHref(app.slug, 'workflows', 'new')}>
      {t('wf.add')}
    </Btn>
  )
  if (all)
    return (
      <Panes cls="solo">
        <Pane kind="main" label={t('wf.runs')}>
          <TopInfo>{views}</TopInfo>
          <div class="sheet wide">
            <Runs app={app} workflows={items.map((w) => w.name)} />
          </div>
        </Pane>
      </Panes>
    )
  if (list.data && !items.length && view.kind === 'list')
    return (
      <Panes cls="solo">
        <Pane kind="main" label={t('tab.workflows')}>
          <Empty action={add}>
            <b>{t('wf.empty')}</b>
            <br />
            {t('wf.emptyText')}
          </Empty>
        </Pane>
      </Panes>
    )
  const back = () => go(appHref(app.slug, 'workflows'))
  return (
    <Panes open={view.kind !== 'list'}>
      <Pane
        kind="list"
        label={t('tab.workflows')}
        cls="slim"
        foot={
          <a class="lnk" href={appHref(app.slug, 'workflows', 'new')}>
            <Icon name="add" />
            {t('wf.add')}
          </a>
        }
      >
        <Loads load={list} what={t('what.workflows')} panel={false}>
          {() => (
            <>
              {view.kind === 'new' || view.kind === 'blank' ? (
                <Row on href={appHref(app.slug, 'workflows', 'new')} lead={<Mark icon="add" tone="vi" size={30} />} top={t('common.new')}>
                  {t('wf.new')}
                </Row>
              ) : null}
              {items.map((w) => (
                <Row
                  key={w.name}
                  on={w.name === name}
                  href={workflowHref(app.slug, w.name)}
                  lead={<Mark icon={w.triggers.some((x) => x.kind === 'mail') ? 'mail' : 'workflows'} tone={unread(w) ? 'bad' : w.runs.waiting ? 'warn' : w.name === name ? 'vi' : undefined} size={30} />}
                  top={w.enabled === false ? t('wf.offShort') : startText(w.triggers)}
                  meta={unread(w) ? t('mbx.down') : w.runs.waiting ? t('wf.nWaiting', { n: w.runs.waiting }) : w.lastRunAt ? ago(w.lastRunAt) : undefined}
                  metaTone={unread(w) ? 'bad' : w.runs.waiting ? 'warn' : undefined}
                >
                  {w.title || w.name}
                </Row>
              ))}
            </>
          )}
        </Loads>
      </Pane>
      {view.kind === 'run' ? (
        <RunView key={view.id} app={app} title={items.find((w) => w.name === ofRun)?.title} runId={view.id} onWorkflow={setOfRun} views={views} back={back} />
      ) : view.kind === 'new' ? (
        <NewWorkflow app={app} views={views} back={back} onCreated={() => void list.reload()} />
      ) : view.kind === 'blank' ? (
        <Editor key="new" app={app} name={null} views={views} back={back} onSaved={() => void list.reload()} />
      ) : name ? (
        <Editor key={name} app={app} name={name} views={views} back={back} onSaved={() => void list.reload()} />
      ) : (
        <Pane kind="main" label={t('tab.workflows')}>
          {null}
        </Pane>
      )}
    </Panes>
  )
}

function Runs({ app, workflows }: { app: ConsoleApplication; workflows: string[] }) {
  const api = forApp(app.id)
  const [status, setStatus] = useState<RunFilter>('all')
  const [workflow, setWorkflow] = useState('')
  const runs = useLoad(
    () => api.admin.workflows.runs({ status: status === 'all' ? undefined : status, workflow: workflow || undefined, limit: 50 }),
    [app.id, status, workflow],
  )
  const labels = Object.fromEntries(RUN_STATUSES.map((s) => [s, s === 'all' ? t('wf.filter.all') : s === 'active' ? t('wf.filter.active') : runStatus(s)]))
  return (
    <Panel
      title={t('wf.runs')}
      actions={
        <span style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
          <Seg options={RUN_STATUSES} value={status} onChange={setStatus} labels={labels} />
          <span style="width:190px">
            <Pick label={t('wf.workflow')} value={workflow} options={[{ value: '', label: t('wf.allWorkflows') }, ...workflows.map((w) => ({ value: w, label: w }))]} onChange={setWorkflow} />
          </span>
        </span>
      }
    >
      <Loads load={runs} what={t('what.workflowRuns')} panel={false}>
        {(data) =>
          data.items.length ? (
            <div class="wx">
              <table class="tbl">
                <thead>
                  <tr>
                    <th>{t('wf.started')}</th>
                    <th>{t('wf.workflow')}</th>
                    <th>{t('wf.status')}</th>
                    <th>{t('wf.trigger')}</th>
                    <th class="r">{t('wf.duration')}</th>
                    <th class="r">{t('wf.usage')}</th>
                  </tr>
                </thead>
                <tbody>
                  {data.items.map((r) => (
                    <RunRow key={r.id} app={app} r={r} />
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p class="hint">{t('wf.noRunsHere')}</p>
          )
        }
      </Loads>
    </Panel>
  )
}

function RunRow({ app, r }: { app: ConsoleApplication; r: WorkflowRun }) {
  return (
    <tr data-go onClick={() => go(runHref(app.slug, r.id))}>
      <td class="s">{r.startedAt ? dateTime(r.startedAt) : ''}</td>
      <td>
        <code>{r.workflow}</code>
      </td>
      <td>
        <Tag tone={RUN_TONE[r.status]} dot>
          {runStatus(r.status)}
        </Tag>
        {r.reason && r.status !== 'done' ? <span class="s"> {r.reason}</span> : null}
      </td>
      <td class="s">{triggerLabel(r.trigger)}</td>
      <td class="num">{ms(r.durationMs)}</td>
      <td class="num">{sharePct(r.capPct)}</td>
    </tr>
  )
}

// the drawing

type State = 'pending' | 'running' | 'waiting' | 'done' | 'failed' | 'skipped' | 'cancelled'

/** What the drawing shows of a run: how each step stands, and the lines the run went along. */
interface Trail {
  state: Map<string, State>
  went: (from: string, to: string) => boolean
  /** The buttons inside a step that waits for a decision. */
  waiting?: (id: string) => preact.ComponentChildren
}

function Board({ steps, start, selected, onSelect, trail, problems }: { steps: WorkflowOutlineStep[]; start: string; selected: string | null; onSelect: (id: string) => void; trail?: Trail; problems?: ReadonlySet<string> }) {
  const heightOf = (s: WorkflowOutlineStep): number =>
    s.branches ? NODE_H + 14 + Math.max(...s.branches.map((b) => b.steps.length)) * 30 + 24 : NODE_H + (trail?.state.get(s.id) === 'waiting' && trail.waiting ? 46 : 0)
  const widthOf = (s: WorkflowOutlineStep): number => (s.branches ? Math.max(NODE_W, s.branches.length * 172 + 24) : NODE_W)
  const d = draw(steps, heightOf, widthOf)
  const over = trail?.state.get(END) === 'done'
  const mini = (s: WorkflowOutlineStep) => {
    const st = trail?.state.get(s.id)
    return (
      <button key={s.id} type="button" class={`wn-m ${st ?? ''}`} aria-pressed={selected === s.id} onClick={() => onSelect(s.id)} title={stepDetail(s)}>
        {st ? <StepMark state={st === 'cancelled' ? 'skipped' : st} /> : <Icon name={KIND_ICON[s.kind] ?? 'dots'} />}
        <span>{s.title || s.id}</span>
      </button>
    )
  }
  return (
    <div class="board" style={{ width: `${d.width}px`, height: `${d.height}px` }}>
      <svg width={d.width} height={d.height} fill="none" aria-hidden="true">
        {d.lines.map((l) => {
          const k = `${l.from}>${l.to}`
          const went = trail?.went(l.from, l.to) ?? false
          const live = went && trail?.state.get(l.to) === 'running'
          return (
            <g key={k}>
              <path d={l.path} class="wl" />
              {went ? <path d={l.path} class="wl on" pathLength={1} /> : null}
              {live ? (
                <circle r="4" class="wl-dot">
                  <animateMotion dur="1.1s" {...{ path: l.path }} repeatCount="indefinite" calcMode="spline" keyTimes="0;1" keySplines=".5 0 .3 1" />
                </circle>
              ) : null}
            </g>
          )
        })}
      </svg>
      {d.lines.map((l) =>
        l.label ? (
          <span key={`${l.from}${l.to}`} class="wl-t" style={{ left: `${l.lx}px`, top: `${l.ly}px` }}>
            {t(`wf.way.${l.label}`)}
          </span>
        ) : null,
      )}
      {[START, ...steps.map((s) => s.id), END].map((id) => {
        const b = d.boxes.get(id)!
        const s = steps.find((x) => x.id === id)
        const at = { left: `${b.x - b.w / 2}px`, top: `${b.y}px`, width: `${b.w}px`, height: `${b.h}px` }
        if (id === END)
          return (
            <span key={id} class={`wn-end ${over ? 'on' : ''}`} style={at}>
              {t('wf.end')}
            </span>
          )
        const st = trail ? (id === START ? 'done' : (trail.state.get(id) ?? 'pending')) : null
        return (
          <div key={id} class={`wn ${st ?? ''} ${selected === id ? 'sel' : ''} ${problems?.has(id) ? 'wrong' : ''}`} style={at}>
            <button type="button" aria-pressed={selected === id} onClick={() => onSelect(id)}>
              {s?.kind === 'agent' && s.agent ? (
                <Orb name={s.agent} size={32} state={st === 'running' ? 'working' : 'idle'} />
              ) : (
                <span class="wn-i">
                  <Icon name={s ? (KIND_ICON[s.kind] ?? 'dots') : 'bolt'} />
                </span>
              )}
              <span class="wn-b">
                <b>{s ? s.title || s.id : start}</b>
                <small>{s ? stepDetail(s) || kindLabel(s.kind) : t('wf.start')}</small>
              </span>
              {st === 'running' ? <Motes /> : st && st !== 'pending' && st !== 'waiting' ? <StepMark state={st === 'cancelled' ? 'skipped' : st} /> : null}
            </button>
            {s?.branches ? (
              <div class="wn-p">
                {s.branches.map((x) => (
                  <div key={x.name}>
                    <small>{x.name}</small>
                    {x.steps.map(mini)}
                  </div>
                ))}
              </div>
            ) : null}
            {st === 'waiting' && trail?.waiting ? <div class="wn-a">{trail.waiting(id)}</div> : null}
          </div>
        )
      })}
    </div>
  )
}

const flat = (steps: WorkflowOutlineStep[]): WorkflowOutlineStep[] => steps.flatMap((s) => [s, ...(s.branches ?? []).flatMap((b) => flat(b.steps))])

// the editor

function Editor(p: { app: ConsoleApplication; name: string | null; views: preact.ComponentChildren; back: () => void; onSaved: () => void }) {
  const { app, name } = p
  const api = forApp(app.id)
  /** The view being shown: a saved version opens where the person was. */
  const shown = useRef<Mode | null>(null)
  const load = useLoad(
    async () => {
      const [w, agents, servers] = await Promise.all([
        name ? api.admin.workflows.get(name) : Promise.resolve(null),
        api.admin.agents.list().catch(() => [] as AgentItem[]),
        api.admin.mcpServers.list().catch(() => [] as McpServerInfo[]),
      ])
      return { w, agents, servers }
    },
    [app.id, name],
  )
  if (!load.data)
    return (
      <Pane kind="main" label={name ?? t('wf.new')}>
        <Loads load={load} what={name ?? t('wf.new')} panel={false}>
          {() => null}
        </Loads>
      </Pane>
    )
  return (
    <EditorBody
      {...p}
      {...load.data}
      shown={shown}
      key={load.data.w?.version ?? 'new'}
      onSaved={() => {
        p.onSaved()
        void load.reload()
      }}
    />
  )
}

type Mode = 'options' | 'flow' | 'text'

function EditorBody({ app, w, agents, servers, views, back, onSaved, shown }: { shown: { current: Mode | null }; app: ConsoleApplication; w: WorkflowDetail | null; agents: AgentItem[]; servers: McpServerInfo[]; views: preact.ComponentChildren; back: () => void; onSaved: () => void }) {
  const c = useConsole()
  const api = forApp(app.id)
  const [format, setFormat] = useState<'yaml' | 'json'>('yaml')
  const first = useMemo(() => w?.definition ?? blank(t('wf.new'), (agents.find((a) => (a.channels ?? []).includes('server')) ?? agents[0])?.name), [])
  const [text, setText] = useState(() => toYaml(ordered(first)))
  const [problems, setProblems] = useState<WorkflowProblem[]>([])
  /** The definition the drawing shows and changes: the last one that could be read. */
  const [def, setDef] = useState<WorkflowDefinition | null>(first)
  // One that is off and has options opens on them: they are what is missing before it is turned on.
  const [mode, setMode] = useState<Mode>(shown.current ?? (w?.enabled === false && hasOptions(first) ? 'options' : 'flow'))
  shown.current = mode
  const [selected, setSelected] = useState<string | null>(null)
  const [asking, setAsking] = useState(false)
  const [outline, setOutline] = useState<WorkflowOutlineStep[]>(w?.outline ?? [])
  const [checked, setChecked] = useState<{ ok: boolean; version: string | null } | null>(null)
  const [busy, setBusy] = useState<'save' | 'run' | null>(null)
  /** The text as last saved (or as it opened), in the format shown: the draft is unsaved while it differs. */
  const [savedText, setSavedText] = useState(text)
  const changed = text !== savedText
  const area = useRef<HTMLTextAreaElement>(null)
  const gutter = useRef<HTMLPreElement>(null)

  useEffect(() => {
    const h = setTimeout(() => {
      api.admin.workflows
        .validate({ text, format })
        .then((v) => {
          setProblems(v.problems)
          if (v.outline.length) setOutline(v.outline)
          if (v.definition) setDef(v.definition)
          setChecked({ ok: v.ok, version: v.version })
        })
        .catch((e: unknown) => setProblems([{ path: '', message: describe(e), line: null }]))
    }, 350)
    return () => clearTimeout(h)
  }, [text, format])

  const switchFormat = (f: 'yaml' | 'json') => {
    if (f === format) return
    api.admin.workflows
      .validate({ text, format })
      .then((v) => {
        if (v.definition) {
          const next = f === 'json' ? JSON.stringify(ordered(v.definition), null, 2) : toYaml(ordered(v.definition))
          // Another format of the same definition is not a change.
          if (!changed) setSavedText(next)
          setText(next)
        }
        setFormat(f)
      })
      .catch(() => setFormat(f))
  }

  const save = async (e?: Event): Promise<boolean> => {
    const btn = e?.currentTarget as Element | undefined
    setBusy('save')
    try {
      const v = await api.admin.workflows.validate({ text, format })
      if (!v.ok || !v.definition) {
        setProblems(v.problems)
        toast(t('wf.notSaved'), t('wf.fixProblems', { n: v.problems.length }), null)
        return false
      }
      const nm = String(v.definition.name ?? '')
      if (w && nm !== w.name) {
        setProblems([{ path: 'name', message: t('wf.nameFixed'), line: 1 }])
        return false
      }
      const r = await api.admin.workflows.put(nm, v.definition)
      sparkle(btn)
      done(btn)
      toast(r.created ? t('wf.savedVersion', { version: r.version }) : t('wf.unchanged'), nm)
      await c.reloadApps()
      setSavedText(text)
      if (!w) go(workflowHref(app.slug, nm))
      else onSaved()
      return true
    } catch (err) {
      toast(t('wf.notSaved'), describe(err), null)
      return false
    } finally {
      setBusy(null)
    }
  }
  useUnsaved(changed, { label: w?.name ?? t('tab.workflows'), save: () => save(), discard: () => setText(savedText), own: true })

  /** A change made from the drawing: the text follows it. */
  const change = (d: WorkflowDefinition) => {
    setDef(d)
    setText(format === 'json' ? JSON.stringify(ordered(d), null, 2) : toYaml(ordered(d)))
  }

  const runNow = async (input: Record<string, unknown>) => {
    if (!w) return
    setBusy('run')
    try {
      const r = await api.admin.workflows.start(w.name, { input })
      toast(t('wf.runStarted'), w.name)
      go(runHref(app.slug, r.id))
    } catch (err) {
      toast(t('wf.notStarted'), describe(err), null)
    } finally {
      setBusy(null)
    }
  }

  const remove = async () => {
    if (!w || !confirm(t('wf.confirmRemove', { name: w.name }))) return
    try {
      await api.admin.workflows.delete(w.name)
      toast(t('wf.removed'), w.name, null)
      go(appHref(app.slug, 'workflows'))
    } catch (err) {
      toast(t('wf.notRemoved'), describe(err), null)
    }
  }

  const naming = useNaming()
  const rename = () =>
    w &&
    naming.open({
      target: { kind: 'workflow', name: w.name, description: w.description ?? '', descriptionMax: 2000 },
      save: (patch) => api.admin.workflows.patch(w.id ?? w.name, patch),
      onDone: (out) => {
        void c.reloadApps()
        if (out && out.name !== w.name) go(workflowHref(app.slug, out.name))
        else onSaved()
      },
    })
  const byLine = problemLines(problems)
  const lines = text.split('\n')
  const gutterText = lines.map((_, i) => `${byLine.has(i + 1) ? '●' : ' '}${String(i + 1).padStart(3)}`).join('\n')
  const steps = flat(outline)
  const step = steps.find((s) => s.id === selected) ?? null
  const wrong = new Set(problems.map((p) => /^steps\[(\d+)\]/.exec(p.path)?.[1]).flatMap((i) => (i == null ? [] : [outline[Number(i)]?.id ?? ''])))
  const can = app.role !== 'viewer'
  const options = hasOptions(def)
  const more: MenuItem[] = w
    ? [
        { label: t('name.rename'), icon: 'pencil', onClick: rename, disabled: !can },
        ...(w.hookPath ? [{ label: t('wf.copyHook'), icon: 'connections' as const, note: w.hookPath, onClick: () => void copy(w.hookPath!).then((ok) => ok && toast(t('ov.std.copied'), w.hookPath!)) }] : []),
        '-',
        { label: t('wf.remove'), icon: 'trash', danger: true, onClick: () => void remove(), disabled: !can },
      ]
    : []
  return (
    <>
      {naming.dialog}
      {asking && w ? <RunDialog schema={w.definition.input_schema} busy={busy === 'run'} onClose={() => setAsking(false)} onRun={runNow} /> : null}
      <TopInfo>{views}</TopInfo>
      <TopActions>
        {w && changed ? <DiscardBtn onDiscard={() => setText(savedText)} /> : null}
        {w && !changed && !byMailOnly(w) ? (
          <Btn sm disabled={!can} busy={busy === 'run' ? t('wf.starting') : false} onClick={() => setAsking(true)}>
            <Icon name="run" />
            {t('wf.runNow')}
          </Btn>
        ) : null}
        {changed || !w ? (
          <Btn sm kind="pri" check disabled={!can} busy={busy === 'save' ? t('common.saving') : false} onClick={(e) => void save(e)}>
            {t('common.save')}
          </Btn>
        ) : null}
        {w ? (
          <Menu
            trigger={
              <button type="button" class="btn sq sm" aria-label={t('shell.more')}>
                <Icon name="dots" />
              </button>
            }
            items={more}
          />
        ) : null}
      </TopActions>
      <Pane kind="main" label={w?.title || w?.name || t('wf.new')} cls="wf-main">
        <div class="wf-top">
          <Back onClick={back} label={t('td.back')} />
          <h2>{w ? w.title || w.name : t('wf.new')}</h2>
          <p>{w ? w.description || t('wf.editSub') : t('wf.blankSub')}</p>
        </div>
        <div class="wf-bar">
          <Seg
            options={options ? (['options', 'flow', 'text'] as const) : (['flow', 'text'] as const)}
            value={mode}
            onChange={setMode}
            labels={{ options: t('wf.options'), flow: t('wf.flow'), text: t('wf.definition') }}
          />
          {mode === 'text' ? <Seg options={['yaml', 'json'] as const} value={format} onChange={switchFormat} labels={{ yaml: 'YAML', json: 'JSON' }} /> : null}
          <span class="sp" />
          {problems.length ? (
            <button type="button" class="tag bad" onClick={() => setMode(options && problems.every((x) => x.path.startsWith('vars.')) ? 'options' : 'text')}>
              <i />
              {t('wf.nProblems', { n: problems.length })}
            </button>
          ) : checked?.ok ? (
            <Tag tone={changed ? 'vi' : 'ok'} dot>
              {changed && checked.version && w && checked.version !== w.version ? t('wf.newVersion', { version: checked.version.slice(0, 7) }) : t('wf.valid')}
            </Tag>
          ) : null}
        </div>
        {mode === 'text' ? (
          <div class="wf-text">
          <div class="wfed">
            <pre class="wfed-g" ref={gutter} aria-hidden="true">
              {gutterText}
            </pre>
            <textarea
              ref={area}
              class="in mono wfed-t"
              spellcheck={false}
              aria-label={t('wf.definition')}
              value={text}
              onInput={(e) => setText(e.currentTarget.value)}
              onScroll={(e) => {
                if (gutter.current) gutter.current.scrollTop = e.currentTarget.scrollTop
              }}
            />
          </div>
          {problems.length ? (
            <ul class="wfprob" role="list">
              {problems.map((p, i) => (
                <li key={i}>
                  <button
                    type="button"
                    onClick={() => {
                      const el = area.current
                      if (!el || !p.line) return
                      const start = lines.slice(0, p.line - 1).join('\n').length + (p.line > 1 ? 1 : 0)
                      el.focus()
                      el.setSelectionRange(start, start + (lines[p.line - 1]?.length ?? 0))
                    }}
                  >
                    {p.line ? <b>{t('wf.line', { n: p.line })}</b> : null} {p.path ? <code>{p.path}</code> : null} {problemText(p)}
                  </button>
                </li>
              ))}
            </ul>
          ) : null}
          </div>
        ) : mode === 'options' && def ? (
          <div class="sheet wf-opts">
            <ParamsForm
              schema={def.vars_schema}
              values={def.vars ?? {}}
              onChange={(vars) => change({ ...def, vars })}
              disabled={!can}
              idPrefix="opt"
              path="vars"
              problem={(path) => problems.filter((x) => x.path === path).map(problemText)[0] ?? null}
              others={(names) => t('wf.optionsRest', { names })}
            />
          </div>
        ) : outline.length ? (
          <div class="wf-canvas">
            <Board steps={outline} start={startText(triggersOf(def, w))} selected={selected ?? START} onSelect={setSelected} problems={wrong} />
          </div>
        ) : (
          <p class="hint" style="text-align:center">{t('wf.noFlow')}</p>
        )}
      </Pane>
      <Pane kind="side" label={t('wf.details')} cls="keep">
        {step && def ? (
          <StepForm
            key={step.id}
            def={def}
            step={step}
            outline={outline}
            agents={agents}
            servers={servers}
            can={can}
            change={change}
            problems={problems.filter((x) => outline[Number(/^steps\[(\d+)\]/.exec(x.path)?.[1] ?? -1)]?.id === step.id)}
            select={setSelected}
          />
        ) : (
          <Part title={t('wf.details')} aside={def && can ? <AddStep after={START} def={def} agents={agents} servers={servers} change={change} select={setSelected} /> : null}>
            {def ? (
              <div class="wf-on">
                <Switch on={def.enabled !== false} disabled={!can} label={t(def.enabled !== false ? 'wf.on' : 'wf.off')} aria={t('wf.on')} onChange={(on) => change(withEnabled(def, on))} />
                <p class="hint">{t(def.enabled !== false ? 'wf.onHint' : 'wf.offHint')}</p>
              </div>
            ) : null}
            {def && !w ? (
              <>
                <Field label={t('wf.f.name')} id="wf-name" hint={t('wf.f.nameHint')} error={problems.filter((x) => x.path === 'name').map(problemText)[0] ?? null}>
                  <input id="wf-name" class="in mono" value={def.name ?? ''} onInput={(e) => change({ ...def, name: e.currentTarget.value })} />
                </Field>
                <Field label={t('wf.f.title')} id="wf-title">
                  <input id="wf-title" class="in" value={def.title ?? ''} maxLength={200} onInput={(e) => change({ ...def, title: e.currentTarget.value })} />
                </Field>
              </>
            ) : null}
            <h4 class="wf-h">{t('wf.triggers')}</h4>
            {def ? <Triggers slug={app.slug} def={def} agents={agents} servers={servers} hookPath={w?.hookPath ?? null} problems={problems} can={can} change={change} /> : <p class="hint">{startText(triggersOf(def, w))}</p>}
            <dl class="facts">
              {w ? (
                <>
                  <div>
                    <dt>{t('wf.nextRun')}</dt>
                    <dd>{w.nextRunAt ? dateTime(w.nextRunAt) : t('common.none')}</dd>
                  </div>
                  <div>
                    <dt>{t('wf.version')}</dt>
                    <dd>
                      <code>{w.version.slice(0, 7)}</code>
                    </dd>
                  </div>
                  <div>
                    <dt>{t('wf.versionsSaved')}</dt>
                    <dd>{w.versions.length}</dd>
                  </div>
                  <div>
                    <dt>{t('wf.timezone')}</dt>
                    <dd>{w.timezone}</dd>
                  </div>
                  <div>
                    <dt>{t('wf.retention')}</dt>
                    <dd>{t('wf.days', { n: w.retentionDays })}</dd>
                  </div>
                </>
              ) : null}
            </dl>
          </Part>
        )}
        {w?.triggers.map((x) => (x.kind === 'mail' && w.enabled !== false ? <Mailbox key={`${x.server}/${x.folder}`} trigger={x} /> : null))}
        {w ? <Latest app={app} workflow={w.name} current={null} /> : null}
      </Pane>
    </>
  )
}

/** The definition turned on (which is the default, so it is not written) or off. */
function withEnabled(d: WorkflowDefinition, on: boolean): WorkflowDefinition {
  const { enabled: _, ...rest } = d
  return on ? rest : { ...rest, enabled: false }
}

/** A workflow only a message can start: run by hand it would have no message to read. */
const byMailOnly = (w: WorkflowSummary): boolean => w.triggers.length > 0 && w.triggers.every((x) => x.kind === 'mail')

/** How a watched mailbox is: when it was read, how much it started, and what to do when it is not read. */
function Mailbox({ trigger }: { trigger: WorkflowSummary['triggers'][number] }) {
  const w = trigger.mailbox
  const h = mailboxText(w)
  const row = (label: string, value: preact.ComponentChildren) => (
    <div>
      <dt>{label}</dt>
      <dd>{value}</dd>
    </div>
  )
  return (
    <Part
      title={t('mbx.title')}
      aside={
        <Tag tone={h.tone} dot>
          {h.text}
        </Tag>
      }
    >
      {h.why ? <p class={`hint ${h.tone === 'bad' ? 'bad' : 'warn'}`}>{h.why}</p> : null}
      {w?.error ? (
        <p class="hint">
          <code>{w.error}</code>
        </p>
      ) : null}
      {w?.notice && w.noticeAt ? <p class="hint warn">{t('mbx.restarted', { when: dateTime(w.noticeAt) })}</p> : null}
      <dl class="facts">
        {row(t('mbx.server'), trigger.server)}
        {row(t('mbx.folder'), trigger.folder)}
        {w?.failingSince ? row(t('mbx.since'), dateTime(w.failingSince)) : null}
        {w?.checkedAt ? row(t('mbx.checked'), ago(w.checkedAt)) : null}
        {w?.status === 'error' && w.nextAt ? row(t('mbx.next'), dateTime(w.nextAt)) : null}
        {w?.lastMessageAt ? row(t('mbx.last'), ago(w.lastMessageAt)) : null}
        {w ? row(t('mbx.started'), num(w.started)) : null}
        {w && Object.keys(w.skipped).length ? row(t('mbx.skipped'), skippedText(w)) : null}
      </dl>
    </Part>
  )
}

/** The triggers of the draft (the saved ones while it cannot be read). */
const triggersOf = (d: WorkflowDefinition | null, w: WorkflowDetail | null): WorkflowSummary['triggers'] => (d?.triggers as WorkflowSummary['triggers'] | undefined) ?? w?.triggers ?? []

const toolsOf = (servers: McpServerInfo[]): string[] => servers.flatMap((s) => (s.tools ?? []).map((x) => `${s.name}/${x.name}`))

function AddStep({ after, def, agents, servers, change, select }: { after: string; def: WorkflowDefinition; agents: AgentItem[]; servers: McpServerInfo[]; change: (d: WorkflowDefinition) => void; select: (id: string) => void }) {
  const add = (kind: NewKind) => {
    const agent = agents.find((a) => (a.channels ?? []).includes('server')) ?? agents[0]
    const r = addStep(def, after, kind, { agent: agent?.name, tool: toolsOf(servers)[0] })
    change(r.definition)
    select(r.id)
  }
  return (
    <Menu
      trigger={
        <button type="button" class="btn sm">
          <Icon name="add" />
          {t('wf.addStep')}
        </button>
      }
      items={NEW_KINDS.map((k) => ({ label: t(`wf.new.${k}`), note: t(`wf.newNote.${k}`), icon: KIND_ICON[k], onClick: () => add(k) }))}
    />
  )
}

/** The step being changed: its fields, where it goes next, a step after it. What a field does not cover is in the text. */
function StepForm(p: {
  def: WorkflowDefinition
  step: WorkflowOutlineStep
  outline: WorkflowOutlineStep[]
  agents: AgentItem[]
  servers: McpServerInfo[]
  can: boolean
  change: (d: WorkflowDefinition) => void
  problems: WorkflowProblem[]
  select: (id: string | null) => void
}) {
  const { step: s, def, can } = p
  const raw = stepIn(def.steps, s.id) ?? {}
  const set = (patch: Record<string, unknown>) => p.change(patchStep(def, s.id, patch))
  const at = p.outline.findIndex((x) => x.id === s.id)
  const later = p.outline.slice(at + 1).map((x) => ({ value: x.id, label: x.title || x.id, note: x.title ? x.id : undefined }))
  const text = (k: string, area = false, mono = false) => {
    const v = raw[k]
    if (v !== undefined && typeof v !== 'string') return <p class="hint">{t('wf.inText')}</p>
    const props = { class: `in ${mono ? 'mono' : ''}`, value: (v as string | undefined) ?? '', disabled: !can }
    return area ? <textarea {...props} rows={3} onInput={(e) => set({ [k]: e.currentTarget.value })} /> : <input {...props} onInput={(e) => set({ [k]: e.currentTarget.value })} />
  }
  const way = (k: 'then' | 'else' | 'next', none: string) => (
    <Pick label={t(`wf.arrow.${k}`)} value={(raw[k] as string | undefined) ?? ''} disabled={!can} options={[{ value: '', label: none }, ...later, { value: END, label: t('wf.end') }]} onChange={(v) => set({ [k]: v })} />
  )
  const tools = toolsOf(p.servers)
  const tool = `${String(raw.server ?? '')}/${String(raw.tool ?? '')}`
  const approvals = p.outline.slice(0, Math.max(0, at)).filter((x) => x.kind === 'approval')
  return (
    <Part title={s.title || s.id} aside={<Tag>{kindLabel(s.kind)}</Tag>} cls="stepform">
      {p.problems.map((x) => (
        <p key={x.path + x.message} class="hint bad">
          {x.message}
        </p>
      ))}
      <Field label={t('wf.f.title')}>{text('title')}</Field>
      {s.kind === 'agent' ? (
        <>
          <Field label={t('tr.agent')}>
            <Pick
              label={t('tr.agent')}
              value={String(raw.agent ?? '')}
              disabled={!can}
              options={p.agents.map((a) => ({ value: a.name, label: a.title || a.name, note: modelName(a.model), lead: <Orb name={a.name} size={20} /> }))}
              onChange={(v) => set({ agent: v })}
            />
          </Field>
          <Field label={t('wf.f.input')} hint={t('wf.f.inputHint')}>
            {text('input', true, true)}
          </Field>
        </>
      ) : s.kind === 'tool' ? (
        <>
          <Field label={t('wf.f.tool')}>
            <Pick
              label={t('wf.f.tool')}
              value={tool}
              disabled={!can}
              options={(tools.includes(tool) ? tools : [tool, ...tools]).map((x) => ({ value: x, label: x.split('/')[1] ?? x, note: x.split('/')[0] }))}
              onChange={(v) => {
                const [server, name] = v.split('/')
                set({ server, tool: name })
              }}
            />
          </Field>
          <Field label={t('wf.f.approval')}>
            <Pick
              label={t('wf.f.approval')}
              value={String(raw.approval ?? '')}
              disabled={!can}
              options={[{ value: '', label: t('wf.f.noApproval') }, ...approvals.map((x) => ({ value: x.id, label: x.title || x.id }))]}
              onChange={(v) => set({ approval: v })}
            />
          </Field>
        </>
      ) : s.kind === 'condition' ? (
        <>
          <Field label={t('wf.f.if')} hint={t('wf.f.ifHint')}>
            {text('if', true, true)}
          </Field>
          <Field label={t('wf.arrow.then')}>{way('then', t('wf.f.below'))}</Field>
          <Field label={t('wf.arrow.else')}>{way('else', t('wf.f.below'))}</Field>
        </>
      ) : s.kind === 'approval' ? (
        <Field label={t('wf.f.question')}>{text('question', true)}</Field>
      ) : s.kind === 'wait' ? (
        <Field label={t('wf.f.seconds')}>
          {raw.until ? text('until') : <input class="in" type="number" min={1} value={Number(raw.seconds ?? 0)} disabled={!can} onInput={(e) => set({ seconds: Number(e.currentTarget.value) || undefined })} />}
        </Field>
      ) : s.kind === 'notify' ? (
        <Field label={t('wf.f.url')}>{text('url', false, true)}</Field>
      ) : null}
      {s.kind !== 'condition' && at >= 0 ? <Field label={t('wf.f.next')}>{way('next', t('wf.f.below'))}</Field> : null}
      <p class="hint">
        <code>{s.id}</code>. {t('wf.f.rest')}
      </p>
      {can ? (
        <div class="links" style="gap:8px;margin-top:10px;display:flex">
          <AddStep after={s.id} def={def} agents={p.agents} servers={p.servers} change={p.change} select={p.select} />
          <Btn
            sm
            kind="ghost danger"
            disabled={flat(p.outline).length < 2}
            onClick={() => {
              p.change(dropStep(def, s.id))
              p.select(null)
            }}
          >
            {t('wf.dropStep')}
          </Btn>
        </div>
      ) : null}
    </Part>
  )
}

/** The input of a run started by hand: the fields its schema names, or its JSON. */
function RunDialog({ schema, busy, onClose, onRun }: { schema?: Record<string, unknown>; busy: boolean; onClose: () => void; onRun: (input: Record<string, unknown>) => void }) {
  const fields = Object.keys((schema?.properties as object | undefined) ?? {}).length > 0
  const [values, setValues] = useState<Record<string, unknown>>({})
  const [raw, setRaw] = useState('{}')
  const [asJson, setAsJson] = useState(!fields)
  const go = () => {
    if (!asJson) return onRun(values)
    try {
      onRun(JSON.parse(raw || '{}') as Record<string, unknown>)
    } catch {
      toast(t('wf.badInput'), '', null)
    }
  }
  return (
    <Modal label={t('wf.runNow')} onClose={onClose} cls="dlg">
      <h2>{t('wf.runNow')}</h2>
      <p class="hint">{t('wf.runReal')}</p>
      {asJson ? (
        <Field label={t('wf.runInput')}>
          <textarea class="in mono" rows={6} value={raw} onInput={(e) => setRaw(e.currentTarget.value)} />
        </Field>
      ) : (
        <ParamsForm schema={schema} values={values} onChange={setValues} idPrefix="run" />
      )}
      <div class="a" style="display:flex;gap:8px;align-items:center;margin-top:14px">
        {fields ? (
          <button
            type="button"
            class="lnk"
            onClick={() => {
              if (!asJson) setRaw(JSON.stringify(values, null, 2))
              setAsJson(!asJson)
            }}
          >
            {t(asJson ? 'wf.asFields' : 'wf.asJson')}
          </button>
        ) : null}
        <span style="flex:1" />
        <Btn kind="ghost" onClick={onClose}>
          {t('common.cancel')}
        </Btn>
        <Btn kind="pri" busy={busy ? t('wf.starting') : false} onClick={go}>
          {t('wf.start')}
        </Btn>
      </div>
    </Modal>
  )
}

/** The latest runs of a workflow, in the inspector. */
function Latest({ app, workflow, current }: { app: ConsoleApplication; workflow: string; current: string | null }) {
  const runs = useLoad(() => forApp(app.id).admin.workflows.runs({ workflow, limit: 8 }), [app.id, workflow, current])
  if (!runs.data) return null
  return (
    <Part
      title={t('wf.latest')}
      aside={
        <a class="lnk" href={`${appHref(app.slug, 'workflows')}?view=runs`}>
          {t('wf.allRuns')}
        </a>
      }
    >
      {runs.data.items.length ? (
        <ul class="mini">
          {runs.data.items.map((r) => (
            <li key={r.id}>
              <a href={runHref(app.slug, r.id)} aria-current={r.id === current ? 'true' : undefined}>
                <StepMark state={r.status === 'rejected' || r.status === 'cancelled' ? 'skipped' : r.status} />
                <span class="t">
                  <b>{runStatus(r.status)}</b>
                </span>
                <small>{r.startedAt ? ago(r.startedAt) : ''}</small>
              </a>
            </li>
          ))}
        </ul>
      ) : (
        <p class="hint">{t('wf.noRunsHere')}</p>
      )}
    </Part>
  )
}

// a run

function RunView({ app, title, runId, onWorkflow, views, back }: { app: ConsoleApplication; title?: string; runId: string; onWorkflow: (name: string) => void; views: preact.ComponentChildren; back: () => void }) {
  const api = forApp(app.id)
  const load = useLoad(() => api.admin.workflows.run(runId), [app.id, runId])
  const r = load.data
  useEffect(() => {
    if (r) onWorkflow(r.workflow)
  }, [r?.workflow])
  useEffect(() => {
    if (!r || !canCancel(r.status)) return
    const h = setInterval(() => void load.reload(), r.status === 'running' ? 1200 : 4000)
    return () => clearInterval(h)
  }, [r?.status])
  if (!r)
    return (
      <Pane kind="main" label={t('wf.run')}>
        <Loads load={load} what={t('wf.run')} panel={false}>
          {() => null}
        </Loads>
      </Pane>
    )
  return <RunBody app={app} title={title} r={r} reload={load.reload} views={views} back={back} />
}

/** Where a run went: a line is lit when both its ends took part and, after a condition, when it is the way it chose. */
function trailOf(r: WorkflowRunDetail): Omit<Trail, 'waiting'> {
  const state = new Map<string, State>()
  const next = new Map<string, string>()
  for (const s of r.steps) {
    state.set(s.id, s.status)
    if (typeof s.meta.next === 'string') next.set(s.id, s.meta.next)
  }
  if (r.status === 'done') state.set(END, 'done')
  const order = r.outline.map((s) => s.id)
  const took = (id: string) => id === START || ['done', 'running', 'waiting', 'failed'].includes(state.get(id) ?? '')
  return {
    state,
    went: (from, to) => {
      if (!took(from) || !(to === END ? r.status === 'done' : took(to))) return false
      const chosen = next.get(from)
      if (chosen) return chosen === to || (chosen === '(next)' && (order[order.indexOf(from) + 1] ?? END) === to)
      return true
    },
  }
}

function RunBody({ app, title, r, reload, views, back }: { app: ConsoleApplication; title?: string; r: WorkflowRunDetail; reload: () => Promise<void>; views: preact.ComponentChildren; back: () => void }) {
  const api = forApp(app.id)
  const c = useConsole()
  const [picked, setPicked] = useState<string | null>(null)
  const [deciding, setDeciding] = useState(false)
  const act = async (what: 'retry' | 'cancel') => {
    if (what === 'cancel' && !confirm(t('wf.confirmCancel'))) return
    try {
      await (what === 'retry' ? api.admin.workflows.retry(r.id) : api.admin.workflows.cancel(r.id))
      toast(what === 'retry' ? t('wf.retried') : t('wf.cancelled'), r.workflow)
      await reload()
    } catch (err) {
      toast(t('wf.actionFailed'), describe(err), null)
    }
  }
  const decide = async (a: WorkflowApproval, decision: 'approve' | 'reject', el: Element) => {
    setDeciding(true)
    try {
      await api.admin.workflows.decide(a.id, { decision })
      if (decision === 'approve') sparkle(el)
      toast(t(decision === 'approve' ? 'ap.approved' : 'ap.rejected'), a.question)
      await Promise.all([reload(), c.reloadApps()])
    } catch (err) {
      toast(t('ap.notDecided'), describe(err), null)
    } finally {
      setDeciding(false)
    }
  }
  const can = app.role !== 'viewer'
  const trail: Trail = useMemo(() => trailOf(r), [r])
  if (can)
    trail.waiting = (id) => {
      const a = r.approvals.find((x) => x.step === id && x.status === 'pending')
      return a ? (
        <>
          <Btn sm kind="pri" disabled={deciding} onClick={(e) => void decide(a, 'approve', e.currentTarget)}>
            {t('ap.approve')}
          </Btn>
          <Btn sm disabled={deciding} onClick={(e) => void decide(a, 'reject', e.currentTarget)}>
            {t('ap.reject')}
          </Btn>
        </>
      ) : null
    }
  const steps = flat(r.outline)
  // The step that says most about the run: the one that waits, runs or failed, else the last one done.
  const now = r.steps.find((s) => ['failed', 'waiting', 'running'].includes(s.status)) ?? [...r.steps].reverse().find((s) => s.status === 'done')
  const id = picked ?? now?.id ?? START
  const outline = steps.find((s) => s.id === id)
  const state = r.steps.find((s) => s.id === id)
  const pending = r.approvals.find((a) => a.step === id && a.status === 'pending')
  return (
    <>
      <TopInfo>{views}</TopInfo>
      <TopActions>
        {canRetry(r.status, r.reason) && can ? (
          <Btn sm kind="pri" onClick={() => void act('retry')}>
            {t('wf.retry')}
          </Btn>
        ) : null}
        {canCancel(r.status) && can ? (
          <Btn sm kind="ghost danger" onClick={() => void act('cancel')}>
            {t('wf.cancel')}
          </Btn>
        ) : null}
        <Btn sm href={appHref(app.slug, 'traces', r.traceId)}>
          {t('wf.trace')}
        </Btn>
      </TopActions>
      <Pane kind="main" label={t('wf.run')} cls="wf-main">
        <div class="wf-top">
          <Back onClick={back} label={t('td.back')} />
          <h2>
            <a href={workflowHref(app.slug, r.workflow)}>{title ?? r.workflow}</a>
          </h2>
          <p>{t('wf.runOf', { when: r.startedAt ? dateTime(r.startedAt) : '', how: triggerLabel(r.trigger) })}</p>
        </div>
        <div class="wf-bar">
          <Tag tone={RUN_TONE[r.status]} dot>
            {runStatus(r.status)}
          </Tag>
          {r.durationMs != null ? <span class="hint" style="margin:0">{ms(r.durationMs)}</span> : null}
          <span class="sp" />
          <Btn sm kind="ghost" href={workflowHref(app.slug, r.workflow)}>
            <Icon name="pencil" />
            {t('wf.editFlow')}
          </Btn>
        </div>
        {r.error ? <p class="runerr">{r.error}</p> : null}
        <div class="wf-canvas">
          <Board steps={r.outline} start={triggerLabel(r.trigger)} selected={id} onSelect={setPicked} trail={trail} />
        </div>
      </Pane>
      <Pane kind="side" label={t('wf.details')} cls="keep">
        {outline ? (
          <Part
            title={outline.title || outline.id}
            aside={
              state ? (
                <Tag tone={state.status === 'done' ? 'ok' : state.status === 'failed' ? 'bad' : state.status === 'waiting' ? 'gold' : state.status === 'running' ? 'vi' : ''} dot>
                  {stepStatus(state.status)}
                </Tag>
              ) : null
            }
          >
            <StepFacts app={app} s={state} kind={outline.kind} />
            {pending ? (
              <p style="margin-top:12px">
                <Btn sm href={appHref(app.slug, 'approvals')}>
                  {t('wf.openApproval')}
                </Btn>
              </p>
            ) : null}
          </Part>
        ) : (
          <Part title={t('wf.input')}>
            <Value v={r.input} />
          </Part>
        )}
        <Part title={t('wf.run')}>
          <dl class="facts">
            {(
              [
                [t('wf.version'), <code key="v">{r.version.slice(0, 7)}</code>],
                [t('wf.usage'), sharePct(r.capPct)],
                [t('wf.reason'), r.reason ?? t('common.none')],
                [t('wf.subject'), r.subjectKey ? <code key="s">{r.subjectKey}</code> : t('common.none')],
                [t('wf.finished'), r.finishedAt ? dateTime(r.finishedAt) : t('wf.notYet')],
              ] as Array<[string, preact.ComponentChildren]>
            ).map(([k, v]) => (
              <div key={k}>
                <dt>{k}</dt>
                <dd>{v}</dd>
              </div>
            ))}
          </dl>
          {r.masked ? <p class="hint">{t('wf.masked')}</p> : null}
          {r.output != null ? (
            <div class="kept">
              <span>{t('wf.output')}</span>
              <Value v={r.output} />
            </div>
          ) : null}
        </Part>
        <Latest app={app} workflow={r.workflow} current={r.id} />
      </Pane>
    </>
  )
}

function StepFacts({ app, s, kind }: { app: ConsoleApplication; s: WorkflowStepState | undefined; kind: string }) {
  if (!s) return <p class="hint">{t('wf.notReached')}</p>
  const took = s.startedAt && s.finishedAt ? new Date(s.finishedAt).getTime() - new Date(s.startedAt).getTime() : null
  const runId = typeof s.meta.runId === 'string' ? s.meta.runId : null
  return (
    <>
      <dl class="facts">
        <div>
          <dt>{t('wf.kindOf')}</dt>
          <dd>{kindLabel(kind)}</dd>
        </div>
        {took !== null ? (
          <div>
            <dt>{t('wf.duration')}</dt>
            <dd>{ms(took)}</dd>
          </div>
        ) : null}
        {typeof s.meta.model === 'string' ? (
          <div>
            <dt>{t('tr.model')}</dt>
            <dd>{modelName(s.meta.model)}</dd>
          </div>
        ) : null}
        {s.attempt > 1 && RETRIED.has(s.kind) ? (
          <div>
            <dt>{t('wf.attempts')}</dt>
            <dd>{s.attempt}</dd>
          </div>
        ) : null}
        {s.dueAt && s.status !== 'done' ? (
          <div>
            <dt>{t('wf.due')}</dt>
            <dd>{dateTime(s.dueAt)}</dd>
          </div>
        ) : null}
      </dl>
      {s.error ? <p class="hint bad">{s.error}</p> : null}
      {s.input != null ? (
        <div class="kept">
          <span>{t('wf.input')}</span>
          <Value v={s.input} />
        </div>
      ) : null}
      {s.output != null ? (
        <div class="kept">
          <span>{t('wf.output')}</span>
          <Value v={s.output} />
        </div>
      ) : null}
      {runId ? (
        <p style="margin-top:10px;font-size:13.5px">
          <a class="lnk" href={appHref(app.slug, 'traces', runId)}>
            {t('wf.agentTrace')}
            <Icon name="chev" />
          </a>
        </p>
      ) : null}
    </>
  )
}

function Value({ v }: { v: unknown }) {
  if (v === null || v === undefined) return <p class="hint">{t('wf.hidden')}</p>
  return <pre class="raw">{typeof v === 'string' ? v : JSON.stringify(v, null, 2)}</pre>
}
