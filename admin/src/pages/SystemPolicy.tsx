/**
 * The system settings (deployment owners): everything the whole deployment gives its applications and agents, in one
 * place. The defaults of the agents, those of the applications, security minimums and what everyone starts from, the
 * data protection every application must meet, and the versions of it all.
 */
import { useMemo, useState } from 'preact/hooks'

import type { DataProtection, SecurityControl, SecurityMode, SecurityPolicy, SecurityView } from '@client/core/types'
import { aboveSystem, parseSettings, withSettings } from '../agentSecurity'
import { consoleJson, describe } from '../api'
import { t } from '../i18n'
import { toast } from '../magic'
import { type PolicyContent, type PolicyTestResult, systemPolicy, testFailures } from '../policy'
import { settingsOf } from '../security'
import { aboveApplicationSettings, type AboveView } from '../securityFields'
import { systemSettings } from '../settingsApi'
import { setTitle, useConsole, useLoad } from '../state'
import { Hero, Panel, Tabs } from '../ui'
import { differs, useUnsaved } from '../unsaved'
import { Loads } from './common'
import { CopyPolicy, PolicyHistory, PolicyTests, TestFailures } from './PolicyTools'
import { PersonalDataPanel } from './PersonalData'
import { usePreview } from './PreviewDialog'
import { ProfileFields } from './Protection'
import { SecurityControls } from './SecurityControls'
import { SecuritySettings } from './SecuritySettings'
import { SettingsBoard } from './SettingsBoard'

interface SystemView {
  version: number
  content: PolicyContent
  effective: { modes: Record<string, SecurityMode>; settings: Record<string, unknown>; floors: Record<string, SecurityMode>; locked?: string[] }
  enabled: boolean
  controls: SecurityControl[]
  above?: AboveView
  piiModel?: SecurityView['piiModel']
  pictures?: SecurityView['pictures']
  piiExtraTypes?: SecurityView['piiExtraTypes']
}

const PARTS = ['agents', 'apps', 'security', 'protection', 'history'] as const
type PartId = (typeof PARTS)[number]
const partHref = (p: PartId): string => (p === 'agents' ? '#/policy' : `#/policy?s=${p}`)

export function SystemPolicy({ q }: { q: URLSearchParams }) {
  setTitle(t('page.systemPolicy'))
  const part = PARTS.find((p) => p === q.get('s')) ?? 'agents'
  const find = q.get('find') ?? undefined
  const api = useMemo(() => systemSettings(), [])
  return (
    <>
      <Hero title={t('page.systemPolicy')} sub={t('sys2.sub')} />
      <Tabs label={t('page.systemPolicy')} current={part} items={PARTS.map((p) => ({ key: p, label: t(`sys2.${p}`), href: partHref(p) }))} />
      {part === 'agents' || part === 'apps' ? (
        <SettingsBoard
          key={part}
          level="system"
          api={api}
          scope={part === 'agents' ? 'agent' : 'application'}
          up={{ system: null }}
          label={t(`sys2.${part}`)}
          find={find}
          intro={<p class="hint">{t(part === 'agents' ? 'sys2.agentsIntro' : 'sys2.appsIntro')}</p>}
          deps={[part]}
        />
      ) : (
        <Policy part={part} />
      )}
    </>
  )
}

/** The parts kept in the policy itself: security and data protection, and its versions. */
function Policy({ part }: { part: 'security' | 'protection' | 'history' }) {
  const load = useLoad(() => consoleJson<SystemView>('GET', '/v1/console/system-policy'), [])
  const api = useMemo(() => systemPolicy(), [])
  const c = useConsole()
  if (part === 'history')
    return (
      <>
        <div class="grid g2">
          <PolicyHistory api={api} canEdit onChanged={load.reload} stamp={load.data?.version} />
          <PolicyTests api={api} canEdit stamp={load.data?.version} />
        </div>
        <CopyPolicy api={api} sources={c.apps.map((a) => ({ value: a.slug, label: a.name }))} onChanged={load.reload} />
      </>
    )
  return (
    <Loads load={load} what={t('page.systemPolicy')}>
      {(view) => <Editor key={`${part}${view.version}`} part={part} view={view} onSaved={load.set} />}
    </Loads>
  )
}

