/**
 * The page the component sits in, read and pointed at by the agent: the text the person sees, the element that shows
 * a text, and the mark around it (a small trail leaves the orb and a border with the assistant's name settles on the
 * place). `page-tools` on `<evokai-chat>` answers the client tools `read_page` and `show_on_page` with these.
 */
import { bindForm, type PageForm } from '@evokai/evokai-client/browser'

/** How long the mark stays, in milliseconds. */
export const MARK_MS = 2400
/** How long the mark of a whole section stays: there is more to take in. */
export const SECTION_MS = 4200
export const PAGE_TEXT_MAX = 6000

export interface ShowArgs {
  /** A text the page shows (a heading, a figure's name, a row). */
  text?: unknown
  /** Mark the whole section the text is in (its heading, table and notes), not only the text. */
  section?: unknown
  /** Mark everything from `text` to this other text, in one mark. */
  to?: unknown
  /** Or a scroll by a screen: `up`, `down`, `top`, `bottom`. */
  scroll?: unknown
}

export interface Shown {
  /** The text the view moved to and marked, as the page writes it. */
  shown?: string
  scrolled?: 'up' | 'down' | 'top' | 'bottom'
  /** After the scroll: whether there is more of the page below, and above. */
  moreBelow?: boolean
  moreAbove?: boolean
}

export interface MarkOptions {
  /** The name on the border. */
  label?: string
  /** Any CSS colour. */
  color?: string
  /** The text on the label. */
  ink?: string
  /** Where the trail starts (the orb); without it the border appears at once. */
  from?: { x: number; y: number } | null
  /** The largest z-index the mark may take. */
  z?: number
  /** How long it stays, in milliseconds (`MARK_MS`). */
  ms?: number
}

/** Spaces collapsed and blank lines dropped, cut at `max` characters. */
export function cleanText(raw: string, max = PAGE_TEXT_MAX): string {
  const out = raw
    .split('\n')
    .map((l) => l.replace(/\s+/g, ' ').trim())
    .filter(Boolean)
    .join('\n')
  return out.length > max ? `${out.slice(0, max)}\n[...]` : out
}

/** The form a text is compared in: lower case, spaces collapsed. */
export const norm = (s: string): string => s.replace(/\s+/g, ' ').trim().toLowerCase()

/**
 * Among the elements whose text holds the one asked for, the most precise: the shortest text (the innermost element).
 *
 * @returns Its index, or -1.
 */
export function pickTarget(texts: string[], wanted: string): number {
  const needle = norm(wanted)
  if (!needle) return -1
  let best = -1
  let len = Infinity
  texts.forEach((t, i) => {
    const n = norm(t)
    if (n.includes(needle) && n.length < len) {
      best = i
      len = n.length
    }
  })
  return best
}

const still = () => typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion:reduce)').matches

/** The element that scrolls around another one (a pane, else the page). */
export function scrollerOf(el: HTMLElement): HTMLElement {
  for (let n: HTMLElement | null = el; n; n = n.parentElement) {
    const y = getComputedStyle(n).overflowY
    if ((y === 'auto' || y === 'scroll') && n.scrollHeight > n.clientHeight) return n
  }
  return (document.scrollingElement as HTMLElement | null) ?? document.documentElement
}

const HEADING = /^H[1-6]$/
const SECTION = 'section,article,fieldset,figure,table,dialog,details,[role=region],[role=group],[role=table],[role=grid],[role=tabpanel],[role=dialog]'

/** Whether a box is drawn as one: a border, a shadow or a background of its own (a card, a panel). */
function drawn(el: HTMLElement): boolean {
  const s = getComputedStyle(el)
  const own = s.backgroundColor && s.backgroundColor !== 'transparent' && !/,\s*0\)$|\/\s*0\)$/.test(s.backgroundColor)
  const around = el.parentElement ? getComputedStyle(el.parentElement).backgroundColor : ''
  const edges = [s.borderTopWidth, s.borderBottomWidth, s.borderLeftWidth, s.borderRightWidth].every((w) => parseFloat(w) > 0)
  return edges || (!!s.boxShadow && s.boxShadow !== 'none') || (!!own && s.backgroundColor !== around)
}

