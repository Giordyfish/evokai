/**
 * Security: the application's policy (each control off, in monitor or enforced, with its OWASP ids, and the minimum the
 * system policy sets), what each agent overrides, the policy's versions and tests, a copy from another policy, the
 * events with filters and their counts by rule. Snippets are masked by the service: no secret or raw personal data
 * ever reaches this page.
 */
import { useMemo, useState } from 'preact/hooks'
import { useUnsaved } from '../unsaved'

import type {
  Application,
  ConsoleApplication,
  SecurityEvent,
  SecurityEventQuery,
  SecurityMode,
  SecurityPolicy,
  SecurityView,
} from '@client/core/types'
import { adminJson, describe, forApp } from '../api'
import { GATEWAY_CONTROLS } from '../gateway'
import { aboveAgent, aboveApplication, type Inherited, locksOf, sameJson, summarise, systemLocks } from '../agentSecurity'
import { appPolicy, type PolicyTestResult, testFailures } from '../policy'
import { CopyPolicy, PolicyHistory, PolicyTests, TestFailures } from './PolicyTools'
import {
  CLASSIFIER_CHOICES,
  type ClassifierChoice,
  classifierIn,
  GATEWAY_ACTIONS,
  type GatewayAction,
  gatewayActionIn,
  INHERIT,
  ON_ERROR,
  type OnError,
  policyFrom,
  settingsOf,
  UNSET,
  withClassifier,
  withGatewayAction,
} from '../security'
import { ago, csv, dateTime, download } from '../format'
import { DEFAULT_MIN_SCORE, GATE_MODES, type GateMode } from '../redteam'
import { done, Empty, sparkle, toast } from '../magic'
import { appHref, setTitle, useConsole, useLoad } from '../state'
import { Bar, Btn, Field, Hero, Panel, Seg, Switch, Tag, type Tone } from '../ui'
import { SecuritySummary } from './AgentSecurity'
import { Loads } from './common'
import { PersonalDataPanel } from './PersonalData'
import { controlText, modeTone, SecurityControls } from './SecurityControls'
import { has, num, t, tn, type TextKey } from '../i18n'

/** A classifier choice as people read it (terms of art such as Bedrock Guardrails stay as they are). */
const classifierName = (c: string): string => (has(`sec.clf.n.${c}`) ? t(`sec.clf.n.${c}` as TextKey) : c)

const actionTone = (a: string): Tone => (a === 'blocked' ? 'bad' : a === 'logged' ? '' : 'vi')
const sevTone = (s: string): Tone => (s === 'high' ? 'bad' : s === 'medium' ? 'warn' : '')
const ACTIONS = ['blocked', 'redacted', 'removed', 'tokenized', 'logged'] as const
const SEVERITIES = ['high', 'medium', 'low'] as const
/** An event's action or severity in the console's language (unknown values as the service sent them). */
const actionLabel = (a: string): string => ((ACTIONS as readonly string[]).includes(a) ? t(`sec.a.${a}` as TextKey) : a)
const sevLabel = (s: string): string => ((SEVERITIES as readonly string[]).includes(s) ? t(`sec.s.${s}` as TextKey) : s)

export function Security({ app }: { app: ConsoleApplication }) {
  setTitle(t('tab.security'), app.name)
  const api = forApp(app.id)
  const c = useConsole()
  const load = useLoad(() => api.admin.security.get(), [app.id])
  const policy = useMemo(() => appPolicy(app.id), [app.id])
  const owner = app.role === 'owner'
  // What this person may copy from: the system policy (deployment owners) and the other applications they see.
  // A slug never starts with '*': the system policy's entry cannot be taken for an application.
  const sources = [
    ...(c.me.deploymentOwner ? [{ value: '*system', label: t('pol.systemSource'), system: true }] : []),
    ...c.apps.filter((a) => a.id !== app.id).map((a) => ({ value: a.slug, label: a.name })),
  ]
  return (
    <>
      <Loads load={load} what={t('what.securityPolicy')}>
        {(view) => <Policy key={JSON.stringify(view.policy)} app={app} view={view} onSaved={(v) => load.set(v)} />}
      </Loads>
      <div class="grid g2" style="margin-top:16px">
        <PolicyHistory api={policy} canEdit={owner} onChanged={load.reload} stamp={load.data?.version} />
        <PolicyTests api={policy} canEdit={owner} stamp={load.data?.version} />
      </div>
      {owner ? <CopyPolicy api={policy} sources={sources} onChanged={load.reload} /> : null}
      <RedTeamGate app={app} />
      <Events app={app} />
    </>
  )
}

