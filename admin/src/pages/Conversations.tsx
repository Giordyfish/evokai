/**
 * Conversations: the review of what people asked and what the agents answered (only for conversations kept in Evokai).
 * The list stays at the left; the conversation is read in the middle and each of its turns can be replayed step by
 * step; the step, and the reviewers' notes and labels, are at the right (a note is kept, and written to the audit log
 * by label and length, never by text). On the assistant's system application each person reads only their own
 * conversations; an owner opens another person's only by an inspection with a written reason, which the author is shown.
 */
import type { ComponentChildren } from 'preact'
import { useEffect, useMemo, useRef, useState } from 'preact/hooks'

import type { AdminConversation, AdminConversationDetail, AdminConversationQuery, Citation, ConsoleApplication, Environment, EvokaiEvent, ReviewNote, SourceCheckView, StoredMessage, TraceDetail, TraceSummary } from '@client/core/types'
import { Markdown } from '@ui/markdown'
import { AnswerComponent } from '../component'
import { Sources } from '../cite'
import { shownParts } from '../shown'
import { adminJson, describe, EvokaiError, forApp } from '../api'
import { ago, dateTime, ms } from '../format'
import { Empty, Motes, toast } from '../magic'
import { Orb } from '../orb'
import { Back, Pane, Panes, Part, Row, TopActions, useKeys } from '../panes'
import { Pick } from '../pop'
import { replayKeys, seenAt, type Seen, StepPanel, stepsOf, Timeline, useClock, useStep } from '../replay'
import { SourceCheckPart, SourceCheckTag } from '../sourcecheck'
import { appHref, go, setTitle, useLoad } from '../state'
import { labelText, LABELS } from '../traces'
import { Btn, Field, Icon, Panel, Tag } from '../ui'
import { Loads } from './common'
import { TestTag } from './Environments'
import { Filters, Visual } from './shared'
import { OutcomeTag } from './Traces'
import { num, t, tn } from '../i18n'

const queryOf = (q: URLSearchParams): AdminConversationQuery => ({
  agent: q.get('agent') || undefined,
  subject: q.get('subject') || undefined,
  feedback: (q.get('feedback') || undefined) as AdminConversationQuery['feedback'],
  noted: q.get('noted') === '1' || undefined,
})

/** The address of a conversation (or of the list) with the filters kept, and the turn being read. */
function hrefOf(app: ConsoleApplication, query: AdminConversationQuery, id?: string, turn?: string): string {
  const p = new URLSearchParams()
  for (const [k, v] of Object.entries(query)) if (v) p.set(k, v === true ? '1' : String(v))
  if (turn) p.set('turn', turn)
  return `${appHref(app.slug, 'conversations', id)}${p.size ? `?${p.toString()}` : ''}`
}

