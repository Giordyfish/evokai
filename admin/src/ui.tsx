/**
 * Small presentational components. Pages compose these and never style by themselves, so the look lives in
 * styles.css (its tokens) and here.
 */
import { cloneElement, createContext, isValidElement, type ComponentChildren, type TargetedMouseEvent, type VNode } from 'preact'
import { useContext, useEffect, useId, useLayoutEffect, useRef } from 'preact/hooks'

import { appColor } from './format'
import { t } from './i18n'
import { Fx, Ring } from './magic'

export const ICONS = {
  today: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M3 11.5h3.6l1.2 2.2h4.4l1.2-2.2H17"/><path d="M5.2 4h9.6L17 11.5V15a1.5 1.5 0 0 1-1.5 1.5h-11A1.5 1.5 0 0 1 3 15v-3.5z"/></svg>',
  spark: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M10 2.8l1.7 5.5 5.5 1.7-5.5 1.7L10 17.2l-1.7-5.5L2.8 10l5.5-1.7z"/></svg>',
  resources: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M10 5.2C8.4 4 6 3.6 3 3.8v11.4c3-.2 5.4.2 7 1.4 1.6-1.2 4-1.6 7-1.4V3.8c-3-.2-5.4.2-7 1.4z"/><path d="M10 5.2v11.4"/></svg>',
  settings: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h7M14.5 6H17M3 14h2.5M10 14h7"/><circle cx="12.2" cy="6" r="2.1"/><circle cx="7.7" cy="14" r="2.1"/></svg>',
  admin: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3.5" width="14" height="5" rx="1.5"/><rect x="3" y="11.5" width="14" height="5" rx="1.5"/><path d="M6 6h.01M6 14h.01M9.5 6H14M9.5 14H14"/></svg>',
  general: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><circle cx="10" cy="10" r="7.2"/><path d="M10 9.2v4.3M10 6.5h.01"/></svg>',
  rail: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3.5" width="14" height="13" rx="2.2"/><path d="M8 3.5v13"/></svg>',
  down: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M5.5 8l4.5 4.5L14.5 8"/></svg>',
  left: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M12 5.5L7.5 10l4.5 4.5"/></svg>',
  up: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M10 16V4.5M5 9.2l5-5 5 5"/></svg>',
  add: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"><path d="M10 4.5v11M4.5 10h11"/></svg>',
  x: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M5.5 5.5l9 9M14.5 5.5l-9 9"/></svg>',
  clock: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><circle cx="10" cy="10" r="7"/><path d="M10 6v4.2l2.6 1.6"/></svg>',
  pencil: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M12.8 4.2l3 3L7 16l-3.6.6L4 13z"/></svg>',
  run: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M6.5 4.2v11.6l9-5.8z" fill="currentColor"/></svg>',
  pause: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M7 4.5v11M13 4.5v11" stroke-width="2.6"/></svg>',
  redo: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M16 10a6 6 0 1 1-1.8-4.3"/><path d="M16.2 3.2v3.2H13"/></svg>',
  person: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><circle cx="10" cy="7" r="3.1"/><path d="M4 16.8c.6-3 3-4.6 6-4.6s5.4 1.6 6 4.6"/></svg>',
  fork: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M10 17v-6M10 11L5 6M10 11l5-5M5 9.4V6h3.4M15 9.4V6h-3.4"/></svg>',
  dots: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><circle cx="4.5" cy="10" r=".9" fill="currentColor"/><circle cx="10" cy="10" r=".9" fill="currentColor"/><circle cx="15.5" cy="10" r=".9" fill="currentColor"/></svg>',
  bolt: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M11 2.8L4.5 11.4H9.6L9 17.2l6.5-8.6h-5.1z"/></svg>',
  doc: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M11.5 2.8H6A1.5 1.5 0 0 0 4.5 4.3v11.4A1.5 1.5 0 0 0 6 17.2h8a1.5 1.5 0 0 0 1.5-1.5V6.8z"/><path d="M11.5 2.8v4h4M7.5 10.5h5M7.5 13.3h3.5"/></svg>',
  trash: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M4 5.5h12M8 5.5V3.8h4v1.7M5.5 5.5l.7 11h7.6l.7-11M8.5 8.5v5M11.5 8.5v5"/></svg>',
  download: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M10 3.5v9M6 9l4 4 4-4M4 16.5h12"/></svg>',
  thumbdown: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M6.5 11V4h7.2a1.5 1.5 0 0 1 1.5 1.2l1 4.6a1.5 1.5 0 0 1-1.5 1.8H11l.6 3.2a1.4 1.4 0 0 1-2.6.9L6.5 11H4V4h2.5"/></svg>',
  thumbup: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M6.5 9v7H4V9zM6.5 9l3-6a1.7 1.7 0 0 1 1.7 2L10.8 8h4a1.5 1.5 0 0 1 1.5 1.8l-1 4.9a1.6 1.6 0 0 1-1.6 1.3H6.5"/></svg>',
  note: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M4 4.5h12v7.5l-4 4H4z"/><path d="M12 16v-4h4"/></svg>',
  mail: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><rect x="2.8" y="4.5" width="14.4" height="11" rx="1.8"/><path d="M3.4 5.6L10 11l6.6-5.4"/></svg>',
  split: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3.5" width="14" height="13" rx="2.2"/><path d="M10 3.5v13"/></svg>',
  out: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M11.5 4H5.5A1.5 1.5 0 0 0 4 5.5v9A1.5 1.5 0 0 0 5.5 16h6M9 10h8M14 7l3 3-3 3"/></svg>',
  apps: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5"><rect x="2.5" y="2.5" width="6" height="6" rx="1.5"/><rect x="11.5" y="2.5" width="6" height="6" rx="3"/><rect x="2.5" y="11.5" width="6" height="6" rx="3"/><rect x="11.5" y="11.5" width="6" height="6" rx="1.5"/></svg>',
  play: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M3 4.5A1.5 1.5 0 0 1 4.5 3h11A1.5 1.5 0 0 1 17 4.5v8a1.5 1.5 0 0 1-1.5 1.5H8l-4 3v-3H4.5"/><path d="M7 8.5h6"/></svg>',
  usage: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M3 16.5h14M5.5 13V9M10 13V5M14.5 13v-6"/></svg>',
  health: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5"><circle cx="10" cy="10" r="7"/><path d="M5 10h2.5l1.5-3 2 6 1.5-3H15"/></svg>',
  agents: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M3 15c2-1 3.5-5 7-11 3.5 6 5 10 7 11z"/><path d="M7.5 11.5h5"/></svg>',
  perms: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5"><rect x="3" y="4" width="14" height="5" rx="2.5"/><circle cx="14.5" cy="6.5" r="1.2" fill="currentColor"/><rect x="3" y="11" width="14" height="5" rx="2.5"/><circle cx="5.5" cy="13.5" r="1.2"/></svg>',
  mcp: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5"><circle cx="5" cy="10" r="2.2"/><circle cx="15" cy="5" r="2.2"/><circle cx="15" cy="15" r="2.2"/><path d="M7 9l6-3M7 11l6 3"/></svg>',
  skills: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M4 3.5h8.5L16 7v9.5H4z"/><path d="M12.5 3.5V7H16M7 11h6M7 14h4"/></svg>',
  prompts: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5"><rect x="3" y="3.5" width="14" height="13" rx="2"/><path d="M6.5 8l2.5 2-2.5 2M10.5 12.5h3"/></svg>',
  knowledge: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M3.5 4.5c2.2-.9 4.4-.9 6.5.6v11c-2.1-1.5-4.3-1.5-6.5-.6z"/><path d="M16.5 4.5c-2.2-.9-4.4-.9-6.5.6v11c2.1-1.5 4.3-1.5 6.5-.6z"/></svg>',
  keys: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5"><circle cx="7" cy="12" r="3.5"/><path d="M9.5 9.5L16 3M13.5 5.5l2 2"/></svg>',
  limits: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M3 14a7 7 0 1 1 14 0"/><path d="M10 14l3.5-4"/></svg>',
  security: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M10 2.5l6 2.5v4.5c0 4-2.6 6.8-6 8-3.4-1.2-6-4-6-8V5z"/><path d="M7.5 10l2 2 3.5-4"/></svg>',
  privacy: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5"><rect x="4" y="9" width="12" height="8.5" rx="2"/><path d="M7 9V6.5a3 3 0 0 1 6 0V9"/><circle cx="10" cy="13" r="1.2" fill="currentColor"/></svg>',
  evals: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M8 2.5h4M9 2.5v5L4.5 15a1.6 1.6 0 0 0 1.4 2.5h8.2a1.6 1.6 0 0 0 1.4-2.5L11 7.5v-5"/><path d="M6.5 12.5h7"/></svg>',
  traces: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"><path d="M3 4.5h9M5.5 8.5h8M8 12.5h6.5M10 16h7"/></svg>',
  conversations: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M3 5a2 2 0 0 1 2-2h7a2 2 0 0 1 2 2v4a2 2 0 0 1-2 2H8l-3 2.5V11a2 2 0 0 1-2-2z"/><path d="M16 7.5a1.5 1.5 0 0 1 1 1.4v3.6a1.5 1.5 0 0 1-1.5 1.5H15V16l-2.6-2H10"/></svg>',
  compliance: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M10 2.5l6 2.5v4.5c0 3.8-2.6 6.6-6 8-3.4-1.4-6-4.2-6-8V5z"/><path d="M7.2 10.2l2 2 3.8-4"/></svg>',
  audit: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M5 3.5h10v13H5z"/><path d="M7.5 7h5M7.5 10h5M7.5 13h3"/></svg>',
  workflows: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5"><rect x="3" y="2.5" width="6" height="4" rx="1"/><rect x="11" y="13.5" width="6" height="4" rx="1"/><path d="M6 6.5v4.5h8v2.5"/></svg>',
  approvals: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5"><rect x="3.5" y="3" width="13" height="14" rx="2"/><path d="M7 10.5l2 2 4-4.5"/></svg>',
  access: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5"><circle cx="10" cy="7" r="3"/><path d="M4 17c.8-3 3.2-4.5 6-4.5s5.2 1.5 6 4.5"/></svg>',
  connections: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"><path d="M8.5 11.5a3 3 0 0 0 4.2 0l2.6-2.6a3 3 0 0 0-4.2-4.2l-.9.9M11.5 8.5a3 3 0 0 0-4.2 0l-2.6 2.6a3 3 0 0 0 4.2 4.2l.9-.9"/></svg>',
  channels: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"><path d="M3 5.5h9v6H7l-3 2.5v-2.5H3z"/><path d="M12 8h5v6h-1v2.5L13 14h-3v-2.5"/></svg>',
  providers: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5"><circle cx="10" cy="10" r="7"/><path d="M3 10h14M10 3c2 2.2 3 4.5 3 7s-1 4.8-3 7c-2-2.2-3-4.5-3-7s1-4.8 3-7z"/></svg>',
  overview: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5"><circle cx="10" cy="10" r="7"/><circle cx="10" cy="10" r="2.5"/></svg>',
  chev: '<svg viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M4.5 2.5L8 6l-3.5 3.5"/></svg>',
  lock: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"><rect x="3" y="7" width="10" height="6.5" rx="1.5"/><path d="M5.2 7V5a2.8 2.8 0 0 1 5.6 0v2"/></svg>',
  undo: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M5.5 3L2.5 6l3 3"/><path d="M2.5 6H10a3.5 3.5 0 0 1 0 7H7"/></svg>',
  sun: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5"><circle cx="10" cy="10" r="3.5"/><path d="M10 2v2M10 16v2M2 10h2M16 10h2M4.3 4.3l1.4 1.4M14.3 14.3l1.4 1.4M4.3 15.7l1.4-1.4M14.3 5.7l1.4-1.4"/></svg>',
  moon: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M16 12.5A6.5 6.5 0 0 1 7.5 4a6.5 6.5 0 1 0 8.5 8.5z"/></svg>',
  menu: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M3 6h14M3 10h14M3 14h9"/></svg>',
  search: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" width="16" height="16"><circle cx="9" cy="9" r="5.5"/><path d="M13 13l4 4"/></svg>',
  check: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M4.5 10.5l3.5 3.5 7.5-8"/></svg>',
  guide: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5"><circle cx="10" cy="10" r="7"/><path d="M12.8 7.2l-1.7 3.9-3.9 1.7 1.7-3.9z" stroke-linejoin="round"/></svg>',
  plus: '<svg viewBox="0 0 64 64" fill="none" stroke="currentColor"><circle cx="32" cy="32" r="28" stroke-dasharray="2 4"/><circle cx="32" cy="32" r="18"/><path d="M32 24v16M24 32h16" stroke-width="1.6" stroke-linecap="round"/></svg>',
} as const
export type IconName = keyof typeof ICONS

