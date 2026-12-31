/**
 * The Security section of an agent: the controls with what applies to it and its own choices, the safety capabilities
 * that add to them, and its settings. It edits `security` (and `capabilities`) of the agent's draft: a save is
 * a new version of the agent, like any other change.
 */
import type { AgentDef, GrantView, SecurityPolicy, SecurityView } from '@client/core/types'
import { type AgentSummary, idleSettings, inheritedOf, parseSettings, resolveControl, summarise, withSettings } from '../agentSecurity'
import { t, tn } from '../i18n'
import { aboveAgentSettings } from '../securityFields'
import { appHref } from '../state'
import { Btn, Panel, Tag } from '../ui'
import type { AgentCtx } from './AgentSettings'
import { CapabilityRows } from './CapabilityRows'
import { PersonalDataPanel } from './PersonalData'
import { SecurityControls } from './SecurityControls'
import { SecuritySettings } from './SecuritySettings'

type Json = Record<string, unknown>
const part = (o: Json, key: string): Json => (o[key] && typeof o[key] === 'object' ? (o[key] as Json) : {})
/** The application's settings with the agent's own choices on personal data on top. */
const withOwnPii = (app: Json, own: Json): Json => ({ ...app, pii: { ...part(app, 'pii'), model: { ...part(part(app, 'pii'), 'model'), ...part(part(own, 'pii'), 'model') } } })

/** How an agent stands against its application, in a line. */
export function SecuritySummary({ sum }: { sum: AgentSummary }) {
  const d = sum.differences.length
  return (
    <span class="marksum">
      <Tag tone={d ? 'vi' : ''}>{d ? tn('asec.nDiff', d) : t('sec.followsApp')}</Tag>
      {sum.looser ? (
        <Tag tone="warn" dot>
          {tn('asec.nLooser', sum.looser)}
        </Tag>
      ) : null}
    </span>
  )
}

export function AgentSecurity(p: {
  slug: string
  view: SecurityView
  grants: GrantView
  draft: AgentDef
  set: (patch: Partial<AgentDef>) => void
  /** The agent's settings as JSON text. */
  text: string
  setText: (v: string) => void
  canEdit: boolean
  /** What the capability rows share with the rest of the editor. */
  ctx: AgentCtx
}) {
  const policy = (p.draft.security ?? null) as SecurityPolicy | null
  const put = (security: SecurityPolicy | null) => p.set({ security: security as AgentDef['security'] })
  /** The settings as text: the one source of what is saved for them, whichever form edits it. */
  const edit = (text: string) => {
    p.setText(text)
    const parsed = parseSettings(text)
    if (parsed) put(withSettings(policy, parsed))
  }
  const up = inheritedOf(p.view)
  const sum = summarise(p.view.controls, up, policy)
  // Settings of the saved version that a lock leaves without effect (the service says which).
  const idle = idleSettings(p.view.agents.find((a) => a.name === p.draft.name)?.ignored)
  const chosen = !!policy?.mode || Object.keys(policy?.modes ?? {}).length > 0
  return (
    <>
      <Panel
        tour="agent-security"
        title={t('ag.sec.sec')}
        actions={
          chosen && p.canEdit ? (
            <Btn sm kind="ghost" onClick={() => put(withSettings(null, parseSettings(p.text) ?? {}))}>
              {t('asec.backAll')}
            </Btn>
          ) : null
        }
      >
        <p class="hint">
          {t('asec.sub')} <a href={appHref(p.slug, 'security')}>{t('asec.openApp')}</a>
        </p>
        {p.view.enabled ? null : <p class="hint bad">{t('sec.guardOff')}</p>}
        <p class="asum">
          <SecuritySummary sum={sum} /> <span class="hint">{t('asec.counts', { enforce: sum.count.enforce, monitor: sum.count.monitor, off: sum.count.off })}</span>
        </p>
        <SecurityControls controls={p.view.controls} up={up} policy={policy} onChange={put} level="agent" readOnly={!p.canEdit} />
      </Panel>
      <Panel title={t('asec.caps')}>
        <p class="hint">{t('asec.capsHint')}</p>
        <CapabilityRows view={p.grants} ctx={p.ctx} safety none={t('asec.capsNone')} />
      </Panel>
      <PersonalDataPanel
        json={p.text}
        setJson={edit}
        now={withOwnPii(p.view.effective.settings, parseSettings(p.text) ?? {})}
        inherited={p.view.effective.settings}
        mode={resolveControl('pii.model', up, policy).mode}
        extraTypes={p.view.piiExtraTypes ?? []}
        localModel={p.view.piiModel}
        pictures={p.view.pictures}
        readOnly={!p.canEdit}
      />
      <Panel title={t('asec.settings')}>
        {idle.length ? <p class="hint bad">{t('asec.idle', { settings: idle.join(', ') })}</p> : null}
        <p class="hint">{t('asec.settingsHint')}</p>
        <SecuritySettings value={parseSettings(p.text) ?? {}} onChange={(v) => edit(JSON.stringify(v, null, 2))} above={aboveAgentSettings(p.view.effective.settings, p.view.policy as Json, p.view.above)} level="agent" disabled={!p.canEdit} />
      </Panel>
    </>
  )
}
