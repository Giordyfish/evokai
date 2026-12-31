/** The pieces the components are made of: the frame, titles, states, buttons, facts, and what they share. */
import type { ComponentChildren, VNode } from 'preact'
import { useContext, useEffect, useId, useMemo, useRef, useState } from 'preact/hooks'

import { useUi } from '../context'
import { safeHref } from '../markdown'
import { fill } from '../strings'
import { ComponentView } from './index'
import { format, type Format } from './format'
import { Gate, Host, Inside, siteOf, useHost, type Shown } from './host'
import { wordsFor, type ComponentWords } from './words'

export { fill, Inside, useHost }

export interface Status {
  label: string
  tone?: 'neutral' | 'good' | 'attention' | 'problem' | 'progress'
}
export interface Fact {
  label: string
  value: string
}
export interface Action {
  label: string
  url?: string
  copy_text?: string
  style?: 'plain' | 'primary' | 'danger'
}

const I = {
  check: 'M5 12.5l4.5 4.5L19 7.5',
  x: 'M6 6l12 12M18 6L6 18',
  down: 'M6 9l6 6 6-6',
  left: 'M15 5l-7 7 7 7',
  right: 'M9 5l7 7-7 7',
  plus: 'M12 5v14M5 12h14',
  minus: 'M5 12h14',
  clock: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM12 7v5l3 2',
  half: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM12 3v18M12 8l7 0M12 12l9 0M12 16l7 0',
  dot: 'M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z',
  truck: 'M2 6h12v10H2zM14 10h4l4 3v3h-8M6 19a2 2 0 1 0 0-4 2 2 0 0 0 0 4zM18 19a2 2 0 1 0 0-4 2 2 0 0 0 0 4z',
  box: 'M3 8l9-5 9 5v8l-9 5-9-5zM3 8l9 5 9-5M12 13v8',
  home: 'M4 11l8-7 8 7v9h-5v-6H9v6H4z',
  warn: 'M12 4l9 16H3zM12 10v4M12 17h.01',
  doc: 'M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8zM14 3v5h5M8 13h8M8 17h5',
  mail: 'M3 6h18v12H3zM3 7l9 7 9-7',
  phone: 'M5 3h4l2 5-3 2a12 12 0 0 0 6 6l2-3 5 2v4a2 2 0 0 1-2 2A17 17 0 0 1 3 5a2 2 0 0 1 2-2z',
  copy: 'M9 9h10a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H9a1 1 0 0 1-1-1V10a1 1 0 0 1 1-1zM5 15H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v1',
  star: 'M12 3.5l2.6 5.4 5.9.8-4.3 4.1 1 5.9L12 16.9l-5.2 2.8 1-5.9L3.5 9.7l5.9-.8z',
  upload: 'M12 16V4M7 9l5-5 5 5M4 16v4h16v-4',
  play: 'M8 5l11 7-11 7z',
  pause: 'M8 5v14M16 5v14',
  sort: 'M12 5v14M6 13l6 6 6-6',
  calendar: 'M4 6h16v14H4zM4 10h16M8 3v5M16 3v5',
  flag: 'M6 21V4M6 5h11l-2 4 2 4H6',
  out: 'M14 5h5v5M19 5l-8 8M18 14v5H5V6h5',
} as const
export type Pic = keyof typeof I

