/**
 * One setting that a level can choose for itself or take from the level above: its name and help, the control with the
 * value that applies, where that value comes from, what the level above says when this one differs, the way back to
 * inheriting, why a choice is not possible, and the lock that keeps lower levels from changing it. It knows nothing
 * about any setting: every text and rule comes from the page.
 */
import type { ComponentChildren } from 'preact'
import { useId } from 'preact/hooks'

import { t } from '../i18n'
import { Icon, Switch, Tag } from '../ui'

export interface InheritRowProps {
  name: ComponentChildren
  /** The setting's id, for whoever writes a config file: shown when the pointer rests on the name. */
  code?: string
  help?: ComponentChildren
  /** The control, showing the value that applies (a Seg, a Switch, a field). */
  children: ComponentChildren
  /** Where the value comes from, in words («from the application», «default», «chosen here»). */
  source: ComponentChildren
  /** The value is this level's own choice: marks the row and offers the way back. */
  own?: boolean
  /** The own choice changes nothing today: the row is not marked. */
  quiet?: boolean
  /** What the level above would give, in words; shown when this level's value differs. */
  above?: ComponentChildren
  /** Goes back to inheriting. Without it (or read-only) the way back is not shown. */
  onInherit?: () => void
  /** A caution about the value («less strict than the application»). */
  warn?: ComponentChildren
  /** Why this level's saved choice is not what applies (a lock, a minimum above). */
  ignored?: ComponentChildren
  /** Why some or all choices are disabled. */
  reason?: ComponentChildren
  /** Whether lower levels may change it, and what locking means for this setting. */
  lock?: { on: boolean; label: string; onChange?: (on: boolean) => void; disabled?: boolean }
  /** The control goes under the text, over the whole width (a text field, a list). */
  wide?: boolean
}

export function InheritRow(p: InheritRowProps) {
  const id = useId()
  return (
    <div class={`inh ${p.own && !p.quiet ? 'own' : ''} ${p.wide ? 'wide' : ''}`} role="group" aria-labelledby={`${id}-n`} aria-describedby={`${id}-s`}>
      <div class="inh-t">
        <b id={`${id}-n`} title={p.code}>
          {p.name}
        </b>
        {p.help ? <small>{p.help}</small> : null}
      </div>
      <div class="inh-c">{p.children}</div>
      <div class="inh-s" id={`${id}-s`} aria-live="polite">
        <span>{p.source}</span>
        {p.above ? <span>{p.above}</span> : null}
        {p.warn ? (
          <Tag tone="warn" dot>
            {p.warn}
          </Tag>
        ) : null}
        {p.own && p.onInherit ? (
          <button type="button" class="lnk" onClick={p.onInherit}>
            <Icon name="undo" /> {t('inh.back')}
          </button>
        ) : null}
        {p.ignored ? <span class="bad">{p.ignored}</span> : null}
        {p.reason ? (
          <span class="inh-l">
            <Icon name="lock" /> <span>{p.reason}</span>
          </span>
        ) : null}
      </div>
      {p.lock ? (
        <div class="inh-k">
          <Switch on={p.lock.on} label={p.lock.label} disabled={p.lock.disabled || !p.lock.onChange} onChange={p.lock.onChange} />
        </div>
      ) : null}
    </div>
  )
}
