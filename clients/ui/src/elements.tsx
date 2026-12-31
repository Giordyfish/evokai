/**
 * The Web Components: `<evokai-chat>` (the launcher and the chat panel, with voice mode) and `<evokai-voice>` (the
 * voice stage on its own). Each renders in its own shadow root; configuration comes from attributes (strings) and
 * properties (functions and objects).
 */
import { render, type VNode } from 'preact'

import { bindForm, localePack, type ClientToolHandler, type CreateVoiceOptions, type EvokaiSession, type FetchLike, type PageContext, type PageForm, type SessionEvent, type TokenInfo, type TokenRequestContext } from '@evokai/evokai-client/browser'
import { type ChatState, chatState, fromEvent } from './chatstate'
import { Ui, defaultFormat, type ToolRenderer, type UiContext, type ValueFormatter } from './context'
import { Controller, type ConversationItem } from './controller'
import { formBySelector, mark, readPage, showOnPage, type MarkOptions, type ShowArgs } from './page'
import { Panel, useController, VisualPart, type Layout } from './panel'
import { VoiceStage } from './stage'
import { baseCss } from './styles'
import { stringsFor, type Strings } from './strings'
import { orbColors, orbImages, resolveTheme, themeVars, type Theme } from './theme'

const CONFIG = ['base-url', 'token-url', 'conversations-url', 'locale', 'storage-key', 'page-context', 'page-selector'] as const
const LOOK = ['theme', 'title', 'app-name', 'voice', 'regenerate', 'free-answer', 'steps', 'scheme', 'position', 'shortcut', 'open', 'unstyled', 'orb-images', 'small', 'layout', 'layout-switch', 'greeting', 'ask-selection', 'page-tools', 'form-selector', 'developer'] as const

// Outside a browser (server rendering) the module still loads; the elements are only defined in a browser.
const HTMLBase: typeof HTMLElement = typeof HTMLElement === 'undefined' ? (Object as unknown as typeof HTMLElement) : HTMLElement

/** What both elements share: configuration, theme, texts, the controller and the shadow root. */
abstract class EvokaiBase extends HTMLBase {
  static get observedAttributes(): string[] {
    return [...CONFIG, ...LOOK]
  }

  /** Your backend's token function (instead of `token-url`). */
  getToken?: (ctx: TokenRequestContext) => TokenInfo | Promise<TokenInfo>
  /** A session you created (instead of `base-url` + `token-url`). */
  session?: EvokaiSession
  /** The user's conversations (instead of `conversations-url`). */
  listConversations?: () => Promise<ConversationItem[]>
  /** What the user is looking at, sent with each message; null sends nothing. */
  getPage?: (() => PageContext | null | undefined) | null
  /** Voice options for the client's engine (microphone sound, rate, barge-in). */
  voiceOptions?: CreateVoiceOptions
  /** Labels for tool activity, by tool name (or a function). */
  toolLabels?: Record<string, string> | ((name: string) => string | null | undefined)
  /**
   * Your own cards for tools, by tool name: `(part) => HTMLElement | null` draws that tool's activity or result in the
   * chat instead of the default line (server, MCP and client tools alike; `ui_chart` and `ui_diagram` replace the
   * built-in visuals). A part carries only what the events carry: a client tool's arguments and result, a server
   * tool's name and status. Return null to keep the default.
   */
  toolRenderers?: Record<string, ToolRenderer>
  /** How chart values are written (default: plain numbers, `pct` with %). */
  formatValue?: ValueFormatter
  /** The fetch used for Evokai and your token and conversation endpoints (default: the global one). */
  fetcher?: FetchLike
  protected root: ShadowRoot | null = null
  protected mount: HTMLDivElement | null = null
  private base: HTMLStyleElement | null = null
  private skinEl: HTMLStyleElement | null = null
  /** The constructed stylesheets that stand in for the two elements where the page forbids them. */
  private sheets = new Map<HTMLStyleElement, CSSStyleSheet>()
  private skin_: string | string[] | null = null
  private icons_: Partial<Record<string, string>> | null = null
  private watched: Controller | null = null
  private unwatch: (() => void) | null = null
  private state_: ChatState = 'idle'
  private controller_: Controller | null = null
  private configKey = ''
  private theme_: Theme | string | null = null
  private strings_: Partial<Strings> | null = null
  private tools_: Record<string, ClientToolHandler> | null = null
  private form_: PageForm | HTMLFormElement | null = null
  /** The form the element gave its session. */
  private given: PageForm | null = null
  private selected: { selector: string; form: PageForm } | null = null
  private unhandle: Array<() => void> = []
  private scheduled = false

