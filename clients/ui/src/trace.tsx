/**
 * What the agent is doing, and what it did: the steps of a turn on one thread, each with an icon of its kind and how
 * long it took. While the agent works the thread is open and grows under the reader's eyes; when it ends it closes into
 * one line that opens it again. Times are the ones this page saw: a conversation read back has none.
 */
import type { ComponentChildren, VNode } from 'preact'
import { useEffect, useLayoutEffect, useRef, useState } from 'preact/hooks'

import { useUi } from './context'
import { Icon, type IconName } from './icons'
import { fill } from './strings'

export interface Step {
  key: number
  icon: IconName
  label: ComponentChildren
  status: string
  /** What the step worked on (arguments the agent shows, a page). */
  detail?: string
  /** What the page reads on the line, for its own styles and tests. */
  data?: Record<string, string | number | undefined>
}

const KINDS: Array<[RegExp, IconName]> = [
  [/^run_code$|^code_run$|script|python/, 'code'],
  [/^show_on_page$|highlight/, 'point'],
  [/^read_page$|page|screen/, 'page'],
  [/skill/, 'spark'],
  [/search|find|knowledge|lookup|cerca|trova/, 'search'],
  [/chart|report|series|forecast|stats|metric|overview|dashboard/, 'chart'],
  [/set|update|create|delete|send|write|decide|close|classify|save/, 'edit'],
  [/list|get|read|fetch|month|status|bills/, 'fileDoc'],
]

/** The icon of a tool, from what its name says it does. */
export const stepIcon = (name: string): IconName => KINDS.find(([re]) => re.test(name.toLowerCase()))?.[1] ?? 'spark'

/** Nine small squares lit in turn: the agent is at work. */
export function Pixels(): VNode {
  return (
    <span class="px" aria-hidden="true">
      {Array.from({ length: 9 }, (_, i) => (
        <i key={i} />
      ))}
    </span>
  )
}

/** The seconds since this was first drawn, from the second one on. */
function Clock(): VNode | null {
  const [n, setN] = useState(0)
  useEffect(() => {
    const id = setInterval(() => setN((x) => x + 1), 1000)
    return () => clearInterval(id)
  }, [])
  return n > 1 ? <span class="tt num">{n} s</span> : null
}

/** Before the first word or step. */
export function Thinking(): VNode {
  const { s } = useUi()
  return (
    <div class="now" part="thinking" role="status" aria-label={s.thinking}>
      <Pixels />
      <span class="shine">{s.thinking}</span>
      <Clock />
    </div>
  )
}

export function Trace({ steps, working, bare }: { steps: Step[]; working: boolean; /** Only the lines, no summary. */ bare?: boolean }): VNode {
  const { s, lang } = useUi()
  const [choice, setChoice] = useState<boolean | null>(null)
  const seen = useRef(new Map<number, { from: number; to?: number }>())
  const [, again] = useState(0)
  useLayoutEffect(() => {
    let changed = false
    const now = performance.now()
    for (const st of steps) {
      const t = seen.current.get(st.key)
      if (st.status === 'start' && !t) seen.current.set(st.key, { from: now })
      else if (st.status !== 'start' && t && t.to === undefined) {
        t.to = now
        changed = true
      }
    }
    if (changed) again((n) => n + 1)
  }, [steps])
  const time = (ms: number) => `${new Intl.NumberFormat(lang, { maximumFractionDigits: ms < 10_000 ? 1 : 0 }).format(ms / 1000)} s`
  const times = [...seen.current.values()]
  const whole = times.length && times.every((t) => t.to !== undefined) ? Math.max(...times.map((t) => t.to as number)) - Math.min(...times.map((t) => t.from)) : 0
  const count = steps.length === 1 ? s.stepOne : fill(s.stepsCount, { n: String(steps.length) })
  const open = working || bare || (choice ?? false)
  const kinds = [...new Set(steps.map((x) => x.icon))].slice(0, 4)
  const [id] = useState(() => `ek-steps-${++lists}`)
  return (
    <div class="trace" part="steps" data-working={working ? '' : undefined}>
      {working || bare ? null : (
        <button type="button" class="tsum" part="steps-toggle" aria-expanded={open} aria-controls={id} onClick={() => setChoice(!open)}>
          <span class="tkinds" aria-hidden="true">
            {kinds.map((k) => (
              <span key={k}>
                <Icon d={k} size={11} />
              </span>
            ))}
          </span>
          <span>{whole >= 1000 ? fill(s.stepsTime, { steps: count, time: time(whole) }) : count}</span>
          <Icon d="down" size={13} />
        </button>
      )}
      <div class="tfold" data-open={open ? '' : undefined}>
        <div id={id} class="tlist" part="steps-list" hidden={!open} role="list">
          {steps.map((st) => {
            const t = seen.current.get(st.key)
            return (
              <div key={st.key} class={`tool ${st.status}`} part="tool" role="listitem" data-status={st.status} {...st.data}>
                <span class="ti" aria-hidden="true">
                  {st.status === 'start' ? <Pixels /> : <Icon d={st.icon} size={13} />}
                </span>
                <span class={`tl0 ${st.status === 'start' ? 'shine' : ''}`}>{st.label}</span>
                {st.status === 'start' ? <Clock /> : t?.to !== undefined && t.to - t.from >= 400 ? <span class="tt num">{time(t.to - t.from)}</span> : null}
                {st.detail ? (
                  <code class="tool-args" part="tool-args">
                    {st.detail}
                  </code>
                ) : null}
              </div>
            )
          })}
        </div>
      </div>
    </div>
  )
}
let lists = 0