/** The box worth marking around a small match: a figure's name is marked with its value, never past their card. */
export function boxOf(el: HTMLElement, root: HTMLElement): HTMLElement {
  const own = norm(el.innerText).length
  let at = el
  while (at.parentElement && at.parentElement !== root && norm(at.parentElement.innerText).length <= Math.max(80, own * 3)) {
    if (norm(at.innerText).length > own && (at.matches(SECTION) || drawn(at))) break
    at = at.parentElement
  }
  return at
}

/** Every element from one to another, as the children of what holds both. */
function between(a: HTMLElement, b: HTMLElement): HTMLElement[] {
  if (a.contains(b)) return [a]
  if (b.contains(a)) return [b]
  let holder = a.parentElement
  while (holder && !holder.contains(b)) holder = holder.parentElement
  const kids = [...(holder?.children ?? [])] as HTMLElement[]
  const i = kids.findIndex((k) => k.contains(a))
  const j = kids.findIndex((k) => k.contains(b))
  return kids.slice(Math.min(i, j), Math.max(i, j) + 1).filter((k) => k.getClientRects().length > 0)
}

/**
 * The section a text is in. A heading's section is the box around it that holds more than headings, or what follows it
 * up to the next heading of its level when that box holds other sections too; any other text's is the nearest section,
 * table or card around it.
 */
export function sectionOf(el: HTMLElement, root: HTMLElement): HTMLElement[] {
  const head = el.closest<HTMLElement>('h1,h2,h3,h4,h5,h6,[role=heading],caption,legend,figcaption,summary')
  const rank = (h: Element) => (HEADING.test(h.tagName) ? Number(h.tagName[1]) : Number(h.getAttribute('aria-level')) || 2)
  if (!head || !root.contains(head)) {
    for (let n: HTMLElement | null = el; n && n !== root; n = n.parentElement) {
      const small = norm(n.innerText).length <= norm(el.innerText).length
      if (!small && (n.matches(SECTION) || drawn(n)) && !n.matches('tr,td,th,button,a')) return [n]
    }
    return [boxOf(el, root)]
  }
  const parent = /^(CAPTION|LEGEND|FIGCAPTION|SUMMARY)$/.test(head.tagName) ? head.parentElement : null
  if (parent) return [parent]
  const own = norm(head.innerText).length
  let at: HTMLElement = head
  while (at.parentElement && at.parentElement !== root) {
    const up: HTMLElement = at.parentElement
    const peers = [...up.querySelectorAll('h1,h2,h3,h4,h5,h6,[role=heading]')].filter((h) => h !== head && rank(h) <= rank(head))
    if (peers.length) break
    at = up
    // The box of the section: it holds more than its title, and is a section or a card.
    if (norm(at.innerText).length > own + 1 && (at.matches(SECTION) || drawn(at))) return [at]
  }
  if (norm(at.innerText).length > own + 1) return [at]
  // A title beside its content: what follows, up to the next title of its level.
  const out = [at]
  for (let n = at.nextElementSibling as HTMLElement | null; n; n = n.nextElementSibling as HTMLElement | null) {
    const heads = [...(n.matches('h1,h2,h3,h4,h5,h6,[role=heading]') ? [n] : []), ...n.querySelectorAll('h1,h2,h3,h4,h5,h6,[role=heading]')]
    if (heads.some((h) => rank(h) <= rank(head))) break
    if (n.getClientRects().length > 0) out.push(n)
  }
  return out
}

/** How much of the top of the window a bar that stays in place covers (a sticky header hides what scrolls under it). */
function covered(): number {
  if (typeof document.elementFromPoint !== 'function') return 0
  for (let n = document.elementFromPoint(innerWidth / 2, 6); n; n = n.parentElement) {
    const at = getComputedStyle(n).position
    if (at === 'sticky' || at === 'fixed') {
      const r = n.getBoundingClientRect()
      return r.height < innerHeight / 3 ? r.bottom : 0
    }
  }
  return 0
}

let clear: (() => void) | null = null

