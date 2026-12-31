/**
 * A conversation with an agent from the console, used by the playground and by the agent studio: a real session token
 * minted with the console login, real turns (priced and recorded under the test subject), every event of the turn kept.
 */
import type { ComponentChildren } from 'preact'
import { useEffect, useRef, useState } from 'preact/hooks'

import type { AgentDef, CallApproval, Chart, Citation, ConfirmField, ConsoleApplication, Diagram, Environment, HistoryMessage, ModuleChoice, SessionToken } from '@client/core/types'
import { readSse } from '@client/browser/sse'
import { Markdown } from '@ui/markdown'
import { baseUrl, describe, forApp } from './api'
import type { PlaygroundReply } from './assistant/drive'
import { Sources } from './cite'
import { AnswerComponent, type ShownComponent, shownOf } from './component'
import { ms } from './format'
import { Motes, sparkle, toast } from './magic'
import { Orb } from './orb'
import { Btn, Icon, Seg } from './ui'
import { Visual } from './pages/shared'
import { num, t } from './i18n'

export type Item =
  | { kind: 'user'; text: string }
  | { kind: 'think' }
  | { kind: 'ai'; text: string; visuals: Array<{ chart?: Chart; diagram?: Diagram; component?: ShownComponent }>; interrupted?: boolean; cites?: Citation[] }
  | { kind: 'reasoning'; text: string }
  | {
      kind: 'tool'
      name: string
      status: 'start' | 'done' | 'error' | 'waiting' | 'args' | 'skipped'
      ms?: number
      t0: number
      /** The call, when the agent shows its tools' arguments (show_tool_args). */
      id?: string
      args?: Record<string, unknown>
    }
  | {
      kind: 'confirm'
      actionId: string
      items: string[]
      /** The fields each item shortens, in full. */
      details?: ConfirmField[][]
      state: 'open' | 'approved' | 'rejected'
    }
  /** A call that waits for a manager, or how it ended. */
  | { kind: 'approval'; approval: CallApproval }
  | { kind: 'ask'; question: string; options: string[]; answered?: boolean }
  | { kind: 'note'; text: string; tone?: 'bad' | 'mu' }

export interface Ev {
  seq: number
  type: string
  t: number
  end?: number
  label: string
  raw: Record<string, unknown>
}

/** Event types by kind: a colour of the semantic scheme and a shape, so the kind reads without colour too. */
const KIND: Record<string, 'meta' | 'tool' | 'text' | 'chart' | 'confirm' | 'usage' | 'bad'> = {
  tool: 'tool',
  text: 'text',
  reasoning: 'text',
  say: 'text',
  chart: 'chart',
  diagram: 'chart',
  component: 'chart',
  navigate: 'chart',
  citation: 'chart',
  confirm: 'confirm',
  approval: 'confirm',
  ask: 'confirm',
  usage: 'usage',
  error: 'bad',
}
const COL = { meta: 'var(--e-meta)', tool: 'var(--e-tool)', text: 'var(--e-text)', chart: 'var(--e-chart)', confirm: 'var(--e-confirm)', usage: 'var(--e-usage)', bad: 'var(--s-bad)' }
const GL = { meta: '○', tool: '◆', text: '●', chart: '▮', confirm: '▲', usage: '■', bad: '⊘' }

/** A call's arguments on one line, cut short (show_tool_args). */
function argsLine(args: Record<string, unknown>): string {
  const text = Object.entries(args)
    .map(([k, v]) => `${k}: ${typeof v === 'string' ? v : JSON.stringify(v)}`)
    .join(', ')
  return text.length > 200 ? `${text.slice(0, 199)}…` : text
}

/** What the caps have left to say: the share of the day's and of the month's, when there is a cap. */
function capText(e: Record<string, unknown>): string {
  const parts = [
    typeof e.dayPct === 'number' ? t('pg.capDay', { n: num(e.dayPct) }) : '',
    typeof e.monthPct === 'number' ? t('pg.capMonth', { n: num(e.monthPct) }) : '',
  ].filter(Boolean)
  return parts.length ? t('pg.capUsed', { parts: parts.join(', ') }) : t('pg.noCap')
}

