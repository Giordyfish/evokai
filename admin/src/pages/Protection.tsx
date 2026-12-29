/**
 * The data protection profile of an application (residency, jurisdiction, retention, what the browser may send) and every external processor under it: allowed, or excluded and why.
 */
import { useState } from 'preact/hooks'
import { differs, useUnsaved } from '../unsaved'

import type { Application, ConsoleApplication, DataProtection, DataProtectionReport, ProcessorVerdict } from '@client/core/types'
import { describe, forApp } from '../api'
import { done, sparkle, toast } from '../magic'
import { useConsole, useLoad } from '../state'
import { Btn, Field, Panel, Seg, Switch, Tag } from '../ui'
import { Loads } from './common'
import { where } from './Providers'
import { t, tn, type TextKey } from '../i18n'
import { GEOS, profileForm, profileFrom, type ProfileValues, RETENTION } from '../protection'
import { JsonBox } from './JsonBox'

export function Protection({ app, a, reload }: { app: ConsoleApplication; a: Application; reload: () => Promise<void> }) {
  const report = useLoad(() => forApp(app.id).admin.dataProtection.get(), [app.id, JSON.stringify(a.data_protection ?? null)])
  return (
    <>
      <ProfileForm key={JSON.stringify(a.data_protection ?? null)} app={app} a={a} reload={reload} />
      <Loads load={report} what={t('what.processors')}>
        {(r) => (
          <>
            <Processors r={r} />
            <div style="height:16px" />
            <BuiltinTools r={r} />
          </>
        )}
      </Loads>
    </>
  )
}

/** The fields of a profile, for an application, a gateway or the whole system. The page around them saves. */
export function ProfileFields({ value, onChange, disabled }: { value: DataProtection; onChange: (v: DataProtection) => void; disabled?: boolean }) {
  // The lists stay as typed: the profile keeps only what they say.
  const [form, setForm] = useState<ProfileValues>(() => profileForm(value))
  const now = differs(profileFrom(form) ?? {}, value) ? profileForm(value) : form
  const set = (patch: Partial<ProfileValues>) => {
    const next = { ...now, ...patch }
    setForm(next)
    onChange(profileFrom(next) ?? {})
  }
  return (
    <fieldset class="bare" disabled={disabled}>
      <Field label={t('dp.residencyLabel')} hint={t('dp.residencyHint')}>
        <div style="display:grid;gap:8px">
          {GEOS.map((k) => (
            <Switch key={k} on={now.geos.includes(k)} disabled={disabled} label={t(`privacy.geo.${k}` as TextKey)} onChange={(v) => set({ geos: v ? [...now.geos, k] : now.geos.filter((x) => x !== k) })} />
          ))}
          <input class="in mono" value={now.countries} placeholder="DE,FR,IT" onInput={(e) => set({ countries: e.currentTarget.value })} aria-label={t('dp.countries')} />
        </div>
      </Field>
      <Field label={t('dp.jurisdictionLabel')} hint={t('dp.jurisdictionHint')}>
        <div style="display:grid;gap:8px">
          <Switch on={now.eu} disabled={disabled} label={t('dp.jurisdictionEu')} onChange={(eu) => set({ eu })} />
          <input class="in mono" value={now.jurisdictions} placeholder="CH" onInput={(e) => set({ jurisdictions: e.currentTarget.value })} aria-label={t('dp.countries')} />
        </div>
      </Field>
      <Field label={t('dp.retentionLabel')} hint={t('dp.retentionHint')}>
        <Seg options={RETENTION} value={now.retention} disabled={disabled} onChange={(retention) => set({ retention })} labels={{ any: t('dp.ret.any'), no_training: t('dp.ret.noTraining'), zero_retention: t('dp.ret.zero') }} />
      </Field>
      <Field label={t('dp.storageLabel')} hint={t('dp.storageHint')}>
        <Switch on={!!now.storage && now.retention !== 'zero_retention'} disabled={disabled} label={t('dp.storageSwitch')} onChange={(storage) => set({ storage })} />
      </Field>
      <Field label={t('dp.browserLabel')} hint={t('dp.browserHint')}>
        <div style="display:grid;gap:8px">
          <Switch on={now.voices} disabled={disabled} label={t('dp.onlineVoices')} onChange={(voices) => set({ voices })} />
          <Switch on={now.recognition} disabled={disabled} label={t('dp.onlineRecognition')} onChange={(recognition) => set({ recognition })} />
          <input class="in" value={now.vendors} placeholder={t('dp.vendorsPh')} onInput={(e) => set({ vendors: e.currentTarget.value })} aria-label={t('dp.vendors')} />
        </div>
      </Field>
      <JsonBox value={value as Record<string, unknown>} onChange={(v) => onChange(v as DataProtection)} disabled={disabled} />
    </fieldset>
  )
}

