/**
 * React wrappers: `<EvokaiChat>` and `<EvokaiVoice>` render the Web Components, set the function and object
 * properties on them and forward their events as callbacks. The elements are registered on first render.
 */
import { createElement, forwardRef, useEffect, useImperativeHandle, useRef, type ReactElement, type ReactNode, type Ref } from 'react'

import type { ClientToolHandler, CreateVoiceOptions, EvokaiSession, PageContext, PageForm, SessionEvent, TokenInfo, TokenRequestContext } from '@evokai/evokai-client/browser'
import type { ToolRenderer, ValueFormatter } from './context'
import type { ConversationItem } from './controller'
import { defineElements, type EvokaiChatElement, type EvokaiVoiceElement } from './elements'
import type { Strings } from './strings'
import type { Theme } from './theme'

export interface EvokaiCommonProps {
  baseUrl?: string
  tokenUrl?: string
  conversationsUrl?: string
  getToken?: (ctx: TokenRequestContext) => TokenInfo | Promise<TokenInfo>
  session?: EvokaiSession
  listConversations?: () => Promise<ConversationItem[]>
  getPage?: (() => PageContext | null | undefined) | null
  locale?: 'en' | 'it' | (string & {})
  /** A preset name (`evokai`) or a theme object. */
  theme?: Theme | string
  /** Your CSS inside the component: it always wins over the default look (see the README, «Skins»). */
  skin?: string | string[]
  /** Drop the default look: only the tokens and a reset remain, the skin draws everything. */
  unstyled?: boolean
  /** Replaced icons by name: SVG markup. */
  icons?: Partial<Record<string, string>>
  /** Elements for the slots (`slot="orb"`, `"launcher"`, `"avatar"`, `"empty"`, `"stage-orb"`). */
  children?: ReactNode
  strings?: Partial<Strings>
  toolLabels?: Record<string, string> | ((name: string) => string | null | undefined)
  /** Your own cards for tools, by tool name (see `EvokaiChatElement.toolRenderers`). */
  toolRenderers?: Record<string, ToolRenderer>
  /** The page's form the agent helps fill in: a `<form>` or a `PageForm` (see `EvokaiChatElement.form`). */
  form?: PageForm | HTMLFormElement | null
  /** Or the selector of a `<form>`, found each time (`form-selector`). */
  formSelector?: string
  /** Your custom client tools, by name (see `EvokaiChatElement.tools`). */
  tools?: Record<string, ClientToolHandler>
  formatValue?: ValueFormatter
  voiceOptions?: CreateVoiceOptions
  title?: string
  appName?: string
  storageKey?: string
  scheme?: 'light' | 'dark'
  /** Every session event. */
  onEvent?: (e: SessionEvent) => void
  /** The agent asked to open a page; call `preventDefault()` to route it yourself. */
  onNavigate?: (path: string, e: CustomEvent<{ path: string }>) => void
  className?: string
}

export interface EvokaiChatProps extends EvokaiCommonProps {
  open?: boolean
  voice?: boolean
  /** `false` hides the regenerate button under the last answer (`regenerate="off"`). */
  regenerate?: boolean
  /** `always`: every question card has a field for an answer of the person's own (`free-answer`). */
  freeAnswer?: 'agent' | 'always'
  /** `compact`: only the step in progress shows, the earlier ones in a collapsed list (`steps`). */
  steps?: 'all' | 'compact'
  position?: 'bottom-right' | 'bottom-left'
  /**
   * The panel's first shape: over the page, beside it or wide (`layout`); the person may change it from the menu.
   * `page` fills the element's own box and stays.
   */
  layout?: 'float' | 'side' | 'wide' | 'page'
  /** `false`: the menu does not offer other shapes (`layout-switch="off"`). */
  layoutSwitch?: boolean
  /** A line above the suggestions of a new conversation. */
  greeting?: string
  /** A text selected in the page can be brought into the question (`ask-selection`). */
  askSelection?: boolean
  /** Answer the client tools `read_page` and `show_on_page`; a selector says which part of the page (`page-tools`). */
  pageTools?: boolean | string
  /** Show the developer panel, when the session token allows it too (`developer`). */
  developer?: boolean
  /** The key that with Ctrl/⌘ toggles the panel (default `j`; `none`). */
  shortcut?: string
  onOpenChange?: (open: boolean) => void
}

