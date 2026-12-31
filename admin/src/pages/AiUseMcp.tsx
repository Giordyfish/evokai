/**
 * The MCP servers of the AI tools on people's computers, on the page with all the AI in use: what each gateway sees and
 * decides. A gateway asks for the list only after an owner turned it on.
 */
import { useState } from 'preact/hooks'

import type { McpDecision, McpInUse, McpServerInUse } from '@client/core/types'
import { consoleJson, describe } from '../api'
import { ago } from '../format'
import { gwHref } from '../gateway'
import { num, rich, t, tn } from '../i18n'
import { toast } from '../magic'
import { Pick } from '../pop'
import { useLoad } from '../state'
import { Btn, Modal, Panel, Tag } from '../ui'
import { Loads } from './common'
import { toolName } from './GatewayRules'

type Group = McpInUse['gateways'][number]
const DECISIONS = ['allow', 'review', 'block'] as const
const options = () => DECISIONS.map((value) => ({ value, label: t(`aiu.mcp.${value}`), note: t(`aiu.mcp.${value}Note`) }))

export function McpPanel() {
  const load = useLoad(() => consoleJson<McpInUse>('GET', '/v1/admin/ai-use/mcp-servers'), [])
  return (
    <Loads load={load} what={t('what.mcpInUse')}>
      {(u) => (u.gateways.length ? <Servers u={u} reload={load.reload} /> : null)}
    </Loads>
  )
}

function Servers({ u, reload }: { u: McpInUse; reload: () => void }) {
  const [asking, setAsking] = useState<Group | null>(null)
  const [busy, setBusy] = useState(false)
  const many = u.gateways.length > 1
  const on = u.gateways.filter((g) => g.inventory)
  const group = (id: string) => u.gateways.find((g) => g.id === id)
  const save = async (g: Group, body: Record<string, unknown>) => {
    setBusy(true)
    try {
      await consoleJson('PATCH', `/v1/admin/gateways/${encodeURIComponent(g.id)}/mcp`, body)
      setAsking(null)
      reload()
    } catch (e) {
      toast(t('aiu.mcp.notSaved'), describe(e), null)
    } finally {
      setBusy(false)
    }
  }
  return (
    <Panel title={t('aiu.mcp')} cls="flat" actions={u.servers.length ? <Tag>{tn('aiu.mcp.n', u.servers.length)}</Tag> : undefined}>
      <div style="padding:4px 20px 14px">
      <p class="hint">{t('aiu.mcp.sub')}</p>
      <ul class="dktools">
        {u.gateways.map((g) => (
          <li key={g.id}>
            <div>
              <b>{g.name}</b>
              <span class="dkline">
                {g.inventory ? rich('aiu.mcp.newOnes', { decision: <Pick inline label={t('aiu.mcp.new')} value={g.new} options={options()} disabled={!g.mayDecide || busy} onChange={(v) => void save(g, { new: v })} /> }) : t('aiu.mcp.off')}
              </span>
            </div>
            {g.mayDecide ? (
              <Btn sm disabled={busy} onClick={() => setAsking(g)}>
                {t(g.inventory ? 'aiu.mcp.turnOff' : 'aiu.mcp.turnOn')}
              </Btn>
            ) : null}
          </li>
        ))}
      </ul>
      </div>
      {u.servers.length ? (
        <div class="wx">
          <table class="tbl">
            <thead>
              <tr>
                <th>{t('aiu.mcp.server')}</th>
                <th>{t('aiu.with')}</th>
                <th>{t('aiu.people')}</th>
                <th class="r">{t('aiu.mcp.computers')}</th>
                <th>{t('aiu.mcp.first')}</th>
                <th>{t('aiu.mcp.last')}</th>
                <th>{t('aiu.mcp.decision')}</th>
              </tr>
            </thead>
            <tbody>
              {u.servers.map((r) => (
                <Row key={`${r.gateway}/${r.key}`} r={r} g={group(r.gateway)} many={many} busy={busy} save={save} />
              ))}
            </tbody>
          </table>
        </div>
      ) : on.length ? (
        <p class="hint" style="padding:0 20px 16px">{on.some((g) => g.computers) ? t('aiu.mcp.none') : t('aiu.mcp.noComputers')}</p>
      ) : null}
      {asking ? (
        <Modal label={t(asking.inventory ? 'aiu.mcp.offAsk' : 'aiu.mcp.onAsk', { gateway: asking.name })} onClose={() => (busy ? undefined : setAsking(null))} cls="dlg">
          <h2>{t(asking.inventory ? 'aiu.mcp.offAsk' : 'aiu.mcp.onAsk', { gateway: asking.name })}</h2>
          {asking.inventory ? (
            <p>{t('aiu.mcp.offSub')}</p>
          ) : (
            <>
              <p>{t('aiu.mcp.onSub')}</p>
              <p>{rich('aiu.mcp.onNotice', { notice: <a href={gwHref(asking.slug, 'notice')}>{t('gw.tab.notice')}</a> })}</p>
            </>
          )}
          <div class="acts">
            <Btn disabled={busy} onClick={() => setAsking(null)}>
              {t('common.cancel')}
            </Btn>
            <Btn kind={asking.inventory ? 'danger' : 'pri'} disabled={busy} onClick={() => void save(asking, { inventory: !asking.inventory })}>
              {t(asking.inventory ? 'aiu.mcp.turnOff' : 'aiu.mcp.turnOn')}
            </Btn>
          </div>
        </Modal>
      ) : null}
    </Panel>
  )
}

function Row({ r, g, many, busy, save }: { r: McpServerInUse; g: Group | undefined; many: boolean; busy: boolean; save: (g: Group, body: Record<string, unknown>) => Promise<void> }) {
  const decide = (v: McpDecision) => g && void save(g, { rules: { [r.key]: v } })
  return (
    <tr>
      <td>
        <b>{r.names.join(', ')}</b>
        <div class="s">
          {t(`aiu.mcp.${r.kind}`)} <code>{r.target}</code>
          {many && g ? ` · ${g.name}` : ''}
        </div>
      </td>
      <td class="s">{r.tools.map((x) => toolName(x)).join(', ')}</td>
      <td class="s">{r.people.slice(0, 4).join(', ') + (r.people.length > 4 ? ` +${num(r.people.length - 4)}` : '')}</td>
      <td class="r">{num(r.computers)}</td>
      <td class="s">{ago(r.first)}</td>
      <td class="s">{ago(r.last)}</td>
      <td>
        <Pick label={t('aiu.mcp.decision')} value={r.decision} options={options()} disabled={!g?.mayDecide || busy} onChange={decide} />
        {r.decision === 'review' && !r.decided ? <div class="s">{t('aiu.mcp.waits')}</div> : null}
        {r.cannot ? <div class="s">{tn('aiu.mcp.cannot', r.cannot)}</div> : null}
      </td>
    </tr>
  )
}
