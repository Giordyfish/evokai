/**
 * The Security section of an agent: the controls with what applies to it and its own choices, the safety capabilities
 * that add to them, and its settings as JSON. It edits `security` (and `capabilities`) of the agent's draft: a save is
 * a new version of the agent, like any other change.
 */
import type { ComponentChildren } from 'preact'

import type { AgentDef, GrantView, SecurityPolicy, SecurityView } from '@client/core/types'
import { type AgentSummary, idleSettings, inheritedOf, parseSettings, summarise, withSettings } from '../agentSecurity'
import { t, tn } from '../i18n'
import { appHref } from '../state'
import { Btn, Field, Panel, Tag } from '../ui'
import { CapabilityRows } from './CapabilityRows'
import { SecurityControls } from './SecurityControls'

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
  /** The agent's settings as typed (the editor keeps them: a change of section must not lose a half-written JSON). */
  text: string
  setText: (v: string) => void
  canEdit: boolean
  /** Shown in place of the switch of a capability the application may not use. */
  locked: ComponentChildren
}) {
  const policy = (p.draft.security ?? null) as SecurityPolicy | null
  const put = (security: SecurityPolicy | null) => p.set({ security: security as AgentDef['security'] })
  /** The settings as text: the one source of what is saved for them, whoever edits it (the JSON box, a form). */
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
        <CapabilityRows view={p.grants} draft={p.draft} set={p.set} safety locked={p.locked} disabled={!p.canEdit} none={t('asec.capsNone')} />
      </Panel>
      <Panel title={t('asec.settings')}>
        {idle.length ? <p class="hint bad">{t('asec.idle', { settings: idle.join(', ') })}</p> : null}
        <Field id="asec-json" label={t('asec.settingsLabel')} hint={t('asec.settingsHint')} error={parseSettings(p.text) === null ? t('sec.settingsInvalid') : null}>
          <textarea
            id="asec-json"
            class="in mono"
            spellcheck={false}
            style="min-height:120px"
            readOnly={!p.canEdit}
            placeholder="{}"
            value={p.text}
            onInput={(e) => edit(e.currentTarget.value)}
          />
        </Field>
        <details>
          <summary class="hint">{t('asec.appSettings')}</summary>
          <pre class="mono" style="white-space:pre-wrap;font-size:12px">{JSON.stringify(p.view.effective.settings, null, 2)}</pre>
        </details>
      </Panel>
    </>
  )
}
