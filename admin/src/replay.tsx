/**
 * The replay of a turn: its steps (model calls, tools, guard decisions, passages found) on a line of time with a
 * cursor that plays, stops and is dragged, and the step being read beside it. Conversations and Traces share it.
 */
import type { ComponentChildren } from 'preact'
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'preact/hooks'

import type { TraceDetail, TraceSpan } from '@client/core/types'
import { modelName, ms } from './format'
import { contentText, layout, spanColor } from './traces'
import { Part } from './panes'
import { Btn, Icon, Tag } from './ui'
import { num, t, type TextKey } from './i18n'

/** The steps of a trace the line shows: the root covers the whole turn, so it is left out when there is anything else. */
export function stepsOf(trace: Pick<TraceDetail, 'spans'> | null | undefined): Array<{ span: TraceSpan; depth: number }> {
  const all = layout(trace?.spans ?? [])
  return all.length > 1 && all[0]!.depth === 0 ? all.slice(1).map((x) => ({ span: x.span, depth: Math.max(0, x.depth - 1) })) : all
}

export const endOf = (spans: TraceSpan[]): number => Math.max(1, ...spans.map((s) => s.start + s.ms))

const str = (v: unknown): string => (typeof v === 'string' ? v : '')

/** A step as people call it: the tool, the model, the control; else the name the trace gave it. */
export function spanName(s: TraceSpan): string {
  const a = s.attrs ?? {}
  if (s.kind === 'tool') return str(a.tool) || s.name.replace(/^execute_tool /, '')
  if (s.kind === 'model') return modelName(str(a.model) || s.name.replace(/^chat /, ''))
  if (s.kind === 'guard') return t(a.control === 'output' ? 'rp.guardOut' : a.control === 'input' ? 'rp.guardIn' : 'rp.guard')
  return s.name
}

export interface Clock {
  now: number
  end: number
  playing: boolean
  speed: number
  /** Whether the cursor is where the turn is over (nothing is hidden then). */
  over: boolean
  play: () => void
  seek: (ms: number) => void
  nextSpeed: () => void
}

/** The time of a replay. `onEnd` runs when it played to the end (not when it was dragged there). */
export function useClock(end: number, id: string, onEnd?: () => boolean): Clock {
  const [now, setNow] = useState(end)
  const [playing, setPlaying] = useState(false)
  const [speed, setSpeed] = useState(1)
  const carry = useRef(false)
  const done = useRef(onEnd)
  done.current = onEnd
  // Another turn, or its steps just loaded: at rest it shows the whole turn; carried on by the one before, it starts.
  useLayoutEffect(() => {
    if (carry.current && end > 1) {
      carry.current = false
      setNow(0)
      setPlaying(true)
    } else if (!playing) setNow(end)
  }, [id, end])
  useEffect(() => {
    if (!playing) return
    let frame = 0
    let last = performance.now()
    let at = now >= end ? 0 : now
    const tick = (n: number) => {
      at += (n - last) * speed
      last = n
      if (at >= end) {
        setNow(end)
        setPlaying(false)
        carry.current = done.current?.() ?? false
        return
      }
      setNow(at)
      frame = requestAnimationFrame(tick)
    }
    frame = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(frame)
  }, [playing, speed, end, id])
  return {
    now,
    end,
    playing,
    speed,
    over: now >= end,
    play: () => {
      if (!playing && now >= end) setNow(0)
      setPlaying(!playing)
    },
    seek: (v) => {
      setPlaying(false)
      setNow(Math.max(0, Math.min(end, v)))
    },
    nextSpeed: () => setSpeed(speed === 1 ? 2 : speed === 2 ? 4 : speed === 4 ? 0.5 : 1),
  }
}

/** Round moments for the ruler: at most eight of them. */
function ticks(end: number): number[] {
  const step = [100, 200, 500, 1000, 2000, 5000, 10_000, 30_000, 60_000, 300_000].find((s) => end / s <= 8) ?? 600_000
  return Array.from({ length: Math.floor(end / step) + 1 }, (_, i) => i * step)
}

const KINDS = ['model', 'tool', 'retrieval', 'guard', 'voice', 'step'] as const