/** An inline SVG icon (the wrapper does not take part in layout). */
export function Icon({ name, style }: { name: IconName; style?: string }) {
  const html = style ? ICONS[name].replace('<svg', `<svg style="${style}"`) : ICONS[name]
  return <i class="ico" dangerouslySetInnerHTML={{ __html: html }} />
}

type BtnProps = {
  children: ComponentChildren
  kind?: string
  sm?: boolean
  onClick?: (e: TargetedMouseEvent<HTMLButtonElement>) => void
  href?: string
  busy?: ComponentChildren | false
  /** The dark flame burns in the button (a turn running). */
  flame?: boolean
  disabled?: boolean
  check?: boolean
  type?: 'button' | 'submit'
  label?: string
  style?: string
  /** The effect that starts on pointerdown: `save` (also given by `check`), `confirm`, `key`. */
  fx?: 'save' | 'confirm' | 'key'
  /** The place a guided tour points at (`data-tour`, see src/tours). */
  tour?: string
}

/** A button; `busy` shows the drawing ring and its label, `check` lets a save draw its check mark. */
export function Btn(p: BtnProps) {
  const working = p.busy !== undefined && p.busy !== false
  const inner = working ? (
    <span class="lb">
      {p.flame ? (Fx({ k: 'flameLoop', size: 30, cls: 'btnflame' }) ?? <Ring />) : <Ring />}
      {p.busy}
    </span>
  ) : (
    <span class="lb">{p.children}</span>
  )
  const cls = `btn ${p.kind ?? ''} ${p.sm ? 'sm' : ''}`
  if (p.href)
    return (
      <a class={cls} href={p.href} aria-label={p.label} style={p.style} data-tour={p.tour}>
        {inner}
      </a>
    )
  return (
    <button
      class={cls}
      type={p.type ?? 'button'}
      onClick={p.onClick}
      disabled={p.disabled || working}
      aria-label={p.label}
      style={p.style}
      data-fx={p.fx ?? (p.check ? 'save' : undefined)}
      data-tour={p.tour}
    >
      {inner}
      {p.check ? (
        <span class="ok">
          <Icon name="check" />
        </span>
      ) : null}
    </button>
  )
}