export function Conversations({ app, id, q }: { app: ConsoleApplication; id: string | null; q: URLSearchParams }) {
  setTitle(t('tab.conversations'), app.name)
  const api = forApp(app.id)
  const query = queryOf(q)
  const [more, setMore] = useState<AdminConversation[]>([])
  const [next, setNext] = useState<string | null>(null)
  const set = (patch: Partial<AdminConversationQuery>) => go(hrefOf(app, { ...query, ...patch }))
  const agents = useLoad(async () => (await api.admin.agents.list()).map((a) => a.name), [app.id])
  const load = useLoad(async () => {
    const page = await api.admin.conversations.list({ ...query, limit: 50 })
    setMore([])
    setNext(page.next ?? null)
    return page
  }, [app.id, JSON.stringify(query)])
  const loadMore = async () => {
    if (!next) return
    try {
      const page = await api.admin.conversations.list({ ...query, before: next, limit: 50 })
      setMore([...more, ...page.items])
      setNext(page.next ?? null)
    } catch (err) {
      toast(t('cv.notLoaded'), describe(err), null)
    }
  }
  const items = [...(load.data?.items ?? []), ...more]
  // Another person's conversation with the assistant is never opened by itself.
  const now = id ?? items.find((c) => c.title !== null)?.id ?? null
  const move = (n: number) => {
    const to = items[items.findIndex((c) => c.id === now) + n]
    if (to) go(hrefOf(app, query, to.id))
  }
  useKeys({ j: () => move(1), k: () => move(-1) })
  const active = [query.subject, query.noted, query.environment].filter(Boolean).length
  if (load.data?.storage === 'external')
    return (
      <Panes cls="solo">
        <Pane kind="main" label={t('tab.conversations')}>
          <Empty k="ember">
            <b>{t('cv.external')}</b>
            <br />
            {t('cv.externalText')}
          </Empty>
        </Pane>
      </Panes>
    )
  return (
    <Panes open={!!id}>
      <Pane
        kind="list"
        label={t('tab.conversations')}
        head={
          <div class="fbar">
            <Pick
              label={t('tr.agent')}
              value={query.agent ?? ''}
              options={[{ value: '', label: t('cv.allAgents') }, ...(agents.data ?? []).map((a) => ({ value: a, label: a, lead: <Orb name={a} size={18} /> }))]}
              onChange={(v) => set({ agent: v || undefined })}
            />
            <Pick
              label={t('tr.feedback')}
              value={query.feedback ?? ''}
              options={[
                { value: '', label: t('cv.allThumbs') },
                { value: 'down', label: t('tr.fb.down') },
                { value: 'up', label: t('tr.fb.up') },
                { value: 'any', label: t('tr.fb.any') },
              ]}
              onChange={(v) => set({ feedback: (v || undefined) as AdminConversationQuery['feedback'] })}
            />
            <Filters active={active} onClear={() => set({ subject: undefined, noted: undefined, environment: undefined })}>
              <Field label={t('cv.subject')}>
                <input class="in mono" value={query.subject ?? ''} placeholder={t('tr.any')} onChange={(e) => set({ subject: e.currentTarget.value.trim() || undefined })} />
              </Field>
              <Field label={t('env.title')}>
                <select class="in" value={query.environment ?? ''} onChange={(e) => set({ environment: (e.currentTarget.value || undefined) as Environment | undefined })}>
                  <option value="">{t('tr.any')}</option>
                  <option value="production">{t('env.production')}</option>
                  <option value="test">{t('env.test')}</option>
                </select>
              </Field>
              <label class="affix">
                <input type="checkbox" checked={!!query.noted} onChange={(e) => set({ noted: e.currentTarget.checked || undefined })} />
                <span>{t('cv.onlyNoted')}</span>
              </label>
            </Filters>
          </div>
        }
      >
        <Loads load={load} what={t('what.conversations')} panel={false}>
          {() => (
            <>
              {items.map((c) => (
                <Row
                  key={c.id}
                  on={c.id === now}
                  href={hrefOf(app, query, c.id)}
                  lead={<Orb name={c.agent} size={28} />}
                  top={c.agent}
                  meta={
                    <>
                      <TestTag of={c.environment} />
                      {c.thumbsDown ? <span class="bad">{Icon({ name: 'thumbdown' })}</span> : null}
                      {c.thumbsUp ? <span class="ok">{Icon({ name: 'thumbup' })}</span> : null}
                      {c.notes ? Icon({ name: 'note' }) : null}
                      <span title={dateTime(c.updatedAt)}>{ago(c.updatedAt)}</span>
                    </>
                  }
                >
                  {c.title ?? t('cv.othersConversation')}
                </Row>
              ))}
              {!items.length ? <p class="lgroup">{t('cv.none')}</p> : null}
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
        <ConversationView key={now} app={app} id={now} focus={id ? q.get('turn') : null} href={(turn) => hrefOf(app, query, now, turn)} back={() => go(hrefOf(app, query))} />
      ) : (
        <Pane kind="main" label={t('cv.one')}>
          {load.data ? (
            <Empty k="ember">
              <b>{t('cv.none')}</b>
            </Empty>
          ) : null}
        </Pane>
      )}
    </Panes>
  )
}

function NoteForm({ app, conversation, turnId, onAdded }: { app: ConsoleApplication; conversation: string; turnId: string | null; onAdded: () => Promise<void> }) {
  const [label, setLabel] = useState('')
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const readOnly = app.role === 'viewer'
  const save = async () => {
    if (!label && !note.trim()) return
    setBusy(true)
    try {
      await forApp(app.id).admin.conversations.addNote(conversation, { turnId, label: label || null, note: note.trim() })
      setLabel('')
      setNote('')
      toast(t('cv.noted'), t('cv.notedSub'), null)
      await onAdded()
    } catch (err) {
      toast(t('cv.notNoted'), describe(err), null)
    } finally {
      setBusy(false)
    }
  }
  return (
    <div class="noteform">
      <Pick label={t('cv.label')} value={label} disabled={readOnly} options={[{ value: '', label: t('cv.noLabel') }, ...LABELS.map((l) => ({ value: l as string, label: labelText(l) }))]} onChange={setLabel} />
      <textarea class="in" rows={2} value={note} disabled={readOnly} maxLength={4000} aria-label={t('cv.note')} placeholder={t('cv.notePh')} onInput={(e) => setNote(e.currentTarget.value)} />
      <div>
        <Btn sm kind="pri" busy={busy ? t('cv.saving') : false} disabled={readOnly || (!label && !note.trim())} onClick={() => void save()}>
          {t('cv.add')}
        </Btn>
      </div>
    </div>
  )
}

