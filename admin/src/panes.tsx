/**
 * The pieces of a workspace: panes side by side that fill the window and scroll on their own (a list, the item being
 * read or changed, an inspector), what a pane is made of, and the page's own title and actions in the top bar. The look
 * is in workspace.css.
 */
import type { ComponentChildren } from 'preact'
import { createPortal } from 'preact/compat'
import { useEffect, useLayoutEffect, useRef, useState } from 'preact/hooks'

import { Icon, type IconName } from './ui'
import { t } from './i18n'

/** Panes side by side. `open` says that an item is being read: on a phone it replaces the list. */
export function Panes(p: { children: ComponentChildren; open?: boolean; cls?: string }) {
  return <div class={`panes ${p.open ? 'open' : ''} ${p.cls ?? ''}`}>{p.children}</div>
}

/** A pane: `list` on the left, `main` in the middle, `side` on the right; `head` and `foot` stay while it scrolls. */
export function Pane(p: {
  kind: 'list' | 'main' | 'side'
  label: string
  children: ComponentChildren
  head?: ComponentChildren
  foot?: ComponentChildren
  cls?: string
  tour?: string
}) {
  const body = useRef<HTMLDivElement>(null)
  const inner = [
    p.head ? (
      <div key="h" class="pn-h">
        {p.head}
      </div>
    ) : null,
    <div key="b" class="pn-b" ref={body}>
      {p.children}
    </div>,
    p.foot ? (
      <div key="f" class="pn-f">
        {p.foot}
      </div>
    ) : null,
  ]
  const cls = `pn ${p.kind} ${p.cls ?? ''}`
  return p.kind === 'side' ? (
    <aside class={cls} aria-label={p.label} data-tour={p.tour}>
      {inner}
    </aside>
  ) : (
    <section class={cls} aria-label={p.label} data-tour={p.tour}>
      {inner}
    </section>
  )
}

/** A row of a list pane: what leads it, a small line above, the title, and what stands at the right of the small line. */
export function Row(p: {
  on: boolean
  onClick?: () => void
  href?: string
  lead?: ComponentChildren
  top?: ComponentChildren
  meta?: ComponentChildren
  metaTone?: 'warn' | 'bad'
  children: ComponentChildren
}) {
  const inner = (
    <>
      {p.lead}
      <span class="rw-b">
        <span class="rw-t">
          <span>{p.top}</span>
          {p.meta ? <em class={p.metaTone ?? ''}>{p.meta}</em> : null}
        </span>
        <span class="rw-n">{p.children}</span>
      </span>
    </>
  )
  return p.href ? (
    <a class="rw" href={p.href} aria-current={p.on ? 'true' : undefined}>
      {inner}
    </a>
  ) : (
    <button class="rw" type="button" aria-current={p.on ? 'true' : undefined} onClick={p.onClick}>
      {inner}
    </button>
  )
}

/** A titled part of a pane. */
export function Part(p: { title: ComponentChildren; aside?: ComponentChildren; children: ComponentChildren; cls?: string }) {
  return (
    <section class={`part ${p.cls ?? ''}`}>
      <h3>
        {p.title}
        {p.aside ? <span class="x">{p.aside}</span> : null}
      </h3>
      {p.children}
    </section>
  )
}

/** The way back to the list, on a phone only. */
export function Back({ onClick, label }: { onClick: () => void; label: string }) {
  return (
    <button type="button" class="btn ghost sm backb" onClick={onClick}>
      <Icon name="left" />
      {label}
    </button>
  )
}

/** The symbol of something that is not an agent, in the place of its face. */
export function Mark({ icon, tone, size = 28 }: { icon: IconName; tone?: 'bad' | 'warn' | 'ok' | 'vi'; size?: number }) {
  return (
    <span class={`mark ${tone ?? ''}`} style={{ width: `${size}px`, height: `${size}px` }}>
      <Icon name={icon} />
    </span>
  )
}

function Slot({ id, children }: { id: string; children: ComponentChildren }) {
  const [at, setAt] = useState<Element | null>(null)
  useLayoutEffect(() => setAt(document.getElementById(id)), [id])
  return at ? createPortal(<>{children}</>, at) : null
}

/** The page's actions, in the top bar. */
export const TopActions = ({ children }: { children: ComponentChildren }) => <Slot id="top-actions">{children}</Slot>
/** What the page says of itself beside its name in the top bar (a version, a state). */
export const TopInfo = ({ children }: { children: ComponentChildren }) => <Slot id="top-info">{children}</Slot>

/** Keys of a workspace (`j`, `k`, `a`...): never while typing, with a modifier, or with a dialog open. */
export function useKeys(map: Record<string, (e: KeyboardEvent) => void>): void {
  const now = useRef(map)
  now.current = map
  useEffect(() => {
    const on = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey || e.defaultPrevented) return
      if (e.composedPath().some((n) => n instanceof Element && (n.localName === 'evokai-chat' || n.matches('input,textarea,select,[contenteditable],[role=listbox],[role=menu]')))) return
      if (document.querySelector('.scrim.on,.tour')) return
      const f = now.current[e.key.length === 1 ? e.key.toLowerCase() : e.key]
      if (f) {
        e.preventDefault()
        f(e)
      }
    }
    addEventListener('keydown', on)
    return () => removeEventListener('keydown', on)
  }, [])
}

export interface Bar {
  label: string
  value: number
  text: string
}

/** One series as bars, each with its value on hover and focus. One colour: the length says the amount. */
export function Bars({ data, label, height = 120 }: { data: Bar[]; label: string; height?: number }) {
  const [at, setAt] = useState<number | null>(null)
  const max = Math.max(1, ...data.map((d) => d.value))
  const now = at == null ? null : data[at]
  return (
    <figure class="bars" onPointerLeave={() => setAt(null)}>
      <div class="bars-p" style={{ height: `${height}px` }} role="img" aria-label={`${label}: ${data.map((d) => `${d.label} ${d.text}`).join(', ')}`}>
        {data.map((d, i) => (
          <span key={d.label} class={i === at ? 'on' : ''} onPointerEnter={() => setAt(i)}>
            <i style={{ height: `${d.value ? Math.max(2, (d.value / max) * 100) : 0}%` }} />
          </span>
        ))}
        {now ? (
          <b class="ctip" style={{ left: `${((at! + 0.5) / data.length) * 100}%`, transform: `translateX(${at! < data.length * 0.15 ? '-10%' : at! > data.length * 0.85 ? '-90%' : '-50%'})` }}>
            {now.text}
            <small>{now.label}</small>
          </b>
        ) : null}
      </div>
      <figcaption>
        <span>{data[0]?.label}</span>
        <span>{data[data.length - 1]?.label}</span>
      </figcaption>
    </figure>
  )
}

/** The states of the steps of a run, a case, a check: a filled mark, one waiting, one still to come. */
export function StepMark({ state }: { state: 'done' | 'failed' | 'waiting' | 'running' | 'pending' | 'skipped' }) {
  return (
    <span class={`smk ${state}`} role="img" aria-label={t(`step.${state}`)}>
      {state === 'done' ? <Icon name="check" /> : state === 'failed' ? <Icon name="x" /> : null}
    </span>
  )
}
