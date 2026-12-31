/** Box, grid, tabs, carousel, dialog, divider: what holds the other components. */
import { useEffect, useId, useRef, useState } from 'preact/hooks'

import type { Drawings } from './index'
import type { Shown } from './host'
import { Card, href, Ic, Inside, linkProps, Parts, Photo, Prose, useKit, Window } from './kit'

interface Titled {
  title?: string
  subtitle?: string
}

function Box({ p }: { p: Titled & { text?: string; children?: Shown[]; note?: string } }) {
  return (
    <Card title={p.title} sub={p.subtitle}>
      <Prose text={p.text} />
      <Parts items={p.children} />
      {p.note ? (
        <>
          <hr />
          <p class="c-s">{p.note}</p>
        </>
      ) : null}
    </Card>
  )
}

function Grid({ p }: { p: Titled & { children: Shown[] } }) {
  return (
    <Card title={p.title} sub={p.subtitle}>
      <div class="c-mosaic">
        {p.children.map((x, i) => (
          <div key={i}>
            <Parts items={[x]} />
          </div>
        ))}
      </div>
    </Card>
  )
}

function Tabs({ p }: { p: { title?: string; tabs: Array<{ label: string; text?: string; children?: Shown[] }> } }) {
  const id = useId()
  const [on, setOn] = useState(0)
  // What was opened stays: a form half filled in another tab is not lost.
  const [seen, setSeen] = useState<number[]>([0])
  const list = useRef<HTMLDivElement>(null)
  const n = p.tabs.length
  const go = (i: number, focus = false) => {
    setOn(i)
    setSeen((s) => (s.includes(i) ? s : [...s, i]))
    if (focus) list.current?.querySelectorAll<HTMLElement>('[role=tab]')[i]?.focus()
  }
  const onKey = (e: KeyboardEvent) => {
    const to = { ArrowRight: (on + 1) % n, ArrowLeft: (on + n - 1) % n, Home: 0, End: n - 1 }[e.key]
    if (to === undefined) return
    e.preventDefault()
    go(to, true)
  }
  return (
    <Card title={p.title}>
      <div ref={list} class="c-tabs" role="tablist" aria-label={p.title ?? p.tabs[0]?.label} onKeyDown={onKey}>
        {p.tabs.map((x, i) => (
          <button key={i} type="button" role="tab" id={`${id}t${i}`} aria-controls={`${id}p${i}`} aria-selected={i === on} tabIndex={i === on ? 0 : -1} onClick={() => go(i)}>
            {x.label}
          </button>
        ))}
      </div>
      {p.tabs.map((x, i) => (
        <div key={i} class="c-pane" role="tabpanel" id={`${id}p${i}`} aria-labelledby={`${id}t${i}`} tabIndex={0} hidden={i !== on}>
          {seen.includes(i) ? (
            <>
              <Prose text={x.text} />
              <Parts items={x.children} />
            </>
          ) : null}
        </div>
      ))}
    </Card>
  )
}

interface Slide {
  title: string
  text?: string
  image?: string
  value?: number
  unit?: string
  url?: string
}

function Carousel({ p }: { p: { title?: string; items: Slide[] } }) {
  const { w, f } = useKit()
  const list = useRef<HTMLUListElement>(null)
  const [edge, setEdge] = useState<[boolean, boolean]>([true, false])
  const sync = () => {
    const el = list.current
    if (!el) return
    const next: [boolean, boolean] = [el.scrollLeft < 4, el.scrollLeft > el.scrollWidth - el.clientWidth - 4]
    setEdge((e) => (e[0] === next[0] && e[1] === next[1] ? e : next))
  }
  useEffect(() => {
    sync()
    if (typeof ResizeObserver !== 'function' || !list.current) return
    const ro = new ResizeObserver(() => requestAnimationFrame(sync))
    ro.observe(list.current)
    return () => ro.disconnect()
  }, [])
  const by = (n: number) => {
    const el = list.current
    const [a, b] = el ? ([...el.children] as HTMLElement[]) : []
    if (el && a && b) el.scrollBy({ left: n * (b.offsetLeft - a.offsetLeft), behavior: 'smooth' })
  }
  const pictures = p.items.some((x) => x.image)
  const all = edge[0] && edge[1]
  return (
    <Card
      title={p.title}
      aside={
        all ? null : (
          <>
            <button type="button" class="c-ib" aria-label={w.previous} disabled={edge[0]} onClick={() => by(-1)}>
              <Ic d="left" />
            </button>
            <button type="button" class="c-ib" aria-label={w.next} disabled={edge[1]} onClick={() => by(1)}>
              <Ic d="right" />
            </button>
          </>
        )
      }
    >
      <ul ref={list} class="c-slides" tabIndex={0} aria-label={p.title ?? w.next} onScroll={sync}>
        {p.items.map((x, i) => {
          const to = href(x.url)
          return (
            <li key={i}>
              {pictures ? <span class="c-shot">{x.image ? <Photo src={x.image} alt="" /> : null}</span> : null}
              <div class="c-row top">
                <span class="c-t c-g">{to ? <a {...linkProps(to)}>{x.title}</a> : x.title}</span>
                {x.value !== undefined ? <span class="c-num">{f.num(x.value, x.unit, true)}</span> : null}
              </div>
              {x.text ? <p class="c-s">{x.text}</p> : null}
            </li>
          )
        })}
      </ul>
    </Card>
  )
}

function Dialog({ p }: { p: { title: string; subtitle?: string; button?: string; text?: string; children?: Shown[] } }) {
  const { w } = useKit()
  const [open, setOpen] = useState(false)
  const opener = useRef<HTMLButtonElement>(null)
  return (
    <Card
      title={p.title}
      sub={p.subtitle}
      lead={
        <span class="c-pic">
          <Ic d="doc" size={20} />
        </span>
      }
    >
      <div class="c-acts">
        <button ref={opener} type="button" class="c-btn" aria-haspopup="dialog" onClick={() => setOpen(true)}>
          {p.button ?? w.open}
        </button>
      </div>
      <Window title={p.title} sub={p.subtitle} open={open} onClose={() => setOpen(false)}>
        {/* A component in the window is a card of its own only on the page. */}
        <Inside.Provider value={true}>
          <Prose text={p.text} />
          <Parts items={p.children} />
        </Inside.Provider>
        <div class="c-acts end">
          <button type="button" class="c-btn primary" onClick={() => setOpen(false)}>
            {w.close}
          </button>
        </div>
      </Window>
    </Card>
  )
}

function Divider({ p }: { p: { label?: string } }) {
  return p.label ? <p class="c-div">{p.label}</p> : <hr />
}

export default { box: Box, grid: Grid, tabs: Tabs, carousel: Carousel, dialog: Dialog, divider: Divider } satisfies Drawings