/** Bring elements of the page into view and mark them. The mark follows them while the page scrolls, then leaves. */
export function mark(els: HTMLElement[], o: MarkOptions = {}): void {
  const first = els[0]
  if (!first) return
  clear?.()
  const calm = still()
  const r0 = first.getBoundingClientRect()
  const phone = innerWidth < 700
  const cover = covered()
  const last = Math.max(...els.map((e) => e.getBoundingClientRect().bottom))
  // What does not fit under its first line starts at the top of the window.
  const tall = last - r0.top > innerHeight - cover - 120
  const away = r0.top < Math.max(60, cover + 32) || (tall ? r0.top > cover + 80 : last > innerHeight - 40) || (phone && r0.top > innerHeight * 0.42)
  if (away) {
    // Room above for the bar that covers the top and for the name on the border.
    const own = first.style.scrollMarginTop
    const top = phone || tall || els.length > 1
    if (top) first.style.scrollMarginTop = `${cover + 40}px`
    first.scrollIntoView({ block: top ? 'start' : 'center', behavior: calm ? 'auto' : 'smooth' })
    first.style.scrollMarginTop = own
  }

  const color = o.color ?? '#8b5cf6'
  const ms = o.ms ?? MARK_MS
  const z = String(o.z ?? 2147482999)
  const nodes: HTMLElement[] = []
  const timers: ReturnType<typeof setTimeout>[] = []
  let over = false
  const end = () => {
    over = true
    timers.forEach(clearTimeout)
    nodes.forEach((n) => n.remove())
    if (clear === end) clear = null
  }
  clear = end
  const add = (style: Partial<CSSStyleDeclaration>) => {
    const n = document.createElement('div')
    n.setAttribute('aria-hidden', 'true')
    n.setAttribute('data-evokai-ignore', '')
    Object.assign(n.style, { position: 'fixed', left: '0', top: '0', zIndex: z, pointerEvents: 'none', boxSizing: 'border-box' }, style)
    document.body.append(n)
    nodes.push(n)
    return n
  }
  const measure = () => {
    const rs = els.map((e) => e.getBoundingClientRect())
    const x = Math.max(4, Math.min(...rs.map((r) => r.left)) - 9)
    const y = Math.max(4, Math.min(...rs.map((r) => r.top)) - 6)
    return { x, y, w: Math.min(innerWidth - 4, Math.max(...rs.map((r) => r.right)) + 9) - x, h: Math.min(innerHeight - 4, Math.max(...rs.map((r) => r.bottom)) + 6) - y }
  }
  const ring = () => {
    if (over) return
    const el = add({ border: `2px solid ${color}`, borderRadius: '10px' })
    el.setAttribute('data-evokai-mark', '')
    if (o.label) {
      const b = document.createElement('b')
      b.textContent = o.label
      Object.assign(b.style, { position: 'absolute', left: '-2px', top: '-24px', height: '22px', padding: '0 8px', borderRadius: '6px', background: color, color: o.ink ?? '#fff', font: '600 12.5px/22px system-ui,sans-serif', whiteSpace: 'nowrap' })
      el.append(b)
    }
    const follow = () => {
      if (over) return
      const m = measure()
      // The name sits over the border; under it when there is no room above.
      if (el.firstElementChild) (el.firstElementChild as HTMLElement).style.top = m.y < 30 ? `${m.h + 2}px` : '-26px'
      Object.assign(el.style, { transform: `translate(${m.x}px,${m.y}px)`, width: `${m.w}px`, height: `${Math.max(0, m.h)}px` })
      requestAnimationFrame(follow)
    }
    follow()
    if (!calm) el.animate?.([{ opacity: 0 }, { opacity: 1, offset: 0.1 }, { opacity: 1, offset: 0.82 }, { opacity: 0 }], { duration: ms, fill: 'both' })
    timers.push(setTimeout(end, ms))
  }
  const start = () => {
    if (over) return
    const a = o.from
    if (calm || !a || typeof Element.prototype.animate !== 'function') return ring()
    const m = measure()
    const b = { x: m.x + 22, y: m.y }
    const dot = add({ width: '14px', height: '14px', margin: '-7px 0 0 -7px', borderRadius: '50%', background: color, boxShadow: `0 0 0 5px color-mix(in oklab,${color} 22%,transparent)` })
    const at = (x: number, y: number, s: number) => `translate(${x}px,${y}px) scale(${s})`
    dot.animate(
      [
        { transform: at(a.x, a.y, 0.4), opacity: 0 },
        { opacity: 1, offset: 0.15 },
        { transform: at((a.x + b.x) / 2, Math.min(a.y, b.y) + Math.abs(a.y - b.y) * 0.25, 1.15), opacity: 1, offset: 0.55 },
        { transform: at(b.x, b.y, 0.6), opacity: 0.9 },
      ],
      { duration: 520, easing: 'cubic-bezier(.45,0,.2,1)', fill: 'both' },
    )
    timers.push(
      setTimeout(() => {
        dot.remove()
        ring()
      }, 520),
    )
  }
  if (away && !calm) timers.push(setTimeout(start, 450))
  else start()
}