  /**
   * Your custom client tools, by name (`docs/client-tools.md`): each function gets the call's arguments, and what it
   * returns is the result of a tool that waits.
   */
  get tools(): Record<string, ClientToolHandler> | null {
    return this.tools_
  }

  set tools(v: Record<string, ClientToolHandler> | null) {
    this.tools_ = v
    const c = this.controller_
    if (c) this.handleTools(c.session)
  }

  /**
   * The form of the page the agent helps fill in (its `client_tools.forms`): a `<form>`, or a `PageForm` for one of your
   * own making. `form-selector` names a `<form>` instead, found each time (it may come and go with the page).
   */
  get form(): PageForm | HTMLFormElement | null {
    return this.form_
  }

  set form(v: PageForm | HTMLFormElement | null) {
    // A page that draws again gives the same form again.
    if (v === this.form_) return
    this.form_ = v
    this.given = null
    if (this.controller_) this.bind(this.controller_.session, true)
  }

  /** `always`: also when nothing is set (a form that was taken away). A session of yours keeps the form you gave it. */
  private bind(session: EvokaiSession, always = false): void {
    const selector = this.getAttribute('form-selector')
    if (this.form_) this.given ??= 'nodeType' in this.form_ ? bindForm(this.form_) : this.form_
    else if (selector) {
      if (this.selected?.selector !== selector) this.selected = { selector, form: formBySelector(selector) }
      this.given = this.selected.form
    } else this.given = null
    if (this.given || always) session.setForm(this.given)
  }

  /** The tools the element answers by itself, under yours. */
  protected ownTools(): Record<string, ClientToolHandler> {
    return {}
  }

  protected handleTools(session: EvokaiSession): void {
    for (const off of this.unhandle) off()
    this.unhandle = Object.entries({ ...this.ownTools(), ...this.tools_ }).map(([name, fn]) => session.handleTool(name, fn))
  }

  /** The theme: a preset name (`evokai`) or a `Theme` object. */
  get theme(): Theme | string | null {
    return this.theme_ ?? this.getAttribute('theme')
  }

  set theme(v: Theme | string | null) {
    this.theme_ = v
    this.update()
  }

  /**
   * Your own CSS inside the component (a string or several). It is unlayered, so it always wins over the default look
   * (cascade layer `evokai`) whatever its selectors: target the parts (`[part~="user-bubble"]`), the slots and the
   * host's state (`:host([data-phase=speaking])`). With the `unstyled` attribute the default look is dropped and only
   * the tokens and a reset remain.
   */
  get skin(): string | string[] | null {
    return this.skin_
  }

  set skin(v: string | string[] | null) {
    this.skin_ = v
    this.update()
  }

  /**
   * Replaced icons by name (`history`, `plus`, `x`, `mic`, `wave`, `up`, `stop`, `thumbUp`, `thumbDown`, `more`, `back`,
   * `memory`, `edit`, `trash`, `keyboard`): SVG markup.
   */
  get icons(): Partial<Record<string, string>> | null {
    return this.icons_
  }

  set icons(v: Partial<Record<string, string>> | null) {
    this.icons_ = v
    this.update()
  }

  /** Text overrides (any key of `Strings`). */
  get strings(): Partial<Strings> | null {
    return this.strings_
  }

  set strings(v: Partial<Strings> | null) {
    this.strings_ = v
    this.update()
  }