/** An owner's inspection of another person's conversation: a written reason first, then a read-only view. */
function InspectForm({ app, id, onDone }: { app: ConsoleApplication; id: string; onDone: (c: AdminConversationDetail) => void }) {
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const ok = reason.trim().length >= 20
  const inspect = async () => {
    setBusy(true)
    try {
      onDone(await adminJson<AdminConversationDetail>(app.id, 'POST', `/v1/admin/assistant/conversations/${encodeURIComponent(id)}/inspect`, { reason: reason.trim() }))
    } catch (err) {
      toast(t('cv.notInspected'), describe(err), null)
    } finally {
      setBusy(false)
    }
  }
  return (
    <Pane kind="main" label={t('cv.inspectTitle')}>
      <div class="sheet">
        <h2 style="margin-top:0">{t('cv.inspectTitle')}</h2>
        <p class="lead">{t('cv.inspectSub')}</p>
        <div style="margin-top:18px">
          <Panel cls="disclaimer">
            <p class="hint">{t('cv.inspectText')}</p>
            <Field label={t('cv.inspectReason')}>
              <textarea class="in" rows={3} maxLength={500} value={reason} placeholder={t('cv.inspectReasonPh')} onInput={(e) => setReason(e.currentTarget.value)} />
            </Field>
            <Btn kind="pri" disabled={!ok} busy={busy ? t('cv.inspecting') : false} onClick={() => void inspect()}>
              {t('cv.inspect')}
            </Btn>
          </Panel>
        </div>
      </div>
    </Pane>
  )
}

interface Turn {
  id: string
  question: StoredMessage | null
  answers: StoredMessage[]
  trace: TraceSummary | undefined
}

/** The messages by turn: what the person wrote, then everything the agent showed in answer. */
function turnsOf(c: AdminConversationDetail): Turn[] {
  const traces = new Map((c.traces ?? []).map((x) => [x.id, x]))
  const out: Turn[] = []
  for (const m of c.messages) {
    const last = out[out.length - 1]
    const same = last && (m.turnId ? last.id === m.turnId : m.role === 'assistant')
    // Between an agent's tools the service keeps the results as an empty message of the person: nothing was written.
    if (m.role === 'user' && !m.text && !m.attachments?.length) continue
    if (same && m.role === 'assistant') last.answers.push(m)
    else out.push({ id: m.turnId ?? m.id, question: m.role === 'user' ? m : null, answers: m.role === 'user' ? [] : [m], trace: m.turnId ? traces.get(m.turnId) : undefined })
  }
  return out
}

function ConversationView({ app, id, focus, href, back }: { app: ConsoleApplication; id: string; focus: string | null; href: (turn?: string) => string; back: () => void }) {
  const api = forApp(app.id)
  const [inspected, setInspected] = useState<AdminConversationDetail | null>(null)
  const load = useLoad(async (): Promise<AdminConversationDetail | null> => {
    try {
      return await api.admin.conversations.get(id)
    } catch (err) {
      // Another person's conversation with the assistant: an owner opens it only by an inspection.
      if (err instanceof EvokaiError && err.code === 'inspection_required') return null
      throw err
    }
  }, [app.id, id])
  const c = load.data ?? inspected
  if (c) return <Reading key={c.id} app={app} c={c} inspected={!!inspected} focus={focus} href={href} back={back} reload={load.reload} />
  if (load.data === null) return <InspectForm app={app} id={id} onDone={setInspected} />
  return (
    <Pane kind="main" label={t('cv.one')}>
      <Loads load={load} what={t('what.conversation')} panel={false}>
        {() => null}
      </Loads>
    </Pane>
  )
}

