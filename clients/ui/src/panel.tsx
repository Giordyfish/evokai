/**
 * The chat panel and its launcher: answers in Markdown, tool activity, charts and schemas, files to download,
 * questions and confirmations, the usage ring (shares only), the conversation list, starter questions, feedback,
 * dictation and voice mode (inside the panel, and minimized into the launcher orb with a speech bubble), the header
 * menu with what the agents remember, and the one-time question about memory; and the small mode, where the written conversation goes on in a bubble beside the launcher. One orb travels between the launcher, the header and the
 * middle of the voice layer (`flow.ts`, `travel.tsx`); an element of the page (`slot="orb"`) or images per state can
 * travel in its place.
 */
import type { ComponentChildren, TargetedKeyboardEvent, TargetedMouseEvent, VNode } from 'preact'
import { useEffect, useLayoutEffect, useRef, useState } from 'preact/hooks'

import { stripMarkup, type ChatMessage, type Citation, type MadeFile, type Part, type ToolPart } from '@evokai/evokai-client/browser'
import { AttachButton, fileError, MessageFiles, Previews, useFiles } from './attach'
import type { ChatState } from './chatstate'
import type { Controller, ControllerState } from './controller'
import { Host, type ComponentHost } from './components/host'
import { ComponentView } from './components/index'
import { useUi } from './context'
import type DeveloperView from './developer'
import { OwnPart } from './own'
import { citedIndexes, Markdown } from './markdown'
import { Flow, settled, viewOf, type Look, type Rest, type View } from './flow'
import { reducedMotion } from './orb'
import { lineCut, stagePhase, Subtitles, VoiceControls, voiceStatus } from './stage'
import { spotOf, TravelOrb, type TravelHandle } from './travel'
import { Icon, type IconName } from './icons'
import { Doubt, NotChecked, withDoubts } from './doubts'
import { ConnectCard, ConnectionsView } from './connections'
import { MemoryAsk, MemoryView } from './memory'
import { fill, type Strings } from './strings'
import { stepIcon, Thinking, Trace, type Step } from './trace'
import type { OrbColors, OrbImages } from './theme'
import { UsageRing } from './usage'
import { ApprovalCard, AskCard, ChartView, ConfirmCard, DiagramView, FileCard } from './visuals'

export function useController(c: Controller): ControllerState {
  const [s, set] = useState(c.state)
  useEffect(() => c.subscribe(set), [c])
  return s
}

/** The panel's shape: floating over the page (default), beside it, or wide. */
export type Layout = 'float' | 'side' | 'wide' | 'page'

/** The developer panel, downloaded the first time it may show. */
function DeveloperPanel({ c }: { c: Controller }) {
  const [View, setView] = useState<typeof DeveloperView | null>(null)
  useEffect(() => {
    let here = true
    void import('./developer').then(
      (m) => here && setView(() => m.default),
      () => undefined,
    )
    return () => {
      here = false
    }
  }, [])
  return View ? <View session={c.session} /> : null
}

export interface PanelProps {
  controller: Controller
  open: boolean
  onOpen: (open: boolean) => void
  /** The voice button and the stage (default true). */
  voice: boolean
  /** The regenerate button under the last answer (default true). */
  regenerate?: boolean | undefined
  /**
   * The free answer of a question card: `agent` (default) offers it when the agent asked for it, `always` on every
   * question.
   */
  freeAnswer?: 'agent' | 'always' | undefined
  /**
   * How a turn's steps show: `all` (default) one line each; `compact` a thread open while the agent works, then one
   * line («3 passaggi in 8 s») that opens them and stays above the answer.
   */
  steps?: 'all' | 'compact' | undefined
  logo?: string | undefined
  orb?: Partial<OrbColors> | undefined
  /** The agent asked to open a page (or a link in an answer was clicked). */
  onNavigate: (path: string) => void
  /** Where keys are listened to (the shadow root's host document). */
  keyTarget: EventTarget | null
  /** The view changed (closed, chat, voice, minimized). */
  onView?: ((view: View) => void) | undefined
  /** Where the orb is now (a resting place, or flying). */
  onOrb?: ((at: Look['orb']) => void) | undefined
  /** The conversation's state (`chatstate.ts`), for an orb made of images. */
  state?: ChatState
  /** Images per chat state in place of the orb (a slotted `orb` element wins over them). */
  images?: OrbImages | null | undefined
  /** The conversation goes on beside the launcher while the panel is closed (`small` on the element). */
  small?: boolean | undefined
  onSmall?: ((small: boolean) => void) | undefined
  /** The panel's shape, and whether the person may change it from the menu. */
  layout?: Layout | undefined
  onLayout?: ((layout: Layout) => void) | undefined
  /** The width beside the page, changed from its edge. */
  onWidth?: ((px: number) => void) | undefined
  /** The page asks for the developer panel; it shows only when the token allows it too. */
  developer?: boolean | undefined
  /** A line above the suggestions of a new conversation. */
  greeting?: string | undefined
  /** A text selected in the page can be brought into the question. */
  askSelection?: boolean | undefined
  /** The host element, whose children fill the slots (read from the first render on). */
  host?: Element | undefined
}

const KNOWLEDGE_TOOL = 'knowledge_search'

/** Where a cited passage is, in words: «p. 3 · Art. 2». */
export function whereLabel(c: Citation, pageLabel: string): string {
  const out: string[] = []
  if (c.location.page != null) out.push(fill(pageLabel, { page: c.location.pageEnd ? `${c.location.page}-${c.location.pageEnd}` : String(c.location.page) }))
  if (c.location.section) out.push(c.location.section)
  return out.join(' · ')
}

/** The citations a message's answer actually uses, in order of first use. */
export function usedCitations(m: ChatMessage): Citation[] {
  const all = new Map((m.citations ?? []).map((c) => [c.index, c]))
  const text = m.parts.map((p) => (p.kind === 'text' ? p.text : '')).join('\n')
  return citedIndexes(text)
    .map((n) => all.get(n))
    .filter((c): c is Citation => !!c)
}

/** A citation marker: the number, linking to the source when it has an address; the passage shows over it. */
function Cite({ c }: { c: Citation }) {
  const { s } = useUi()
  const label = fill(s.openSource, { title: c.title })
  const mark = useRef<HTMLElement>(null)
  const [at, setAt] = useState<{ left: number; bottom: number; width: number } | null>(null)
  const show = () => {
    const el = mark.current
    const room = el?.closest('.list,.slist')?.getBoundingClientRect()
    if (!el || !room) return
    const r = el.getBoundingClientRect()
    const width = Math.min(300, room.width - 24)
    setAt({ width, left: Math.max(room.left + 12, Math.min(r.left + r.width / 2 - width / 2, room.right - 12 - width)), bottom: innerHeight - r.top + 6 })
  }
  const hide = () => setAt(null)
  return (
    <sup ref={mark} class="cite" part="citation" data-index={c.index} onPointerEnter={show} onPointerLeave={hide} onFocusIn={show} onFocusOut={hide}>
      {c.url ? (
        <a href={c.url} target="_blank" rel="noopener noreferrer" aria-label={label}>
          {c.index}
        </a>
      ) : (
        <span>{c.index}</span>
      )}
      {at ? (
        <span class="citecard" part="citation-card" aria-hidden="true" style={{ left: `${at.left}px`, bottom: `${at.bottom}px`, width: `${at.width}px` }}>
          <Passage c={{ ...c, url: null }} />
        </span>
      ) : null}
    </sup>
  )
}

/** The sources under an answer: one line with their numbers, which opens each passage's document, place and text. */
function Sources({ cites }: { cites: Citation[] }) {
  const { s } = useUi()
  if (!cites.length) return null
  return (
    <details class="sources" part="sources">
      <summary class="sources-title">
        <span class="snums" aria-hidden="true">
          {cites.slice(0, 4).map((c) => (
            <i key={c.index}>{c.index}</i>
          ))}
        </span>
        {s.sources} <span class="num">{cites.length}</span>
        <Icon d="down" size={13} />
      </summary>
      <ol>
        {cites.map((c) => (
          <li key={c.index} part="source" data-index={c.index} value={c.index}>
            <Passage c={c} />
          </li>
        ))}
      </ol>
    </details>
  )
}

