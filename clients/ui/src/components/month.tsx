/** A month in days, with the arrow keys: the calendar and the date fields. */
import type { VNode } from 'preact'
import { useLayoutEffect, useRef } from 'preact/hooks'

import { day, isoDay } from './format'
import { Ic, useKit } from './kit'

export interface MonthProps {
  /** The day in evidence, which the keyboard moves. */
  value: string
  onValue: (iso: string) => void
  /** A day chosen with a press or Enter (after `onValue`). */
  onPick?: ((iso: string) => void) | undefined
  /** What a day has, for its dot and its name. */
  about?: ((iso: string) => string) | undefined
  min?: string | undefined
  max?: string | undefined
  /** The day takes the focus when the month appears. */
  focus?: boolean | undefined
}

const noon = (iso: string) => day(iso) ?? new Date()

export function Month({ value, onValue, onPick, about, min, max, focus }: MonthProps): VNode {
  const { w, f } = useKit()
  const grid = useRef<HTMLDivElement>(null)
  const moved = useRef(!!focus)
  const at = noon(value)
  const y = at.getFullYear()
  const m = at.getMonth()
  const lead = (new Date(y, m, 1, 12).getDay() + 7 - (f.first % 7)) % 7
  const last = new Date(y, m + 1, 0, 12).getDate()
  const days = Array.from({ length: Math.ceil((lead + last) / 7) * 7 }, (_, i) => new Date(y, m, i - lead + 1, 12))
  const today = isoDay(new Date())
  const out = (iso: string) => (!!min && iso < min) || (!!max && iso > max)
  useLayoutEffect(() => {
    if (!moved.current) return
    moved.current = false
    grid.current?.querySelector<HTMLElement>('[tabindex="0"]')?.focus()
  }, [value])
  const go = (d: Date, keep = false) => {
    moved.current = keep
    let iso = isoDay(d)
    if (min && iso < min) iso = min
    if (max && iso > max) iso = max
    onValue(iso)
  }
  const step = (n: number) => {
    const end = new Date(y, m + n + 1, 0, 12).getDate()
    go(new Date(y, m + n, Math.min(at.getDate(), end), 12))
  }
  const onKey = (e: KeyboardEvent) => {
    const by: Record<string, number> = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 }
    const n = by[e.key]
    if (n !== undefined) {
      e.preventDefault()
      go(new Date(y, m, at.getDate() + n, 12), true)
    } else if (e.key === 'PageUp' || e.key === 'PageDown') {
      e.preventDefault()
      moved.current = true
      const by = e.key === 'PageUp' ? -1 : 1
      const end = new Date(y, m + by + 1, 0, 12).getDate()
      go(new Date(y, m + by, Math.min(at.getDate(), end), 12), true)
    }
  }
  const before = isoDay(new Date(y, m, 0, 12))
  const after = isoDay(new Date(y, m + 1, 1, 12))
  return (
    <div class="c-month">
      <div class="c-row">
        <p class="c-t c-g" aria-live="polite">
          {f.month(at)}
        </p>
        <button type="button" class="c-ib" aria-label={w.previousMonth} disabled={!!min && before < min} onClick={() => step(-1)}>
          <Ic d="left" />
        </button>
        <button type="button" class="c-ib" aria-label={w.nextMonth} disabled={!!max && after > max} onClick={() => step(1)}>
          <Ic d="right" />
        </button>
      </div>
      <div ref={grid} class="c-cal" role="group" aria-label={f.month(at)} onKeyDown={onKey}>
        {f.weekdays.map((x) => (
          <span key={x} aria-hidden="true">
            {x}
          </span>
        ))}
        {days.map((d) => {
          const iso = isoDay(d)
          const has = about?.(iso) ?? ''
          const on = iso === isoDay(at)
          return (
            <button
              key={iso}
              type="button"
              class={`${d.getMonth() === m ? '' : 'out'} ${iso === today ? 'today' : ''}`}
              aria-pressed={on}
              {...(iso === today ? { 'aria-current': 'date' } : {})}
              aria-label={`${f.long(iso)}${has ? `, ${has}` : ''}`}
              tabIndex={on ? 0 : -1}
              disabled={out(iso)}
              onClick={() => {
                go(d, true)
                onPick?.(iso)
              }}
            >
              {d.getDate()}
              {has ? <u /> : null}
            </button>
          )
        })}
      </div>
    </div>
  )
}