function Reading({ app, c, inspected, focus, href, back, reload }: { app: ConsoleApplication; c: AdminConversationDetail; inspected: boolean; focus: string | null; href: (turn?: string) => string; back: () => void; reload: () => Promise<void> }) {
  const turns = useMemo(() => turnsOf(c), [c])
  const notes = c.notes ?? []
  const checks = useMemo(() => new Map((c.sourceChecks ?? []).map((x) => [x.turnId, x])), [c])
  const traced = turns.filter((x) => x.trace)
  const [turnId, setTurnId] = useState(focus ?? traced[traced.length - 1]?.id ?? '')
  useEffect(() => {
    if (focus) setTurnId(focus)
  }, [focus])
  const at = turns.findIndex((x) => x.id === turnId)
  const turn = turns[at] ?? null
  const spans = useLoad(async (): Promise<TraceDetail | null> => (turn?.trace && !inspected ? forApp(app.id).admin.traces.get(turn.trace.id) : null), [app.id, turn?.id, inspected])
  const trace = spans.data && spans.data.id === turn?.trace?.id ? spans.data : null
  const steps = useMemo(() => stepsOf(trace), [trace])
  const end = trace ? Math.max(1, trace.durationMs, ...steps.map((s) => s.span.start + s.span.ms)) : 1
  const follow = useRef(false)
  const clock = useClock(end, turnId, () => {
    // The replay goes on with the next turn.
    const next = turns.slice(at + 1).find((x) => x.trace)
    if (next) setTurnId(next.id)
    return !!next
  })
  const { step, pick } = useStep(steps, clock, turnId)
  useKeys(trace ? replayKeys(clock) : {})
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (clock.playing) follow.current = true
    if (follow.current) box.current?.querySelector('.turn.on')?.scrollIntoView({ block: 'end', behavior: clock.playing ? 'auto' : 'smooth' })
    if (!clock.playing) follow.current = false
  }, [clock.playing, step?.id, turnId])
  const remove = async (noteId: string) => {
    try {
      await forApp(app.id).admin.conversations.deleteNote(c.id, noteId)
      await reload()
    } catch (err) {
      toast(t('cv.notDeleted'), describe(err), null)
    }
  }
  const tryAgain = turn?.question ? `#/playground?${new URLSearchParams({ app: app.slug, agent: c.agent, say: turn.question.text }).toString()}` : null
  return (
    <>
      <Pane
        kind="main"
        label={c.title}
        cls="replay"
        foot={trace && steps.length ? <Timeline clock={clock} spans={steps} selected={step?.id ?? null} onSelect={pick} before={traced.length > 1 ? <span class="of">{t('cv.turnOf', { n: traced.findIndex((x) => x.id === turnId) + 1, total: traced.length })}</span> : null} /> : null}
      >
        <div class="sheet talk" ref={box}>
          <Back onClick={back} label={t('td.back')} />
          <div class="sheet-h">
            <Orb name={c.agent} size={36} />
            <span>
              <b>{c.agent}</b>
              {t('cv.with', { version: c.agentVersion.slice(0, 7), subject: c.subject })}
            </span>
            <span class="x"><TestTag of={c.environment} /> {inspected ? <Tag tone="warn">{t('cv.inspectedTag')}</Tag> : null}</span>
          </div>
          {turns.map((x, i) => {
            const on = x.id === turnId
            // While a turn is replayed the ones after it have not happened yet.
            if (!clock.over && i > at && at >= 0) return null
            return (
              <TurnBlock
                key={x.id}
                app={app}
                agent={c.agent}
                turn={x}
                on={on}
                live={on && !clock.over ? { now: clock.now, trace } : null}
                notes={notes.filter((n) => n.turnId === x.id)}
                check={checks.get(x.id)}
                pick={() => {
                  if (!x.trace || on) return
                  history.replaceState(null, '', href(x.id))
                  setTurnId(x.id)
                }}
                onTool={(k) => {
                  const s = steps.filter((y) => y.span.kind === 'tool')[k]
                  if (s) pick(s.span.id)
                }}
              />
            )
          })}
        </div>
      </Pane>
      {inspected ? null : (
        <Pane kind="side" label={t('cv.review')}>
          <TopActions>
            {tryAgain ? (
              <Btn sm href={tryAgain}>
                <Icon name="redo" />
                {t('cv.tryAgain')}
              </Btn>
            ) : null}
          </TopActions>
          {turn?.trace ? <TurnFacts app={app} x={turn.trace} /> : null}
          {step ? <StepPanel span={step} /> : null}
          <SourceCheckPart x={checks.get(turnId)} />
          <Part title={t('cv.notes')} aside={notes.length ? num(notes.length) : null}>
            <Notes notes={notes} can={app.role !== 'viewer'} remove={remove} />
            <NoteForm app={app} conversation={c.id} turnId={turn?.trace ? turn.id : null} onAdded={reload} />
            <p class="hint">{t(turn?.trace ? 'cv.onTurn' : 'cv.reviewHint')}</p>
          </Part>
        </Pane>
      )}
    </>
  )
}