/** One cited passage: its document, where in it, and how it starts. */
function Passage({ c }: { c: Citation }) {
  const { s } = useUi()
  const where = whereLabel(c, s.sourcePage)
  return (
    <>
      <span class="src-head">
        <Icon d="fileDoc" size={14} />
        {c.url ? (
          <a class="src-title" href={c.url} target="_blank" rel="noopener noreferrer">
            {c.title}
          </a>
        ) : (
          <span class="src-title">{c.title}</span>
        )}
        <span class="src-n" aria-hidden="true">
          {c.index}
        </span>
      </span>
      {c.snippet ? <span class="src-snippet">{c.snippet}</span> : null}
      {where ? <span class="src-where">{where}</span> : null}
    </>
  )
}

type ToolLine = Extract<Part, { kind: 'tool' }>

/** The label of one of Evokai's own tools, when the application has none for it. */
function builtinLabel(s: Strings, name: string): string | undefined {
  switch (name) {
    case KNOWLEDGE_TOOL:
      return s.searching
    case 'run_code':
      return s.toolRunCode
    case 'code_run':
      return s.toolCodeRun
    case 'skill_run':
      return s.toolSkillRun
    case 'skill_load':
      return s.toolSkillLoad
    case 'read_page':
      return s.toolReadPage
    case 'show_on_page':
      return s.toolShowOnPage
    case 'ui_form':
      return s.toolForm
    default:
      return undefined
  }
}

/**
 * Runs of the same tool one after another, by the index of their first part: how many calls it stands for (1 for a
 * part on its own), 0 for the calls folded into it. Only plain lines fold: a client tool, a call showing its arguments
 * or a tool the page draws with its own card stays one part per call.
 */
export function toolRepeats(parts: Part[], ownCard: (name: string) => boolean): number[] {
  const out = parts.map(() => 1)
  const plain = (p: Part | undefined): p is ToolLine => p?.kind === 'tool' && !p.client && !p.args && !ownCard(p.name)
  let head = -1
  parts.forEach((p, i) => {
    const prev = head >= 0 ? parts[head] : undefined
    if (plain(p) && plain(prev) && prev.name === p.name) {
      out[head] = (out[head] ?? 1) + 1
      out[i] = 0
    } else head = i
  })
  return out
}

/** What a tool card says after its name: running, failed, stopped, or (shown arguments) not run yet. */
function toolStatus(s: Strings, status: ToolPart['status']): string {
  switch (status) {
    case 'start':
      return s.toolRunning
    case 'error':
      return `, ${s.toolFailed}`
    case 'args':
      return `, ${s.toolPreparing}`
    case 'waiting':
      return `, ${s.toolWaiting}`
    case 'skipped':
      return `, ${s.toolSkipped}`
    case 'stopped':
      return `, ${s.toolStopped}`
    default:
      return ''
  }
}

/** A call's arguments on one line, cut short (the agent shows them: show_tool_args). */
function argsText(args: Record<string, unknown>): string {
  const text = Object.entries(args)
    .map(([k, v]) => `${k}: ${typeof v === 'string' ? v : JSON.stringify(v)}`)
    .join(', ')
  return text.length > 240 ? `${text.slice(0, 239)}…` : text
}

function Parts({
  m,
  p,
}: {
  m: ChatMessage
  p: {
    busy: boolean
    openAsk: string | null
    c: Controller
    st: ControllerState
    keyTarget: EventTarget | null
    freeAnswer?: 'agent' | 'always' | undefined
    steps?: 'all' | 'compact' | undefined
    /** What the person wrote after this answer, if anything: what it asks no longer waits. */
    next?: ChatMessage | undefined
  }
}) {
  const { s, toolLabel, toolRenderer } = useUi()
  // A page's own card for this tool (`toolRenderers`), else the default view.
  const mine = (i: number, part: ToolPart, view: VNode) => {
    const render = toolRenderer?.(part.name)
    return render ? (
      <OwnPart key={i} render={render} part={part}>
        {view}
      </OwnPart>
    ) : (
      view
    )
  }
  const cites = new Map((m.citations ?? []).map((c) => [c.index, c]))
  // The application's label, else Evokai's for its own tools, else a generic one: never a raw tool name.
  const label = (name: string) => {
    const l = toolLabel(name)
    return l && l !== name ? l : (builtinLabel(s, name) ?? s.toolGeneric)
  }
  // The same step repeated one after another (a program calling a tool in a loop) is one line with a count.
  const repeats = toolRepeats(m.parts, (name) => !!toolRenderer?.(name))
  const step = (part: Extract<Part, { kind: 'tool' | 'navigate' }>, i: number): Step => {
    if (part.kind === 'navigate') return { key: i, icon: 'go', label: part.path, status: 'done' }
    const args = !part.client && part.args ? argsText(part.args) : ''
    const times = repeats[i] ?? 1
    // A repeated step: how many times it ran; running while any call runs, else stopped or failed if any was.
    const run = m.parts.slice(i, i + times) as ToolLine[]
    const status = run.some((x) => x.status === 'start') ? 'start' : run.some((x) => x.status === 'stopped') ? 'stopped' : run.some((x) => x.status === 'error') ? 'error' : part.status
    const retried = status === 'error' && m.parts.slice(i + times).some((x) => x.kind === 'tool' && x.name === part.name && x.status === 'done')
    return {
      key: i,
      icon: stepIcon(part.name),
      label: `${label(part.name)}${times > 1 ? ` · ${fill(s.toolRepeated, { n: String(times) })}` : ''}${retried ? `, ${s.toolRetried}` : toolStatus(s, status)}`,
      status: retried ? 'retried' : status,
      ...(args ? { detail: args } : {}),
      data: { 'data-tool': part.name, 'data-count': times > 1 ? times : undefined },
    }
  }
  const doubts = m.sourceCheck?.sentences
  const doubt = (n: number, k: string) => (doubts?.[n] ? <Doubt key={k} d={doubts[n]} /> : null)
  const view = (part: Part, i: number): VNode | null => {
    switch (part.kind) {
      case 'text':
        return <Markdown key={i} text={withDoubts(stripMarkup(part.text, p.st.markup), doubts)} cites={cites} cite={(c, k) => <Cite key={k} c={c} />} doubt={doubt} />
      case 'reasoning':
        // The model's reasoning (show_reasoning): collapsed, the answer stays in front.
        return (
          <details key={i} class="reasoning" part="reasoning">
            <summary>{s.reasoning}</summary>
            <div class="reasoning-text">{part.text}</div>
          </details>
        )
      case 'tool': {
        const { kind: _k, client: _c, ...shown } = part
        return mine(i, shown, <Trace key={i} steps={[step(part, i)]} working={false} bare />)
      }
      case 'chart':
        return mine(i, { name: 'ui_chart', status: 'done', result: part.chart }, <ChartView key={i} chart={part.chart} />)
      case 'diagram':
        return mine(i, { name: 'ui_diagram', status: 'done', result: part.diagram }, <DiagramView key={i} diagram={part.diagram} />)
      case 'component':
        return <ComponentView key={i} part={part} callId={part.id} />
      case 'file':
        return <FileCard key={i} file={part.file} onDownload={() => p.c.session.downloadFile(part.file)} />
      case 'ask':
        return (
          <AskCard
            key={i}
            question={part.question}
            options={part.options}
            multiple={part.multiple}
            other={part.other || p.freeAnswer === 'always'}
            answered={part.answered}
            active={part.askId === p.openAsk}
            disabled={p.busy}
            keyTarget={p.keyTarget}
            onAnswer={(labels) => void p.c.session.answer(part.askId, labels)}
          />
        )
      case 'navigate':
        return (
          <div key={i} class="nav" part="navigation">
            <Icon d="go" size={13} />
            {part.path}
          </div>
        )
      case 'connect':
        return <ConnectCard key={i} provider={part.provider} title={part.title} c={p.c} state={p.st} />
      case 'confirm':
        return <ConfirmCard key={i} items={part.items} why={part.why} details={part.details} state={part.state} disabled={p.busy} onDecide={(ok) => void p.c.session.confirm(part.actionId, ok)} />
      case 'approval':
        return <ApprovalCard key={i} approval={part.approval} disabled={p.busy} onDecide={(run) => void p.c.session.confirm(part.approval.approvalId, run)} />
      case 'error':
        return (
          <div key={i} class="err" part="error" role="alert">
            {fileError(s, part.code) ?? part.message}
          </div>
        )
    }
    return null
  }
  // `steps="compact"`: the steps (plain tool lines, page moves) make one thread where the first one was, open while the
  // agent works and one line afterwards.
  const heads = m.parts.flatMap((part, i) => (repeats[i] !== 0 && p.steps === 'compact' && isStep(part, toolRenderer) ? [i] : []))
  const turn = p.st.session.currentTurn
  const live = !!turn && (turn.turnId ? turn.turnId === m.turnId : p.st.session.messages.at(-1)?.id === m.id)
  // At work until something else than a step follows the last one.
  const working = live && m.parts.length > 0 && isStep(m.parts.at(-1) as Part, toolRenderer)
  const rows = cardRows(m.parts)
  const draw = (part: Part, i: number): VNode | null => {
    if (repeats[i] === 0) return null
    if (!heads.includes(i)) return view(part, i)
    if (i !== heads[0]) return null
    return <Trace key={i} steps={heads.map((j) => step(m.parts[j] as Extract<Part, { kind: 'tool' | 'navigate' }>, j))} working={working} />
  }
  const host: ComponentHost = {
    send: (text, files) => p.c.send(text, false, files, true),
    busy: p.busy,
    closed: !!p.next,
    next: p.next?.parts.map((x) => (x.kind === 'text' ? x.text : '')).join(''),
    files: p.st.files,
    dense: m.parts.filter((x) => x.kind === 'component').length > 2,
  }
  return (
    <Host.Provider value={host}>
      {m.parts.map((part: Part, i) => {
        const n = rows[i]
        if (n === 0) return null
        return n ? <CardRow key={i} n={n}>{m.parts.slice(i, i + n).map((x, j) => draw(x, i + j))}</CardRow> : draw(part, i)
      })}
    </Host.Provider>
  )
}