/** The line of time at the foot of the pane: play, speed, the steps in rows, the cursor. */
export function Timeline({ clock, spans, selected, onSelect, before }: { clock: Clock; spans: Array<{ span: TraceSpan; depth: number }>; selected: string | null; onSelect: (id: string) => void; before?: ComponentChildren }) {
  const lane = useRef<HTMLDivElement>(null)
  const seekTo = (x: number) => {
    const r = lane.current!.getBoundingClientRect()
    clock.seek(((x - r.left) / r.width) * clock.end)
  }
  const drag = (e: PointerEvent) => {
    if (e.button) return
    seekTo(e.clientX)
    const move = (x: PointerEvent) => seekTo(x.clientX)
    const up = () => {
      removeEventListener('pointermove', move)
      removeEventListener('pointerup', up)
      removeEventListener('pointercancel', up)
    }
    addEventListener('pointermove', move)
    addEventListener('pointerup', up)
    addEventListener('pointercancel', up)
  }
  const kinds = KINDS.filter((k) => spans.some((s) => s.span.kind === k))
  const pct = (v: number) => `${(v / clock.end) * 100}%`
  return (
    <div class="tmln">
      <div class="tl-h">
        <Btn kind="pri" sm label={t(clock.playing ? 'rp.pause' : 'rp.play')} onClick={clock.play}>
          <Icon name={clock.playing ? 'pause' : 'run'} />
        </Btn>
        <b>{ms(clock.now)}</b>
        <span class="of">{t('rp.of', { total: ms(clock.end) })}</span>
        <button type="button" class="btn ghost sm" onClick={clock.nextSpeed} aria-label={t('rp.speed')}>
          {num(clock.speed)}×
        </button>
        {before}
        <span class="tl-k">
          {kinds.map((k) => (
            <span key={k}>
              <i style={{ background: spanColor({ kind: k, status: 'ok' } as TraceSpan) }} />
              {t(`rp.k.${k}` as TextKey)}
            </span>
          ))}
        </span>
      </div>
      <div class="tl-b">
        <div class="tl-n">
          {spans.map(({ span: s, depth }) => (
            <button key={s.id} type="button" aria-current={selected === s.id ? 'true' : undefined} style={{ paddingLeft: `${depth * 10}px` }} onClick={() => onSelect(s.id)} title={spanName(s)}>
              {spanName(s)}
            </button>
          ))}
        </div>
        <div
          class="tl-l"
          ref={lane}
          role="slider"
          tabIndex={0}
          aria-label={t('rp.moment')}
          aria-valuemin={0}
          aria-valuemax={Math.round(clock.end)}
          aria-valuenow={Math.round(clock.now)}
          aria-valuetext={ms(clock.now)}
          onPointerDown={drag}
          onKeyDown={(e) => {
            const by = e.key === 'ArrowRight' ? clock.end / 50 : e.key === 'ArrowLeft' ? -clock.end / 50 : 0
            if (!by) return
            e.preventDefault()
            clock.seek(clock.now + by)
          }}
        >
          {ticks(clock.end).map((v) => (
            <span key={v} class="tl-t" style={{ left: pct(v) }}>
              {clock.end - v > clock.end * 0.06 ? ms(v) : ''}
            </span>
          ))}
          {spans.map(({ span: s }) => {
            const part = Math.max(0, Math.min(1, s.ms ? (clock.now - s.start) / s.ms : clock.now >= s.start ? 1 : 0))
            const color = spanColor(part < 1 ? { ...s, status: 'ok' } : s)
            return (
              <div key={s.id} class="tl-r">
                <button
                  type="button"
                  tabIndex={-1}
                  class={selected === s.id ? 'on' : ''}
                  title={`${spanName(s)}, ${ms(s.ms)}`}
                  style={{ left: pct(s.start), width: `max(5px, calc(${pct(s.ms)} - 1px))`, '--k': color }}
                  onClick={() => onSelect(s.id)}
                >
                  <i style={{ width: `${part * 100}%` }} />
                </button>
              </div>
            )
          })}
          <span class="tl-c" style={{ left: pct(clock.now) }} />
        </div>
      </div>
    </div>
  )
}

function attrText(v: unknown): string {
  if (typeof v === 'boolean') return v ? t('tr.yes') : t('tr.no')
  if (typeof v === 'number') return num(v)
  if (typeof v === 'string') return v
  return JSON.stringify(v)
}

const CONTENT: Record<string, TextKey> = { args: 'rp.args', result: 'rp.result', input: 'rp.input', output: 'rp.output' }

