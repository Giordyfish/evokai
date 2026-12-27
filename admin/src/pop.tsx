/**
 * What opens over the page: menus, a choice from a list, short tooltips. Behaviour and accessibility come from
 * Base UI (keyboard, focus, dismissal, placement); the look is in styles.css (`.popup`, `.mi`).
 */
import { Menu as M } from '@base-ui/react/menu'
import { Popover as P } from '@base-ui/react/popover'
import { Select as S } from '@base-ui/react/select'
import { Tooltip as T } from '@base-ui/react/tooltip'
import type { ComponentChildren, VNode } from 'preact'

import { Icon, type IconName } from './ui'

export type MenuItem =
  | { label: ComponentChildren; icon?: IconName; lead?: ComponentChildren; onClick?: () => void; href?: string; danger?: boolean; checked?: boolean; note?: ComponentChildren; disabled?: boolean; key?: string }
  | '-'

/** A menu opened by `trigger` (one element: a button). */
export function Menu(p: { trigger: VNode; items: MenuItem[]; align?: 'start' | 'end' | 'center'; side?: 'top' | 'bottom' | 'right'; width?: number }) {
  return (
    <M.Root modal={false}>
      <M.Trigger render={p.trigger} />
      <M.Portal>
        <M.Positioner sideOffset={6} align={p.align ?? 'end'} side={p.side ?? 'bottom'} className="popat">
          <M.Popup className="popup" style={{ minWidth: `${p.width ?? 200}px` }}>
            {p.items.map((it, i) =>
              it === '-' ? (
                <div key={i} class="popsep" />
              ) : (
                <M.Item
                  key={it.key ?? i}
                  className={`mi ${it.danger ? 'danger' : ''}`}
                  disabled={it.disabled}
                  onClick={it.onClick}
                  render={it.href ? <a href={it.href} /> : undefined}
                >
                  {it.lead ?? (it.icon ? <Icon name={it.icon} /> : null)}
                  <span class="mil">
                    {it.label}
                    {it.note ? <small>{it.note}</small> : null}
                  </span>
                  {it.checked ? (
                    <span class="mic">
                      <Icon name="check" />
                    </span>
                  ) : null}
                </M.Item>
              ),
            )}
          </M.Popup>
        </M.Positioner>
      </M.Portal>
    </M.Root>
  )
}

/** One of a list, for a short choice with a line of explanation each. */
export function Pick<V extends string>(p: {
  label: string
  value: V
  options: Array<{ value: V; label: string; note?: string; lead?: ComponentChildren }>
  onChange: (v: V) => void
  disabled?: boolean
  /** Written inside a sentence: the look of a word, not of a field. */
  inline?: boolean
}) {
  const now = p.options.find((o) => o.value === p.value)
  return (
    <S.Root value={p.value} onValueChange={(v) => v != null && p.onChange(v as V)} disabled={p.disabled}>
      <S.Trigger aria-label={p.label} className={p.inline ? 'pickw' : 'pick'}>
        {now?.lead}
        <span class="pickl">{now?.label ?? p.value}</span>
        <Icon name="down" />
      </S.Trigger>
      <S.Portal>
        <S.Positioner sideOffset={5} alignItemWithTrigger={false} className="popat">
          <S.Popup className="popup pickpop">
            {p.options.map((o) => (
              <S.Item key={o.value} value={o.value} className="mi">
                {o.lead}
                <span class="mil">
                  <S.ItemText>{o.label}</S.ItemText>
                  {o.note ? <small>{o.note}</small> : null}
                </span>
                <S.ItemIndicator className="mic">
                  <Icon name="check" />
                </S.ItemIndicator>
              </S.Item>
            ))}
          </S.Popup>
        </S.Positioner>
      </S.Portal>
    </S.Root>
  )
}

/** A short label on hover and focus. The element it wraps keeps its own accessible name. */
export function Tip(p: { label: ComponentChildren; children: VNode; side?: 'top' | 'bottom' | 'left' | 'right'; off?: boolean }) {
  if (p.off) return p.children
  return (
    <T.Root>
      <T.Trigger render={p.children} />
      <T.Portal>
        <T.Positioner sideOffset={7} side={p.side ?? 'bottom'} className="popat">
          <T.Popup className="tip">{p.label}</T.Popup>
        </T.Positioner>
      </T.Portal>
    </T.Root>
  )
}

export const TipGroup = ({ children }: { children: ComponentChildren }) => <T.Provider delay={350}>{children}</T.Provider>

/** A small panel opened by `trigger`: filters, a form of a few fields. */
export function Pop(p: { trigger: VNode; label: string; children: ComponentChildren; width?: number; align?: 'start' | 'end' }) {
  return (
    <P.Root>
      <P.Trigger render={p.trigger} />
      <P.Portal>
        <P.Positioner sideOffset={6} align={p.align ?? 'start'} className="popat">
          <P.Popup className="popup form" aria-label={p.label} style={{ width: `${p.width ?? 300}px` }}>
            {p.children}
          </P.Popup>
        </P.Positioner>
      </P.Portal>
    </P.Root>
  )
}