  /** The controller (created from the configuration); share it with an `<evokai-voice for=...>`. */
  get controller(): Controller | null {
    const key = JSON.stringify([...CONFIG.map((a) => this.getAttribute(a)), !!this.getToken, !!this.session])
    if (this.controller_ && key === this.configKey) return this.controller_
    const base = this.getAttribute('base-url') ?? undefined
    if (!this.session && !(base && (this.getToken || this.getAttribute('token-url')))) return null
    this.controller_?.dispose()
    this.configKey = key
    const page = this.getAttribute('page-context') === 'off' ? null : this.getPage
    const c = new Controller({
      ...(base ? { baseUrl: base } : {}),
      ...(this.getAttribute('token-url') ? { tokenUrl: this.getAttribute('token-url') as string } : {}),
      ...(this.getToken ? { getToken: this.getToken } : {}),
      ...(this.session ? { session: this.session } : {}),
      ...(this.getAttribute('conversations-url') ? { conversationsUrl: this.getAttribute('conversations-url') as string } : {}),
      ...(this.listConversations ? { listConversations: this.listConversations } : {}),
      locale: this.getAttribute('locale') ?? 'en',
      ...(this.hasAttribute('storage-key') ? { storageKey: this.getAttribute('storage-key') ?? '' } : {}),
      ...(page !== undefined ? { getPage: page } : {}),
      ...(this.getAttribute('page-selector') ? { pageSelector: this.getAttribute('page-selector') as string } : {}),
      ...(this.voiceOptions ? { voice: this.voiceOptions } : {}),
      ...(this.fetcher ? { fetch: this.fetcher } : {}),
    })
    c.session.on('*', (e: SessionEvent) => {
      this.dispatchEvent(new CustomEvent('evokai-event', { detail: e, bubbles: true, composed: true }))
      if (e.type === 'navigate') this.navigate(e.path)
    })
    this.handleTools(c.session)
    this.bind(c.session)
    this.controller_ = c
    return c
  }

  set controller(c: Controller | null) {
    this.controller_ = c
    if (c) {
      this.handleTools(c.session)
      this.bind(c.session)
    }
    this.configKey = JSON.stringify([...CONFIG.map((a) => this.getAttribute(a)), !!this.getToken, !!this.session])
    this.update()
  }

  connectedCallback(): void {
    if (!this.root) {
      this.root = this.attachShadow({ mode: 'open' })
      this.base = document.createElement('style')
      this.skinEl = document.createElement('style')
      this.skinEl.setAttribute('data-evokai-skin', '')
      this.mount = document.createElement('div')
      this.mount.setAttribute('part', 'root')
      this.root.append(this.base, this.skinEl, this.mount)
    }
    this.given?.read()
    this.update()
  }

  disconnectedCallback(): void {
    if (this.mount) render(null, this.mount)
    this.unwatch?.()
    this.unwatch = null
    this.watched = null
    // Listened to again when it is read, or when the element comes back.
    this.given?.unbind?.()
  }

  /** The conversation's state in one word (`chatstate.ts`): also `data-state` on the host. */
  get chatState(): ChatState {
    return this.state_
  }

  /** A new state: `data-state` on the host and a `statechange` event (`detail: { state, previous }`). */
  private setState(next: ChatState): void {
    if (next === this.state_) return
    const previous = this.state_
    this.state_ = next
    this.setAttribute('data-state', next)
    // An orb made of images follows the state.
    if (this.hasAttribute('orb-images') || resolveTheme(this.theme).orb?.images) this.update()
    this.dispatchEvent(new CustomEvent('statechange', { detail: { state: next, previous }, bubbles: true, composed: true }))
  }