/** A line icon, replaceable by name like the chat's (`icons` on the element). */
export function Ic({ d, size = 16 }: { d: Pic; size?: number }): VNode {
  const own = useUi().icons?.[d]
  const box = { width: size, height: size, 'aria-hidden': 'true', class: 'c-i' } as const
  if (own && /^\s*<svg[\s>]/i.test(own)) return <span {...{ 'aria-hidden': 'true' }} class="c-i" style={{ width: `${size}px`, height: `${size}px` }} dangerouslySetInnerHTML={{ __html: own }} />
  const svg = { ...box, viewBox: '0 0 24 24', fill: d === 'play' ? 'currentColor' : 'none', stroke: 'currentColor', 'stroke-width': d === 'pause' ? 3.5 : 1.8, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' } as const
  return own ? <svg {...svg} dangerouslySetInnerHTML={{ __html: own }} /> : <svg {...svg}>{<path d={I[d]} />}</svg>
}

export interface Kit {
  w: ComponentWords
  f: Format
}

/** The words and the formats of the conversation's language. */
export function useKit(): Kit {
  const { lang, s } = useUi()
  const over = s.components
  return useMemo(() => ({ w: wordsFor(lang, over), f: format(lang) }), [lang, over])
}

/** Only addresses that open a page, a mail or a call: the service filtered them, the browser checks again. */
export const href = (url: string | undefined): string | null => (!url ? null : /^tel:[+\d() .-]+$/i.test(url) ? url : safeHref(url))
export const linkProps = (to: string): { href: string; target?: '_blank'; rel?: string } => ({
  href: to,
  ...(/^https?:/i.test(to) ? { target: '_blank', rel: 'noopener noreferrer' } : {}),
})

export function Head({ title, sub, id }: { title?: string | null | undefined; sub?: string | null | undefined; id?: string }): VNode | null {
  if (!title && !sub) return null
  return (
    <div class="c-g">
      {title ? (
        <p class="c-t" id={id}>
          {title}
        </p>
      ) : null}
      {sub ? <p class="c-s">{sub}</p> : null}
    </div>
  )
}

/** The keyboard's place for something that takes the place of what the person just used. */
function useFocus<E extends HTMLElement>(on: boolean) {
  const box = useRef<E>(null)
  useEffect(() => {
    if (on) box.current?.focus({ preventScroll: true })
  }, [on])
  return box
}

export interface CardProps {
  title?: string | null | undefined
  sub?: string | null | undefined
  /** Beside the title. */
  aside?: ComponentChildren
  /** Before the title. */
  lead?: ComponentChildren
  children?: ComponentChildren
  class?: string
  /** The name of a frame without a title of its own. */
  label?: string | undefined
  /** The keyboard comes here when it appears: what the person was in is gone. */
  focus?: boolean
}

/** The frame of a component; inside another one it is only a group with its name. */
export function Card({ title, sub, aside, lead, children, class: cls = '', label, focus = false }: CardProps): VNode {
  const inside = useContext(Inside)
  const id = useId()
  const box = useFocus<HTMLDivElement>(focus)
  const head = <Head title={title} sub={sub} id={id} />
  return (
    <div ref={box} {...(focus ? { tabIndex: -1 } : {})} class={`${inside ? 'c-in' : 'c-card'} ${cls}`} part={inside ? 'component-group' : 'component-card'} role="group" {...(title ? { 'aria-labelledby': id } : label ? { 'aria-label': label } : {})}>
      {lead || aside ? (
        <div class="c-row">
          {lead}
          {head ?? <span class="c-g" />}
          {aside}
        </div>
      ) : (
        head
      )}
      {children}
    </div>
  )
}

/** Paragraphs as the agent wrote them: plain text. */
export const Prose = ({ text }: { text?: string | null | undefined }): VNode | null => (text ? <p class="c-p">{text}</p> : null)

/** The parts of a component that holds others. */
export function Parts({ items }: { items?: Shown[] | undefined }): VNode | null {
  if (!items?.length) return null
  return (
    <Inside.Provider value={true}>
      {items.map((x, i) => (
        <ComponentView key={i} part={x} />
      ))}
    </Inside.Provider>
  )
}

const TONE: Record<NonNullable<Status['tone']>, [string, Pic]> = { neutral: ['', 'dot'], good: ['ok', 'check'], attention: ['warn', 'clock'], problem: ['bad', 'warn'], progress: ['go', 'half'] }

/** A state in words, with its colour and its icon: never the colour alone. */
export function Badge({ s, icon }: { s: Status | null | undefined; icon?: Pic | undefined }): VNode | null {
  if (!s) return null
  const [cls, pic] = TONE[s.tone ?? 'neutral'] ?? TONE.neutral
  return (
    <span class={`c-badge ${cls}`} part="component-status">
      <Ic d={icon ?? pic} size={13} />
      {s.label}
    </span>
  )
}

export function Facts({ items }: { items?: Fact[] | undefined }): VNode | null {
  if (!items?.length) return null
  return (
    <dl class="c-kvs">
      {items.map((x, i) => [<dt key={`t${i}`}>{x.label}</dt>, <dd key={`d${i}`}>{x.value}</dd>])}
    </dl>
  )
}

function Copy({ a, cls }: { a: Action; cls: string }): VNode {
  const { w } = useKit()
  const [said, setSaid] = useState<'' | 'copied' | 'failed'>('')
  useEffect(() => {
    if (!said) return
    const t = setTimeout(() => setSaid(''), 2400)
    return () => clearTimeout(t)
  }, [said])
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(a.copy_text ?? '')
      setSaid('copied')
    } catch {
      setSaid('failed')
    }
  }
  return (
    <button type="button" class={cls} part="component-button" onClick={() => void copy()}>
      <Ic d={said === 'copied' ? 'check' : said === 'failed' ? 'warn' : 'copy'} />
      <span aria-live="polite">{said === 'copied' ? w.copied : said === 'failed' ? w.copyFailed : a.label}</span>
    </button>
  )
}