function TurnFacts({ app, x }: { app: ConsoleApplication; x: TraceSummary }) {
  return (
    <Part
      title={t('tr.kind.turn')}
      aside={
        <a class="lnk" href={appHref(app.slug, 'traces', x.id)} title={t('cv.openTrace')}>
          {t('tr.trace')}
          <Icon name="chev" />
        </a>
      }
    >
      <dl class="facts">
        <div>
          <dt>{t('tr.outcome')}</dt>
          <dd>
            <OutcomeTag x={x} />
          </dd>
        </div>
        <div>
          <dt>{t('tr.duration')}</dt>
          <dd>{ms(x.durationMs)}</dd>
        </div>
        <div>
          <dt>{t('tr.firstToken')}</dt>
          <dd>{ms(x.firstTokenMs)}</dd>
        </div>
        {x.guardEvents ? (
          <div>
            <dt>{t('rp.guard')}</dt>
            <dd>
              <Tag tone="gold">{tn('tr.nGuard', x.guardEvents)}</Tag>
            </dd>
          </div>
        ) : null}
      </dl>
    </Part>
  )
}

function Notes({ notes, can, remove }: { notes: ReviewNote[]; can: boolean; remove: (id: string) => Promise<void> }) {
  if (!notes.length) return null
  return (
    <ul class="notes">
      {notes.map((n) => (
        <li key={n.id}>
          <p>
            {n.label ? <Tag tone="vi">{labelText(n.label)}</Tag> : null} {n.note}
          </p>
          <small>
            {n.author}, {ago(n.createdAt)}
            {n.turnId ? `, ${t('cv.onATurn')}` : ''}
            {can ? (
              <button type="button" class="lnk" onClick={() => void remove(n.id)}>
                {t('cv.delete')}
              </button>
            ) : null}
          </small>
        </li>
      ))}
    </ul>
  )
}

/** A question and its answer. While it is replayed (`live`) it shows what the person saw at that moment. */
function TurnBlock({ agent, turn, on, live, notes, check, pick, onTool }: { app: ConsoleApplication; agent: string; turn: Turn; on: boolean; live: { now: number; trace: TraceDetail | null } | null; notes: ReviewNote[]; check: SourceCheckView | undefined; pick: () => void; onTool: (k: number) => void }) {
  const parts = turn.answers.flatMap((m) => shownParts(m))
  const seen = live
    ? seenAt(
        parts.map((e) => ({ kind: e.type === 'text' ? 'text' : e.type === 'tool' ? 'tool' : 'other', length: e.type === 'text' ? e.delta.length : 0 })),
        live.trace?.spans ?? [],
        live.now,
        false,
      )
    : null
  const feedback = turn.answers.find((m) => m.feedback != null)?.feedback
  return (
    <div class={`turn ${on ? 'on' : ''}`} onClick={pick}>
      {turn.question ? (
        <p class="said">
          {turn.question.text}
          {turn.question.attachments?.map((a) => (
            <small key={a.id}>{a.name}</small>
          ))}
        </p>
      ) : null}
      {turn.answers.length ? (
        <div class="reply">
          <Orb name={agent} size={28} state={live ? 'working' : 'idle'} />
          <div>
            <Parts parts={parts} seen={seen} onTool={on ? onTool : undefined} />
            {turn.answers.some((m) => m.interrupted) ? <small class="s">{t('cv.interrupted')}</small> : null}
            {!live && (feedback != null || notes.length || check) ? (
              <p class="marks">
                {feedback != null ? (
                  <span class={feedback > 0 ? 'ok' : 'bad'}>
                    <Icon name={feedback > 0 ? 'thumbup' : 'thumbdown'} />
                    {t(feedback > 0 ? 'tr.fb.up' : 'tr.fb.down')}
                  </span>
                ) : null}
                {check ? <SourceCheckTag x={check} /> : null}
                {notes.map((n) => (
                  <Tag key={n.id} tone="vi" title={n.note || undefined}>
                    {n.label ? labelText(n.label) : t('cv.noteTag')}
                  </Tag>
                ))}
              </p>
            ) : null}
          </div>
        </div>
      ) : null}
    </div>
  )
}