const CARDS = new Set(['card', 'customer', 'product', 'order', 'shipment', 'person', 'figure', 'image'])

/**
 * Three small cards or more one after the other go side by side in one row to scroll, so they do not fill the answer:
 * how many the row that starts at each part has, 0 for the parts in a row, undefined for any other.
 */
export function cardRows(parts: Part[]): Array<number | undefined> {
  const out: Array<number | undefined> = parts.map(() => undefined)
  const small = (p: Part | undefined) => p?.kind === 'component' && CARDS.has(p.component)
  for (let i = 0; i < parts.length; i++) {
    let n = 0
    while (small(parts[i + n])) n++
    if (n > 2) out.fill(0, i, i + n)[i] = n
    i += Math.max(0, n - 1)
  }
  return out
}

function CardRow({ n, children }: { n: number; children: ComponentChildren }) {
  const { s } = useUi()
  return (
    <div class="cardrow" part="component-row" role="group" tabIndex={0} aria-label={fill(s.cardRow, { n: String(n) })}>
      {children}
    </div>
  )
}

/** What the agent drew, beside the voice: a chart, a diagram or a component of the latest answer. */
export function VisualPart({ p, c, st, busy }: { p: Part; c: Controller; st: ControllerState; busy: boolean }): VNode | null {
  if (p.kind === 'chart') return <ChartView chart={p.chart} />
  if (p.kind === 'diagram') return <DiagramView diagram={p.diagram} />
  if (p.kind !== 'component') return null
  return (
    <Host.Provider value={{ send: (text, files) => c.send(text, false, files, true), busy, closed: false, files: st.files, dense: true }}>
      <ComponentView part={p} callId={p.id} />
    </Host.Provider>
  )
}

function visualTitle(p: Part): string {
  if (p.kind === 'chart') return p.chart.title
  if (p.kind === 'diagram') return p.diagram.title
  const t = p.kind === 'component' ? (p.props.title ?? p.props.label ?? p.props.name) : ''
  return typeof t === 'string' ? t : ''
}

/** A step of the thread: a tool line (not one the page draws with its own card) or a page move. */
function isStep(part: Part, ownCard: ((name: string) => unknown) | undefined): boolean {
  return part.kind === 'navigate' || (part.kind === 'tool' && !ownCard?.(part.name))
}

export interface MenuItem {
  id: string
  label: string
  icon: IconName
  part: string
  onSelect: () => void
}

let menus = 0

/**
 * The header menu: a button that opens a short list of actions. Arrow keys, Home and End move between them, Escape
 * closes it and gives the focus back to the button, Tab or a click outside closes it.
 */
export function HeaderMenu({ items, buttonRef }: { items: MenuItem[]; buttonRef: { current: HTMLButtonElement | null } }): VNode {
  const { s } = useUi()
  const [open, setOpen] = useState(false)
  const [id] = useState(() => `ek-menu-${++menus}`)
  const list = useRef<HTMLDivElement>(null)
  const entries = () => [...(list.current?.querySelectorAll<HTMLButtonElement>('[role=menuitem]') ?? [])]
  const close = (focus = true) => {
    setOpen(false)
    if (focus) buttonRef.current?.focus()
  }
  useEffect(() => {
    if (open) entries()[0]?.focus()
  }, [open])
  const onKey = (e: TargetedKeyboardEvent<HTMLDivElement>) => {
    const all = entries()
    const at = all.indexOf((list.current?.getRootNode() as ShadowRoot | Document | undefined)?.activeElement as HTMLButtonElement)
    const go = (i: number) => {
      e.preventDefault()
      all[(i + all.length) % all.length]?.focus()
    }
    if (e.key === 'ArrowDown') go(at + 1)
    else if (e.key === 'ArrowUp') go(at - 1)
    else if (e.key === 'Home') go(0)
    else if (e.key === 'End') go(all.length - 1)
    else if (e.key === 'Escape') {
      e.preventDefault()
      e.stopPropagation()
      close()
    } else if (e.key === 'Tab') close(false)
  }
  return (
    <span
      class="menuwrap"
      onFocusOut={(e) => {
        const to = e.relatedTarget as Node | null
        if (open && to && !e.currentTarget.contains(to)) setOpen(false)
      }}
    >
      <button
        ref={buttonRef}
        type="button"
        class="ib"
        part="header-button menu-button"
        aria-label={s.menu}
        title={s.menu}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => setOpen(!open)}
        onKeyDown={(e) => {
          if (e.key === 'ArrowDown' && !open) {
            e.preventDefault()
            setOpen(true)
          } else if (e.key === 'Escape' && open) {
            e.preventDefault()
            e.stopPropagation()
            close()
          }
        }}
      >
        <Icon d="more" />
      </button>
      {open ? (
        <>
          <div class="scrim" aria-hidden="true" onClick={() => close(false)} />
          <div ref={list} id={id} class="menu" part="menu" role="menu" aria-label={s.menu} onKeyDown={onKey}>
            {items.map((it) => (
              <button
                key={it.id}
                type="button"
                role="menuitem"
                tabIndex={-1}
                part={`menu-item ${it.part}`}
                onClick={() => {
                  setOpen(false)
                  it.onSelect()
                }}
              >
                <Icon d={it.icon} />
                <span>{it.label}</span>
              </button>
            ))}
          </div>
        </>
      ) : null}
    </span>
  )
}

