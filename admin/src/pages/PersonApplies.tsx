/**
 * What applies to a person of a gateway with one tool, and where each thing comes from. It is worked out from the rules a
 * request meets: nobody signs in as the person.
 */
import { useState } from 'preact/hooks'

import type { EffectiveRow, Gateway, GatewayPerson, PersonEffective } from '@client/core/types'
import { gateways } from '../gateway'
import { num, t, type TextKey } from '../i18n'
import { Pick } from '../pop'
import { useLoad } from '../state'
import { Btn, Field, Icon, Modal, Tag } from '../ui'
import { Loads } from './common'
import { toolsOf } from './GatewayRules'

const NAMES: Record<string, TextKey> = {
  use: 'gwp.f.use',
  models: 'gwp.models',
  tokens_per_day: 'gw.perDay',
  tokens_per_month: 'gw.perMonth',
  level: 'gwr.personal',
  secrets: 'gwr.secrets',
  topics: 'gwc.list.topics',
  commands: 'gwc.list.commands',
  hosts: 'gwc.list.hosts',
  links: 'gwc.list.links',
  max_chars: 'gwp.f.chars',
  requests_per_minute: 'gwp.f.rate',
  instructions: 'gwc.notes',
  supervisor: 'gwc.sup',
}
const nameOf = (field: string): string => {
  const key = NAMES[field] ?? (field.startsWith('controls.') ? (`gwc.${field.slice(9)}` as TextKey) : null)
  return key ? t(key) : field
}
const from = (x: { from: string; name: string }): string => (x.from === 'profile' ? t('gwp.from.profile', { name: x.name }) : t(`gwp.from.${x.from}` as TextKey))

/** A value in words. */
export function said(field: string, v: unknown): string {
  if (field === 'use') return t(v === 'block' ? 'gwr.block' : 'gwr.allow')
  if (field === 'level') return v === 'off' ? t('gwr.notHidden') : t(`sec.pii.level.${v as 'basic'}`)
  if (field === 'secrets') return t(v ? 'gwr.checked' : 'gwr.notChecked')
  if (field === 'models') return Array.isArray(v) && v.length ? v.join(', ') : t('gwp.any')
  if (field === 'tokens_per_day' || field === 'tokens_per_month') return v ? num(Number(v)) : t('gwp.noCap')
  if (field === 'new' || /^(local|remote):/.test(field)) return t(`aiu.mcp.${v as 'allow'}`)
  if (Array.isArray(v)) return v.length ? v.join(', ') : t('gwp.empty')
  if (typeof v === 'number') return num(v)
  return v === null || v === undefined || v === '' ? t('gwp.empty') : String(v)
}

/** One thing that applies, where it comes from, and what the other levels say. */
export function Applies({ row, label }: { row: EffectiveRow; label?: string }) {
  return (
    <tr>
      <th scope="row">{label ?? nameOf(row.field)}</th>
      <td style="overflow-wrap:anywhere">{said(row.field, row.value)}</td>
      <td>
        {from(row)}{' '}
        {row.locked ? (
          <Tag>
            <Icon name="lock" /> {t('gwp.locked')}
          </Tag>
        ) : null}
        {row.others.map((o, i) => (
          <div class="s" key={i} style="overflow-wrap:anywhere">
            {t(o.nearer ? 'gwp.heldBack' : 'gwp.instead', { from: from(o), value: said(row.field, o.value) })}
          </div>
        ))}
      </td>
    </tr>
  )
}

export function Table({ rows, labels }: { rows: EffectiveRow[]; labels?: Record<string, string> }) {
  return (
    <div class="wx">
      <table class="tbl">
        <thead>
          <tr>
            <th>{t('gwp.thing')}</th>
            <th>{t('gwp.value')}</th>
            <th>{t('gwp.where')}</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <Applies key={r.field} row={r} label={labels?.[r.field]} />
          ))}
        </tbody>
      </table>
    </div>
  )
}

export function PersonApplies({ g, k, onClose }: { g: Gateway; k: GatewayPerson; onClose: () => void }) {
  const tools = toolsOf(g.providers)
  const [tool, setTool] = useState(tools[0]?.id ?? 'claude_code')
  const load = useLoad(() => gateways.effective(g.id, k.id, tool), [g.id, k.id, tool])
  return (
    <Modal label={t('gwp.appliesTo', { name: k.label })} onClose={onClose} cls="dlg gwrdlg wide">
      <h2>{t('gwp.appliesTo', { name: k.label })}</h2>
      <p class="hint">{t('gwp.appliesSub')}</p>
      <Field label={t('gwr.tool')}>
        <Pick label={t('gwr.tool')} value={tool} options={tools.map((x) => ({ value: x.id, label: x.name }))} onChange={setTool} />
      </Field>
      <Loads load={load} what={t('what.gatewayProfiles')}>
        {(e) => <Whole e={e} />}
      </Loads>
      <div class="acts">
        <Btn onClick={onClose}>{t('common.close')}</Btn>
      </div>
    </Modal>
  )
}

/** Everything that applies: the profiles, the rules, the skills, the MCP servers. */
export function Whole({ e }: { e: PersonEffective }) {
  // What nobody chose stays folded: the rest is what somebody decided.
  const chosen = e.rows.filter((r) => r.from !== 'default' || ['use', 'models', 'level', 'secrets'].includes(r.field))
  const others = e.rows.filter((r) => !chosen.includes(r))
  return (
    <>
      <p>
        {t('gwp.title')}:{' '}
        {e.profiles.length
          ? e.profiles.map((p) => (
              <Tag key={p.id}>
                {p.name} ({p.group ? t('gwp.byGroup', { group: p.group }) : t('gwp.byHand')})
              </Tag>
            ))
          : t('gwp.noProfile')}
      </p>
      <Table rows={chosen} />
      {others.length ? (
        <details class="more">
          <summary>{t('gwp.rest')}</summary>
          <Table rows={others} />
        </details>
      ) : null}
      {e.skills.length ? (
        <>
          <h3>{t('csk.title')}</h3>
          <ul class="checks">
            {e.skills.map((s) => (
              <li key={s.name}>
                <b>{s.name}</b> <span class="s">{s.from === 'gateway' ? t('gwp.everyone') : from({ from: s.from, name: s.profile })}</span>
              </li>
            ))}
          </ul>
        </>
      ) : null}
      {e.mcp ? (
        <>
          <h3>{t('aiu.mcp')}</h3>
          <Table rows={[e.mcp.new, ...e.mcp.rules]} labels={{ new: t('aiu.mcp.new'), ...Object.fromEntries(e.mcp.rules.map((r) => [r.field, r.field.replace(/^(local|remote):/, '')])) }} />
        </>
      ) : null}
      {e.modelRules.length ? <p>{t('gwp.modelRules', { names: e.modelRules.join(', ') })}</p> : null}
    </>
  )
}