function label(e: Record<string, unknown>): string {
  switch (e.type) {
    case 'conversation':
      return String(e.id ?? '').slice(0, 8)
    case 'tool':
      return `${e.status} ${e.name}`
    case 'text':
    case 'reasoning':
      return JSON.stringify(e.delta).slice(0, 60)
    case 'say':
      return `${e.filler ? t('pg.ev.filler') : ''}${String(e.text).slice(0, 60)}`
    case 'chart':
      return `${(e.chart as Chart).type}, ${(e.chart as { title?: string }).title ?? ''}`
    case 'diagram':
      return `${(e.diagram as Diagram).kind}, ${(e.diagram as { title?: string }).title ?? ''}`
    case 'component':
      return String(e.component)
    case 'confirm':
      return `${String(e.actionId).slice(0, 10)}: ${(e.items as string[]).join('; ')}`
    case 'approval':
      return `${e.status}: ${String(e.item)}`
    case 'ask':
      return String(e.question)
    case 'navigate':
      return String(e.path)
    case 'citation':
      return `[${e.index}] ${String(e.title)}`
    case 'usage':
      return capText(e)
    case 'error':
      return `${e.code}: ${e.message}`
    case 'done':
      return t('pg.ev.reason', { reason: String(e.reason) })
    default:
      return ''
  }
}

export interface TalkOptions {
  app: ConsoleApplication
  agent: AgentDef | undefined
  subject: string
  tags: string
  mode: 'text' | 'voice'
  choices: Record<string, ModuleChoice>
  /** `''`: the application's. */
  locale: string
  environment: Environment
  onEnd: () => void
}

export type Talk = ReturnType<typeof useTalk>