/**
 * The red team gate (owner): what happens when a saved version scores below the minimum (`off` nothing, `monitor` a
 * warning, `enforce` the version waits and is held back), the minimum score, and whether every saved version is attacked.
 */
function RedTeamGate({ app }: { app: ConsoleApplication }) {
  const load = useLoad(() => forApp(app.id).admin.application.get(), [app.id])
  return (
    <Loads load={load} what={t('what.application')}>
      {(a) => <GateForm key={`${a.redteam_gate}/${a.redteam_min_score}/${a.redteam_on_save}`} app={app} a={a} reload={load.reload} />}
    </Loads>
  )
}

function GateForm({ app, a, reload }: { app: ConsoleApplication; a: Application; reload: () => Promise<void> }) {
  const owner = app.role === 'owner'
  const [mode, setMode] = useState<GateMode>(a.redteam_gate ?? 'off')
  const [min, setMin] = useState(String(a.redteam_min_score ?? DEFAULT_MIN_SCORE))
  const [onSave, setOnSave] = useState(a.redteam_on_save !== false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const save = async (e: Event) => {
    const btn = e.currentTarget as Element
    const score = Number(min.replace(',', '.'))
    if (min.trim() === '' || Number.isNaN(score) || score < 0 || score > 100) return setError(t('sec.rt.minRange'))
    setBusy(true)
    setError(null)
    try {
      await forApp(app.id).admin.application.patch({ redteam_gate: mode, redteam_min_score: score, redteam_on_save: onSave })
      sparkle(btn)
      done(btn)
      toast(t('sec.rt.saved'), t(`sec.rt.m.${mode}`))
      await reload()
    } catch (err) {
      setError(describe(err))
    } finally {
      setBusy(false)
    }
  }
  return (
    <Panel
      style="margin-top:16px"
      title={
        <>
          {t('sec.rt.title')} <Tag tone={modeTone(a.redteam_gate ?? 'off')} dot>{a.redteam_gate ?? 'off'}</Tag>
        </>
      }
      actions={
        owner ? (
          <Btn sm kind="pri" check busy={busy ? t('common.saving') : false} onClick={(e) => void save(e)}>
            {t('common.save')}
          </Btn>
        ) : null
      }
    >
      <p class="hint" style="margin:0 0 12px">
        {t('sec.rt.sub')}
      </p>
      {!owner ? <p class="hint">{t('sec.rt.ownerOnly')}</p> : null}
      {error ? <p class="hint" style="color:var(--s-bad)">{error}</p> : null}
      <div class="grid g2" style="gap:0 14px">
        <Field label={t('sec.rt.mode')}>
          <Seg options={GATE_MODES} value={mode} onChange={setMode} disabled={!owner} />
          <ul class="opts">
            {GATE_MODES.map((m) => (
              <li key={m} aria-current={m === mode ? 'true' : undefined}>
                <code>{m}</code> {t(`sec.rt.m.${m}`)}
              </li>
            ))}
          </ul>
        </Field>
        <div>
          <Field label={t('sec.rt.min')} id="rt-min" hint={t('sec.rt.minHint', { n: DEFAULT_MIN_SCORE })}>
            <div class="affix">
              <input id="rt-min" class="in num" inputMode="decimal" value={min} disabled={!owner} onInput={(e) => setMin(e.currentTarget.value)} />
              <span>/100</span>
            </div>
          </Field>
          <Field label={t('sec.rt.onSave')} hint={t('sec.rt.onSaveHint')}>
            <Switch on={onSave} disabled={!owner} onChange={setOnSave} label={t(onSave ? 'sec.rt.onSaveOn' : 'sec.rt.onSaveOff')} />
          </Field>
        </div>
      </div>
    </Panel>
  )
}

/** Whose policy a page edits: an application, or a gateway (stored as an application row, `src/gateway.ts`). */
export type PolicyOwner = Pick<ConsoleApplication, 'id' | 'slug' | 'name' | 'role'>

/**
 * The policy's controls and settings, saved as a new version. On a gateway only the controls a gateway runs are listed
 * (`GATEWAY_CONTROLS`), and there is no classifier and no agent.
 */
export function Policy({
  app,
  view,
  onSaved,
  gateway = false,
}: {
  app: PolicyOwner
  view: SecurityView
  onSaved: (v: SecurityView) => void
  gateway?: boolean
}) {
  const controls = gateway ? view.controls.filter((c) => (GATEWAY_CONTROLS as readonly string[]).includes(c.id)) : view.controls
  /** The modes and the locks as edited; the settings are the JSON below, the one source of what is saved for them. */
  const saved = policyFrom(view.policy.mode ?? INHERIT, view.policy.modes ?? {}, {}, locksOf(view.policy))
  const [chosen, setChosen] = useState<SecurityPolicy | null>(saved)
  const [json, setJson] = useState(JSON.stringify(settingsOf(view.policy), null, 2))
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [note, setNote] = useState('')
  const [failures, setFailures] = useState<PolicyTestResult[] | null>(null)
  const savedJson = JSON.stringify(settingsOf(view.policy), null, 2)
  const changed = !sameJson(chosen ?? {}, saved) || json !== savedJson
  const discard = () => {
    setChosen(saved)
    setJson(savedJson)
    setError(null)
    setFailures(null)
  }

  const save = async (e: Event | null, force = false): Promise<boolean> => {
    const btn = e ? (e.currentTarget as Element) : null
    let settings: Record<string, unknown>
    try {
      settings = json.trim() ? (JSON.parse(json) as Record<string, unknown>) : {}
    } catch {
      setError(t('sec.settingsInvalid'))
      return false
    }
    setSaving(true)
    setError(null)
    try {
      // A save is a new version of the policy: the note goes with it; force saves although policy tests fail.
      const q = new URLSearchParams()
      if (note.trim()) q.set('note', note.trim())
      if (force) q.set('force', 'true')
      const query = q.toString()
      const v = await adminJson<SecurityView>(app.id, 'PUT', `/v1/admin/security${query ? `?${query}` : ''}`, policyFrom(chosen?.mode ?? INHERIT, chosen?.modes ?? {}, settings, locksOf(chosen)))
      sparkle(btn)
      done(btn)
      setFailures(null)
      toast(t('sec.saved'), t('sec.savedSub'))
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
  useUnsaved(changed, { label: gateway ? t('gw.tab.policy') : t('tab.security'), save: () => save(null), discard })

  /** What the agents would get from the choices on this page, saved or not. */
  const below = aboveAgent(controls, view.effective.floors, chosen, systemLocks(view))

  return (
    <>
      <Hero
        title={gateway ? t('gw.tab.policy') : t('tab.security')}
        sub={gateway ? t('gw.policySub') : t('sec.sub')}
        actions={
          <span style="display:flex;gap:8px;align-items:center">
            <input class="in" style="max-width:240px" maxLength={500} value={note} placeholder={t('pol.note')} title={t('pol.noteHint')} onInput={(e) => setNote(e.currentTarget.value)} />
            <Btn kind="pri" check busy={saving ? t('common.saving') : false} onClick={(e) => void save(e)}>
              {t('common.save')}
            </Btn>
          </span>
        }
      />
      {failures ? <TestFailures failures={failures} busy={saving} onForce={() => void save(null, true)} /> : null}
      {!view.enabled ? (
        <p class="hint" style="color:var(--s-bad);margin-bottom:12px">
          {t('sec.guardOff')}
        </p>
      ) : null}
      {error ? <p class="hint" style="color:var(--s-bad);margin-bottom:12px">{error}</p> : null}
      <Panel tour="sec-controls" title={t('sec.controls')}>
        <p class="hint">{t(gateway ? 'asec.gatewayHint' : 'asec.appHint')}</p>
        <SecurityControls
          controls={controls}
          up={aboveApplication(controls, view.effective.floors)}
          policy={chosen}
          onChange={setChosen}
          level="application"
          readOnly={app.role === 'viewer'}
          locks={gateway ? undefined : { above: systemLocks(view) }}
        />
      </Panel>
      {gateway ? null : <ClassifierPanel view={view} json={json} setJson={setJson} />}
      {gateway ? null : (
        <PersonalDataPanel
          json={json}
          setJson={setJson}
          now={view.effective.settings}
          mode={below.modes['pii.model']}
          extraTypes={view.piiExtraTypes ?? []}
          localModel={view.piiModel}
        />
      )}
      <div class="grid g2">
        <Panel title={t('sec.settings')}>
          <Field label={t('sec.policySettings')} hint={t('sec.policySettingsHint')}>
            <textarea class="in" value={json} spellcheck={false} onInput={(e) => setJson(e.currentTarget.value)} />
          </Field>
          <details>
            <summary class="hint">{t('sec.appliesNow')}</summary>
            <pre class="mono" style="white-space:pre-wrap;font-size:12px">{JSON.stringify(view.effective.settings, null, 2)}</pre>
          </details>
        </Panel>
        {gateway ? (
          <Panel title={t('gw.checksTitle')}>
            <p class="hint">{t('gw.checksText')}</p>
            <GatewayActionField view={view} json={json} setJson={setJson} />
          </Panel>
        ) : (
        <Panel title={t('sec.agents')}>
          {view.agents.length ? (
            <ul class="plain agdiffs">
              {view.agents.map((a) => (
                <AgentRow key={a.name} slug={app.slug} view={view} agent={a} up={below} />
              ))}
            </ul>
          ) : (
            <p class="hint">{t('sec.noAgents')}</p>
          )}
          <p class="hint">{t('sec.agentOverride')}</p>
          <p class="hint">
            {(view.eventTtlDays ?? view.defaultEventTtlDays)
              ? t('sec.eventsKeptDays', { n: (view.eventTtlDays ?? view.defaultEventTtlDays)! })
              : t('sec.eventsKeptForever')}
          </p>
        </Panel>
        )}
      </div>
    </>
  )
}

/** The differences shown for an agent before «and n more». */
const FEW_DIFFERENCES = 4

/** One agent against its application: what really differs, in words, with the way to the agent's own section. */
function AgentRow({ slug, view, agent, up }: { slug: string; view: SecurityView; agent: SecurityView['agents'][number]; up: Inherited }) {
  const sum = summarise(view.controls, up, agent.security)
  const name = (id: string) => controlText('ctl', id, view.controls.find((c) => c.id === id)?.label ?? id)
  const rest = sum.differences.length - FEW_DIFFERENCES
  return (
    <li>
      <p class="agd-h">
        <a href={`${appHref(slug, 'agents', agent.name)}?sec=sec`}>
          <b>{agent.name}</b>
        </a>
        <SecuritySummary sum={sum} />
        {agent.security ? <AgentClassifier policy={agent.security} /> : null}
      </p>
      {sum.differences.length ? (
        <ul class="agd">
          {sum.differences.slice(0, FEW_DIFFERENCES).map((d) => (
            <li key={d.id}>
              {name(d.id)}: <Tag tone={d.looser ? 'warn' : modeTone(d.mode)}>{d.mode}</Tag> <small>{t('asec.appHas', { mode: d.inherited })}</small>
            </li>
          ))}
          {rest > 0 ? <li>{tn('asec.nMore', rest)}</li> : null}
        </ul>
      ) : null}
      {sum.settings.length ? <p class="hint">{t('asec.ownSettings', { settings: sum.settings.join(', ') })}</p> : null}
      {sum.held.length ? <p class="hint">{t('asec.heldList', { controls: sum.held.map(name).join(', ') })}</p> : null}
    </li>
  )
}

/**
 * What a gateway does with an enforced `input.secrets` or `pii.model` finding: refuse the request, or mask it and put
 * the values back in the answer (`gateway.action`, kept in the settings JSON, which stays the one source of what is saved).
 */
function GatewayActionField({ view, json, setJson }: { view: SecurityView; json: string; setJson: (v: string) => void }) {
  const current = gatewayActionIn(json)
  const labels = { [UNSET]: t('sec.inherit'), refuse: t('gw.actionRefuse'), mask: t('gw.actionMask') } as Record<GatewayAction | typeof UNSET, string>
  const now = ((view.effective.settings.gateway ?? {}) as { action?: GatewayAction | null }).action ?? 'refuse'
  return (
    <>
      {current === null ? (
        <p class="hint" style="color:var(--s-bad)">
          {t('sec.settingsInvalid')}
        </p>
      ) : (
        <Field label={t('gw.action')} hint={t('gw.actionNow', { action: labels[now] })}>
          <Seg
            options={[UNSET, ...GATEWAY_ACTIONS] as const}
            value={current}
            labels={labels}
            onChange={(v) => {
              const next = withGatewayAction(json, v)
              if (next !== null) setJson(next)
            }}
          />
        </Field>
      )}
      <p class="hint">{t('gw.neverMask')}</p>
      <p class="hint">{t('gw.maskHint')}</p>
    </>
  )
}

/** An agent's own classifier choice, when it has one. */
function AgentClassifier({ policy }: { policy: SecurityPolicy }) {
  const own = classifierIn(JSON.stringify(settingsOf(policy)))
  if (!own || own.choice === UNSET) return null
  return <Tag tone="vi">{t('sec.clf.agent', { name: classifierName(own.choice) })}</Tag>
}

/**
 * The prompt-injection classifier of the application: the choice (kept in the settings JSON, which stays the one
 * source of what is saved), what this deployment can actually use and why not, and the characters a turn may send.
 */
function ClassifierPanel({ view, json, setJson }: { view: SecurityView; json: string; setJson: (v: string) => void }) {
  const current = classifierIn(json)
  const set = (patch: Parameters<typeof withClassifier>[1]) => {
    const next = withClassifier(json, patch)
    if (next !== null) setJson(next)
  }
  const effective = (view.effective.settings.injection ?? {}) as {
    classifier?: string | boolean
    classifier_max_chars?: number
    classifier_on_error?: OnError
  }
  const onErrorLabels = { [UNSET]: t('sec.inherit'), open: t('sec.clf.onError.open'), closed: t('sec.clf.onError.closed') } as Record<
    OnError | typeof UNSET,
    string
  >
  const now = effective.classifier === true ? 'default' : effective.classifier === false ? 'none' : (effective.classifier ?? 'none')
  const nowName = now === 'default' ? (view.defaultClassifier ? classifierName(view.defaultClassifier) : classifierName('none')) : classifierName(now)
  const available = new Map(view.classifiers.map((c) => [c.id, c.available]))
  const labels = Object.fromEntries([[UNSET, t('sec.inherit')], ...CLASSIFIER_CHOICES.map((c) => [c, classifierName(c)])]) as Record<
    ClassifierChoice | typeof UNSET,
    string
  >
  return (
    <Panel title={t('sec.clf.title')} actions={<Tag tone={now === 'none' ? '' : 'ok'}>{t('sec.clf.now', { name: nowName })}</Tag>}>
      <p class="hint">{t('sec.clf.sub')}</p>
      {current ? (
        <Field label={t('sec.clf.choice')}>
          <Seg
            options={[UNSET, ...CLASSIFIER_CHOICES] as const}
            value={current.choice}
            labels={labels}
            onChange={(v) => set({ choice: v })}
          />
        </Field>
      ) : (
        <p class="hint" style="color:var(--s-bad)">
          {t('sec.clf.invalidJson')}
        </p>
      )}
      {current?.choice === 'default' || current?.choice === UNSET ? (
        <p class="hint">
          {view.defaultClassifier ? t('sec.clf.defaultIs', { name: classifierName(view.defaultClassifier) }) : t('sec.clf.defaultNone')}
        </p>
      ) : null}
      {current && current.choice !== UNSET && current.choice !== 'none' && current.choice !== 'default' && !available.get(current.choice) ? (
        <p class="hint" style="color:var(--s-bad)">
          {t('sec.clf.chosenUnavailable')}
        </p>
      ) : null}
      <div class="wx">
        <table class="tbl">
          <thead>
            <tr>
              <th>{t('sec.clf.choice')}</th>
              <th>{t('sec.clf.here')}</th>
            </tr>
          </thead>
          <tbody>
            {view.classifiers.map((c) => (
              <tr key={c.id}>
                <td>
                  <b>{classifierName(c.id)}</b>
                  <div class="s">
                    <code>{c.id}</code> · {t(`sec.clf.d.${c.id}` as TextKey)}
                  </div>
                </td>
                <td>
                  <Tag tone={c.available ? 'ok' : ''} dot>
                    {c.available ? t('sec.clf.available') : t('sec.clf.unavailable')}
                  </Tag>
                  {c.reason ? <div class="s mono" style="overflow-wrap:anywhere">{c.reason}</div> : null}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {current ? (
        <Field label={t('sec.clf.maxChars')} hint={t('sec.clf.maxCharsHint', { n: num(effective.classifier_max_chars ?? 24000) })}>
          <input
            class="in mono"
            type="number"
            min={0}
            step={1000}
            value={current.maxChars ?? ''}
            placeholder={String(effective.classifier_max_chars ?? 24000)}
            onChange={(e) => {
              const v = e.currentTarget.value.trim()
              set({ maxChars: v === '' ? null : Math.max(0, Math.floor(Number(v))) })
            }}
          />
        </Field>
      ) : null}
      {current ? (
        <Field label={t('sec.clf.onError')} hint={t('sec.clf.onErrorHint', { now: onErrorLabels[effective.classifier_on_error ?? 'open'] })}>
          <Seg options={[UNSET, ...ON_ERROR] as const} value={current.onError} labels={onErrorLabels} onChange={(v) => set({ onError: v })} />
        </Field>
      ) : null}
    </Panel>
  )
}

const CONTROL_FILTERS: Array<[string, TextKey]> = [
  ['', 'sec.everyControl'],
  ['input.', 'sec.f.input'],
  ['untrusted.', 'sec.f.untrusted'],
  ['pii.', 'sec.f.pii'],
  ['output.', 'sec.f.output'],
  ['tools.', 'sec.f.tools'],
  ['abuse.', 'sec.f.abuse'],
  ['scope', 'sec.f.scope'],
  ['memory.write', 'sec.f.memory'],
  ['turn.budget', 'sec.f.budget'],
]

export function Events({ app }: { app: PolicyOwner }) {
  const api = forApp(app.id)
  const [q, setQ] = useState<SecurityEventQuery>({})
  const [more, setMore] = useState<SecurityEvent[]>([])
  const [next, setNext] = useState<string | null>(null)
  const load = useLoad(async () => {
    const [page, summary] = await Promise.all([api.admin.security.events({ ...q, limit: 50 }), api.admin.security.summary()])
    setMore([])
    setNext(page.next)
    return { page, summary }
  }, [app.id, JSON.stringify(q)])

  const loadMore = async () => {
    if (!next) return
    try {
      const page = await api.admin.security.events({ ...q, before: next, limit: 50 })
      setMore([...more, ...page.items])
      setNext(page.next)
    } catch (err) {
      toast(t('sec.notLoaded'), describe(err), null)
    }
  }
  const exportCsv = (items: SecurityEvent[]) =>
    download(
      `${app.slug}-security-events.csv`,
      csv([
        ['at', 'control', 'rule', 'action', 'mode', 'severity', 'agent', 'tool', 'subject', 'snippet'],
        ...items.map((e) => [e.at, e.control, e.rule, e.action, e.mode, e.severity, e.agent, e.tool, e.subject, e.snippet]),
      ]),
      'text/csv',
    )

  return (
    <Loads load={load} what={t('what.securityEvents')}>
      {({ page, summary }) => {
        const items = [...page.items, ...more]
        const top = summary.byRule.slice(0, 8)
        const max = Math.max(1, ...top.map((r) => r.count))
        return (
          <div class="grid g2" style="margin-top:16px" data-tour="sec-events">
            <Panel title={t('sec.byRule')} actions={<Tag>{tn('sec.nEvents', summary.total)}</Tag>}>
              {top.length ? (
                <div class="wx">
                  <table class="tbl">
                    <tbody>
                      {top.map((r) => (
                        <tr key={`${r.control}/${r.rule}`} data-go onClick={() => setQ({ ...q, control: r.control, rule: r.rule })}>
                          <td>
                            <b>{r.rule}</b>
                            <div class="s">
                              <code>{r.control}</code>
                            </div>
                          </td>
                          <td style="width:40%">
                            <Bar value={(r.count / max) * 100} />
                          </td>
                          <td class="num">
                            {r.count}
                            {r.acted ? <div class="s">{t('sec.actedOn', { n: r.acted })}</div> : null}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <Empty k="ember">
                  <b>{t('sec.nothing')}</b>
                  <br />
                  {t('sec.nothingText')}
                </Empty>
              )}
            </Panel>
            <Panel title={t('sec.filters')}>
              <div class="grid g2" style="gap:0 14px">
                <Field label={t('sec.control')}>
                  <select class="in" value={q.control ?? ''} onChange={(e) => setQ({ ...q, control: e.currentTarget.value || undefined, rule: undefined })}>
                    {CONTROL_FILTERS.map(([v, l]) => (
                      <option key={v} value={v}>
                        {t(l)}
                      </option>
                    ))}
                  </select>
                </Field>
                <Field label={t('sec.action')}>
                  <select class="in" value={q.action ?? ''} onChange={(e) => setQ({ ...q, action: (e.currentTarget.value || undefined) as SecurityEventQuery['action'] })}>
                    <option value="">{t('sec.any')}</option>
                    {ACTIONS.map((a) => (
                      <option key={a} value={a}>
                        {actionLabel(a)}
                      </option>
                    ))}
                  </select>
                </Field>
                <Field label={t('sec.severity')}>
                  <select class="in" value={q.severity ?? ''} onChange={(e) => setQ({ ...q, severity: (e.currentTarget.value || undefined) as SecurityEventQuery['severity'] })}>
                    <option value="">{t('sec.any')}</option>
                    {SEVERITIES.map((s) => (
                      <option key={s} value={s}>
                        {sevLabel(s)}
                      </option>
                    ))}
                  </select>
                </Field>
                <Field label={t('sec.subject')}>
                  <input class="in mono" value={q.subject ?? ''} placeholder={t('sec.any')} onChange={(e) => setQ({ ...q, subject: e.currentTarget.value.trim() || undefined })} />
                </Field>
              </div>
              {q.rule ? (
                <p class="hint">
                  {t('sec.rule')} <code>{q.rule}</code>{' '}
                  <Btn sm kind="ghost" onClick={() => setQ({ ...q, rule: undefined })}>
                    {t('sec.clear')}
                  </Btn>
                </p>
              ) : null}
            </Panel>
            <Panel
              title={t('sec.events')}
              cls="flat"
              style="grid-column:1/-1"
              actions={
                items.length ? (
                  <Btn sm kind="ghost" onClick={() => exportCsv(items)}>
                    {t('usage.export')}
                  </Btn>
                ) : undefined
              }
            >
              {items.length ? (
                <div class="wx">
                  <table class="tbl">
                    <thead>
                      <tr>
                        <th>{t('audit.when')}</th>
                        <th>{t('sec.rule')}</th>
                        <th>{t('sec.action')}</th>
                        <th>{t('sec.where')}</th>
                        <th>{t('sec.excerpt')}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {items.map((e) => (
                        <tr key={e.id}>
                          <td class="s" title={dateTime(e.at)}>
                            {ago(e.at)}
                          </td>
                          <td>
                            <b>{e.rule}</b>
                            <div class="s">
                              <code>{e.control}</code> <Tag tone={sevTone(e.severity)}>{sevLabel(e.severity)}</Tag>
                            </div>
                          </td>
                          <td>
                            <Tag tone={actionTone(e.action)} dot>
                              {actionLabel(e.action)}
                            </Tag>
                          </td>
                          <td class="s">
                            {e.agent || '-'}
                            {e.tool ? ` · ${e.tool}` : ''}
                            <div>{e.subject ?? ''}</div>
                          </td>
                          <td class="s mono" style="max-width:420px;overflow-wrap:anywhere">
                            {e.snippet || JSON.stringify(e.details)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  {next ? (
                    <div style="padding:12px;text-align:center">
                      <Btn sm onClick={() => void loadMore()}>
                        {t('audit.loadMore')}
                      </Btn>
                    </div>
                  ) : null}
                </div>
              ) : (
                <Empty k="ember">
                  <b>{t('sec.noMatch')}</b>
                </Empty>
              )}
            </Panel>
          </div>
        )
      }}
    </Loads>
  )
}