/**
 * What the person was shown, in the order it was shown: the text, the tools that ran, charts, questions, confirmations
 * and errors, then the sources it cited. `seen` cuts it at a moment of the replay.
 */
function Parts({ parts, seen, onTool }: { parts: EvokaiEvent[]; seen: Seen | null; onTool?: (k: number) => void }) {
  const cites: Citation[] = parts.filter((e) => e.type === 'citation').map((e) => e as unknown as Citation)
  const byIndex = new Map(cites.map((c) => [c.index, c]))
  let texts = 0
  let tools = 0
  // Nothing after the first thing not shown yet.
  let cut = false
  const out: ComponentChildren[] = []
  parts.forEach((e, i) => {
    if (cut) return
    switch (e.type) {
      case 'text': {
        const n = seen ? (seen.chars[texts] ?? 0) : e.delta.length
        texts++
        if (n < e.delta.length) cut = true
        if (n) out.push(<Markdown key={i} text={e.delta.slice(0, n)} cites={byIndex} />)
        break
      }
      case 'tool': {
        const k = tools++
        const st = seen ? (seen.tools[k] ?? null) : 'end'
        if (!st) {
          cut = true
          break
        }
        const failed = e.status === 'error' && st === 'end'
        out.push(
          <button key={i} type="button" class={`chip ${failed ? 'bad' : ''}`} title={t(`cv.tool.${e.status}`, { name: e.name })} disabled={!onTool} onClick={() => onTool?.(k)}>
            {st === 'run' ? <Motes /> : <Icon name={failed ? 'x' : e.status === 'done' ? 'check' : 'pause'} />}
            {e.name}
            {e.args ? <code>{JSON.stringify(e.args)}</code> : null}
          </button>,
        )
        break
      }
      case 'reasoning':
        out.push(
          <details key={i} class="pgreason">
            <summary>{t('cv.reasoning')}</summary>
            <div>{e.delta}</div>
          </details>,
        )
        break
      case 'client_tool': {
        const status = e.status ?? (e.wait ? 'start' : 'done')
        out.push(
          <span key={i} class={`chip ${status === 'error' ? 'bad' : ''}`} title={t(`cv.clientTool.${status}`, { name: e.name })}>
            <Icon name={status === 'error' ? 'x' : status === 'done' ? 'check' : 'pause'} />
            {e.name}
          </span>,
        )
        break
      }
      case 'chart':
        out.push(<Visual key={i} v={{ chart: e.chart }} />)
        break
      case 'diagram':
        out.push(<Visual key={i} v={{ diagram: e.diagram }} />)
        break
      case 'component':
        out.push(<AnswerComponent key={i} part={e} />)
        break
      case 'ask':
        out.push(<Aside key={i}>{t('cv.asked', { question: `${e.question} (${(e.options ?? []).join(', ')})` })}</Aside>)
        break
      case 'confirm':
        out.push(<Aside key={i}>{t('cv.confirmAsked', { items: (e.items ?? []).join('; ') })}</Aside>)
        break
      case 'approval':
        out.push(<Aside key={i}>{t('cv.approval', { item: e.item, state: t(`ap.c.${e.status}`) })}</Aside>)
        break
      case 'confirmed':
        out.push(<Aside key={i}>{e.approve ? t('cv.confirmed') : t('cv.refused')}</Aside>)
        break
      case 'navigate':
        out.push(<Aside key={i}>{t('pg.navigate', { path: e.path })}</Aside>)
        break
      case 'connect':
        out.push(<Aside key={i}>{t('cv.connectAsked', { title: e.title || e.provider })}</Aside>)
        break
      case 'handoff':
        out.push(<Aside key={i}>{t('cv.handedOff', { title: e.title || e.to })}</Aside>)
        break
      case 'error':
        out.push(
          <Aside key={i} bad>
            {e.message}
          </Aside>,
        )
        break
    }
  })
  if (seen && cut) out.push(<Motes key="wait" />)
  if (!out.length) return seen ? <Motes /> : <span class="s">{t('cv.noText')}</span>
  return (
    <>
      {out}
      {seen ? null : <Sources cites={cites} all />}
    </>
  )
}

const Aside = ({ children, bad }: { children: ComponentChildren; bad?: boolean }) => <p class={`aside ${bad ? 'bad' : ''}`}>{children}</p>
