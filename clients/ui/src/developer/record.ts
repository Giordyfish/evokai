/**
 * What the developer panel shows of a session, collected in the page: the events as they arrive, what each message sent,
 * the client tools with their results, the errors and the times. Nothing is asked of the service for it, and the session
 * token is never part of it.
 */
import type { EvokaiSession, SessionEvent } from '@evokai/evokai-client/browser'

export interface Entry {
  /** Milliseconds since the request it belongs to (since the recording began, without one). */
  at: number
  type: string
  /** Consecutive deltas of one kind are one entry. */
  count: number
  data: unknown
}

export interface ToolRun {
  id: string
  name: string
  /** The page runs it (else the service does: only its name and status come here). */
  client: boolean
  status: string
  args?: unknown
  result?: unknown
  error?: string
  ms?: number
}

export interface TurnTimes {
  turnId: string | null
  /** Milliseconds from the request to the first event, to the first text and to the end. */
  first?: number
  text?: number
  end?: number
  reason?: string
}

export interface Problem {
  code: string
  message: string
}

export const MAX_ENTRIES = 300
const MAX_TURNS = 30
const JOINED = new Set(['text', 'reasoning'])

export class Recorder {
  entries: Entry[] = []
  turns: TurnTimes[] = []
  tools: ToolRun[] = []
  problems: Problem[] = []
  /** The body of the last message, without the files' content. */
  sent: Record<string, unknown> | null = null
  private origin = performance.now()
  private readonly starts = new Map<string, number>()
  private readonly listeners = new Set<() => void>()
  private failed: unknown = null

  constructor(session: EvokaiSession) {
    session.onRequest((body) => {
      this.origin = performance.now()
      const files = body.attachments as Array<{ name?: string; mediaType?: string }> | undefined
      this.sent = { ...body, ...(files ? { attachments: files.map(({ name, mediaType }) => ({ name, mediaType })) } : {}) }
      this.turns = [...this.turns.slice(1 - MAX_TURNS), { turnId: null }]
      this.changed()
    })
    session.on('*', (e) => this.event(e))
    session.subscribe((s) => {
      // A failure of the connection has no event; the results the page gave are in the state.
      let news = false
      if (s.error && s.error !== this.failed) {
        this.problems = [...this.problems.slice(-49), { code: s.error.code, message: s.error.message }]
        news = true
      }
      this.failed = s.error
      for (const m of s.messages)
        for (const p of m.parts) {
          if (p.kind !== 'tool' || !p.client || !p.callId) continue
          const run = this.tools.find((x) => x.id === p.callId)
          if (!run || run.status === p.status) continue
          this.end(run, p.status)
          if (p.result !== undefined) run.result = p.result
          if (p.error) run.error = p.error
          news = true
        }
      if (news) this.changed()
    })
  }

  subscribe(fn: () => void): () => void {
    this.listeners.add(fn)
    return () => this.listeners.delete(fn)
  }

  clear(): void {
    this.entries = []
    this.turns = []
    this.tools = []
    this.problems = []
    this.changed()
  }

  /** Everything recorded, to paste in a report. */
  report(): string {
    const { entries, turns, tools, problems, sent } = this
    return JSON.stringify({ sent, turns, tools, errors: problems, events: entries }, null, 2)
  }

  private now(): number {
    return Math.round(performance.now() - this.origin)
  }

  private end(run: ToolRun, status: string): void {
    run.status = status
    const from = this.starts.get(run.id)
    if (from !== undefined && status !== 'start') run.ms = Math.round(performance.now() - from)
  }

  private event(e: SessionEvent): void {
    const at = this.now()
    const last = this.entries.at(-1)
    if (JOINED.has(e.type) && last?.type === e.type) {
      const before = last.data as { delta?: string }
      this.entries[this.entries.length - 1] = { ...last, count: last.count + 1, data: { ...before, delta: `${before.delta ?? ''}${(e as { delta?: string }).delta ?? ''}` } }
    } else this.entries = [...this.entries.slice(1 - MAX_ENTRIES), { at, type: e.type, count: 1, data: e }]
    const turn = this.turns.at(-1)
    if (turn && e.type !== 'phase' && turn.end === undefined) {
      if (e.turnId) turn.turnId ??= e.turnId
      turn.first ??= at
      if (e.type === 'text') turn.text ??= at
      if (e.type === 'done') {
        turn.end = at
        turn.reason = e.reason
      }
    }
    if (e.type === 'tool' && e.id) {
      const run = this.tools.find((x) => x.id === e.id) ?? this.start(e.id, e.name, false)
      if (e.args) run.args = e.args
      this.end(run, e.status)
    } else if (e.type === 'client_tool') {
      const run = this.start(e.callId, e.name, true)
      run.args = e.args
      run.status = e.wait ? 'start' : 'done'
    } else if (e.type === 'error') this.problems = [...this.problems.slice(-49), { code: String(e.code), message: String(e.message) }]
    this.changed()
  }

  private start(id: string, name: string, client: boolean): ToolRun {
    const run: ToolRun = { id, name, client, status: 'start' }
    this.starts.set(id, performance.now())
    this.tools = [...this.tools.slice(-99), run]
    return run
  }

  private changed(): void {
    for (const fn of this.listeners) fn()
  }
}

const recorders = new WeakMap<EvokaiSession, Recorder>()

/** The session's recorder: one, however many times the panel is opened. */
export function recorderOf(session: EvokaiSession): Recorder {
  let r = recorders.get(session)
  if (!r) recorders.set(session, (r = new Recorder(session)))
  return r
}