function ProfileForm({ app, a, reload }: { app: ConsoleApplication; a: Application; reload: () => Promise<void> }) {
  const c = useConsole()
  const saved = a.data_protection ?? {}
  const [profile, setProfile] = useState<DataProtection>(saved)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const changed = differs(profile, saved)
  const discard = () => {
    setProfile(saved)
    setError(null)
  }

  const save = async (e?: Event): Promise<boolean> => {
    const btn = e?.currentTarget as Element | undefined
    setSaving(true)
    setError(null)
    try {
      await forApp(app.id).admin.application.patch({ data_protection: Object.keys(profile).length ? profile : null })
      sparkle(btn)
      done(btn)
      toast(t('dp.saved'), t('dp.savedSub'))
      await c.reloadApps()
      await reload()
      return true
    } catch (err) {
      setError(describe(err))
      return false
    } finally {
      setSaving(false)
    }
  }
  useUnsaved(changed, { label: t('dp.profileTitle'), save: () => save(), discard })
  return (
    <Panel
      changed={changed}
      title={t('dp.profileTitle')}
      actions={
        <Btn sm kind="pri" check disabled={app.role !== 'owner'} busy={saving ? t('common.saving') : false} onClick={(e) => void save(e)}>
          {t('common.save')}
        </Btn>
      }
    >
      <p class="hint">{t('dp.profileSub')}</p>
      {error ? <p class="hint" style="color:var(--s-bad)">{error}</p> : null}
      <ProfileFields value={profile} onChange={setProfile} disabled={app.role !== 'owner'} />
    </Panel>
  )
}

function Processors({ r }: { r: DataProtectionReport }) {
  const excluded = r.processors.filter((x) => !x.allowed).length
  return (
    <Panel
      title={t('dp.processorsTitle')}
      actions={<Tag tone={excluded ? 'warn' : 'ok'}>{excluded ? tn('dp.excludedN', excluded) : t('dp.allAllowed')}</Tag>}
    >
      <div class="wx">
        <table class="tbl">
          <thead>
            <tr>
              <th>{t('dp.processor')}</th>
              <th>{t('prov.where')}</th>
              <th>{t('prov.controlledFrom')}</th>
              <th>{t('dp.verdict')}</th>
            </tr>
          </thead>
          <tbody>
            {r.processors.map((x) => (
              <Row key={`${x.kind}/${x.name}`} x={x} />
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  )
}

function BuiltinTools({ r }: { r: DataProtectionReport }) {
  const rows = r.builtinTools ?? []
  if (!rows.length) return null
  return (
    <Panel title={t('dp.builtinTitle')}>
      <p class="hint">{t('dp.builtinSub')}</p>
      <div class="wx">
        <table class="tbl">
          <thead>
            <tr>
              <th>{t('dp.builtinTool')}</th>
              <th>{t('dp.builtinAgent')}</th>
              <th>{t('dp.verdict')}</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((x) => (
              <tr key={`${x.agent}/${x.kind}`}>
                <td>
                  <code>{x.kind}</code>
                  {x.keepsData ? <div class="s">{t('dp.builtinKeeps')}</div> : null}
                  {x.egress === 'unrestricted' ? <div class="s">{t('dp.builtinAnyAddress')}</div> : null}
                  {x.egress === 'allow_list' ? <div class="s">{t('dp.builtinAllowList')}</div> : null}
                </td>
                <td>{x.agent}</td>
                <td>
                  <Tag tone={x.allowed ? 'ok' : 'warn'} dot>
                    {x.allowed ? t('dp.allowed') : t('dp.excluded')}
                  </Tag>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  )
}

function Row({ x }: { x: ProcessorVerdict }) {
  const f = x.facts
  return (
    <tr>
      <td>
        <code>{x.name}</code>
        <div class="s">
          {t(`dp.kind.${x.kind}` as TextKey)}
          {f?.title ? <> · {f.title}</> : null}
        </div>
      </td>
      <td>{where(f)}</td>
      <td>{f?.controlledFrom ?? (f?.inProcess ? t('dp.inProcess') : t('dp.unknown'))}</td>
      <td>
        <Tag tone={x.allowed ? 'ok' : 'warn'} dot>
          {x.allowed ? t('dp.allowed') : t('dp.excluded')}
        </Tag>
        {x.reasons.map((r) => (
          <div class="s" key={`${r.dimension}/${r.code}`}>
            {t(`dp.why.${r.dimension}.${r.code}` as TextKey)}
          </div>
        ))}
      </td>
    </tr>
  )
}