  /**
   * The conversation's state on the host, for your styles and for slotted content: `data-phase`, `data-busy`,
   * `data-voice`, `data-dictating`, `data-state` (and `data-view` on `<evokai-chat>`).
   */
  private reflect(c: Controller | null): void {
    if (c === this.watched) return
    this.unwatch?.()
    this.watched = c
    this.unwatch = null
    if (!c) return
    const put = (st: Controller['state']) => {
      const phase = st.voiceOn || st.session.busy ? st.session.phase : 'idle'
      if (this.getAttribute('data-phase') !== phase) this.setAttribute('data-phase', phase)
      this.toggleAttribute('data-busy', st.session.busy)
      this.toggleAttribute('data-voice', st.voiceOn)
      this.toggleAttribute('data-dictating', st.dictating)
      this.setState(chatState(this.state_, { phase: st.session.phase, busy: st.session.busy, voiceOn: st.voiceOn, dictating: st.dictating }))
    }
    if (!this.hasAttribute('data-state')) this.setAttribute('data-state', this.state_)
    put(c.state)
    const offState = c.subscribe(put)
    const offEvents = c.session.on('*', (e: SessionEvent) => this.setState(fromEvent(this.state_, e)))
    this.unwatch = () => {
      offState()
      offEvents()
    }
  }

  attributeChangedCallback(name?: string): void {
    if (name === 'form-selector' && this.controller_) this.bind(this.controller_.session, true)
    if (name === 'page-tools' && this.controller_) this.handleTools(this.controller_.session)
    this.update()
  }

  /** Re-render on the next microtask (several changes in a row render once). */
  update(): void {
    if (this.scheduled) return
    this.scheduled = true
    queueMicrotask(() => {
      this.scheduled = false
      if (this.mount && this.isConnected) this.paint()
    })
  }

  /**
   * Write one of the two stylesheets. A page whose Content-Security-Policy has no `style-src 'unsafe-inline'` ignores a
   * `<style>`: the same text then goes in a constructed stylesheet, which the policy allows.
   */
  private dress(el: HTMLStyleElement, css: string): void {
    if (el.textContent === css) return
    el.textContent = css
    const root = this.root
    if (!root || typeof root.adoptedStyleSheets !== 'object') return
    const old = this.sheets.get(el)
    if (!css || el.sheet) {
      if (old) root.adoptedStyleSheets = [...root.adoptedStyleSheets].filter((x) => x !== old)
      this.sheets.delete(el)
      return
    }
    const sheet = old ?? new CSSStyleSheet()
    sheet.replaceSync(css)
    this.sheets.set(el, sheet)
    if (!old) root.adoptedStyleSheets = [...root.adoptedStyleSheets, sheet]
  }

  private paint(): void {
    const css = baseCss(this.hasAttribute('unstyled'))
    if (this.base) this.dress(this.base, css)
    const skin = Array.isArray(this.skin_) ? this.skin_.join('\n') : (this.skin_ ?? '')
    if (this.skinEl) this.dress(this.skinEl, skin)
    this.reflect(this.controller)
    const theme = resolveTheme(this.theme)
    for (const [k, v] of Object.entries(themeVars(theme))) this.style.setProperty(k, v)
    if (theme.scheme && theme.scheme !== 'auto' && !this.hasAttribute('scheme')) this.setAttribute('scheme', theme.scheme)
    if (theme.position && !this.hasAttribute('position')) this.setAttribute('position', theme.position)
    const locale = this.getAttribute('locale') ?? 'en'
    const labels = this.toolLabels
    const ctx: UiContext = {
      s: stringsFor(locale, this.strings_),
      lang: this.controller?.lang ?? localePack(locale).lang,
      fmt: this.formatValue ?? defaultFormat,
      toolLabel: (name) => (typeof labels === 'function' ? labels(name) : labels?.[name]) ?? name,
      names: { title: this.getAttribute('title') ?? 'Assistant', app: this.getAttribute('app-name') ?? '' },
      icons: this.icons_ ?? undefined,
      toolRenderer: (name) => this.toolRenderers?.[name],
    }
    render(<Ui.Provider value={ctx}>{this.view(theme)}</Ui.Provider>, this.mount as HTMLDivElement)
  }

  protected abstract view(theme: Theme): VNode | null

  /** The agent asked to open a page, or an answer's link was clicked: `evokai-navigate` (cancelable), then the page. */
  navigate(path: string): void {
    const ev = new CustomEvent('evokai-navigate', { detail: { path }, bubbles: true, composed: true, cancelable: true })
    if (this.dispatchEvent(ev) && path.startsWith('/') && !path.startsWith('//')) location.assign(path)
  }

