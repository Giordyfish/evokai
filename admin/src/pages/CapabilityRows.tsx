/** The capabilities of an agent as rows, each with its settings and where they come from. Its safety ones sit in Security, the others in Knowledge. */
import type { AgentDef, GrantItem, GrantView } from '@client/core/types'
import { agentRow } from '../agentSettings'
import { capabilityRows, capabilityUsable } from '../grants'
import { t } from '../i18n'
import type { Item } from '../settings'
import { Field } from '../ui'
import { type AgentCtx, AgentRowOf } from './AgentSettings'
import { FewFirst } from './SettingsBoard'

/** A capability the settings view does not list (a service that is older, or one this deployment does not offer). */
const unlisted = (name: string): Item => ({ id: `capabilities.${name}`, group: 'capabilities', scope: 'agent', kind: 'map', lock: 'none', default: { enabled: false, config: {} }, effective: { enabled: false, config: {} }, source: 'default' })

/** Whether the application may use a capability here; one that does nothing may still be turned off. */
export const capabilityBlocked = (x: GrantItem | undefined, on: boolean): boolean => !!x && !capabilityUsable(x) && !(x.inert && on)

export function CapabilityRows({ view, ctx, safety, none }: { view: GrantView; ctx: AgentCtx; safety: boolean; /** What to say when there is none. */ none: string }) {
  const uses = ctx.draft.capabilities ?? {}
  const rows = capabilityRows(view, uses, safety).map((x) => ({ x, row: agentRow(ctx.items.find((i) => i.id === `capabilities.${x.name}`) ?? unlisted(x.name), ctx.draft) }))
  if (!rows.length) return <p class="hint">{none}</p>
  const on = (v: unknown): boolean => (v as { enabled?: boolean } | null)?.enabled === true
  return (
    <FewFirst
      rows={rows}
      idOf={(r) => r.row.item.id}
      keep={(r) => safety || r.row.differs || on(r.row.value)}
      draw={({ x, row }) => {
        const config = (row.value as { config?: Record<string, unknown> } | null)?.config
        return (
          <div key={x.name}>
            <AgentRowOf ctx={ctx} row={row} warn={on(row.value) && config?.acts_as === 'application' ? t('ag.capActsAsApplication') : undefined} />
            {x.inert ? <p class="hint">{t('ag.capInert')}</p> : null}
            {x.name === 'subagents' && on(row.value) ? <Subagents ctx={ctx} /> : null}
          </div>
        )
      }}
    />
  )
}

function Subagents({ ctx }: { ctx: AgentCtx }) {
  const names = (v: string): AgentDef['subagents'] =>
    v
      .split(',')
      .map((x) => x.trim())
      .filter(Boolean)
  return (
    <Field label={t('ag.subagents')} hint={t('ag.subagentsHint')} id="ag-subagents">
      <input id="ag-subagents" class="in mono" readOnly={ctx.readOnly} value={(ctx.draft.subagents ?? []).join(', ')} onChange={(e) => ctx.put({ ...ctx.draft, subagents: names(e.currentTarget.value) })} />
    </Field>
  )
}