export interface EvokaiVoiceProps extends EvokaiCommonProps {
  /** The id of an `<evokai-chat>` whose conversation the stage continues. */
  for?: string
  onEnd?: () => void
}

type Props = EvokaiCommonProps & Partial<EvokaiChatProps & EvokaiVoiceProps>

const PROPS = ['getToken', 'session', 'listConversations', 'getPage', 'strings', 'toolLabels', 'toolRenderers', 'tools', 'form', 'formatValue', 'voiceOptions', 'skin', 'icons'] as const

function attrs(p: Props): Record<string, string | undefined> {
  const str = (v: unknown) => (v === undefined || v === null || v === false ? undefined : v === true ? '' : String(v))
  return {
    'base-url': str(p.baseUrl),
    'token-url': str(p.tokenUrl),
    'conversations-url': str(p.conversationsUrl),
    locale: str(p.locale),
    title: str(p.title),
    'app-name': str(p.appName),
    'storage-key': str(p.storageKey),
    scheme: str(p.scheme),
    position: str(p.position),
    shortcut: str(p.shortcut),
    voice: p.voice === false ? 'off' : undefined,
    regenerate: p.regenerate === false ? 'off' : undefined,
    'free-answer': str(p.freeAnswer),
    steps: str(p.steps),
    layout: str(p.layout),
    'layout-switch': p.layoutSwitch === false ? 'off' : undefined,
    greeting: str(p.greeting),
    'ask-selection': str(p.askSelection),
    'page-tools': str(p.pageTools),
    'form-selector': str(p.formSelector),
    developer: str(p.developer),
    unstyled: p.unstyled ? '' : undefined,
    for: str(p.for),
    theme: typeof p.theme === 'string' ? p.theme : undefined,
    class: str(p.className),
  }
}

function useElement<E extends HTMLElement>(tag: 'evokai-chat' | 'evokai-voice', p: Props, ref: Ref<E | null>): ReactElement {
  const el = useRef<E | null>(null)
  useImperativeHandle(ref, () => el.current as E, [])
  defineElements()
  useEffect(() => {
    const e = el.current as unknown as Record<string, unknown> | null
    if (!e) return
    for (const k of PROPS) if (p[k] !== undefined) e[k] = p[k]
    if (typeof p.theme === 'object') e.theme = p.theme
    ;(e as unknown as { update(): void }).update()
  })
  useEffect(() => {
    const e = el.current
    if (!e) return
    const on = (name: string, fn: (ev: Event) => void) => {
      e.addEventListener(name, fn)
      return () => e.removeEventListener(name, fn)
    }
    const offs = [
      on('evokai-event', (ev) => p.onEvent?.((ev as CustomEvent<SessionEvent>).detail)),
      on('evokai-navigate', (ev) => p.onNavigate?.((ev as CustomEvent<{ path: string }>).detail.path, ev as CustomEvent<{ path: string }>)),
      on('evokai-open', () => p.onOpenChange?.(true)),
      on('evokai-close', () => p.onOpenChange?.(false)),
      on('evokai-voice-end', () => p.onEnd?.()),
    ]
    return () => offs.forEach((off) => off())
  })
  useEffect(() => {
    const e = el.current as unknown as EvokaiChatElement | null
    if (!e || tag !== 'evokai-chat' || p.open === undefined) return
    if (p.open) e.open()
    else e.close()
  }, [p.open, tag])
  const a = Object.fromEntries(Object.entries(attrs(p)).filter(([, v]) => v !== undefined))
  return createElement(tag, { ...a, ref: el }, p.children)
}

/** The launcher and chat panel. `ref` gives the element (`open()`, `close()`, `send(text)`, `startVoice()`). */
export const EvokaiChat = forwardRef<EvokaiChatElement | null, EvokaiChatProps>(function EvokaiChat(props, ref) {
  return useElement<EvokaiChatElement>('evokai-chat', props, ref)
})

/** The voice stage on its own. `ref` gives the element (`start()`, `stop()`). */
export const EvokaiVoice = forwardRef<EvokaiVoiceElement | null, EvokaiVoiceProps>(function EvokaiVoice(props, ref) {
  return useElement<EvokaiVoiceElement>('evokai-voice', props, ref)
})

export type { EvokaiChatElement, EvokaiVoiceElement }
export type { ToolRenderer }