  /** Send a message (opens the session if needed). */
  async send(text: string): Promise<void> {
    await this.controller?.open()
    await this.controller?.send(text)
  }
}

/**
 * `<evokai-chat>`: the launcher orb and the chat panel (Ctrl/⌘+J toggles it, Escape closes it), with voice mode inside
 * the panel. Closing the panel while voice is on minimizes it: the conversation goes on in the launcher orb, and
 * `open()` brings it back.
 */
export class EvokaiChatElement extends EvokaiBase {
  private keys = (e: KeyboardEvent) => {
    const key = (this.getAttribute('shortcut') ?? 'j').toLowerCase()
    if (key !== 'none' && (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === key) {
      e.preventDefault()
      this.toggle()
    } else if (e.key === 'Escape' && !e.defaultPrevented && this.isOpen && !this.controller?.state.voiceOn) this.close()
  }

  /** What is on screen, on the host for your styles: `data-view` = `closed`, `chat`, `voice`, `minimized` or `small`. */
  private onView = (view: string) => {
    if (this.getAttribute('data-view') !== view) this.setAttribute('data-view', view)
  }

  /** Where the orb (or what stands in for it) is: `data-orb` = `launcher`, `head`, `center` or `flying`. */
  private onOrb = (at: string) => {
    if (this.getAttribute('data-orb') !== at) this.setAttribute('data-orb', at)
  }

  /** The panel's shape and its width beside the page: the person's last choice, else the `layout` attribute. */
  private shape: { layout?: Layout; width?: number } | null = null

  private get shapeKey(): string {
    const base = this.getAttribute('storage-key') ?? 'evokai'
    return base ? `${base}.layout` : ''
  }

  private chosen(): { layout?: Layout; width?: number } {
    if (!this.shape) {
      this.shape = {}
      try {
        const v: unknown = this.shapeKey ? JSON.parse(localStorage.getItem(this.shapeKey) ?? '{}') : {}
        if (v && typeof v === 'object') this.shape = v
      } catch {
        // No storage, or not ours: the attribute decides.
      }
    }
    return this.shape
  }

  private choose(next: { layout?: Layout; width?: number }): void {
    this.shape = { ...this.chosen(), ...next }
    try {
      if (this.shapeKey) localStorage.setItem(this.shapeKey, JSON.stringify(this.shape))
    } catch {
      // Not remembered.
    }
    this.update()
  }

  /** The panel's shape: `float` over the page (default), `side` beside it, `wide`, or `page` (it fills its own box). */
  get layout(): Layout {
    if (this.getAttribute('layout') === 'page') return 'page'
    const off = this.getAttribute('layout-switch') === 'off'
    const v = (off ? undefined : this.chosen().layout) ?? this.getAttribute('layout')
    return v === 'side' || v === 'wide' ? v : 'float'
  }

  set layout(v: Layout) {
    this.choose({ layout: v })
  }

  /**
   * The room the panel takes from the page beside it, as `--evokai-chat-space` on the document (0 when it floats, is
   * closed or fills a phone) and as an `evokai-layout` event: `body{padding-right:var(--evokai-chat-space,0)}`.
   */
  private space = -1
  private syncShape = (): void => {
    const layout = this.layout
    const width = this.chosen().width ?? 408
    if (this.getAttribute('data-layout') !== layout) this.setAttribute('data-layout', layout)
    this.style.setProperty('--ek-side', `${width}px`)
    const space = this.isConnected && this.isOpen && layout === 'side' && innerWidth > 640 ? width : 0
    if (space === this.space) return
    const first = this.space < 0
    this.space = space
    document.documentElement.style.setProperty('--evokai-chat-space', `${space}px`)
    if (!first) this.dispatchEvent(new CustomEvent('evokai-layout', { detail: { layout, space }, bubbles: true, composed: true }))
  }

  protected override ownTools(): Record<string, ClientToolHandler> {
    if (!this.hasAttribute('page-tools')) return {}
    const root = () => document.querySelector<HTMLElement>(this.getAttribute('page-tools') || 'main') ?? document.body
    return { read_page: () => readPage(root()), show_on_page: (args) => this.show(root(), args) }
  }

  /** On a phone the panel fills the screen: it steps aside, so the person sees the place. */
  private aside(): void {
    if (this.isOpen && innerWidth <= 640) this.minimize()
  }

  private markOptions(label?: string): MarkOptions {
    const cs = getComputedStyle(this)
    const orb = this.root?.querySelector('[part~="orb"]')?.getBoundingClientRect()
    const color = cs.getPropertyValue('--ek-accent').trim()
    const ink = cs.getPropertyValue('--ek-surface').trim()
    return {
      label: label ?? this.getAttribute('title') ?? 'Assistant',
      ...(color ? { color } : {}),
      ...(ink ? { ink } : {}),
      from: orb && orb.width ? { x: orb.left + orb.width / 2, y: orb.top + orb.height / 2 } : null,
    }
  }

  /** Move the view to a text of the page and mark it, or scroll by a screen (the `show_on_page` client tool). */
  show(root: HTMLElement, args: ShowArgs, pane?: HTMLElement | null): ReturnType<typeof showOnPage> {
    this.aside()
    return showOnPage(root, args, { ...this.markOptions(), pane: pane ?? null })
  }

  /**
   * Point at a place of the page: a trail leaves the orb and a border with the assistant's name settles on it. Takes
   * a selector, an element or several (marked as one). Returns false when the page has none of them.
   */
  highlight(target: string | HTMLElement | HTMLElement[], label?: string): boolean {
    const els = (typeof target === 'string' ? [...document.querySelectorAll<HTMLElement>(target)] : [target].flat()).filter((e) => e.getClientRects().length > 0)
    if (!els.length) return false
    this.aside()
    mark(els, this.markOptions(label))
    return true
  }

  get isSmall(): boolean {
    return this.hasAttribute('small')
  }

  /** Go on beside the launcher orb: the panel closes, the conversation stays in the bubble with its message box. */
  minimize(): void {
    this.setSmall(true)
  }

  private setSmall(on: boolean): void {
    if (on && this.layout === 'page') return
    if (on === this.isSmall) {
      if (on) this.close()
      return
    }
    this.toggleAttribute('small', on)
    if (on) {
      this.close()
      void this.controller?.open()
    }
    this.dispatchEvent(new CustomEvent('evokai-small', { detail: { small: on }, bubbles: true, composed: true }))
  }

  get isOpen(): boolean {
    return this.hasAttribute('open')
  }

  open(): void {
    if (this.isOpen) return
    this.setSmall(false)
    this.setAttribute('open', '')
    this.dispatchEvent(new CustomEvent('evokai-open', { bubbles: true, composed: true }))
  }

  close(): void {
    // The panel that is the page has nowhere to go.
    if (!this.isOpen || this.layout === 'page') return
    this.removeAttribute('open')
    this.dispatchEvent(new CustomEvent('evokai-close', { bubbles: true, composed: true }))
  }

  toggle(): void {
    if (this.isOpen) this.close()
    else this.open()
  }

  /** Start voice mode (call from a user gesture: the microphone needs one). */
  async startVoice(): Promise<void> {
    this.open()
    const c = this.controller
    if (c && !c.state.voiceOn) await c.toggleVoice()
  }

  override connectedCallback(): void {
    super.connectedCallback()
    if (this.layout === 'page') this.open()
    addEventListener('keydown', this.keys)
    addEventListener('resize', this.syncShape)
  }

  override disconnectedCallback(): void {
    removeEventListener('keydown', this.keys)
    removeEventListener('resize', this.syncShape)
    if (this.space > 0) this.syncShape()
    super.disconnectedCallback()
  }

  protected view(theme: Theme): VNode | null {
    const c = this.controller
    this.syncShape()
    if (!c) return null
    return (
      <Panel
        controller={c}
        open={this.isOpen}
        onOpen={(o) => (o ? this.open() : this.close())}
        voice={this.getAttribute('voice') !== 'off'}
        regenerate={this.getAttribute('regenerate') !== 'off'}
        freeAnswer={this.getAttribute('free-answer') === 'always' ? 'always' : 'agent'}
        steps={this.getAttribute('steps') === 'compact' ? 'compact' : 'all'}
        logo={theme.logo}
        orb={orbColors(theme.orb)}
        images={orbImages(this.getAttribute('orb-images'), theme.orb)}
        state={this.chatState}
        keyTarget={typeof window === 'undefined' ? null : window}
        onNavigate={(p) => this.navigate(p)}
        onView={this.onView}
        onOrb={this.onOrb}
        host={this}
        small={this.isSmall}
        onSmall={this.layout === 'page' ? undefined : (on) => this.setSmall(on)}
        layout={this.layout}
        onLayout={this.getAttribute('layout-switch') === 'off' || this.layout === 'page' ? undefined : (l) => (this.layout = l)}
        onWidth={(width) => this.choose({ width })}
        greeting={this.getAttribute('greeting') ?? undefined}
        askSelection={this.hasAttribute('ask-selection')}
        developer={this.hasAttribute('developer')}
      />
    )
  }
}

function Standalone({ c, orb, onEnd }: { c: Controller; orb: Theme['orb']; onEnd: () => void }): VNode | null {
  const st = useController(c)
  if (!st.voiceOn) return null
  const last = [...st.session.messages].reverse().find((m) => m.role === 'assistant')
  const parts = (last?.parts ?? []).filter((p) => p.kind === 'chart' || p.kind === 'diagram' || p.kind === 'component').slice(-2)
  const cards = parts.length
    ? parts.map((p, i) => (
        <div key={i} class="vcard">
          <VisualPart p={p} c={c} st={st} busy={st.session.busy} />
        </div>
      ))
    : null
  return <VoiceStage controller={c} state={st} cards={cards} orb={orb} onKeyboard={onEnd} onEnd={onEnd} />
}

/**
 * `<evokai-voice>`: the voice stage alone (a kiosk, a voice button of your own). `start()` from a user gesture opens it;
 * it closes when the user ends it (`evokai-voice-end`). With `for="<id of an evokai-chat>"` it shares that panel's
 * conversation.
 */
export class EvokaiVoiceElement extends EvokaiBase {
  static override get observedAttributes(): string[] {
    return [...super.observedAttributes, 'for']
  }