/** A button that speaks for the person belongs to its answer: it closes when the conversation goes on. */
export function useChoice(): { disabled: boolean; title?: string } {
  const h = useHost()
  const { w } = useKit()
  return { disabled: h.busy || h.closed, ...(h.closed ? { title: w.closed } : {}) }
}

/**
 * What the person can do: open an address, copy a text, or say the button's words. Nothing here changes data: the
 * agent answers the message, and what changes data passes through its tool and the usual confirmation.
 */
export function Actions({ items, end }: { items?: Action[] | undefined; end?: boolean }): VNode | null {
  const choice = useChoice()
  const h = useHost()
  if (!items?.length) return null
  return (
    <div class={`c-acts${end ? ' end' : ''}`}>
      {items.map((a, i) => {
        const cls = `c-btn ${a.style === 'primary' || a.style === 'danger' ? a.style : ''}`
        const to = href(a.url)
        // Without its address it would write its label as the person.
        if (a.url && !to) return null
        if (to) {
          const icon: Pic | null = to.startsWith('mailto:') ? 'mail' : to.startsWith('tel:') ? 'phone' : /^https?:/i.test(to) ? 'out' : null
          return (
            <a key={i} class={cls} part="component-button" {...linkProps(to)}>
              {icon ? <Ic d={icon} /> : null}
              {a.label}
            </a>
          )
        }
        if (a.copy_text) return <Copy key={i} a={a} cls={cls} />
        return (
          <button key={i} type="button" class={cls} part="component-button" {...choice} onClick={() => void h.send(a.label)}>
            {a.label}
          </button>
        )
      })}
    </div>
  )
}

/** Rows of a long component: the first ones, then all. */
export function useMore<T>(items: T[], few: number): { shown: T[]; more: VNode | null } {
  const { dense } = useHost()
  const { w } = useKit()
  const [all, setAll] = useState(false)
  const n = dense ? Math.max(3, Math.ceil(few * 0.6)) : few
  // One row more than the first ones is shown at once: a button for it would take its place.
  if (items.length <= n + 1) return { shown: items, more: null }
  return {
    shown: all ? items : items.slice(0, n),
    more: (
      <button type="button" class="c-more" aria-expanded={all} onClick={() => setAll(!all)}>
        {all ? w.showLess : fill(w.showAll, { n: String(items.length) })}
      </button>
    ),
  }
}

/** What a component asked: the answer is a message of the person, sent once. */
export function useAnswer() {
  const h = useHost()
  const [sent, setSent] = useState(false)
  const alive = useRef(true)
  useEffect(() => () => void (alive.current = false), [])
  const send = async (text: string, files?: File[]) => {
    if (h.busy || h.closed || sent) return
    setSent(true)
    const ok = await h.send(text, files)
    // Refused or not reached: what was written is still here.
    if (!ok && alive.current) setSent(false)
  }
  return { send, sent, done: sent || h.closed, busy: h.busy }
}

/** What an answered question leaves: its name, and that it no longer waits. */
export function Closed({ title, sent }: { title: string; sent: boolean }): VNode {
  const { w } = useKit()
  const { next } = useHost()
  const done = sent || !!next?.includes(title)
  return (
    <Card class="c-closed" label={title} focus={sent}>
      <div class="c-row">
        <span class="c-tick">
          <Ic d={done ? 'check' : 'minus'} size={13} />
        </span>
        <p class="c-g">
          <span class="c-t">{title}</span>
          <span class="c-s" role="status">
            {done ? w.sent : w.closed}
          </span>
        </p>
      </div>
    </Card>
  )
}

/** «Sent», where a component stays open to read after its answer went. */
export function Sent({ of }: { of?: string }): VNode {
  const { w } = useKit()
  const box = useFocus<HTMLParagraphElement>(true)
  return (
    <p ref={box} tabIndex={-1} class="c-s c-sent" role="status">
      {of ? `${of} ` : ''}
      {w.sent}
    </p>
  )
}

/** «Label: value», or the question and its answer. */
export const said = (label: string, value: string): string => `${label.trim()}${/[?:.!]$/.test(label.trim()) ? '' : ':'} ${value}`

/** Whether a picture, a film or a recording may load now. */
export const useMay = (): ((url: string) => boolean) => useContext(Gate).may

/** Takes the keyboard to what comes in the place of an element, which may go with the boxes around it. */
function successor(el: Element): () => void {
  const path: Array<[Element, number]> = []
  for (let x = el; x.parentElement; x = x.parentElement) path.push([x.parentElement, [...x.parentElement.children].indexOf(x)])
  return () => {
    const [box, at] = path.find(([p]) => p.isConnected) ?? []
    const now = box?.children[at ?? 0] as HTMLElement | undefined
    if (!now) return
    const can = 'button,video,input'
    const next = now.matches(can) ? now : (now.querySelector<HTMLElement>(can) ?? now)
    if (next === now && !now.matches(can)) now.tabIndex = -1
    next.focus({ preventScroll: true })
  }
}