const Off = createContext(false)

/** Everything inside can be read and not changed (`when`): who may only look sees the same page. */
export function ReadOnly({ when, children }: { when: boolean; children: ComponentChildren }) {
  return (
    <Off.Provider value={when}>
      <fieldset class="bare" disabled={when}>
        {children}
      </fieldset>
    </Off.Provider>
  )
}

/** A switch with its glowing orb. */
export function Switch(p: { on: boolean; onChange?: (v: boolean) => void; label?: string; disabled?: boolean; aria?: string }) {
  // Not a form control: a disabled fieldset does not reach it by itself.
  const disabled = useContext(Off) || p.disabled
  const flip = () => !disabled && p.onChange?.(!p.on)
  return (
    <span
      role="switch"
      tabIndex={disabled ? -1 : 0}
      aria-checked={p.on}
      aria-disabled={disabled ? 'true' : undefined}
      aria-label={p.aria ?? p.label}
      onClick={flip}
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault()
          flip()
        }
      }}
    >
      <span class="tr" />
      {p.label ? <span>{p.label}</span> : null}
    </span>
  )
}

/** A segmented control. */
export function Seg<T extends string>(p: {
  options: readonly T[]
  value: T
  onChange: (v: T) => void
  labels?: Partial<Record<T, string>>
  disabled?: boolean
  /** Choices that cannot be made here, each with the reason. */
  off?: Partial<Record<T, string>>
  /** What is being chosen, for screen readers (when no label beside it says so). */
  label?: string
  /** The value is inherited, not chosen here: it reads lighter. */
  soft?: boolean
}) {
  return (
    <span class={`seg ${p.soft ? 'soft' : ''}`} data-seg role={p.label ? 'group' : undefined} aria-label={p.label}>
      {p.options.map((o) => (
        <button key={o} type="button" data-v={o} aria-pressed={o === p.value} disabled={p.disabled || !!p.off?.[o]} title={p.off?.[o]} onClick={() => p.onChange(o)}>
          {p.labels?.[o] ?? o}
        </button>
      ))}
    </span>
  )
}