/** The minimized bubble's line: the end of what was said and the start of what follows, at word boundaries. */
export function lineWindow(text: string, cut: number, before = 46, after = 18): { said: string; tosay: string } {
  let said = text.slice(0, cut)
  let tosay = text.slice(cut)
  if (said.length > before) {
    const sp = said.indexOf(' ', said.length - before)
    said = sp < 0 ? said.slice(-before) : said.slice(sp + 1)
  }
  if (tosay.length > after) {
    const sp = tosay.indexOf(' ', after)
    tosay = sp < 0 ? tosay : tosay.slice(0, sp)
  }
  return { said, tosay }
}

/**
 * Beside the launcher while voice goes on with the panel minimized: the status, the line, the latest chart, and the
 * latest answer's file as a download card (it stays while the bubble does: the person may save it after the answer).
 */
function VoiceBubble({
  st,
  chart,
  file,
  onOpen,
  onDownload,
  asks,
}: {
  st: ControllerState
  chart: string | null
  file?: MadeFile | null
  onOpen: () => void
  onDownload?: (file: MadeFile) => Promise<void>
  /** The question or confirmation that waits on the person: answered here, or aloud. */
  asks?: VNode | null
}): VNode {
  const { s } = useUi()
  const phase = stagePhase(st)
  const waiting = phase === 'listening' || phase === 'thinking'
  // A file keeps the bubble wide enough for its card.
  const small = waiting && !file && !asks
  const line = st.line
  const w = phase === 'speaking' && line.text ? lineWindow(line.text, lineCut(line)) : null
  return (
    <div class={`vbubble ${small ? 'small' : ''}`} part="voice-bubble" data-phase={phase}>
      <div class="vst" part="voice-bubble-status">
        <span aria-live="polite">{voiceStatus(s, st, true)}</span>
        {waiting && !st.muted ? (
          <i class="hop" aria-hidden="true">
            <b />
            <b />
            <b />
          </i>
        ) : null}
      </div>
      {phase === 'user' && st.heard ? (
        <p class="vtxt" part="voice-bubble-text">
          <span class="sub heard">{st.heard}</span>
        </p>
      ) : w ? (
        <p class="vtxt" part="voice-bubble-text">
          <span class="said">{w.said}</span>
          <span class="tosay">{w.tosay}</span>
        </p>
      ) : null}
      {chart && phase === 'speaking' ? (
        <div class="vchip" part="voice-bubble-chart">
          <Icon d="chart" size={14} />
          <span class="vct">{chart}</span>
          <button type="button" part="voice-bubble-open" onClick={onOpen}>
            {s.openChart}
          </button>
        </div>
      ) : null}
      {file && onDownload ? (
        <div class="vfile" part="voice-bubble-file">
          <FileCard key={file.id} file={file} onDownload={() => onDownload(file)} />
        </div>
      ) : null}
      {asks ? (
        <div class="vask" part="voice-bubble-ask">
          {asks}
        </div>
      ) : null}
    </div>
  )
}

/** The small mode: the latest answer in a bubble beside the launcher, with everything it carries, and a message box. */
function SmallBubble(p: { m: ChatMessage | undefined; view: Parameters<typeof Parts>[0]['p']; waiting: boolean; error: boolean; onSend: (text: string) => void; onStop: () => void; onClose: () => void }): VNode {
  const { s, names } = useUi()
  const t = (x: string) => fill(x, { title: names.title, app: names.app })
  const [text, setText] = useState('')
  const box = useRef<HTMLInputElement>(null)
  const list = useRef<HTMLDivElement>(null)
  useEffect(() => box.current?.focus({ preventScroll: true }), [])
  useLayoutEffect(() => {
    const el = list.current
    if (el && typeof el.scrollTo === 'function') el.scrollTo({ top: el.scrollHeight })
  }, [p.m])
  const { busy } = p.view
  return (
    <div
      class="vbubble sbubble"
      part="small-bubble"
      role="region"
      aria-label={names.title}
      onKeyDown={(e) => {
        if (e.key !== 'Escape') return
        e.preventDefault()
        e.stopPropagation()
        p.onClose()
      }}
    >
      {p.m || p.waiting || p.error ? (
        <div ref={list} class="slist msg assistant" part="small-answer" aria-live="polite">
          {p.error ? (
            <div class="err" role="alert">
              {s.unreachable}
            </div>
          ) : null}
          {p.m ? <Parts m={p.m} p={p.view} /> : null}
          {p.m && !busy ? <Sources cites={usedCitations(p.m)} /> : null}
          {p.m && !busy ? <NotChecked check={p.m.sourceCheck} /> : null}
          {p.waiting ? <Thinking /> : null}
        </div>
      ) : null}
      <form
        class="sform"
        part="small-composer"
        onSubmit={(e) => {
          e.preventDefault()
          if (busy || !text.trim()) return
          p.onSend(text.trim())
          setText('')
        }}
      >
        <input ref={box} part="small-input" value={text} aria-label={t(s.message)} placeholder={p.m ? s.askMore : t(s.placeholder)} onInput={(e) => setText(e.currentTarget.value)} />
        {busy ? (
          <button type="button" class="cb send" part="small-stop" aria-label={s.stop} onClick={p.onStop}>
            <Icon d="stop" size={14} />
          </button>
        ) : (
          <button type="submit" class="cb send" part="small-send" disabled={!text.trim()} aria-label={s.send}>
            <Icon d="up" />
          </button>
        )}
      </form>
    </div>
  )
}

/** Copies the answer's text as written (Markdown). */
function CopyButton({ m }: { m: ChatMessage }): VNode {
  const { s } = useUi()
  const [done, setDone] = useState(false)
  const copy = () => {
    const text = m.parts.map((p) => (p.kind === 'text' ? p.text : '')).join('').trim()
    void navigator.clipboard?.writeText(text).then(
      () => {
        setDone(true)
        setTimeout(() => setDone(false), 1600)
      },
      () => undefined,
    )
  }
  return (
    <div class="fb" part="copy">
      <button type="button" aria-label={done ? s.copied : s.copy} title={done ? s.copied : s.copy} onClick={copy}>
        <Icon d={done ? 'check' : 'copy'} size={14} />
      </button>
    </div>
  )
}

const QUOTE_CHARS = 400

/** A question about a text of the page: the text quoted over it, and back. */
export const withQuote = (quote: string, text: string): string => `> ${quote}\n\n${text}`
export function splitQuote(text: string): { quote: string | null; text: string } {
  const m = /^> ([^\n]+)\n\n([\s\S]+)$/.exec(text)
  return m ? { quote: m[1] as string, text: m[2] as string } : { quote: null, text }
}

/** The person's words, with the quoted text of the page over them. */
function Said({ text }: { text: string }): VNode {
  const q = splitQuote(text)
  return (
    <>
      {q.quote ? (
        <span class="quoted" part="user-quote">
          {q.quote}
        </span>
      ) : null}
      <span>{q.text}</span>
    </>
  )
}

/** The text selected in the page (outside the component) and where to offer the question about it. */
function useSelection(on: boolean, host: Element | undefined): [{ text: string; x: number; y: number } | null, () => void] {
  const [sel, setSel] = useState<{ text: string; x: number; y: number } | null>(null)
  useEffect(() => {
    if (!on) return
    const read = () =>
      setTimeout(() => {
        const z = document.getSelection()
        const text = z?.toString().replace(/\s+/g, ' ').trim() ?? ''
        if (!z || z.isCollapsed || text.length < 4 || !z.rangeCount || (z.anchorNode && host?.contains(z.anchorNode))) return setSel(null)
        const r = z.getRangeAt(0).getBoundingClientRect()
        setSel({ text: text.slice(0, QUOTE_CHARS), x: Math.min(innerWidth - 90, Math.max(90, r.left + r.width / 2)), y: r.top > 56 ? r.top - 44 : r.bottom + 8 })
      }, 0)
    const hide = () => setSel(null)
    document.addEventListener('pointerup', read)
    document.addEventListener('keyup', read)
    addEventListener('scroll', hide, true)
    return () => {
      document.removeEventListener('pointerup', read)
      document.removeEventListener('keyup', read)
      removeEventListener('scroll', hide, true)
    }
  }, [on, host])
  return [
    sel,
    () => {
      setSel(null)
      document.getSelection()?.removeAllRanges()
    },
  ]
}

