/**
 * What starts a workflow, as a form: a schedule, a signed call from outside, an agent run that ended, a new message in
 * a mailbox. What a field does not cover (a template of the input, how often a mailbox is read) stays in the text.
 */
import { useState } from 'preact/hooks'

import type { AgentItem, McpServerInfo, WorkflowDefinition, WorkflowProblem } from '@client/core/types'
import { WEEKDAYS, weekdayName } from '../format'
import { EVERY, readCron, writeCron } from '../graph'
import { Menu, Pick } from '../pop'
import { appHref } from '../state'
import { Field, Icon, type IconName, Switch } from '../ui'
import { problemText } from '../workflows'
import { t, type TextKey } from '../i18n'

type Trigger = Record<string, unknown>
const KINDS = ['mail', 'schedule', 'webhook', 'event'] as const
export const TRIGGER_ICON: Record<string, IconName> = { mail: 'mail', schedule: 'clock', webhook: 'connections', event: 'agents' }

const text = (v: unknown): string => (typeof v === 'string' ? v : '')

export function Triggers(p: {
  slug: string
  def: WorkflowDefinition
  agents: AgentItem[]
  servers: McpServerInfo[]
  hookPath: string | null
  problems: WorkflowProblem[]
  can: boolean
  change: (d: WorkflowDefinition) => void
}) {
  const triggers = p.def.triggers ?? []
  const boxes = p.servers.filter((s) => s.folders)
  const put = (next: Trigger[]) => p.change({ ...p.def, triggers: next })
  const fresh = (kind: (typeof KINDS)[number]): Trigger =>
    kind === 'schedule'
      ? { kind, cron: '0 8 * * 1' }
      : kind === 'webhook'
        ? { kind, secret_env: 'WORKFLOW_HOOK_SECRET' }
        : kind === 'event'
          ? { kind, event: 'agent_run.finished' }
          : { kind, server: boxes[0]?.name ?? '', folder: boxes[0]?.folders?.[0] ?? '' }
  return (
    <div class="trigs">
      {triggers.length ? null : <p class="hint">{t('wf.t.none')}</p>}
      {triggers.map((x, i) => (
        <One key={i} {...p} at={i} trigger={x} boxes={boxes} set={(patch) => put(triggers.map((y, n) => (n === i ? clean({ ...y, ...patch }) : y)))} drop={() => put(triggers.filter((_, n) => n !== i))} />
      ))}
      {p.can && triggers.length < 10 ? (
        <Menu
          trigger={
            <button type="button" class="btn sm">
              <Icon name="add" />
              {t('wf.t.add')}
            </button>
          }
          items={KINDS.filter((k) => k !== 'webhook' || !triggers.some((x) => x.kind === 'webhook')).map((k) => ({
            label: t(`wf.t.${k}`),
            note: t(`wf.t.${k}Note`),
            icon: TRIGGER_ICON[k],
            onClick: () => put([...triggers, fresh(k)]),
          }))}
        />
      ) : null}
    </div>
  )
}

/** A trigger without the keys whose value is the default. */
const clean = (x: Trigger): Trigger => Object.fromEntries(Object.entries(x).filter(([, v]) => v !== undefined))

function One(p: {
  slug: string
  at: number
  trigger: Trigger
  agents: AgentItem[]
  boxes: McpServerInfo[]
  hookPath: string | null
  problems: WorkflowProblem[]
  can: boolean
  set: (patch: Trigger) => void
  drop: () => void
}) {
  const { trigger: x, can, set } = p
  const kind = String(x.kind)
  const known = (KINDS as readonly string[]).includes(kind)
  const label = known ? t(`wf.t.${kind}` as TextKey) : kind
  return (
    <div class="card pad trig" role="group" aria-label={label}>
      <header>
        <Icon name={TRIGGER_ICON[kind] ?? 'bolt'} />
        <b>{label}</b>
        {can ? (
          <button type="button" class="btn sq sm ghost" aria-label={t('wf.t.remove', { name: label })} title={t('wf.t.remove', { name: label })} onClick={p.drop}>
            <Icon name="trash" />
          </button>
        ) : null}
      </header>
      {p.problems
        .filter((q) => q.path.startsWith(`triggers[${p.at}]`))
        .map((q) => (
          <p key={q.path + q.message} class="hint bad">
            {problemText(q)}
          </p>
        ))}
      {kind === 'schedule' ? (
        <ScheduleFields cron={text(x.cron)} can={can} id={`trig-${p.at}`} onChange={(cron) => set({ cron })} />
      ) : kind === 'webhook' ? (
        <>
          <Field label={t('wf.t.secret')} id={`trig-${p.at}-env`} hint={t('wf.t.secretHint')}>
            <input id={`trig-${p.at}-env`} class="in mono" value={text(x.secret_env)} disabled={!can} onInput={(e) => set({ secret_env: e.currentTarget.value.trim() })} />
          </Field>
          {p.hookPath ? (
            <p class="hint">
              {t('wf.t.address')} <code>{p.hookPath}</code>
            </p>
          ) : null}
        </>
      ) : kind === 'event' ? (
        <>
          <Field label={t('tr.agent')}>
            <Pick
              label={t('tr.agent')}
              value={text(x.agent)}
              disabled={!can}
              options={[{ value: '', label: t('wf.t.anyAgent') }, ...p.agents.map((a) => ({ value: a.name, label: a.title || a.name }))]}
              onChange={(v) => set({ agent: v || undefined })}
            />
          </Field>
          <Field label={t('wf.t.ended')}>
            <Pick
              label={t('wf.t.ended')}
              value={text(x.status) || 'done'}
              disabled={!can}
              options={(['done', 'failed', 'any'] as const).map((v) => ({ value: v as string, label: t(`wf.t.ended.${v}`) }))}
              onChange={(v) => set({ status: v === 'done' ? undefined : v })}
            />
          </Field>
        </>
      ) : kind === 'mail' ? (
        <MailFields {...p} />
      ) : null}
    </div>
  )
}