/** One step: what it is, how long it took, what the trace keeps of it. */
export function StepPanel({ span: s, note }: { span: TraceSpan; note?: ComponentChildren }) {
  const attrs = Object.entries(s.attrs ?? {}).filter(([k]) => !['tool', 'model'].includes(k))
  const content = Object.entries(s.content ?? {})
  return (
    <Part
      title={<span class={s.kind === 'tool' ? 'mono' : ''}>{spanName(s)}</span>}
      aside={
        <Tag tone={s.status === 'error' ? 'bad' : s.status === 'cancelled' ? '' : 'ok'} dot>
          {t(`tr.st.${s.status}` as TextKey)}
        </Tag>
      }
    >
      <dl class="facts">
        <div>
          <dt>{t('tr.duration')}</dt>
          <dd>{ms(s.ms)}</dd>
        </div>
        <div>
          <dt>{t('tr.startsAt')}</dt>
          <dd>{ms(s.start)}</dd>
        </div>
        {attrs.map(([k, v]) => (
          <div key={k}>
            <dt>
              <code>{k}</code>
            </dt>
            <dd>{attrText(v)}</dd>
          </div>
        ))}
      </dl>
      {content.map(([k, v]) => (
        <div key={k} class="kept">
          <span>{CONTENT[k] ? t(CONTENT[k]) : <code>{k}</code>}</span>
          <pre class="raw">{Array.isArray(v) ? v.map(contentText).join('\n\n') : contentText(v)}</pre>
        </div>
      ))}
      {content.length ? null : <p class="hint">{t('tr.noContent')}</p>}
      {note}
    </Part>
  )
}

/** What a person saw at a moment of a turn: how much of each text is written, which tools have started or ended. */
export interface Seen {
  /** Per text part: how many characters. */
  chars: number[]
  /** Per tool part, in order: `null` before it starts. */
  tools: Array<'run' | 'end' | null>
}

/**
 * Where a turn's parts stand at `now`. The trace holds the steps, not the letters: a text is written during the first
 * model call after the tool before it, from its first token to its end.
 */
export function seenAt(parts: Array<{ kind: 'text' | 'tool' | 'other'; length?: number }>, spans: TraceSpan[], now: number, over: boolean): Seen {
  const tools = spans.filter((s) => s.kind === 'tool').sort((a, b) => a.start - b.start)
  const models = spans.filter((s) => s.kind === 'model').sort((a, b) => a.start - b.start)
  const out: Seen = { chars: [], tools: [] }
  let from = 0
  let n = 0
  for (const p of parts) {
    if (p.kind === 'tool') {
      const s = tools[n++]
      out.tools.push(over || !s ? 'end' : now < s.start ? null : now < s.start + s.ms ? 'run' : 'end')
      if (s) from = Math.max(from, s.start + s.ms)
    } else if (p.kind === 'text') {
      const all = p.length ?? 0
      const m = models.find((x) => x.start + x.ms > from) ?? models[models.length - 1]
      if (over || !m) out.chars.push(all)
      else {
        const first = m.start + Math.min(m.ms, Number(m.attrs?.ttftMs ?? 0) || 0)
        const share = (now - first) / Math.max(1, m.start + m.ms - first)
        out.chars.push(Math.round(all * Math.max(0, Math.min(1, share))))
      }
    }
  }
  return out
}

/** The keys of a replay: space plays and stops, the arrows move the cursor. */
export const replayKeys = (clock: Clock): Record<string, () => void> => ({
  ' ': clock.play,
  ArrowRight: () => clock.seek(clock.now + clock.end / 50),
  ArrowLeft: () => clock.seek(clock.now - clock.end / 50),
})

/** The step the panel shows: the one picked, else the one the cursor is on, else the first that failed, else the last. */
export function useStep(spans: Array<{ span: TraceSpan; depth: number }>, clock: Clock, id: string): { step: TraceSpan | null; pick: (id: string | null) => void } {
  const [picked, setPicked] = useState<string | null>(null)
  useEffect(() => setPicked(null), [id])
  useEffect(() => {
    if (clock.playing) setPicked(null)
  }, [clock.playing])
  const step = useMemo(() => {
    const all = spans.map((s) => s.span)
    const chosen = all.find((s) => s.id === picked)
    if (chosen) return chosen
    if (!clock.over) {
      const at = [...all].reverse().find((s) => clock.now >= s.start)
      if (at) return at
    }
    return all.find((s) => s.status === 'error') ?? [...all].reverse().find((s) => s.kind === 'tool') ?? all[all.length - 1] ?? null
  }, [spans, picked, clock.over, clock.over ? 0 : clock.now])
  return { step, pick: setPicked }
}