/** The conversation: what was said, the events of the last turn, and what can be done. */
export function useTalk({ app, agent, subject, tags, mode, choices, locale, environment, onEnd }: TalkOptions) {
  const api = forApp(app.id)
  const [items, setItems] = useState<Item[]>([])
  const [events, setEvents] = useState<Ev[]>([])
  const [busy, setBusy] = useState(false)
  const [usage, setUsage] = useState<string | null>(null)
  const token = useRef<SessionToken | null>(null)
  const history = useRef<HistoryMessage[]>([])
  const abort = useRef<AbortController | null>(null)
  /** What the turn in flight has said so far, for the assistant when its time runs out. */
  const live = useRef<PlaygroundReply | null>(null)
  /** The modules or the locale changed: the next message takes a new token. */
  const changed = useRef(false)
  useEffect(() => {
    changed.current = true
  }, [JSON.stringify(choices), locale])
  useEffect(() => () => abort.current?.abort(), [])
  // The decision is taken elsewhere: while a call waits for it, its state is asked now and then.
  const waits = items.some((x) => x.kind === 'approval' && (x.approval.status === 'pending' || x.approval.status === 'running'))
  useEffect(() => {
    if (!waits || busy) return
    const h = setInterval(() => {
      if (document.visibilityState !== 'hidden') void refresh().catch(() => {})
    }, 10_000)
    return () => clearInterval(h)
  }, [waits, busy])

  const reset = () => {
    abort.current?.abort()
    token.current = null
    history.current = []
    setItems([])
    setEvents([])
    setUsage(null)
  }
  useEffect(reset, [agent?.name, subject, environment])

  const ensureToken = async (): Promise<SessionToken> => {
    const prev = token.current
    if (prev && !changed.current && prev.expiresAt * 1000 - Date.now() > 20_000) return prev
    const next = await api.mintSessionToken({
      subject: subject.trim() || 'playground:console',
      agent: agent!.name,
      tags: tags.split(/[\s,]+/).filter(Boolean),
      ...(prev ? { conversationId: prev.conversationId } : {}),
      ...(environment === 'test' ? { environment } : {}),
      ...(Object.keys(choices).length ? { modules: choices } : {}),
      // Always sent: "" (the application's locale) clears what this conversation chose before.
      locale,
    })
    changed.current = false
    token.current = next
    return next
  }

  const refresh = async (): Promise<void> => {
    const tok = await ensureToken()
    const res = await fetch(`${baseUrl}/v1/session/approvals`, { headers: { Authorization: `Bearer ${tok.token}` } })
    if (!res.ok || token.current?.conversationId !== tok.conversationId) return
    const now = new Map(((await res.json()) as { items: CallApproval[] }).items.map((x) => [x.approvalId, x]))
    setItems((l) => l.map((x) => (x.kind === 'approval' && now.has(x.approval.approvalId) ? { ...x, approval: now.get(x.approval.approvalId)! } : x)))
  }

  const run = async (body: Record<string, unknown>, shown: Item | null): Promise<PlaygroundReply | null> => {
    if (!agent || busy) return null
    setBusy(true)
    const reply: PlaygroundReply = { application: app.slug, agent: agent.name, answer: '', tools: [] }
    live.current = reply
    const t0 = performance.now()
    setEvents([])
    let list: Item[] = [...items.filter((x) => x.kind !== 'think'), ...(shown ? [shown] : []), { kind: 'think' }]
    setItems(list)
    const push = (f: (l: Item[]) => Item[]) => {
      list = f(list)
      setItems(list)
    }
    const evs: Ev[] = []
    const openTools = new Map<string, number>()
    let cites: Citation[] = []
    try {
      const tok = await ensureToken()
      const ctl = new AbortController()
      abort.current = ctl
      const res = await fetch(`${baseUrl}/v1/session/chat`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${tok.token}`, 'Content-Type': 'application/json', Accept: 'text/event-stream' },
        body: JSON.stringify({ mode, ...body, ...(tok.storageMode === 'external' ? { history: history.current } : {}) }),
        signal: ctl.signal,
      })
      if (!res.ok) {
        const err = await res.json().catch(() => ({}))
        throw new Error(err.message ?? `HTTP ${res.status}`)
      }
      for await (const m of readSse(res.body!, ctl.signal)) {
        let e: Record<string, unknown>
        try {
          e = JSON.parse(m.data)
        } catch {
          continue
        }
        const at = Math.round(performance.now() - t0)
        const ev: Ev = { seq: Number(e.seq ?? evs.length + 1), type: String(e.type), t: at, label: label(e), raw: e }
        if (e.type === 'tool' && e.status === 'start') openTools.set(String(e.name), evs.length)
        if (e.type === 'tool' && (e.status === 'done' || e.status === 'error')) {
          const i = openTools.get(String(e.name))
          if (i != null) evs[i]!.end = at
        }
        evs.push(ev)
        setEvents([...evs])
        const unthink = (l: Item[]) => l.filter((x) => x.kind !== 'think')
        switch (e.type) {
          case 'text': {
            reply.answer += String(e.delta)
            push((l) => {
              const last = l[l.length - 1]
              if (last?.kind === 'ai') return [...l.slice(0, -1), { ...last, text: last.text + String(e.delta), cites }]
              return [...unthink(l), { kind: 'ai', text: String(e.delta), visuals: [], cites }]
            })
            break
          }
          case 'citation':
            cites = [...cites.filter((x) => x.index !== Number(e.index)), e as unknown as Citation]
            break
          case 'chart':
          case 'diagram':
          case 'component': {
            const v = e.type === 'chart' ? { chart: e.chart as Chart } : e.type === 'diagram' ? { diagram: e.diagram as Diagram } : { component: shownOf(e) }
            push((l) => {
              const last = l[l.length - 1]
              if (last?.kind === 'ai') return [...l.slice(0, -1), { ...last, visuals: [...last.visuals, v] }]
              return [...unthink(l), { kind: 'ai', text: '', visuals: [v] }]
            })
            break
          }
          case 'reasoning':
            push((l) => {
              const last = l[l.length - 1]
              if (last?.kind === 'reasoning') return [...l.slice(0, -1), { ...last, text: last.text + String(e.delta) }]
              return [...unthink(l), { kind: 'reasoning', text: String(e.delta) }, { kind: 'think' }]
            })
            break
          case 'tool': {
            const name = String(e.name)
            const status = e.status as Extract<Item, { kind: 'tool' }>['status']
            if (status === 'start') reply.tools.push(name)
            const id = typeof e.id === 'string' ? e.id : undefined
            const args = e.args && typeof e.args === 'object' ? { args: e.args as Record<string, unknown> } : {}
            if (id && status !== 'start') {
              // A call the agent shows as it is written (show_tool_args): one chip from its arguments to its end.
              push((l) => {
                const at0 = l.findIndex((x) => x.kind === 'tool' && x.id === id)
                if (at0 < 0) return [...unthink(l), { kind: 'tool', name, status, t0: at, id, ...args }, { kind: 'think' }]
                return l.map((x, k) =>
                  k === at0 && x.kind === 'tool' ? { ...x, status, ...args, ...(x.status === 'start' ? { ms: at - x.t0 } : {}) } : x,
                )
              })
            } else if (id && status === 'start') {
              push((l) => {
                const at0 = l.findIndex((x) => x.kind === 'tool' && x.id === id)
                if (at0 < 0) return [...unthink(l), { kind: 'tool', name, status: 'start', t0: at, id }, { kind: 'think' }]
                return l.map((x, k) => (k === at0 && x.kind === 'tool' ? { ...x, status: 'start', t0: at } : x))
              })
            } else if (status === 'start') push((l) => [...unthink(l), { kind: 'tool', name, status: 'start', t0: at }, { kind: 'think' }])
            else
              push((l) =>
                l.map((x) => (x.kind === 'tool' && x.name === name && x.status === 'start' ? { ...x, status: e.status as 'done', ms: at - x.t0 } : x)),
              )
            break
          }
          case 'confirm':
            reply.waiting = 'confirm'
            push((l) => [
              ...unthink(l),
              {
                kind: 'confirm',
                actionId: String(e.actionId),
                items: (e.items as string[]) ?? [],
                details: (e.details as ConfirmField[][] | undefined) ?? [],
                state: 'open',
              },
            ])
            break
          case 'approval': {
            const { type: _t, seq: _s, turnId: _u, ...rest } = e
            const approval = rest as unknown as CallApproval
            push((l) =>
              l.some((x) => x.kind === 'approval' && x.approval.approvalId === approval.approvalId)
                ? l.map((x) => (x.kind === 'approval' && x.approval.approvalId === approval.approvalId ? { ...x, approval } : x))
                : [...unthink(l), { kind: 'approval', approval }, { kind: 'think' }],
            )
            break
          }
          case 'ask':
            reply.waiting = 'ask'
            push((l) => [...unthink(l), { kind: 'ask', question: String(e.question), options: (e.options as string[]) ?? [] }])
            break
          case 'navigate':
            push((l) => [...unthink(l), { kind: 'note', text: t('pg.navigate', { path: String(e.path) }), tone: 'mu' }])
            break
          case 'usage':
            setUsage(capText(e))
            break
          case 'error':
            reply.error = String(e.message)
            push((l) => [...unthink(l), { kind: 'note', text: String(e.message), tone: 'bad' }])
            break
          case 'done':
            if (Array.isArray(e.messages)) history.current = [...history.current, ...(e.messages as HistoryMessage[])]
            break
        }
      }
    } catch (err) {
      if (!(err instanceof DOMException && err.name === 'AbortError')) {
        reply.error = describe(err)
        push((l) => [...l.filter((x) => x.kind !== 'think'), { kind: 'note', text: describe(err), tone: 'bad' }])
      }
    } finally {
      push((l) => l.filter((x) => x.kind !== 'think'))
      setBusy(false)
      abort.current = null
      onEnd()
    }
    return reply
  }

  const decide = (actionId: string, approve: boolean, el: Element) => {
    setItems((l) => l.map((x) => (x.kind === 'confirm' && x.actionId === actionId ? { ...x, state: approve ? 'approved' : 'rejected' } : x)))
    if (approve) {
      sparkle(el)
      toast(t('pg.confirmed'), t('pg.resumes'), null)
    }
    void run({ confirm: { actionId, approve } }, null)
  }
  const say = (text: string) => run({ text }, { kind: 'user', text })
  /** What the person pressed in a component: never read as a spoken answer to a confirmation. */
  const press = (text: string) => void run({ text, pressed: true }, { kind: 'user', text })
  const answer = (at: number, option: string) => {
    setItems((l) => l.map((y, k) => (k === at && y.kind === 'ask' ? { ...y, answered: true } : y)))
    void say(option)
  }

  return { items, events, busy, usage, live, run, say, press, decide, answer, reset }
}

interface Turn {
  said: string | null
  parts: Array<{ x: Item; at: number }>
}

/** What was said, turn by turn. `after` adds to a finished turn (a link, an action). */
export function Thread({ talk, name, after }: { talk: Talk; name: string; after?: (turn: { said: string; tools: string[]; answer: string }) => ComponentChildren }) {
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (talk.items.length) box.current?.lastElementChild?.scrollIntoView({ block: 'end', behavior: 'smooth' })
  }, [talk.items])
  const turns: Turn[] = []
  talk.items.forEach((x, at) => {
    if (x.kind === 'user') turns.push({ said: x.text, parts: [] })
    else {
      if (!turns.length) turns.push({ said: null, parts: [] })
      turns[turns.length - 1]!.parts.push({ x, at })
    }
  })
  return (
    <div class="talk live" ref={box}>
      {turns.map((turn, i) => {
        const now = talk.busy && i === turns.length - 1
        const tools = turn.parts.flatMap(({ x }) => (x.kind === 'tool' ? [x.name] : []))
        const answer = turn.parts.flatMap(({ x }) => (x.kind === 'ai' ? [x.text] : [])).join('\n')
        return (
          <article key={i} class="turn on">
            {turn.said ? <p class="said">{turn.said}</p> : null}
            <div class="reply">
              <Orb name={name} size={30} state={now ? 'working' : 'idle'} />
              <div>
                {turn.parts.map(({ x, at }) => (
                  <Said key={at} x={x} talk={talk} at={at} name={name} />
                ))}
                {!now && turn.said && after ? <div class="marks">{after({ said: turn.said, tools, answer })}</div> : null}
              </div>
            </div>
          </article>
        )
      })}
    </div>
  )
}

function Said({ x, talk, at, name }: { x: Item; talk: Talk; at: number; name: string }) {
  switch (x.kind) {
    case 'user':
      return null
    case 'think':
      return (
        <p class="aside thinking">
          <Motes />
          {t('pg.thinking', { name })}
        </p>
      )
    case 'ai':
      return (
        <div class="spoken">
          <Markdown text={x.text} cites={new Map((x.cites ?? []).map((c) => [c.index, c]))} />
          <Sources text={x.text} cites={x.cites ?? []} />
          {x.visuals.map((v, k) =>
            v.component ? (
              <AnswerComponent key={k} part={v.component} busy={talk.busy} send={talk.items.slice(at + 1).some((y) => y.kind === 'user') ? undefined : talk.press} />
            ) : (
              <Visual key={k} v={v} />
            ),
          )}
        </div>
      )
    case 'reasoning':
      return (
        <details class="pgreason">
          <summary>{t('pg.reasoning')}</summary>
          <div>{x.text}</div>
        </details>
      )
    case 'tool':
      return (
        <span class={`chip ${x.status === 'error' ? 'bad' : ''}`} data-status={x.status}>
          {x.status === 'start' || x.status === 'args' ? <Motes /> : <Icon name={x.status === 'done' ? 'check' : x.status === 'error' ? 'x' : 'clock'} />}
          {x.name}
          {x.status === 'args' ? <code>{t('pg.toolArgs')}</code> : null}
          {x.status === 'waiting' ? <code>{t('pg.toolWaiting')}</code> : null}
          {x.status === 'skipped' ? <code>{t('pg.toolSkipped')}</code> : null}
          {x.ms != null ? <code>{ms(x.ms)}</code> : null}
          {x.args ? <code>{argsLine(x.args)}</code> : null}
        </span>
      )
    case 'confirm':
      return (
        <div class={`askbox ${x.state === 'open' ? 'open' : ''}`}>
          <small>{t(x.state === 'open' ? 'pg.confirmChange' : x.state === 'approved' ? 'pg.confirmed' : 'pg.cancelled')}</small>
          {x.items.map((it, i) => (
            <div key={i} class="askitem">
              <p>{it}</p>
              {x.details?.[i]?.length ? (
                <details class="pgreason">
                  <summary>{t('pg.confirmAll')}</summary>
                  <dl class="vals" tabIndex={0} role="group" aria-label={t('pg.confirmAll')}>
                    {x.details[i].map((f) => (
                      <div key={f.name}>
                        <dt>{f.name}</dt>
                        <dd>{f.value}</dd>
                      </div>
                    ))}
                  </dl>
                </details>
              ) : null}
            </div>
          ))}
          {x.state === 'open' ? (
            <div>
              <Btn kind="pri" sm disabled={talk.busy} onClick={(e) => talk.decide(x.actionId, true, e.currentTarget)}>
                {t('pg.confirm')}
              </Btn>
              <Btn sm disabled={talk.busy} onClick={(e) => talk.decide(x.actionId, false, e.currentTarget)}>
                {t('common.cancel')}
              </Btn>
            </div>
          ) : null}
        </div>
      )
    case 'approval': {
      const a = x.approval
      const mine = a.status === 'approved'
      return (
        <div class={`askbox ${mine ? 'open' : ''}`}>
          <small role="status">{t(`pg.ap.${a.status}`)}</small>
          <div class="askitem">
            <p>{a.item}</p>
            {a.decidedBy ? <p class="hint">{a.comment ? `${a.decidedBy}: ${t('ap.commentQuoted', { comment: a.comment })}` : a.decidedBy}</p> : null}
          </div>
          {mine || a.status === 'pending' ? (
            <div>
              {mine ? (
                <Btn kind="pri" sm disabled={talk.busy} onClick={(e) => talk.decide(a.approvalId, true, e.currentTarget)}>
                  {t('pg.ap.run')}
                </Btn>
              ) : null}
              <Btn sm disabled={talk.busy} onClick={(e) => talk.decide(a.approvalId, false, e.currentTarget)}>
                {t('pg.ap.drop')}
              </Btn>
            </div>
          ) : null}
        </div>
      )
    }
    case 'ask':
      return (
        <div class={`askbox ${x.answered ? '' : 'open'}`}>
          <p>{x.question}</p>
          <div>
            {x.options.map((o) => (
              <Btn key={o} sm disabled={talk.busy || x.answered} onClick={() => talk.answer(at, o)}>
                {o}
              </Btn>
            ))}
          </div>
        </div>
      )
    case 'note':
      return <p class={`aside ${x.tone === 'bad' ? 'bad' : ''}`}>{x.text}</p>
  }
}

/** Where the message is written. */
export function Composer({ text, setText, talk, placeholder, disabled, tour }: { text: string; setText: (v: string) => void; talk: Talk; placeholder: string; disabled?: boolean; tour?: string }) {
  const send = (e?: Event) => {
    e?.preventDefault()
    const said = text.trim()
    if (!said || talk.busy) return
    setText('')
    void talk.say(said)
  }
  return (
    <form class="say" onSubmit={send} data-tour={tour}>
      <textarea
        rows={1}
        value={text}
        placeholder={placeholder}
        aria-label={t('pg.message')}
        disabled={disabled}
        onInput={(e) => setText(e.currentTarget.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) send(e)
        }}
      />
      <button type="submit" class="btn pri sq" aria-label={t(talk.busy ? 'pg.running' : 'pg.send')} disabled={disabled || talk.busy || !text.trim()}>
        {talk.busy ? <Motes /> : <Icon name="up" />}
      </button>
    </form>
  )
}

/** The events of the last turn, as they arrive: each on the line of time, or as received. */
export function Events({ events }: { events: Ev[] }) {
  const [view, setView] = useState<'waterfall' | 'raw'>('waterfall')
  const total = Math.max(1, ...events.map((e) => e.end ?? e.t + 40))
  // The pieces of one text come by the dozen: one row, from the first to the last.
  const rows: Ev[] = []
  for (const e of events) {
    const last = rows[rows.length - 1]
    if (last && last.type === e.type && (e.type === 'text' || e.type === 'reasoning'))
      rows[rows.length - 1] = { ...last, end: e.t, label: last.label.length < 90 ? last.label + String(e.raw.delta ?? '') : last.label }
    else rows.push(e.type === 'text' || e.type === 'reasoning' ? { ...e, label: String(e.raw.delta ?? '') } : e)
  }
  return (
    <section class="part">
      <h3>
        {t('pg.events')}
        <span class="x">
          <Seg options={['waterfall', 'raw'] as const} labels={{ waterfall: t('pg.waterfall'), raw: t('pg.raw') }} value={view} onChange={setView} />
        </span>
      </h3>
      {!events.length ? (
        <p class="hint">{t('pg.sendToWatch')}</p>
      ) : view === 'raw' ? (
        <pre class="raw">{events.map((e) => JSON.stringify(e.raw)).join('\n')}</pre>
      ) : (
        <ol class="wf">
              {rows.map((e) => {
                const kind = KIND[e.type] ?? 'meta'
                const col = COL[kind]
                const left = (e.t / total) * 100
                const width = Math.max(1.5, (((e.end ?? e.t + 40) - e.t) / total) * 100)
                return (
                  <li key={`${e.seq}${e.type}`}>
                    <span class="q">{e.seq}</span>
                    <span class="ty" style={{ color: col }}>
                      <span class="gl" aria-hidden="true">
                        {GL[kind]}
                      </span>
                      {e.type}
                    </span>
                    <span class="lane">
                      <i style={{ left: `${left}%`, width: `${Math.min(width, 100 - left)}%`, background: col }} />
                      <span>{num(e.t)}</span>
                    </span>
                    <small>{e.label}</small>
                  </li>
                )
              })}
            </ol>
      )}
    </section>
  )
}