function MailFields({ trigger: x, boxes, can, set, slug }: { trigger: Trigger; boxes: McpServerInfo[]; can: boolean; set: (patch: Trigger) => void; slug: string }) {
  const server = text(x.server)
  const folder = text(x.folder)
  const folders = boxes.find((s) => s.name === server)?.folders ?? []
  const withNow = (list: string[], now: string) => (now && !list.includes(now) ? [now, ...list] : list).map((v) => ({ value: v, label: v }))
  if (!boxes.length && !server)
    return (
      <p class="hint">
        {t('wf.t.noMailbox')}{' '}
        <a class="lnk" href={appHref(slug, 'mcp')}>
          {t('wf.t.connect')}
        </a>
      </p>
    )
  return (
    <>
      <Field label={t('mbx.server')}>
        <Pick
          label={t('mbx.server')}
          value={server}
          disabled={!can}
          options={withNow(boxes.map((s) => s.name), server)}
          onChange={(v) => set({ server: v, folder: boxes.find((s) => s.name === v)?.folders?.[0] ?? '' })}
        />
      </Field>
      <Field label={t('mbx.folder')} hint={t('wf.t.fromNow')}>
        <Pick label={t('mbx.folder')} value={folder} disabled={!can} options={withNow(folders, folder)} onChange={(v) => set({ folder: v })} />
      </Field>
      <Field label={t('wf.t.automatic')} hint={t('wf.t.automaticHint')}>
        <Switch on={x.include_automatic === true} disabled={!can} aria={t('wf.t.automatic')} onChange={(v) => set({ include_automatic: v || undefined })} />
      </Field>
    </>
  )
}

function ScheduleFields({ cron, can, id, onChange }: { cron: string; can: boolean; id: string; onChange: (cron: string) => void }) {
  const s = readCron(cron)
  // A line the fields can say may still be written by hand, once the person asks to.
  const [byHand, setByHand] = useState(false)
  const every = byHand ? 'custom' : s.every
  const set = (patch: Partial<typeof s>) => onChange(writeCron({ ...s, ...patch }))
  return (
    <>
      <Field label={t('wf.t.every')}>
        <Pick
          label={t('wf.t.every')}
          value={every}
          disabled={!can}
          options={EVERY.map((v) => ({ value: v, label: t(`wf.t.every.${v}`) }))}
          onChange={(v) => {
            setByHand(v === 'custom')
            if (v !== 'custom') set({ every: v })
          }}
        />
      </Field>
      {every === 'week' ? (
        <Field label={t('wf.t.weekday')}>
          <Pick label={t('wf.t.weekday')} value={String(s.weekday)} disabled={!can} options={WEEKDAYS.map((d, i) => ({ value: String(i), label: weekdayName(d) }))} onChange={(v) => set({ weekday: Number(v) })} />
        </Field>
      ) : null}
      {every === 'month' ? (
        <Field label={t('wf.t.day')} id={`${id}-day`}>
          <input id={`${id}-day`} class="in" type="number" min={1} max={31} value={s.day} disabled={!can} onInput={(e) => e.currentTarget.value && set({ day: Math.min(31, Math.max(1, Number(e.currentTarget.value))) })} />
        </Field>
      ) : null}
      {every === 'custom' ? (
        <Field label={t('wf.t.cron')} id={`${id}-cron`} hint={t('wf.t.cronHint')}>
          <input id={`${id}-cron`} class="in mono" value={cron} disabled={!can} onInput={(e) => onChange(e.currentTarget.value)} />
        </Field>
      ) : every === 'hour' ? (
        <Field label={t('wf.t.minute')} id={`${id}-min`}>
          <input id={`${id}-min`} class="in" type="number" min={0} max={59} value={Number(s.time.split(':')[1])} disabled={!can} onInput={(e) => set({ time: `08:${String(Math.min(59, Math.max(0, Number(e.currentTarget.value) || 0))).padStart(2, '0')}` })} />
        </Field>
      ) : (
        <Field label={t('wf.t.time')} id={`${id}-time`}>
          <input id={`${id}-time`} class="in" type="time" value={s.time} disabled={!can} onInput={(e) => e.currentTarget.value && set({ time: e.currentTarget.value })} />
        </Field>
      )}
    </>
  )
}
