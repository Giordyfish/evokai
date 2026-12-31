/** Steps, timeline, calendar, Gantt, kanban. */
import { useMemo, useRef, useState } from 'preact/hooks'

import type { Drawings } from './index'
import { day, isoDay } from './format'
import { Card, fill, Ic, pct, useAnswer, useKit, useMore } from './kit'
import { Month } from './month'
import { StepList, type Step } from './steps'

function Steps({ p }: { p: { title?: string; steps: Step[] } }) {
  const { w } = useKit()
  const done = p.steps.filter((x) => x.state === 'done').length
  const now = p.steps.findIndex((x) => x.state === 'current')
  const at = now >= 0 ? now + 1 : done
  return (
    <Card title={p.title} aside={<span class="c-s c-num">{fill(w.of, { n: String(at), total: String(p.steps.length) })}</span>}>
      <StepList steps={p.steps} />
    </Card>
  )
}

function Timeline({ p }: { p: { title?: string; events: Array<{ when: string; title: string; detail?: string }> } }) {
  const { f } = useKit()
  const { shown, more } = useMore(p.events, 5)
  return (
    <Card title={p.title}>
      <ol class="c-steps">
        {shown.map((x, i) => {
          const head = (
            <span class="c-g">
              <span class="c-t">{x.title}</span>
              <span class="c-s c-num">{f.short(x.when)}</span>
            </span>
          )
          return (
            <li key={i} data-s={i ? 'done' : 'current'}>
              <span class="c-dot" aria-hidden="true">
                {i ? <Ic d="check" size={12} /> : <i />}
              </span>
              {x.detail ? (
                <details open={i === 0}>
                  <summary class="c-row">
                    {head}
                    <Ic d="down" size={15} />
                  </summary>
                  <p class="c-s">{x.detail}</p>
                </details>
              ) : (
                <div class="c-row">{head}</div>
              )}
            </li>
          )
        })}
      </ol>
      {more}
    </Card>
  )
}

interface Appointment {
  date: string
  title: string
  time?: string
  detail?: string
}

function Calendar({ p }: { p: { title?: string; events: Appointment[] } }) {
  const { w, f } = useKit()
  const by = useMemo(() => {
    const m = new Map<string, Appointment[]>()
    for (const e of p.events) m.set(e.date, [...(m.get(e.date) ?? []), e])
    return m
  }, [p.events])
  // The next day with something, else the last one there was.
  const [sel, setSel] = useState(() => {
    const days = [...by.keys()].sort()
    const today = isoDay(new Date())
    return days.find((d) => d >= today) ?? days.at(-1) ?? today
  })
  const list = by.get(sel) ?? []
  return (
    <Card title={p.title}>
      <Month value={sel} onValue={setSel} about={(d) => (by.get(d) ?? []).map((e) => `${e.time ? `${e.time} ` : ''}${e.title}`).join(', ')} />
      <hr />
      <div class="c-dayof" aria-live="polite">
        <p class="c-t">{f.long(sel)}</p>
        {list.length ? (
          <ul>
            {list.map((e, i) => (
              <li key={i}>
                {e.time ? <span class="c-num c-s">{e.time} </span> : null}
                {e.title}
                {e.detail ? <span class="c-s">, {e.detail}</span> : null}
              </li>
            ))}
          </ul>
        ) : (
          <p class="c-s">{w.nothing}</p>
        )}
      </div>
    </Card>
  )
}

const DAY = 864e5
const utc = (iso: string) => {
  const d = day(iso) ?? new Date()
  return Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()) / DAY
}
const local = (n: number) => {
  const d = new Date(n * DAY)
  return new Date(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate(), 12)
}