export type Tone = '' | 'vi' | 'ok' | 'warn' | 'bad' | 'teal' | 'gold' | 'c1' | 'kserver'

export function Tag(p: { children: ComponentChildren; tone?: Tone; dot?: boolean; title?: string; href?: string }) {
  if (p.href)
    return (
      <a class={`tag ${p.tone ?? ''}`} href={p.href} title={p.title} style="cursor:pointer;text-decoration:none">
        {p.dot ? <i /> : null}
        {p.children}
      </a>
    )
  return (
    <span class={`tag ${p.tone ?? ''}`} title={p.title}>
      {p.dot ? <i /> : null}
      {p.children}
    </span>
  )
}

export function StatusTag({ status }: { status: string | null | undefined }) {
  if (status === 'ok') return <Tag tone="ok" dot>{t('common.healthy')}</Tag>
  if (status === 'slow') return <Tag tone="warn" dot>{t('common.slow')}</Tag>
  if (status === 'down') return <Tag tone="bad" dot>{t('common.down')}</Tag>
  return <Tag>{t('common.notChecked')}</Tag>
}

/** A labelled field; `changed` marks a value that differs from what is saved (a bar and the word, not colour alone). */
export function Field(p: {
  label: ComponentChildren
  children: ComponentChildren
  hint?: ComponentChildren
  id?: string
  changed?: boolean
  /** What is wrong with the value: shown under the field, read with it, and the field is marked invalid. */
  error?: string | null
}) {
  // With an id, the control of that id is described by the hint and the error (screen readers read them with it).
  const hintId = p.id && p.hint ? `${p.id}-hint` : undefined
  const errorId = p.id && p.error ? `${p.id}-error` : undefined
  const described = [errorId, hintId].filter(Boolean).join(' ') || undefined
  const child = p.children
  const control =
    p.id && isValidElement(child) && (child as VNode<{ id?: string }>).props.id === p.id && (described || p.error)
      ? cloneElement(child as VNode<Record<string, unknown>>, {
          'aria-describedby': described,
          'aria-invalid': p.error ? 'true' : undefined,
        })
      : child
  // Without an id, the label still names the control under it.
  const box = useRef<HTMLDivElement>(null)
  const labelId = useId()
  useEffect(() => {
    if (p.id) return
    const el = box.current?.querySelector('input,select,textarea')
    if (el && !el.id && !el.hasAttribute('aria-label') && !el.closest('label')) el.setAttribute('aria-labelledby', labelId)
  })
  return (
    <div ref={box} class={`fld ${p.changed ? 'chg' : ''} ${p.error ? 'err' : ''}`}>
      <label class="lbl" id={labelId} for={p.id}>
        {p.label}
        {p.changed ? <ChangedMark /> : null}
      </label>
      {control}
      {p.error ? (
        <div class="hint bad" id={errorId} role="alert">
          {p.error}
        </div>
      ) : null}
      {p.hint ? (
        <div class="hint" id={hintId}>
          {p.hint}
        </div>
      ) : null}
    </div>
  )
}

