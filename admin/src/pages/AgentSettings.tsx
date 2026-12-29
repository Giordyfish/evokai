/**
 * The settings an agent can take from its application, inside the agent editor: a group of them in the section they
 * belong to, and the list of what the agent decides for itself. A change edits the agent's draft.
 */
import type { ComponentChildren } from 'preact'

import type { AgentDef } from '@client/core/types'
import { ALL, agentItems, type AgentRow, agentRow, decide, follow, follows, summary } from '../agentSettings'
import { rich, t, tn } from '../i18n'
import { equal, type Item, nameOf, valueText } from '../settings'
import { Btn, Panel, Tag } from '../ui'
import { usePreview } from './PreviewDialog'
import { AgentSettingRow, type Upstairs } from './SettingRow'
import { FewFirst } from './SettingsBoard'

/** What the editor shares with every group of settings. */
export interface AgentCtx {
  items: Item[]
  /** The agent's name and its application, for a preview. */
  name: string
  app: string
  draft: AgentDef
  /** The agent as saved, to mark what changed. */
  saved: AgentDef
  put: (next: AgentDef) => void
  up: Upstairs
  readOnly: boolean
  /** What else the saved agent sets that a lock holds, by setting. */
  held: (id: string) => readonly string[] | undefined
  /** Why the application may not use a setting, with the way to Permissions. */
  blocked: (id: string) => ComponentChildren
}

const changed = (x: AgentCtx, i: Item): boolean => {
  const a = agentRow(i, x.draft)
  const b = agentRow(i, x.saved)
  return a.own !== b.own || !equal(a.value, b.value)
}
/** Whether any of these settings differs from the saved agent. */
export const anyChanged = (x: AgentCtx, belongs: (i: Item) => boolean): boolean => agentItems(x.items).some((i) => belongs(i) && changed(x, i))

/** What applies to the agent for a setting, with the draft. */
export const effective = (x: AgentCtx, id: string): unknown => {
  const i = x.items.find((k) => k.id === id)
  return i ? agentRow(i, x.draft).value : undefined
}
/** The draft with a value of the agent's own. */
export const choose = (x: AgentCtx, id: string, v: unknown): AgentDef => decide(x.draft, id, v, x.items)

export function AgentRowOf(p: { ctx: AgentCtx; row: AgentRow; warn?: ComponentChildren }) {
  const { ctx, row } = p
  const id = row.item.id
  return (
    <AgentSettingRow
      row={row}
      up={ctx.up}
      readOnly={ctx.readOnly}
      changed={changed(ctx, row.item)}
      blocked={ctx.blocked(id) || undefined}
      warn={p.warn}
      held={ctx.held(id)}
      onChoose={(v) => ctx.put(decide(ctx.draft, id, v, ctx.items))}
      onFollow={() => ctx.put(follow(ctx.draft, [id], ctx.items))}
    />
  )
}

type Moves = Array<{ id: string; before: unknown; after: unknown }>

/** Goes back to following, after showing what it changes. */
function useFollow(ctx: AgentCtx) {
  const preview = usePreview(ctx.items)
  /** `security`: what giving up the agent's own security changes, when it goes too. */
  const ask = async (rows: AgentRow[], ids = rows.map((r) => r.item.id), security: Moves | null = null) => {
    const next = ids.length ? follow(ctx.draft, ids, ctx.items) : ctx.draft
    const pairs = rows.map((r) => ({ id: r.item.id, before: r.value, after: agentRow(r.item, next).value }))
    const moves = [...pairs.filter((x) => !equal(x.before, x.after)), ...(security ?? [])]
    const same = pairs.filter((x) => equal(x.before, x.after)).map((x) => x.id)
    const changes = moves.map((x) => ({ scope: 'agent' as const, application: ctx.app, name: ctx.name, ...x }))
    if (await preview.confirm(Promise.resolve({ changes, following: { same } }))) ctx.put(security ? { ...next, security: null } : next)
  }
  return { dialog: preview.dialog, ask }
}