/** The `read_page` client tool: the page's path, title and visible text. */
export function readPage(root: HTMLElement | null): { path: string; title: string; text: string } {
  return { path: location.pathname + location.search, title: document.title, text: cleanText(root?.innerText ?? '') }
}

/**
 * The `show_on_page` client tool: move the view to a text and mark it, or the whole section it is in (`section`), or
 * everything from it to another text (`to`); or scroll by a screen.
 */
export function showOnPage(root: HTMLElement | null, args: ShowArgs, o: MarkOptions & { pane?: HTMLElement | null } = {}): Shown {
  if (!root) throw new Error('No page is open.')
  const text = typeof args.text === 'string' ? args.text.trim() : ''
  if (text) {
    // Elements of the page only (an SVG chart has no innerText), and only those on screen.
    const els = [...root.querySelectorAll('*')].filter((e): e is HTMLElement => e instanceof HTMLElement && e.getClientRects().length > 0)
    const texts = els.map((e) => e.innerText)
    const find = (t: string) => {
      const el = els[pickTarget(texts, t)]
      if (!el) throw new Error(`The page does not show "${t}". Read the page (read_page) for what it shows.`)
      return el
    }
    const found = find(text)
    const to = typeof args.to === 'string' ? args.to.trim() : ''
    const whole = !!to || args.section === true
    const targets = to ? between(boxOf(found, root), boxOf(find(to), root)) : whole ? sectionOf(found, root) : [boxOf(found, root)]
    mark(targets, whole ? { ms: SECTION_MS, ...o } : o)
    return { shown: cleanText(targets.map((t) => t.innerText).join('\n'), whole ? 400 : 200) }
  }
  const dir = args.scroll
  if (dir !== 'up' && dir !== 'down' && dir !== 'top' && dir !== 'bottom') throw new Error('Give text, or scroll: up, down, top or bottom.')
  const s = scrollerOf(o.pane ?? root)
  const max = s.scrollHeight - s.clientHeight
  const step = Math.round(s.clientHeight * 0.8)
  const to = dir === 'top' ? 0 : dir === 'bottom' ? max : Math.min(max, Math.max(0, s.scrollTop + (dir === 'down' ? step : -step)))
  s.scrollTo({ top: to, behavior: still() ? 'auto' : 'smooth' })
  return { scrolled: dir, moreBelow: to < max - 2, moreAbove: to > 2 }
}

/** A `<form>` of the page by selector: looked for each time, so it may be drawn later or replaced (`form-selector`). */
export function formBySelector(selector: string): PageForm {
  let bound: { el: HTMLFormElement; form: PageForm } | null = null
  const now = (): PageForm | null => {
    let el: Element | null = null
    try {
      el = document.querySelector(selector)
    } catch {
      /* not a selector */
    }
    if (bound?.el !== el) {
      bound?.form.unbind?.()
      bound = el instanceof HTMLFormElement ? { el, form: bindForm(el) } : null
    }
    return bound?.form ?? null
  }
  // Bound as soon as the person is in it, so that a password they show later is known as one.
  const seen = () => void now()
  const listen = () => document.addEventListener('focusin', seen)
  listen()
  seen()
  return {
    read: () => {
      listen()
      return now()?.read() ?? null
    },
    write: (values) => now()?.write(values),
    editing: () => now()?.editing?.(),
    unbind: () => {
      document.removeEventListener('focusin', seen)
      bound?.form.unbind?.()
      bound = null
    },
  }
}