/** The days a plan covers and its marks: Mondays while they fit, else the first of the months. */
export function scale(tasks: Array<{ start: string; end: string }>, most = 8): { from: number; days: number; marks: number[]; months: boolean } {
  const lo = Math.min(...tasks.map((x) => utc(x.start)))
  const hi = Math.max(...tasks.map((x) => utc(x.end)))
  // 1 January 1970 was a Thursday: the Monday on or before `lo`.
  const from = lo - ((lo + 3) % 7)
  const days = Math.max(7, Math.ceil((hi + 1 - from) / 7) * 7)
  if (days / 7 <= 26) {
    const every = Math.ceil(days / 7 / most)
    return { from, days, marks: Array.from({ length: Math.ceil(days / 7 / every) }, (_, i) => i * 7 * every), months: false }
  }
  const marks: number[] = []
  const first = local(from)
  const every = Math.ceil(days / 30 / most)
  for (let m = 1; ; m += every) {
    const d = new Date(first.getFullYear(), first.getMonth() + m, 1, 12)
    const at = Date.UTC(d.getFullYear(), d.getMonth(), 1) / DAY - from
    if (at >= days) break
    marks.push(at)
  }
  return { from, days, marks, months: true }
}

interface Task {
  label: string
  start: string
  end: string
  progress?: number
  important?: boolean
  note?: string
}

function Gantt({ p }: { p: { title?: string; subtitle?: string; tasks: Task[] } }) {
  const { w, f } = useKit()
  const { from, days, marks, months } = useMemo(() => scale(p.tasks), [p.tasks])
  const { shown, more } = useMore(p.tasks, 8)
  const at = (n: number) => pct((n / days) * 100)
  const lines = (
    <span class="c-gl" aria-hidden="true">
      {marks.map((m) => (
        <i key={m} style={{ left: at(m) }} />
      ))}
    </span>
  )
  return (
    <Card title={p.title} sub={p.subtitle}>
      <div class="c-gantt">
        <div class="c-gr head" aria-hidden="true">
          <span />
          <span class="c-gh c-num">
            {marks.map((m, i) => (
              <span key={m} class={i % 2 ? 'odd' : ''} style={{ left: at(m) }}>
                {months ? f.monthShort(local(from + m)) : f.brief(isoDay(local(from + m)))}
              </span>
            ))}
          </span>
        </div>
        <ul>
          {shown.map((x, i) => {
            const a = utc(x.start) - from
            const n = utc(x.end) - utc(x.start) + 1
            const one = x.start === x.end
            return (
              <li key={i} class="c-gr">
                <span class="c-gn">
                  <span class="c-t">
                    {x.important ? <Ic d="flag" size={13} /> : null}
                    {x.label}
                    {x.important ? <span class="c-sr"> ({w.important})</span> : null}
                  </span>
                  <span class="c-s c-num">
                    {one ? f.brief(x.start) : `${f.brief(x.start)} \u2013 ${f.brief(x.end)}`}
                    {x.progress !== undefined ? `, ${f.num(x.progress, '%')}` : ''}
                  </span>
                </span>
                <span class="c-gb" aria-hidden="true">
                  {lines}
                  {one ? (
                    <s style={{ left: at(a + 0.5) }} />
                  ) : (
                    <b class={x.important ? 'main' : ''} style={{ left: at(a), width: at(n) }}>
                      {x.progress ? <i style={{ width: pct(x.progress) }} /> : null}
                    </b>
                  )}
                </span>
                {x.note ? <span class="c-s c-gnote">{x.note}</span> : null}
              </li>
            )
          })}
        </ul>
      </div>
      {more}
    </Card>
  )
}

interface KanbanCard {
  title: string
  detail?: string
  value?: string
}

/**
 * Work by column. Wide: the columns side by side, the cards dragged or moved from their menu. In a narrow panel one
 * column at a time, chosen above, with the same menus. The moves are sent together, as the person's message.
 */