/**
 * In the place of something of another site: its name, and a press that loads it. An address the agent wrote can carry
 * what it knows to that site as soon as the browser asks for it, so nothing is asked before.
 */
export function Held({ url, name, children }: { url: string; name: string; children?: ComponentChildren }): VNode {
  const { w } = useKit()
  const gate = useContext(Gate)
  const site = siteOf(url)
  const label = `${fill(w.loadFrom, { site })}${name ? `: ${name}` : ''}`
  return (
    <button
      type="button"
      class="c-held"
      part="component-held"
      aria-label={label}
      title={label}
      onClick={(e) => {
        const follow = successor(e.currentTarget)
        gate.allow(url)
        requestAnimationFrame(follow)
      }}
    >
      <Ic d="out" size={18} />
      <span>{site}</span>
      <b>{w.load}</b>
      {children}
    </button>
  )
}

/** A picture; one that cannot be loaded says what it was, one of another site waits (`Held`). */
export function Photo({ src, alt, class: cls = '' }: { src: string; alt: string; class?: string }): VNode {
  const { w } = useKit()
  const may = useMay()
  const [gone, setGone] = useState(false)
  if (!may(src)) return <Held url={src} name={alt} />
  if (gone) return <span class={`c-gone ${cls}`}>{alt ? fill(w.noPicture, { name: alt }) : null}</span>
  return <img class={`c-img ${cls}`} src={src} alt={alt} loading="lazy" decoding="async" referrerpolicy="no-referrer" onError={() => setGone(true)} />
}

export const initials = (name: string): string =>
  name
    .split(/\s+/)
    .map((x) => [...x][0] ?? '')
    .slice(0, 2)
    .join('')
    .toUpperCase()

export const Avatar = ({ name }: { name: string }): VNode => (
  <span class="c-av" aria-hidden="true">
    {initials(name)}
  </span>
)

export const pct = (v: number): string => `${Math.max(0, Math.min(100, v)).toFixed(2)}%`

/** A native window over the page. Escape closes it and not the chat behind. */
export function Window({ title, sub, open, onClose, children, wide }: { title: string; sub?: string | undefined; open: boolean; onClose: () => void; children: ComponentChildren; wide?: boolean }): VNode {
  const { w } = useKit()
  const id = useId()
  const box = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const el = box.current
    if (!el) return
    if (open && !el.open) {
      if (typeof el.showModal === 'function') el.showModal()
      else el.setAttribute('open', '')
    } else if (!open && el.open) {
      if (typeof el.close === 'function') el.close()
      else el.removeAttribute('open')
    }
  }, [open])
  return (
    <dialog
      ref={box}
      class={wide ? 'c-win wide' : 'c-win'}
      part="component-window"
      aria-labelledby={id}
      onClose={onClose}
      onKeyDown={(e) => {
        if (e.key === 'Escape') e.stopPropagation()
      }}
      onClick={(e) => {
        // A press on what is around the window (a key press on a button has no position).
        const el = box.current
        if (!el || e.target !== el || !e.detail) return
        const r = el.getBoundingClientRect()
        if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) onClose()
      }}
    >
      {open ? (
        <div class="c-body">
          <div class="c-row">
            <div class="c-g">
              <p class="c-t big" id={id}>
                {title}
              </p>
              {sub ? <p class="c-s">{sub}</p> : null}
            </div>
            <button type="button" class="c-ib" aria-label={w.close} onClick={onClose}>
              <Ic d="x" />
            </button>
          </div>
          {children}
        </div>
      ) : null}
    </dialog>
  )
}

/** A wide content that scrolls sideways inside its frame, reachable with the keyboard when it does. */
export function Sideways({ label, children }: { label: string; children: ComponentChildren }): VNode {
  const { w } = useKit()
  const box = useRef<HTMLDivElement>(null)
  const [over, setOver] = useState(false)
  useEffect(() => {
    const el = box.current
    if (!el) return
    const read = () => setOver(el.scrollWidth > el.clientWidth + 1)
    read()
    if (typeof ResizeObserver !== 'function') return
    const ro = new ResizeObserver(() => requestAnimationFrame(read))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])
  return (
    <div ref={box} class="c-side" data-over={over ? '' : undefined} {...(over ? { tabIndex: 0, role: 'region', 'aria-label': fill(w.scroll, { title: label }) } : {})}>
      {children}
    </div>
  )
}

export { Host }