  override get controller(): Controller | null {
    const id = this.getAttribute('for')
    if (id) {
      const other = document.getElementById(id) as EvokaiChatElement | null
      if (other?.controller) return other.controller
    }
    return super.controller
  }

  override set controller(c: Controller | null) {
    super.controller = c
  }

  /** Open the stage and start listening (from a user gesture). */
  async start(): Promise<void> {
    const c = this.controller
    if (!c) return
    await c.open()
    this.setAttribute('open', '')
    this.update()
    if (!c.state.voiceOn) await c.toggleVoice()
    if (!c.state.voiceOn) this.removeAttribute('open')
    this.update()
  }

  async stop(): Promise<void> {
    await this.controller?.stopVoice()
    this.removeAttribute('open')
    this.dispatchEvent(new CustomEvent('evokai-voice-end', { bubbles: true, composed: true }))
  }

  protected view(theme: Theme): VNode | null {
    const c = this.controller
    if (!c || !this.hasAttribute('open')) return null
    return <Standalone c={c} orb={orbColors(theme.orb)} onEnd={() => void this.stop()} />
  }
}

/** Register `<evokai-chat>` and `<evokai-voice>` (once; safe to call again). */
export function defineElements(registry: CustomElementRegistry | undefined = typeof customElements === 'undefined' ? undefined : customElements): void {
  if (!registry) return
  if (!registry.get('evokai-chat')) registry.define('evokai-chat', EvokaiChatElement)
  if (!registry.get('evokai-voice')) registry.define('evokai-voice', EvokaiVoiceElement)
}

declare global {
  interface HTMLElementTagNameMap {
    'evokai-chat': EvokaiChatElement
    'evokai-voice': EvokaiVoiceElement
  }
}