/** The word that marks a changed, unsaved value. */
export function ChangedMark({ text }: { text?: string }) {
  return <span class="chgmark">{text ?? t('unsaved.changed')}</span>
}

/**
 * A panel; `tour` names the place a guided tour points at (`data-tour`, see src/tours), `changed` marks a panel whose
 * values differ from what is saved.
 */
export function Panel(p: {
  title?: ComponentChildren
  actions?: ComponentChildren
  children: ComponentChildren
  cls?: string
  style?: string
  tour?: string
  changed?: boolean
}) {
  return (
    <section class={`panel ${p.cls ?? ''} ${p.changed ? 'chg' : ''}`} style={p.style} data-tour={p.tour}>
      {p.title ? (
        <h3>
          {p.title}
          {p.changed ? <ChangedMark text={t('unsaved.title')} /> : null}
          {p.actions ? <span class="x">{p.actions}</span> : null}
        </h3>
      ) : null}
      {p.children}
    </section>
  )
}

/** The elements that take the keyboard focus, in order. */
export const focusables = (root: HTMLElement): HTMLElement[] =>
  [
    ...root.querySelectorAll<HTMLElement>(
      'a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])',
    ),
  ].filter((el) => !el.hasAttribute('hidden') && el.getAttribute('aria-hidden') !== 'true')

/** Keeps Tab and Shift+Tab inside `root` (a modal dialog). */
export function trapTab(e: KeyboardEvent, root: HTMLElement | null): void {
  if (e.key !== 'Tab' || !root) return
  const all = focusables(root)
  if (!all.length) {
    e.preventDefault()
    return
  }
  const first = all[0]!
  const last = all[all.length - 1]!
  const now = document.activeElement
  if (e.shiftKey && (now === first || !root.contains(now))) {
    e.preventDefault()
    last.focus()
  } else if (!e.shiftKey && (now === last || !root.contains(now))) {
    e.preventDefault()
    first.focus()
  }
}

