/** New and changed tools of an MCP server (the control `tools.changes`): what changed, and the approval. */
import { useState } from 'preact/hooks'

import type { ConsoleApplication, McpServerInfo, ToolDefinition, ToolVersionRef, ToolVersions } from '@client/core/types'
import { describe, forApp } from '../api'
import { wordDiff } from '../diff'
import { ago } from '../format'
import { toast } from '../magic'
import { useLoad } from '../state'
import { approvable, fieldText, rulesOf, shownFields, TOO_LARGE } from '../toolVersions'
import { Btn, Panel, Tag } from '../ui'
import { t } from '../i18n'

const flag = (v: boolean | null): string => t(v === null ? 'mcp.v.unsaid' : v ? 'mcp.v.yes' : 'mcp.v.no')

export function McpToolVersions({ app, server, reload }: { app: ConsoleApplication; server: McpServerInfo; reload: () => Promise<void> }) {
  const api = forApp(app.id)
  const load = useLoad(() => api.admin.mcpServers.tools(server.id ?? server.name), [app.id, server.name, server.checkedAt, server.toolsWaiting])
  const [busy, setBusy] = useState<string | null>(null)
  const data = load.data
  // With the control off and nothing kept there is nothing to say.
  if (!data || (data.mode === 'off' && !data.items.length)) return null
  const may = app.role !== 'viewer'
  const waiting = data.items.filter((x) => x.waiting.length)
  const approved = data.items.filter((x) => x.approved)
  const all = approvable(data.items)

  const decide = async (what: 'approve' | 'hold', items: ToolVersionRef[], key: string) => {
    setBusy(key)
    try {
      if (what === 'approve') await api.admin.mcpServers.approveTools(server.id ?? server.name, items)
      else await api.admin.mcpServers.holdTools(server.id ?? server.name, items)
      toast(t(what === 'approve' ? 'mcp.v.approvedOk' : 'mcp.v.held'), items.map((x) => x.tool).join(', '), null)
    } catch (err) {
      toast(t('mcp.v.failed'), describe(err), null)
    } finally {
      // After a refusal too: what waits may have changed in the meantime.
      await Promise.all([load.reload(), reload()])
      setBusy(null)
    }
  }

  return (
    <div style="margin-top:16px">
      <Panel
        title={t('mcp.v.title')}
        actions={
          may && all.length > 1 ? (
            <Btn sm busy={busy === 'all' ? t('common.saving') : false} onClick={() => void decide('approve', all, 'all')}>
              {t('mcp.v.approveAll')}
            </Btn>
          ) : undefined
        }
      >
        <p class="hint">{t(`mcp.v.${data.mode}`)}</p>
        {!waiting.length ? <p class="hint">{t(data.items.length ? 'mcp.v.none' : 'mcp.v.nothing')}</p> : null}
        {waiting.map((x) =>
          x.waiting.map((v) => <Version key={v.fingerprint} item={x} v={v} may={may} busy={busy === v.fingerprint} onApprove={(ack) => void decide('approve', [{ tool: x.tool, fingerprint: v.fingerprint, ...(ack ? { acknowledged: true } : {}) }], v.fingerprint)} />),
        )}
        {approved.length ? (
          <details style="margin-top:12px">
            <summary>{t('mcp.v.approvedList')}</summary>
            <div class="wx">
              <table class="tbl">
                <tbody>
                  {approved.map((x) => (
                    <tr key={x.tool}>
                      <td>
                        <code>{x.tool}</code>
                      </td>
                      <td class="s">{x.approved!.decidedBy ? t('mcp.v.by', { who: x.approved!.decidedBy, when: ago(x.approved!.decidedAt) }) : t('mcp.v.asFirst')}</td>
                      <td>
                        {may ? (
                          <Btn sm kind="ghost" busy={busy === x.approved!.fingerprint ? t('common.saving') : false} onClick={() => void decide('hold', [{ tool: x.tool, fingerprint: x.approved!.fingerprint }], x.approved!.fingerprint)}>
                            {t('mcp.v.hold')}
                          </Btn>
                        ) : null}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
        ) : null}
      </Panel>
    </div>
  )
}

type Item = ToolVersions['items'][number]

function Version({ item, v, may, busy, onApprove }: { item: Item; v: Item['waiting'][number]; may: boolean; busy: boolean; onApprove: (acknowledged: boolean) => void }) {
  const [read, setRead] = useState(false)
  const before: ToolDefinition | null = item.before
  const rules = rulesOf(v)
  return (
    <div style="margin-top:14px;padding-top:14px;border-top:1px solid var(--hair2)">
      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
        <code>{item.tool}</code>
        <Tag tone={before ? 'warn' : undefined}>{t(before ? 'mcp.v.changed' : 'mcp.v.new')}</Tag>
        <span class="hint" style="margin:0">
          {t('mcp.v.seen', { when: ago(v.seenAt) })}
        </span>
      </div>
      {rules.length ? <p class="hint" style="color:var(--s-bad)">{t('mcp.v.findings', { rules: rules.join(', ') })}</p> : null}
      {v.findings.includes(TOO_LARGE) ? <p class="hint" style="color:var(--s-bad)">{t('mcp.v.tooLarge')}</p> : null}
      {shownFields(v, before).map((f) => (
        <div key={f} style="margin-top:10px">
          <div class="hint" style="margin:0">
            {t(`mcp.v.f.${f}`)}
          </div>
          {f === 'target' ? (
            <p style="margin:4px 0 0">{t('mcp.v.f.targetText')}</p>
          ) : (
            <div class="evdiff" style="max-height:320px;overflow:auto">
              {before
                ? wordDiff(fieldText(before, f, flag), fieldText(v.definition, f, flag)).map((d, i) =>
                    d.kind === 'same' ? <span key={i}>{d.text}</span> : d.kind === 'add' ? <ins key={i}>{d.text}</ins> : <del key={i}>{d.text}</del>,
                  )
                : fieldText(v.definition, f, flag)}
            </div>
          )}
        </div>
      ))}
      {may ? (
        <div style="display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin-top:10px">
          {v.findings.length ? (
            <label style="display:inline-flex;gap:8px;align-items:center">
              <input type="checkbox" checked={read} onChange={(e) => setRead(e.currentTarget.checked)} />
              {t('mcp.v.read')}
            </label>
          ) : null}
          <Btn sm kind="pri" disabled={!!v.findings.length && !read} busy={busy ? t('common.saving') : false} onClick={() => onApprove(read)}>
            {t('mcp.v.approve')}
          </Btn>
        </div>
      ) : null}
    </div>
  )
}
