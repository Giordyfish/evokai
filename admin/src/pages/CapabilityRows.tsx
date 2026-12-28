/** The capabilities of an agent as rows: a switch and, while on, its settings. Its safety ones sit in Security, the others in Knowledge. */
import type { ComponentChildren } from 'preact'

import type { AgentDef, GrantItem, GrantView } from '@client/core/types'
import { capDescription, safetyText } from '../capabilityText'
import { capabilityRows, capabilityUsable } from '../grants'
import { t } from '../i18n'
import { toast } from '../magic'
import { Field, Switch, Tag } from '../ui'

export function CapabilityRows(p: {
  view: GrantView
  draft: AgentDef
  set: (patch: Partial<AgentDef>) => void
  safety: boolean
  /** Shown in place of the switch when the application may not use it. */
  locked: ComponentChildren
  disabled?: boolean
  /** What to say when there is none. */
  none: string
}) {
  const uses = p.draft.capabilities ?? {}
  const items = capabilityRows(p.view, uses, p.safety)
  if (!items.length) return <p class="hint">{p.none}</p>
  const put = (name: string, enabled: boolean, config: Record<string, unknown>) => p.set({ capabilities: { ...uses, [name]: { enabled, config } } })
  const row = (x: GrantItem) => {
    const use = uses[x.name]
    const on = !!use?.enabled
    const ok = capabilityUsable(x) || (!!x.inert && on)
    const said = p.safety ? safetyText(x.name) : null
    return (
      <div key={x.name}>
        <div class={`opt ${ok ? '' : 'blocked'}`}>
          <div class="t">
            <b>{said ? said.name : <code>{x.name}</code>}</b>
            <small>
              {said ? (
                <>
                  <code>{x.name}</code> · {said.adds}
                </>
              ) : (
                capDescription(x)
              )}
            </small>
          </div>
          {ok ? <Switch on={on} aria={said?.name ?? x.name} disabled={p.disabled} onChange={(v) => put(x.name, v, use?.config ?? {})} /> : p.locked}
        </div>
        {x.inert ? <p class="hint">{t('ag.capInert')}</p> : null}
        {on && use?.config?.acts_as === 'application' ? (
          <p style="margin:4px 0 8px">
            <Tag tone="warn" dot>
              {t('ag.capActsAsApplication')}
            </Tag>
          </p>
        ) : null}
        {on && !x.inert ? (
          <Field label={t('ag.capSettings', { name: x.name })} hint={t('ag.capSettingsHint')}>
            <textarea
              class="in mono"
              rows={3}
              style="min-height:84px"
              readOnly={p.disabled}
              value={JSON.stringify(use?.config ?? {}, null, 2)}
              onChange={(e) => {
                try {
                  put(x.name, true, JSON.parse(e.currentTarget.value || '{}') as Record<string, unknown>)
                } catch {
                  toast(t('ag.capSettingsBad'), x.name, null)
                }
              }}
            />
          </Field>
        ) : null}
        {on && x.name === 'subagents' ? (
          <Field label={t('ag.subagents')} hint={t('ag.subagentsHint')}>
            <input
              class="in mono"
              readOnly={p.disabled}
              value={(p.draft.subagents ?? []).join(', ')}
              onChange={(e) =>
                p.set({
                  subagents: e.currentTarget.value
                    .split(',')
                    .map((v) => v.trim())
                    .filter(Boolean),
                })
              }
            />
          </Field>
        ) : null}
      </div>
    )
  }
  return <>{items.map(row)}</>
}