/** The way back for every setting of a section, while the section has choices of its own. */
export function FollowSection({ ctx, belongs }: { ctx: AgentCtx; belongs: (i: Item) => boolean }) {
  const { dialog, ask } = useFollow(ctx)
  const own = agentItems(ctx.items)
    .filter(belongs)
    .map((i) => agentRow(i, ctx.draft))
    .filter((r) => r.own)
  if (!own.length || ctx.readOnly) return null
  return (
    <>
      {dialog}
      <Btn sm kind="ghost" onClick={() => void ask(own)}>
        {t('agi.followSection')}
      </Btn>
    </>
  )
}

/** The settings of a group as rows, the common ones first. */
export function AgentGroup({ ctx, belongs, perms }: { ctx: AgentCtx; belongs: (i: Item) => boolean; /** The page of the permissions. */ perms?: string }) {
  const rows = agentItems(ctx.items)
    .filter(belongs)
    .map((i) => agentRow(i, ctx.draft))
  // Nothing of the group is granted: say it once, with the settings a click away.
  if (perms && rows.length && rows.every((r) => ctx.blocked(r.item.id)))
    return (
      <>
        <p class="hint">{rich('agi.groupBlocked', { perms: <a href={perms}>{t('ag.permissions')}</a> })}</p>
        <details class="more inhs">
          <summary>{tn('inh.more', rows.length)}</summary>
          {rows.map((r) => (
            <AgentRowOf key={r.item.id} ctx={ctx} row={r} />
          ))}
        </details>
      </>
    )
  return <FewFirst rows={rows} idOf={(r) => r.item.id} keep={(r) => r.differs || r.ignored || !!ctx.held(r.item.id)?.length} draw={(r) => <AgentRowOf key={r.item.id} ctx={ctx} row={r} />} />
}

/** How the agent stands against its application, in a line. */
export function DifferenceTags({ ctx }: { ctx: AgentCtx }) {
  const s = summary(ctx.items, ctx.draft)
  return (
    <span class="marksum">
      <Tag tone={s.different.length ? 'vi' : ''}>{s.different.length ? tn('agi.nDiff', s.different.length) : t('agi.noDiff')}</Tag>
    </span>
  )
}

/** What changes from the application: each choice of the agent, editable here, and the way back for one or for all. */
export function Differences({ ctx, name, href, security, back }: { ctx: AgentCtx; name: string; href: string; /** The agent's security in a line. */ security: ComponentChildren; /** What its own security would become, null when it has none. */ back: Moves | null }) {
  const s = summary(ctx.items, ctx.draft)
  const { dialog, ask } = useFollow(ctx)
  const everything = agentItems(ctx.items).every((i) => follows(ctx.draft, i.id)) && !s.different.length && !back
  return (
    <>
      {dialog}
      <Panel
        tour="agent-own"
        title={t('agi.title')}
        actions={
          everything || ctx.readOnly ? null : (
            <Btn sm kind="ghost" onClick={() => void ask([...s.different, ...s.sameNow], [ALL], back)}>
              {t('agi.followAll')}
            </Btn>
          )
        }
      >
        <p class="hint">
          {t(s.different.length ? 'agi.sub' : everything ? 'agi.all' : 'agi.sameAll')} <a href={href}>{t('agi.open', { app: name })}</a>
        </p>
        <div class="inhs">
          {s.different.map((r) => (
            <AgentRowOf key={r.item.id} ctx={ctx} row={r} />
          ))}
        </div>
      </Panel>
      {s.sameNow.length ? (
        <Panel
          title={t('agi.sameTitle')}
          actions={
            ctx.readOnly ? null : (
              <Btn sm onClick={() => void ask(s.sameNow)}>
                {t('agi.follow')}
              </Btn>
            )
          }
        >
          <p class="hint">{tn('agi.sameHint', s.sameNow.length)}</p>
          <details class="more">
            <summary>{t('agi.sameList')}</summary>
            <ul class="plain samel">
              {s.sameNow.map((r) => (
                <li key={r.item.id}>
                  {nameOf(r.item.id)}: <b>{valueText(r.item, r.value)}</b>
                </li>
              ))}
            </ul>
          </details>
        </Panel>
      ) : null}
      <Panel
        title={t('ag.sec.sec')}
        actions={
          back && !ctx.readOnly ? (
            <Btn sm onClick={() => void ask([], [], back)}>
              {t('agi.follow')}
            </Btn>
          ) : null
        }
      >
        {security}
      </Panel>
    </>
  )
}