/** Animation support: without it (or with reduced motion) every change of view is instant. */
const canMove = () => typeof requestAnimationFrame === 'function' && typeof Element !== 'undefined' && typeof Element.prototype.animate === 'function' && !reducedMotion()

/** Where the focus goes once a view is on screen (`opened`: the composer, unless the person already moved inside). */
type FocusAim = 'opened' | 'voiceButton' | 'voice' | 'launcher'

export function Panel(props: PanelProps): VNode {
  const { controller: c, open, onOpen } = props
  const st = useController(c)
  const { s, names } = useUi()
  const t = (x: string) => fill(x, { title: names.title, app: names.app })
  const [input, setInput] = useState('')
  const attached = useFiles(st.files)
  /** Editing the last question: the next send rewrites it. */
  const [editing, setEditing] = useState(false)
  const rootRef = useRef<HTMLDivElement>(null)
  const panelRef = useRef<HTMLElement>(null)
  const list = useRef<HTMLDivElement>(null)
  const box = useRef<HTMLTextAreaElement>(null)
  const voiceBtn = useRef<HTMLButtonElement>(null)
  const launcher = useRef<HTMLButtonElement>(null)
  const [quote, setQuote] = useState('')
  const [selection, dropSelection] = useSelection(!!props.askSelection, props.host)
  const menuBtn = useRef<HTMLButtonElement | null>(null)
  const launchSlot = useRef<HTMLSpanElement>(null)
  const headSlot = useRef<HTMLSpanElement>(null)
  const centerSlot = useRef<HTMLSpanElement>(null)
  const travel = useRef<TravelHandle | null>(null)
  const aim = useRef<FocusAim | null>(null)
  const [, slotsChanged] = useState(0)
  const ss = st.session
  const busy = ss.busy
  // What a rewrite is replacing is hidden until the service has replaced it (or refused).
  const msgs = ss.messages.filter((m) => !m.replacing)

  // The view: voice started or shown in this panel goes on minimized when the panel closes.
  const own = useRef(false)
  // Voice started from the launcher's own action: it goes on minimized, as if started in the panel.
  const startMini = useRef(false)
  if (!st.voiceOn) own.current = startMini.current
  else if (open || startMini.current) {
    own.current = true
    startMini.current = false
  }
  const target = viewOf(open, st.voiceOn, own.current, props.small)

  const slot = (r: Rest) => (r === 'launcher' ? launchSlot.current : r === 'head' ? headSlot.current : centerSlot.current)
  const [look, setLook] = useState<Look>(() => settled(target))
  const flow = useRef<Flow | null>(null)
  if (!flow.current)
    flow.current = new Flow(target, {
      show: (l) =>
        new Promise<void>((r) => {
          setLook(l)
          setTimeout(r, 0)
        }),
      spot: (r) => spotOf(slot(r)),
      fly: (a, b, ms) => travel.current?.fly(a, b, ms) ?? Promise.resolve(),
      wait: (ms) => new Promise<void>((r) => setTimeout(r, ms)),
      motion: canMove,
    })
  // Changes that arrive together (voice stops and the panel closes, in two renders) make one transition: the timer
  // reads the latest view when it fires.
  const latest = useRef(target)
  latest.current = target
  useEffect(() => {
    const id = setTimeout(() => flow.current?.go(latest.current), 0)
    return () => clearTimeout(id)
  }, [target])
  const onView = props.onView
  useEffect(() => onView?.(target), [target, onView])
  const onOrb = props.onOrb
  useEffect(() => onOrb?.(look.orb), [look.orb, onOrb])

  // Where the focus goes after a change of view, once the place is on screen.
  const prev = useRef(target)
  useEffect(() => {
    const was = prev.current
    prev.current = target
    if (was === target) return
    const inside = !!(rootRef.current?.getRootNode() as ShadowRoot | Document | undefined)?.activeElement
    if (target === 'chat') aim.current = was === 'voice' ? 'voiceButton' : 'opened'
    else if (target === 'voice') aim.current = 'voice'
    else if (target === 'small') aim.current = null
    else aim.current = inside || was === 'minimized' ? 'launcher' : null
  }, [target])
  useEffect(() => {
    const a = aim.current
    if (!a) return
    let el: HTMLElement | null | undefined = null
    if (a === 'launcher') el = look.box === 'none' ? launcher.current : null
    else if ((look.box === 'open' || look.box === 'in') && look.layer === (a === 'voice' ? 'voice' : 'chat'))
      el = a === 'opened' ? box.current : a === 'voiceButton' ? voiceBtn.current : panelRef.current?.querySelector<HTMLElement>('.layer.voice [part~="stage-controls"] button')
    if (!el) return
    aim.current = null
    const now = (rootRef.current?.getRootNode() as ShadowRoot | Document | undefined)?.activeElement
    if (a === 'opened' && now && now !== launcher.current && panelRef.current?.contains(now)) return
    el.focus()
  }, [look])

  // A slotted launcher, avatar or stage orb stands in for the orb where it rests; a slotted `orb` replaces it. The
  // host's children are watched too: a slot that is not rendered yet fires no slotchange.
  useEffect(() => {
    const r = rootRef.current
    const on = () => slotsChanged((n) => n + 1)
    r?.addEventListener('slotchange', on)
    const host = props.host ?? (r?.getRootNode() as ShadowRoot | undefined)?.host
    // Children added or removed, or a child's slot changed; not what happens inside a slotted element.
    const watch =
      host && typeof MutationObserver === 'function'
        ? new MutationObserver((recs) => {
            if (recs.some((m) => m.target === host || m.type === 'attributes')) on()
          })
        : null
    if (host) watch?.observe(host, { childList: true, subtree: true, attributes: true, attributeFilter: ['slot'] })
    // The first render ran before the root existed: read the slots again now.
    on()
    return () => {
      r?.removeEventListener('slotchange', on)
      watch?.disconnect()
    }
  }, [props.host])
  const slotted = (name: string) => {
    const host = props.host ?? (rootRef.current?.getRootNode() as ShadowRoot | undefined)?.host
    return !!host && [...host.children].some((e) => e.getAttribute('slot') === name)
  }
  const custom = (r: Look['orb']) => (r === 'launcher' ? slotted('launcher') : r === 'head' ? !!props.logo || slotted('avatar') : r === 'center' ? slotted('stage-orb') : false)

  useEffect(() => {
    if (props.voice) c.prepare()
  }, [props.voice, c])
  useEffect(() => {
    if (open) void c.open()
  }, [open, c])
  useEffect(() => {
    if (st.dictating) setInput(st.dictated)
  }, [st.dictated, st.dictating])
  const shown = look.box !== 'none'
  useLayoutEffect(() => {
    const el = list.current
    if (el && typeof el.scrollTo === 'function') el.scrollTo({ top: el.scrollHeight })
  }, [msgs, shown, st.memoryView, ss.followUps])

  const submit = (e?: Event) => {
    e?.preventDefault()
    const words = input.trim()
    if (!words || busy) return
    const text = quote && !editing ? withQuote(quote, words) : words
    setInput('')
    setQuote('')
    if (editing) {
      setEditing(false)
      void c.rewrite(text)
    } else {
      // The files leave the composer with the message, and come back if the service refused it or was not reached.
      const sent = attached.files
      attached.clear()
      const back = () => {
        if (sent.length) attached.restore(sent)
      }
      void c.send(text, false, sent).then((ok) => {
        if (!ok) back()
      }, back)
    }
  }
  const onLink = (e: TargetedMouseEvent<HTMLDivElement>) => {
    const a = (e.target as HTMLElement).closest?.('a')
    if (!a) return
    const href = a.getAttribute('href') ?? ''
    if (href.startsWith('/') && !href.startsWith('//')) {
      e.preventDefault()
      props.onNavigate(href)
    }
  }
  const leaveVoice = () => void c.stopVoice()
  const closePanel = () => {
    if (st.voiceOn) void c.stopVoice()
    onOpen(false)
  }
  const phaseText = st.voiceOn ? voiceStatus(s, st) : busy ? s.working : s.tagline
  const voiceTitle = st.support === 'unsupported' ? s.recognitionUnsupported : st.support === 'downloadable' ? s.recognitionDownloadable : ''
  const noSpeech = st.support === 'unsupported' || st.support === 'checking'
  const openAsk = ss.openAsk?.askId ?? null
  const last = msgs.at(-1)
  // An answer that arrived while the panel was closed: a dot on the launcher until it opens.
  const [unread, setUnread] = useState(false)
  useEffect(() => c.session.on('done', () => setUnread(latest.current === 'closed')), [c])
  useEffect(() => {
    if (target !== 'closed') setUnread(false)
  }, [target])
  const waiting = busy && (!last || last.role === 'user' || last.parts.length === 0)
  const view = { busy, openAsk, c, st, keyTarget: props.keyTarget, freeAnswer: props.freeAnswer }
  // What waits on the person, for the bubble of minimized voice.
  const asks = (last?.role === 'assistant' ? last.parts : []).filter((p) => (p.kind === 'ask' && p.askId === openAsk) || (p.kind === 'confirm' && p.state === 'open'))
  const visuals = (() => {
    const a = [...msgs].reverse().find((m) => m.role === 'assistant')
    return (a?.parts ?? []).filter((p) => p.kind === 'chart' || p.kind === 'diagram' || p.kind === 'component').slice(-2)
  })()
  const cards = visuals.length
    ? visuals.map((p, i) => (
        <div key={i} class="vcard" part="stage-card">
          <VisualPart p={p} c={c} st={st} busy={busy} />
        </div>
      ))
    : null
  // The latest answer's files: a voice turn shows them as download cards too (stage and bubble).
  const files = (() => {
    const a = [...msgs].reverse().find((m) => m.role === 'assistant')
    return (a?.parts ?? []).flatMap((p) => (p.kind === 'file' ? [p.file] : []))
  })()
  const fileCards = files.length
    ? files.slice(-2).map((f) => (
        <div key={f.id} class="vcard" part="stage-card">
          <FileCard file={f} onDownload={() => c.session.downloadFile(f)} />
        </div>
      ))
    : null
  const lastVisual = visuals.at(-1)
  const chartTitle = lastVisual ? visualTitle(lastVisual) || s.details : null

  const mem = st.memory
  const menu: MenuItem[] = [
    ...(mem && mem.mode !== 'off'
      ? [{ id: 'memory', label: t(s.memoryMenu), icon: 'memory' as const, part: 'memory-menu-item', onSelect: () => void c.openMemory() }]
      : []),
    ...(st.connections?.length
      ? [{ id: 'connections', label: s.connectionsMenu, icon: 'link' as const, part: 'connections-menu-item', onSelect: () => void c.openConnections() }]
      : []),
    ...(props.onLayout
      ? (['side', 'wide'] as const).map((l) => {
          const on = props.layout === l
          return { id: l as string, label: on ? s.layoutFloat : l === 'side' ? s.layoutSide : s.layoutWide, icon: on ? ('float' as const) : l, part: 'layout-menu-item', onSelect: () => props.onLayout?.(on ? 'float' : l) }
        })
      : []),
    ...(props.onSmall ? [{ id: 'small', label: s.smallHint, icon: 'mini' as const, part: 'small-menu-item', onSelect: () => props.onSmall?.(true) }] : []),
  ]
  const closeMemory = () => {
    c.closeMemory()
    setTimeout(() => (menuBtn.current ?? box.current)?.focus(), 0)
  }
  const closeConnections = () => {
    c.closeConnections()
    setTimeout(() => (menuBtn.current ?? box.current)?.focus(), 0)
  }
  const answered = msgs.some((m) => m.role === 'assistant' && m.parts.some((p) => p.kind === 'text'))
  const askMemory = !!mem?.ask && mem.mode === 'ask' && !st.memoryAnswered && answered && !busy && !st.voiceOn
  const voiceLayer = look.layer === 'voice'
  const phase = stagePhase(st)
  const here = (r: Rest) => (look.orb === r ? '' : undefined)

  return (
    // The empty title keeps the host's `title` (the assistant's name) from being a tooltip over the whole panel.
    <div ref={rootRef} class="root" title="" data-view={target}>
      <div class="dock" part="dock" data-mini={look.bubble ? '' : undefined} data-idle={target === 'closed' ? '' : undefined}>
        {look.bubble && target === 'small' ? (
          <SmallBubble
            m={last?.role === 'assistant' ? last : undefined}
            view={{ ...view, steps: 'compact' }}
            waiting={waiting}
            error={!!st.error}
            onSend={(text) => void c.send(text)}
            onStop={() => void c.stop()}
            onClose={() => props.onSmall?.(false)}
          />
        ) : look.bubble && st.voiceOn ? (
          <VoiceBubble
            st={st}
            asks={asks.length && last ? <Parts m={{ ...last, parts: asks, citations: [] }} p={view} /> : null}
            chart={chartTitle} file={files.at(-1) ?? null} onOpen={() => onOpen(true)} onDownload={(f) => c.session.downloadFile(f)} />
        ) : null}
        <button
          ref={launcher}
          type="button"
          class={`launcher ${open ? 'is-open' : ''}`}
          part="launcher"
          data-hidden={shown ? '' : undefined}
          aria-label={open ? s.close : target === 'minimized' || target === 'small' ? s.restoreHint : unread ? `${t(s.open)}. ${s.answerReady}` : t(s.open)}
          aria-expanded={open}
          title={target === 'minimized' ? s.restoreHint : names.title}
          onClick={() => onOpen(!open)}
        >
          <span ref={launchSlot} class="oslot launch" part="orb-slot" data-rest="launcher" data-here={here('launcher')}>
            <slot name="launcher" />
          </span>
        </button>
        {look.bubble && st.voiceOn ? (
          <div class="acts" part="voice-actions" role="group" aria-label={s.voiceActions}>
            <button
              type="button"
              class={`ab ${st.muted ? 'muted' : ''}`}
              part="voice-action mute-action"
              aria-pressed={st.muted}
              aria-label={st.muted ? s.unmute : s.mute}
              title={st.muted ? s.unmute : s.mute}
              onClick={() => c.setMuted(!st.muted)}
            >
              <Icon d="mic" />
            </button>
            <button type="button" class="ab" part="voice-action restore-action" aria-label={s.restoreHint} title={s.restoreHint} onClick={() => onOpen(true)}>
              <Icon d="restore" />
            </button>
            <button type="button" class="ab fin" part="voice-action end-action" aria-label={s.endVoice} title={s.endVoice} onClick={() => void c.stopVoice()}>
              <Icon d="x" />
            </button>
          </div>
        ) : target === 'closed' || target === 'small' ? (
          <div class="acts" part="launcher-actions" role="group" aria-label={t(s.launcherActions)}>
            {noSpeech || !props.voice ? null : (
              <button
                type="button"
                class="ab"
                part="voice-mini-action"
                // The session says which voice engine it uses: read it before the click needs it.
                onPointerEnter={() => void c.open()}
                onFocus={() => void c.open()}
                aria-label={t(s.voiceModeHint)}
                title={t(s.voiceModeHint)}
                onClick={() => {
                  // From the click itself (audio needs the gesture); a refusal leaves the launcher as it was.
                  startMini.current = true
                  void c.toggleVoice().finally(() => {
                    if (!c.state.voiceOn) startMini.current = false
                  })
                }}
              >
                <Icon d="wave" />
              </button>
            )}
            {target === 'small' ? (
              <>
                <button type="button" class="ab" part="restore-action" aria-label={s.restoreHint} title={s.restoreHint} onClick={() => onOpen(true)}>
                  <Icon d="restore" />
                </button>
                <button type="button" class="ab fin" part="close-small-action" aria-label={s.closeSmall} title={s.closeSmall} onClick={() => props.onSmall?.(false)}>
                  <Icon d="x" />
                </button>
              </>
            ) : props.onSmall ? (
              <button type="button" class="ab" part="small-action" aria-label={s.small} title={s.small} onClick={() => props.onSmall?.(true)}>
                <Icon d="keyboard" />
              </button>
            ) : null}
          </div>
        ) : null}
      </div>
      {unread && target === 'closed' ? <i class="unread" part="unread" aria-hidden="true" /> : null}
      {selection ? (
        <button
          type="button"
          class="asksel"
          part="ask-selection"
          style={{ left: `${selection.x}px`, top: `${selection.y}px` }}
          onClick={() => {
            setQuote(selection.text)
            dropSelection()
            onOpen(true)
            box.current?.focus()
          }}
        >
          <Icon d="chat" size={15} />
          {t(s.askSelection)}
        </button>
      ) : null}
      {shown ? (
        <section
          ref={panelRef}
          class="panel"
          part="panel"
          {...(props.layout === 'page' ? { role: 'region' } : { role: 'dialog', 'aria-modal': 'false' })}
          aria-labelledby="ek-title"
          data-box={look.box}
          data-layer={look.layer}
          inert={look.box === 'pre' || look.box === 'out'}
        >
          {props.layout === 'side' && props.onWidth ? <Edge onWidth={props.onWidth} left={props.host?.getAttribute('position') === 'bottom-left'} /> : null}
          <div class="aurora" part="aurora" aria-hidden="true">
            <i />
            <i />
            <i />
          </div>
          <header part="header">
            <span ref={headSlot} class="oslot head" part="orb-slot" data-rest="head" data-here={here('head')}>
              <slot name="avatar">{props.logo ? <img class="logo" part="avatar" src={props.logo} alt="" /> : null}</slot>
            </span>
            <div class="ht">
              {c.hasHistory && !voiceLayer ? (
                <button type="button" class="title tbtn" part="history-button" aria-label={`${names.title}. ${s.history}`} title={s.history} aria-expanded={!!st.history} onClick={() => void c.toggleHistory()}>
                  <span id="ek-title" part="title">
                    {names.title}
                  </span>
                  <Icon d="down" size={14} />
                </button>
              ) : (
                <div id="ek-title" class="title" part="title">
                  {names.title}
                </div>
              )}
              <div class="sub tag" part="tagline" aria-live="polite">
                {phaseText}
              </div>
            </div>
            {ss.usage && !voiceLayer ? <UsageRing usage={ss.usage} /> : null}
            <div class="hb" part="header-buttons">
              {voiceLayer ? props.layout === 'page' ? null : (
                <button type="button" class="ib min" part="header-button minimize-button" aria-label={s.minimize} title={s.minimizeHint} onClick={() => onOpen(false)}>
                  <Icon d="minimize" />
                </button>
              ) : (
                <>
                  {menu.length ? <HeaderMenu items={menu} buttonRef={menuBtn} /> : null}
                  <button
                    type="button"
                    class="ib"
                    part="header-button new-button"
                    aria-label={s.newChat}
                    onClick={() => {
                      if (st.memoryView) c.closeMemory()
                      if (st.connectionsView) c.closeConnections()
                      void c.newConversation()
                      box.current?.focus()
                    }}
                  >
                    <Icon d="plus" />
                  </button>
                </>
              )}
              {props.layout === 'page' ? null : (
                <button type="button" class="ib" part="header-button close-button" aria-label={s.close} onClick={closePanel}>
                  <Icon d="x" />
                </button>
              )}
            </div>
          </header>

          <div class="body">
            <div class="layer chat" inert={voiceLayer}>
              {st.history ? (
                <nav class="history" part="history" aria-label={s.history}>
                  {st.history.length === 0 ? (
                    <p class="sub">{s.noHistory}</p>
                  ) : (
                    st.history.map((h) => (
                      <button
                        key={h.id}
                        type="button"
                        part="history-item"
                        aria-current={h.id === ss.conversationId ? 'true' : undefined}
                        onClick={() => {
                          if (st.memoryView) c.closeMemory()
                          if (st.connectionsView) c.closeConnections()
                          void c.switchTo(h.id)
                        }}
                      >
                        {h.title || s.untitled}
                      </button>
                    ))
                  )}
                </nav>
              ) : null}

              {st.memoryView ? (
                <MemoryView controller={c} state={st} onClose={closeMemory} />
              ) : st.connectionsView ? (
                <ConnectionsView controller={c} state={st} onClose={closeConnections} />
              ) : (
                <>
                  <div ref={list} class="list" part="messages" role="log" aria-live="polite" aria-relevant="additions" onClick={onLink}>
                    {msgs.length === 0 ? (
                      <div class="starters" part="starters">
                        {props.greeting ? (
                          <h2 class="greet" part="greeting">
                            {props.greeting}
                          </h2>
                        ) : null}
                        <slot name="empty" />
                        {st.error ? (
                          <div class="err" role="alert">
                            {s.unreachable}
                          </div>
                        ) : null}
                        {st.suggestions.map((q) => (
                          <button key={q} type="button" class="starter" part="starter" onClick={() => void c.send(q, false, [], true)}>
                            {q}
                          </button>
                        ))}
                      </div>
                    ) : (
                      msgs.map((m) => waiting && m === last && m.role === 'assistant' ? null : (
                        <div key={m.id} class={`msg ${m.role}`} part={`message ${m.role}-message`}>
                          {m.role === 'user' ? (
                            // A chosen option is the person's message like a typed one, and looks the same.
                            <>
                              <div class="bubble" part="user-bubble" data-answer={m.answer ? '' : undefined}>
                                <MessageFiles items={m.attachments} c={c} />
                                {m.parts.map((p, i) => (p.kind === 'text' ? <Said key={i} text={p.text} /> : null))}
                              </div>
                              {m.rewritable && !m.answer && !busy && !editing ? (
                                <div class="fb" part="edit-message">
                                  <button
                                    type="button"
                                    aria-label={s.edit}
                                    onClick={() => {
                                      setEditing(true)
                                      setInput(m.parts.map((p) => (p.kind === 'text' ? p.text : '')).join(''))
                                      box.current?.focus()
                                    }}
                                  >
                                    <Icon d="edit" size={14} />
                                  </button>
                                </div>
                              ) : null}
                            </>
                          ) : (
                            <>
                              <Parts m={m} p={{ ...view, steps: props.steps, next: msgs.slice(msgs.findIndex((x) => x.id === m.id)).find((x) => x.role === 'user') }} />
                              {busy && m === last ? null : <Sources cites={usedCitations(m)} />}
                              <NotChecked check={m.sourceCheck} />
                              <div class="fbrow">
                              {!(busy && m === last) && m.parts.some((p) => p.kind === 'text') ? <CopyButton m={m} /> : null}
                              {m.regenerable && !busy && props.regenerate !== false ? (
                                <div class="fb" part="regenerate">
                                  <button type="button" aria-label={s.regenerate} onClick={() => void c.session.regenerate()}>
                                    <Icon d="again" size={14} />
                                  </button>
                                </div>
                              ) : null}
                              {m.messageId && !busy && m.parts.some((p) => p.kind === 'text') ? (
                                <div class="fb" part="feedback">
                                  <button type="button" aria-label={s.helpful} aria-pressed={m.feedback === 1} onClick={() => void c.session.feedback(m.messageId as string, m.feedback === 1 ? null : 1)}>
                                    <Icon d="thumbUp" size={14} />
                                  </button>
                                  <button type="button" aria-label={s.notHelpful} aria-pressed={m.feedback === -1} onClick={() => void c.session.feedback(m.messageId as string, m.feedback === -1 ? null : -1)}>
                                    <Icon d="thumbDown" size={14} />
                                  </button>
                                </div>
                              ) : null}
                              </div>
                            </>
                          )}
                        </div>
                      ))
                    )}
                    {waiting ? (
                      <Thinking />
                    ) : null}
                    {ss.followUps?.items.length && !busy && !editing && last?.role === 'assistant' ? (
                      <div class="after" part="follow-ups" role="group" aria-label={s.followUps} aria-live="off">
                        {ss.followUps.items.map((q) => (
                          <button key={q} type="button" class="starter" part="follow-up" onClick={() => void c.send(q, false, [], true)}>
                            {q}
                          </button>
                        ))}
                      </div>
                    ) : null}
                  </div>

                  {st.installing !== 'no' ? (
                    <div class="notice" part="notice" role="status" aria-live="polite">
                      {st.installing === 'downloading' ? <span class="spin" aria-hidden="true" /> : null}
                      <span>{st.installing === 'downloading' ? s.recognitionDownloading : st.installing === 'done' ? s.recognitionReady : s.recognitionFailed}</span>
                    </div>
                  ) : null}
                  {askMemory ? <MemoryAsk c={c} /> : null}
                  {st.memoryNote ? (
                    <div class="notice" part="notice memory-note" role="status" aria-live="polite">
                      <span>{st.memoryNote === 'on' ? s.memoryOnNote : s.memoryOffNote}</span>
                    </div>
                  ) : null}
                  {editing ? (
                    <div class="notice" part="notice editing" role="status">
                      <span>{s.editing}</span>
                      <button
                        type="button"
                        class="chip"
                        onClick={() => {
                          setEditing(false)
                          setInput('')
                        }}
                      >
                        {s.cancelEdit}
                      </button>
                    </div>
                  ) : null}
                  {props.developer && st.developer ? <DeveloperPanel c={c} /> : null}
                  <form
                    class="composer"
                    part="composer"
                    onSubmit={submit}
                    onDragOver={(e) => st.files && e.preventDefault()}
                    onDrop={(e) => {
                      if (!st.files || editing) return
                      e.preventDefault()
                      attached.add(e.dataTransfer?.files)
                    }}
                  >
                    {editing ? null : <Previews files={attached.files} error={attached.error} onRemove={attached.remove} />}
                    <div class="field" part="field">
                      {quote && !editing ? (
                        <div class="quote" part="quote">
                          <span>{quote}</span>
                          <button type="button" class="ib" aria-label={s.removeQuote} title={s.removeQuote} onClick={() => setQuote('')}>
                            <Icon d="x" size={13} />
                          </button>
                        </div>
                      ) : null}
                      <textarea
                        ref={box}
                        data-evokai="composer"
                        part="input"
                        value={input}
                        rows={1}
                        aria-label={t(s.message)}
                        placeholder={st.dictating ? s.placeholderDictating : t(s.placeholder)}
                        onInput={(e) => setInput(e.currentTarget.value)}
                        onPaste={(e) => {
                          const pasted = e.clipboardData?.files
                          if (!st.files || editing || !pasted?.length) return
                          e.preventDefault()
                          attached.add(pasted)
                        }}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
                            e.preventDefault()
                            submit()
                          }
                        }}
                      />
                      {st.files && !editing ? <AttachButton offer={st.files} onFiles={attached.add} /> : null}
                      <button
                        type="button"
                        class={`cb ${st.dictating ? 'on' : ''}`}
                        part="composer-button dictate-button"
                        disabled={noSpeech}
                        aria-pressed={st.dictating}
                        aria-label={st.dictating ? s.stopDictation : s.dictate}
                        title={voiceTitle || (st.dictating ? s.stopDictation : s.dictate)}
                        onClick={() => void c.toggleDictation(input)}
                      >
                        <Icon d="mic" />
                      </button>
                      {props.voice && !busy && (!input.trim() || st.voiceOn) ? (
                        <button
                          ref={voiceBtn}
                          type="button"
                          class={`cb ${noSpeech && !st.voiceOn ? '' : 'on'}`}
                          part="composer-button voice-button"
                          disabled={noSpeech && c.session.voiceEngine === 'browser'}
                          aria-pressed={st.voiceOn}
                          aria-label={st.voiceOn ? s.leaveVoice : s.voiceMode}
                          title={voiceTitle || (st.voiceOn ? s.leaveVoice : t(s.voiceModeHint))}
                          onClick={() => void c.toggleVoice()}
                        >
                          <Icon d="wave" />
                        </button>
                      ) : null}
                      {busy ? (
                        <button type="button" class="cb send" part="composer-button send-button stop-button" aria-label={s.stop} onClick={() => void c.stop()}>
                          <Icon d="stop" size={14} />
                        </button>
                      ) : props.voice && !noSpeech && !input.trim() ? null : (
                        <button type="submit" class="cb send" part="composer-button send-button" disabled={!input.trim()} aria-label={s.send}>
                          <Icon d="up" />
                        </button>
                      )}
                    </div>
                  </form>
                </>
              )}
            </div>

            <div
              class="layer voice"
              part="stage"
              data-phase={phase}
              role="group"
              aria-label={t(s.voiceDialog)}
              inert={!voiceLayer}
              onKeyDown={(e) => {
                if (e.key === 'Escape') {
                  e.preventDefault()
                  leaveVoice()
                }
              }}
            >
              <div class="stagebox">
                <span ref={centerSlot} class="oslot mid" part="stage-orb orb-slot" data-rest="center" data-here={here('center')}>
                  <slot name="stage-orb" />
                </span>
                <div class="status" part="stage-status" aria-live="polite">
                  {voiceLayer ? voiceStatus(s, st, true) : ''}
                </div>
                {st.voiceOn && st.noVoice ? (
                  <p class="sub vnote" part="stage-notice" role="status">
                    {s.speechUnavailable}
                  </p>
                ) : null}
                {voiceLayer ? <Subtitles st={st} /> : <p class="subtitles" part="subtitles" />}
                {voiceLayer && (cards || fileCards) ? (
                  <div class="vcards" part="stage-cards" role="group" aria-label={s.details}>
                    {cards}
                    {fileCards}
                  </div>
                ) : null}
              </div>
              <VoiceControls controller={c} state={st} size={18} onEnd={leaveVoice} />
            </div>
          </div>
        </section>
      ) : null}
      <TravelOrb
        handle={travel}
        controller={c}
        at={look.orb}
        find={slot}
        frozen={look.box === 'pre' || look.box === 'in' || look.box === 'out'}
        hidden={custom(look.orb)}
        phase={st.voiceOn ? phase : 'idle'}
        busy={busy || ss.phase === 'speaking'}
        muted={st.muted || !st.micOpen}
        colors={props.orb}
        custom={slotted('orb')}
        images={props.images}
        state={props.state ?? 'idle'}
      />
    </div>
  )
}

const EDGE_MIN = 360
const EDGE_MAX = 720

/** The panel's edge beside the page: dragged, or moved with the arrow keys. */
function Edge({ onWidth, left }: { onWidth: (px: number) => void; left: boolean }): VNode {
  const { s } = useUi()
  const set = (px: number) => onWidth(Math.round(Math.min(EDGE_MAX, innerWidth - 320, Math.max(EDGE_MIN, px))))
  return (
    <div
      class="edge"
      part="edge"
      role="separator"
      aria-orientation="vertical"
      aria-label={s.panelWidth}
      tabIndex={0}
      onPointerDown={(e) => {
        e.preventDefault()
        const move = (z: PointerEvent) => set(left ? z.clientX : innerWidth - z.clientX)
        const up = () => {
          removeEventListener('pointermove', move)
          removeEventListener('pointerup', up)
        }
        addEventListener('pointermove', move)
        addEventListener('pointerup', up)
      }}
      onKeyDown={(e) => {
        const by = e.key === 'ArrowLeft' ? 24 : e.key === 'ArrowRight' ? -24 : 0
        if (!by) return
        e.preventDefault()
        set((e.currentTarget.parentElement as HTMLElement).offsetWidth + (left ? -by : by))
      }}
    />
  )
}