function Editor({ part, view, onSaved }: { part: 'security' | 'protection'; view: SystemView; onSaved: (v: SystemView) => void }) {
  const saved = { security: (view.content.security ?? null) as SecurityPolicy | null, profile: (view.content.data_protection ?? {}) as DataProtection }
  const [security, setSecurity] = useState(saved.security)
  const [profile, setProfile] = useState(saved.profile)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [failures, setFailures] = useState<PolicyTestResult[] | null>(null)
  const [note, setNote] = useState<string | null>(null)
  const preview = usePreview([])
  const parts = () => ({
    security: security && Object.keys(security).length ? security : null,
    data_protection: Object.keys(profile).length ? profile : null,
  })

  const put = async (why: string | null, force: boolean): Promise<boolean> => {
    setSaving(true)
    try {
      const v = await consoleJson<SystemView>('PUT', '/v1/console/system-policy', { ...parts(), note: why, force })
      setFailures(null)
      toast(t('sys.saved'), t('sys.savedSub', { n: v.version }))
      onSaved(v)
      return true
    } catch (err) {
      const f = testFailures(err)
      if (f) setFailures(f)
      else setError(describe(err))
      return false
    } finally {
      setSaving(false)
    }
  }
  const save = async (): Promise<boolean> => {
    setError(null)
    try {
      const { security: s, data_protection: d } = parts()
      const ok = await preview.confirm(systemSettings().preview({ values: {}, ...(part === 'security' ? { security: s } : { data_protection: d }) }))
      if (!ok) return false
      setNote(ok.note)
      return await put(ok.note, false)
    } catch (err) {
      setError(describe(err))
      return false
    }
  }
  const discard = () => {
    setSecurity(saved.security)
    setProfile(saved.profile)
    setError(null)
    setFailures(null)
  }
  const changed = differs(security ?? {}, saved.security ?? {}) || differs(profile, saved.profile)
  useUnsaved(changed, { label: t(`sys2.${part}`), save, discard })

  return (
    <>
      {preview.dialog}
      {!view.enabled ? <p class="hint bad">{t('sec.guardOff')}</p> : null}
      {error ? (
        <p class="hint bad" role="alert">
          {error}
        </p>
      ) : null}
      {failures ? <TestFailures failures={failures} busy={saving} onForce={() => void put(note, true)} /> : null}
      {part === 'security' ? (
        <>
          <Panel tour="sys-controls" title={t('sec.controls')}>
            <p class="hint">{t('sys2.controlsHint')}</p>
            <SecurityControls controls={view.controls} up={aboveSystem(view.controls)} policy={security} onChange={setSecurity} level="system" locks={{}} labels={{ off: t('sys.none') }} />
          </Panel>
          <PersonalDataPanel
            json={JSON.stringify(settingsOf(security ?? {}))}
            setJson={(v) => setSecurity(withSettings(security, parseSettings(v) ?? {}))}
            now={view.effective.settings}
            extraTypes={view.piiExtraTypes ?? []}
            localModel={view.piiModel}
            pictures={view.pictures}
          />
          <Panel title={t('sys2.start')}>
            <p class="hint">{t('sys2.startHint')}</p>
            <SecuritySettings
              value={settingsOf(security ?? {})}
              onChange={(v) => setSecurity(withSettings(security, v))}
              above={aboveApplicationSettings(view.above)}
              level="system"
            />
          </Panel>
        </>
      ) : (
        <Panel title={t('sys.protection')}>
          <p class="hint">{t('sys2.protectionHint')}</p>
          <ProfileFields value={profile} onChange={setProfile} />
        </Panel>
      )}
    </>
  )
}