function Kanban({ p }: { p: { title?: string; columns: Array<{ title: string; cards?: KanbanCard[] }>; movable?: boolean } }) {
  const { w } = useKit()
  const a = useAnswer()
  const cards = useMemo(() => p.columns.flatMap((c, i) => (c.cards ?? []).map((card) => ({ card, from: i }))), [p.columns])
  const [at, setAt] = useState<number[]>(() => cards.map((c) => c.from))
  const [on, setOn] = useState(() => Math.max(0, p.columns.findIndex((c) => c.cards?.length)))
  const [drag, setDrag] = useState(-1)
  const [over, setOver] = useState(-1)
  const box = useRef<HTMLDivElement>(null)
  const can = !!p.movable && !a.done
  const name = (i: number) => p.columns[i]?.title ?? ''
  const moved = cards.flatMap((c, i) => (at[i] === c.from ? [] : [{ title: c.card.title, from: name(c.from), to: name(at[i] ?? c.from) }]))
  const move = (i: number, to: number) => {
    setAt((x) => x.map((v, j) => (j === i ? to : v)))
    // The card's menu keeps the focus in its new column, when that column is on screen.
    requestAnimationFrame(() => box.current?.querySelector<HTMLElement>(`[data-card="${i}"] select`)?.focus())
  }
  const count = (c: number) => at.filter((x) => x === c).length
  return (
    <Card title={p.title}>
      <div class="c-seg c-kseg" role="group" aria-label={p.title ?? w.columnOf}>
        {p.columns.map((c, i) => (
          <button key={i} type="button" aria-pressed={i === on} onClick={() => setOn(i)}>
            {c.title} <span class="c-num">{count(i)}</span>
          </button>
        ))}
      </div>
      <div ref={box} class="c-kan" style={{ '--n': p.columns.length }}>
        {p.columns.map((c, i) => (
          <section
            key={i}
            class={`c-col${over === i ? ' over' : ''}`}
            data-on={i === on ? '' : undefined}
            aria-label={c.title}
            onDragOver={(e) => {
              if (drag < 0) return
              e.preventDefault()
              setOver(i)
            }}
            onDrop={(e) => {
              if (drag < 0) return
              e.preventDefault()
              move(drag, i)
              setDrag(-1)
              setOver(-1)
            }}
          >
            <p class="c-colh">
              <span>{c.title}</span>
              <span class="c-s c-num">{count(i)}</span>
            </p>
            {cards.map(({ card }, j) =>
              at[j] !== i ? null : (
                <div
                  key={j}
                  class={`c-kc${drag === j ? ' drag' : ''}`}
                  data-card={j}
                  draggable={can}
                  onDragStart={(e) => {
                    setDrag(j)
                    e.dataTransfer?.setData('text/plain', card.title)
                  }}
                  onDragEnd={() => {
                    setDrag(-1)
                    setOver(-1)
                  }}
                >
                  <span class="c-t">{card.title}</span>
                  {card.detail || card.value ? (
                    <span class="c-row c-s">
                      <span class="c-g">{card.detail}</span>
                      <span class="c-num">{card.value}</span>
                    </span>
                  ) : null}
                  {can ? (
                    <select class="c-input" aria-label={fill(w.columnOf, { title: card.title })} value={String(i)} onChange={(e) => move(j, Number(e.currentTarget.value))}>
                      {p.columns.map((o, n) => (
                        <option key={n} value={String(n)}>
                          {o.title}
                        </option>
                      ))}
                    </select>
                  ) : null}
                </div>
              ),
            )}
          </section>
        ))}
      </div>
      {can && moved.length ? (
        <div class="c-row wrap">
          <span class="c-g c-s" role="status">
            {moved.length === 1 ? w.move : fill(w.moves, { n: String(moved.length) })}
          </span>
          <button type="button" class="c-btn quiet" onClick={() => setAt(cards.map((c) => c.from))}>
            {w.cancel}
          </button>
          <button type="button" class="c-btn primary" disabled={a.busy} onClick={() => void a.send([w.moveLines, ...moved.map((m) => fill(w.moved, m))].join('\n'))}>
            {w.save}
          </button>
        </div>
      ) : null}
      {a.sent ? (
        <p class="c-s" role="status">
          {w.sent}
        </p>
      ) : null}
    </Card>
  )
}

export default { steps: Steps, timeline: Timeline, calendar: Calendar, gantt: Gantt, kanban: Kanban } satisfies Drawings