/**
 * A modal dialog: the focus moves in (to `[data-autofocus]` or the first control) and stays in, Escape or a click
 * outside closes it, and the focus goes back to what had it (the trigger) when it closes.
 */
export function Modal(p: { label: string; onClose: () => void; children: ComponentChildren; cls?: string; labelledBy?: string }) {
  const box = useRef<HTMLDivElement>(null)
  const close = useRef(p.onClose)
  close.current = p.onClose
  useEffect(() => {
    const back = document.activeElement as HTMLElement | null
    const root = box.current
    if (root) (root.querySelector<HTMLElement>('[data-autofocus]') ?? focusables(root)[0] ?? root).focus()
    // Escape closes the dialog even when the focus went outside it (a click on its padding moves it to the page).
    const esc = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !e.defaultPrevented) {
        e.preventDefault()
        close.current()
      }
    }
    addEventListener('keydown', esc)
    return () => {
      removeEventListener('keydown', esc)
      if (back && document.contains(back)) back.focus()
    }
  }, [])
  return (
    <div class="scrim on" onClick={(e) => e.target === e.currentTarget && p.onClose()}>
      <div
        class={p.cls}
        role="dialog"
        aria-modal="true"
        aria-label={p.labelledBy ? undefined : p.label}
        aria-labelledby={p.labelledBy}
        tabIndex={-1}
        ref={box}
        onKeyDown={(e) => {
          if (e.key === 'Escape') {
            e.preventDefault()
            e.stopPropagation()
            p.onClose()
          } else trapTab(e, box.current)
        }}
      >
        {p.children}
      </div>
    </div>
  )
}

export function Hero(p: { title: ComponentChildren; sub?: ComponentChildren; actions?: ComponentChildren; avatar?: ComponentChildren }) {
  return (
    <div class="hero">
      {p.avatar}
      <div>
        <h1>{p.title}</h1>
        {p.sub ? <p>{p.sub}</p> : null}
      </div>
      <div class="acts">{p.actions}</div>
    </div>
  )
}

export function AppAvatar({ slug, name, big }: { slug: string; name: string; big?: boolean }) {
  return (
    <span class="av" style={{ background: appColor(slug), ...(big ? { width: '44px', height: '44px', borderRadius: '13px', fontSize: '20px' } : {}) }}>
      {(name[0] ?? '?').toUpperCase()}
    </span>
  )
}

/** Tabs with the underline that glides. */
export function Tabs(p: { items: Array<{ key: string; label: string; href: string; count?: number | null }>; current: string; label: string; /** On a phone the tabs go on a second line: none is out of sight. */ wrap?: boolean }) {
  const nav = useRef<HTMLElement>(null)
  const place = () => {
    const t = nav.current
    if (!t) return
    const a = t.querySelector<HTMLElement>('[aria-current]')
    const b = t.querySelector<HTMLElement>('.bar')
    if (a && b) {
      b.style.left = `${a.offsetLeft + 8}px`
      b.style.width = `${a.offsetWidth - 16}px`
    }
  }
  useLayoutEffect(place)
  useEffect(() => {
    addEventListener('resize', place)
    return () => removeEventListener('resize', place)
  }, [])
  return (
    <nav class={p.wrap ? 'tabs wraps' : 'tabs'} aria-label={p.label} ref={nav}>
      {p.items.map((t) => (
        <a key={t.key} href={t.href} aria-current={t.key === p.current ? 'page' : undefined}>
          {t.label}
          {t.count != null ? <span class="n">{t.count}</span> : null}
        </a>
      ))}
      <span class="bar" />
    </nav>
  )
}

/** Key and value pairs. */
export function KV({ rows }: { rows: Array<[ComponentChildren, ComponentChildren]> }) {
  return (
    <dl class="kv">
      {rows.map(([k, v], i) => [<dt key={`k${i}`}>{k}</dt>, <dd key={`v${i}`}>{v}</dd>])}
    </dl>
  )
}

/** A bar of a share (0 to 100). */
export function Bar({ value, style }: { value: number; style?: string }) {
  return (
    <div class="bar1" style={style}>
      <i style={{ width: `${Math.max(0, Math.min(100, value))}%` }} />
    </div>
  )
}

/**
 * Technical details a developer needs and a person setting things up does not (field names, events, error codes):
 * folded under «Details for developers», so the help text above it stays plain.
 */
export function DevNote({ children }: { children: ComponentChildren }) {
  return (
    <details class="devnote">
      <summary>{t('dev.details')}</summary>
      <div>{children}</div>
    </details>
  )
}
