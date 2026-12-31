/** Ready-made rules for a kind of team: fill in the tools and the limits, see what changes, apply. They only add. */
import { useState } from 'preact/hooks'

import type { ConsoleApplication, RuleSet, RuleSetPreview } from '@client/core/types'
import { describe, forApp } from '../api'
import { done, sparkle, toast } from '../magic'
import { type PolicyTestResult, testFailures } from '../policy'
import { useLoad } from '../state'
import { Btn, Field, Panel, Seg, Tag } from '../ui'
import { RuleList } from './AskRules'
import { Loads } from './common'
import { TestFailures } from './PolicyTools'
import { controlText, modeName, modeTone } from './SecurityControls'
import { has, num, t, tn, type TextKey } from '../i18n'

export function RuleSetsPanel({ app, onApplied }: { app: ConsoleApplication; onApplied: () => void }) {
  const api = forApp(app.id)
  const load = useLoad(() => api.admin.ruleSets.list(), [app.id])
  return (
    <Loads load={load} what={t('rs.title')}>
      {(sets) => <Sets app={app} sets={sets} onApplied={onApplied} />}
    </Loads>
  )
}

const defaults = (s: RuleSet): Record<string, string> => Object.fromEntries(s.fields.map((f) => [f.id, f.default]))
const controlName = (id: string): string => controlText('ctl', id, id)
const label = (key: string, fallback: string): string => (has(key) ? t(key as TextKey) : fallback)

function Sets({ app, sets, onApplied }: { app: ConsoleApplication; sets: RuleSet[]; onApplied: () => void }) {
  const api = forApp(app.id)
  const [set, setSet] = useState(sets[0]!)
  const [values, setValues] = useState(defaults(sets[0]!))
  const [preview, setPreview] = useState<RuleSetPreview | null>(null)
  const [failed, setFailed] = useState<PolicyTestResult[]>([])
  const [busy, setBusy] = useState<'preview' | 'apply' | null>(null)
  const owner = app.role === 'owner'

  const choose = (id: string) => {
    const next = sets.find((s) => s.id === id)!
    setSet(next)
    setValues(defaults(next))
    setPreview(null)
    setFailed([])
  }
  const look = async () => {
    setBusy('preview')
    setFailed([])
    try {
      setPreview(await api.admin.ruleSets.preview(set.id, values))
    } catch (err) {
      setPreview(null)
      toast(t('rs.notRead'), describe(err), null)
    } finally {
      setBusy(null)
    }
  }
  const apply = async (force: boolean, btn?: Element) => {
    if (!preview) return
    setBusy('apply')
    try {
      await api.admin.ruleSets.apply(preview, force)
      sparkle(btn)
      done(btn)
      toast(t('rs.applied'), label(`rs.n.${set.id}`, set.id))
      setPreview(null)
      setFailed([])
      onApplied()
    } catch (err) {
      const tests = testFailures(err)
      if (tests) setFailed(tests)
      else toast(t('rs.notApplied'), describe(err), null)
    } finally {
      setBusy(null)
    }
  }

  return (
    <Panel title={t('rs.title')}>
      <p class="hint">{t('rs.sub')}</p>
      <div style="margin:10px 0">
        <Seg options={sets.map((s) => s.id)} labels={Object.fromEntries(sets.map((s) => [s.id, label(`rs.n.${s.id}`, s.id)]))} value={set.id} onChange={choose} />
      </div>
      <p>{label(`rs.d.${set.id}`, '')}</p>
      <div class="grid g2" style="gap:0 14px">
        {set.fields.map((f) => (
          <Field key={f.id} label={label(`rs.f.${f.id}`, f.id)} id={`rs-${f.id}`} hint={t(`rs.h.${f.kind}`)}>
            <input
              id={`rs-${f.id}`}
              class={f.kind === 'limit' ? 'in num' : 'in mono'}
              inputMode={f.kind === 'limit' ? 'decimal' : undefined}
              maxLength={f.kind === 'currency' ? 3 : 1000}
              spellcheck={false}
              value={values[f.id] ?? ''}
              onInput={(e) => {
                setValues({ ...values, [f.id]: e.currentTarget.value })
                setPreview(null)
                setFailed([])
              }}
            />
          </Field>
        ))}
      </div>
      <Btn sm busy={busy === 'preview' ? t('rs.previewing') : false} onClick={() => void look()}>
        {t('rs.preview')}
      </Btn>
      <div aria-live="polite">
        {preview ? (
          <div style="border-top:1px solid var(--hair);margin-top:14px;padding-top:12px">
            {preview.changes ? <Changes p={preview} /> : <p>{t('rs.nothing')}</p>}
            {preview.kept.length ? <p class="hint">{t('rs.kept', { ids: preview.kept.join(', ') })}</p> : null}
            {preview.agents.length ? <p class="hint">{t('rs.agents', { agents: preview.agents.map((a) => `${a.name} (${a.controls.map(controlName).join(', ')})`).join('; ') })}</p> : null}
            {!preview.changes ? null : !owner ? (
              <p class="hint">{t('rs.ownerOnly')}</p>
            ) : failed.length ? (
              <TestFailures failures={failed} busy={busy === 'apply'} onForce={() => void apply(true)} />
            ) : (
              <Btn kind="pri" busy={busy === 'apply' ? t('rs.applying') : false} onClick={(e) => void apply(false, e.currentTarget as Element)}>
                {t('rs.apply')}
              </Btn>
            )}
          </div>
        ) : null}
      </div>
    </Panel>
  )
}

function Changes({ p }: { p: RuleSetPreview }) {
  return (
    <>
      {p.modes.length ? (
        <>
          <h4 style="margin:14px 0 4px">{t('rs.modes')}</h4>
          <ul>
            {p.modes.map((m) => (
              <li key={m.control}>
                {controlName(m.control)}: <Tag tone={modeTone(m.from)}>{modeName(m.from)}</Tag> → <Tag tone={modeTone(m.to)}>{modeName(m.to)}</Tag>
              </li>
            ))}
          </ul>
        </>
      ) : null}
      {p.settings.length ? (
        <>
          <h4 style="margin:14px 0 4px">{t('rs.settings')}</h4>
          <ul>
            {p.settings.map((s) => (
              <li key={s.setting}>
                {label(`rs.set.${s.setting}`, s.setting)}: {s.from == null ? t('rs.none') : num(s.from)} → {num(s.to)}
              </li>
            ))}
          </ul>
        </>
      ) : null}
      {p.rules.length ? (
        <>
          <h4 style="margin:14px 0 4px">{t('rs.rules')}</h4>
          {p.rules.map(({ rule, tools }) => {
            const reads = tools.filter((x) => !x.mutating).map((x) => x.name)
            return (
              <div key={rule.id}>
                <RuleList rules={[rule]} />
                <p class="hint" style="margin:0 0 8px 18px">
                  {tools.length ? t('rs.matches', { tools: tools.map((x) => x.name).join(', ') }) : t('rs.noTool')}
                </p>
                {reads.length ? (
                  <p class="hint" style="margin:0 0 8px 18px;color:var(--s-warn)">
                    {tn('rs.reads', reads.length, { tools: reads.join(', ') })}
                  </p>
                ) : null}
              </div>
            )
          })}
        </>
      ) : null}
    </>
  )
}
