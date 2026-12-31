/**
 * The gateway proxy's status (gateway module; the operator key, or an operator or owner of every gateway): whether it
 * runs (its instances' heartbeats), the last day's PCs, people and requests, format alerts, refused organisations and
 * unidentified requests, and the `proxy` console settings (allowed organisations per provider, unidentified requests,
 * default gateway, the AI services blocked, and the list of other sites to block or pass unread, with their attempts
 * over 7 days), which
 * deployment owners change here. The proxy itself is never switched from the console. Both settings panels are drafts
 * until saved: changed fields and rows are marked, and the shell's unsaved-changes bar saves or discards them.
 */
import { useState } from 'preact/hooks'

import type { ProxySettings, ProxySite, ProxyStatus } from '@client/core/types'
import { describe } from '../api'
import { ago, dateTime } from '../format'
import { proxy, PROXY_APPS } from '../gateway'
import { siteKey } from '../sites'
import { sparkle, toast } from '../magic'
import { setTitle, useLoad } from '../state'
import { Btn, ChangedMark, Field, Hero, Panel, Seg, Tag } from '../ui'
import { useUnsaved } from '../unsaved'
import { has, num, rich, t, type TextKey } from '../i18n'
import { AiServicesPanel } from './AiServices'
import { Loads } from './common'

export function Proxy() {
  setTitle(t('page.proxy'))
  const load = useLoad(() => proxy.status(), [])
  return (
    <>
      <Hero title={t('page.proxy')} sub={t('px.sub')} />
      <Loads load={load} what={t('what.proxy')}>
        {(s) => <StatusView s={s} reload={load.reload} />}
      </Loads>
    </>
  )
}

const code = (s: string) => <code>{s}</code>

type InstanceState = ProxyStatus['instances'][number]['state']
const INSTANCE_TONE: Record<InstanceState, 'ok' | 'warn' | 'bad'> = { running: 'ok', draining: 'warn', stopped: 'bad', silent: 'bad' }
const INSTANCE_LABEL: Record<InstanceState, TextKey> = { running: 'px.running', draining: 'px.draining', stopped: 'px.stopped', silent: 'px.stale' }

function Stat({ label, value, hint }: { label: string; value: number | null; hint?: string }) {
  return (
    <div class="panel flat" style="padding:14px 16px;min-width:150px;flex:1">
      <div class="s">{label}</div>
      <div style="font:600 26px var(--disp);margin-top:4px">{value === null ? '-' : num(value)}</div>
      {hint ? <div class="hint" style="margin:4px 0 0">{hint}</div> : null}
    </div>
  )
}

const surfaceLabel = (k: string): string => (has(`px.surface.${k}`) ? t(`px.surface.${k}` as TextKey) : k)

function StatusView({ s, reload }: { s: ProxyStatus; reload: () => Promise<void> }) {
  const d = s.lastDay
  return (
    <div data-tour="px-status">
      <Panel
        title={t('px.state')}
        actions={
          <Btn sm kind="ghost" onClick={() => void reload()}>
            {t('px.refresh')}
          </Btn>
        }
      >
        <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
          {s.running ? (
            <Tag tone="ok" dot>
              {t('px.running')}
            </Tag>
          ) : (
            <Tag tone="bad" dot>
              {t('px.notRunning')}
            </Tag>
          )}
          {s.configured ? <Tag tone="ok">{t('px.configured')}</Tag> : <Tag tone="warn">{t('px.notConfigured')}</Tag>}
          {s.providers.length ? s.providers.map((p) => <Tag key={p}>{PROXY_APPS[p] ?? p}</Tag>) : <Tag tone="warn">{t('px.noProviders')}</Tag>}
          <Tag tone={s.pacFallback === 'direct' ? 'warn' : ''}>{t('px.fallback', { v: s.pacFallback })}</Tag>
        </div>
        <p class="hint">{s.running ? t('px.runningHint') : rich('px.notRunningHint', { cmd: code('evokai proxy'), on: code('EVOKAI_PROXY=on') })}</p>
        {s.publicAddress ? (
          <p class="s" style="margin:0">
            {t('px.address')} <code>{s.publicAddress}</code>
          </p>
        ) : null}
        {s.instances.length ? (
          <div class="wx" style="margin-top:12px">
            <table class="tbl">
              <thead>
                <tr>
                  <th>{t('px.instance')}</th>
                  <th>{t('px.lastBeat')}</th>
                  <th>{t('px.providers')}</th>
                  <th class="r">{t('px.connections')}</th>
                  <th class="r">{t('px.pcs')}</th>
                </tr>
              </thead>
              <tbody>
                {s.instances.map((i) => (
                  <tr key={i.instance}>
                    <td>
                      <code>{i.instance}</code>{' '}
                      <Tag tone={INSTANCE_TONE[i.state]} dot>
                        {t(INSTANCE_LABEL[i.state])}
                      </Tag>
                    </td>
                    <td class="s">{ago(i.at)}</td>
                    <td class="s">{i.providers.join(', ') || '-'}</td>
                    <td class="r">{i.connections === null ? '-' : num(i.connections)}</td>
                    <td class="r">{i.pcs24h === null ? '-' : num(i.pcs24h)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}
      </Panel>

      <LegalPanel key={JSON.stringify(s.legal)} s={s} reload={reload} />

      <h3 style="font:600 17px var(--disp);margin:24px 0 10px">{t('px.lastDay')}</h3>
      <div style="display:flex;gap:12px;flex-wrap:wrap" data-tour="px-day">
        <Stat label={t('px.pcs')} value={d.pcs} hint={d.pcs === null ? t('px.pcsOff', { v: 'EVOKAI_PROXY_ADDRESS_IDENTITY' }) : t('px.pcsHint')} />
        <Stat label={t('px.people')} value={d.people} hint={t('px.peopleHint')} />
        <Stat label={t('px.accounts')} value={d.accounts} hint={t('px.accountsHint')} />
        <Stat label={t('px.requests')} value={d.requests} />
        <Stat label={t('px.unidentified')} value={d.unidentifiedRefused + d.unidentifiedRecorded} hint={t('px.unidentifiedHint', { refused: d.unidentifiedRefused, recorded: d.unidentifiedRecorded })} />
      </div>
      {Object.keys(d.surfaces).length ? (
        <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:12px">
          {Object.entries(d.surfaces).map(([k, n]) => (
            <Tag key={k}>
              {surfaceLabel(k)}: {num(n)}
            </Tag>
          ))}
        </div>
      ) : null}

      <Panel title={t('px.alerts')} style="margin-top:16px" tour="px-alerts">
        <p class="hint">{rich('px.alertsHint', { event: code('proxy.format_unknown'), unread: code('input.unread') })}</p>
        {d.formatAlerts.length ? (
          <div class="wx">
            <table class="tbl">
              <thead>
                <tr>
                  <th>{t('audit.when')}</th>
                  <th>{t('px.adapter')}</th>
                  <th>{t('px.host')}</th>
                  <th>{t('px.why')}</th>
                  <th>{t('px.gateway')}</th>
                </tr>
              </thead>
              <tbody>
                {d.formatAlerts.map((a, i) => (
                  <tr key={`${a.at}${i}`}>
                    <td class="s">{ago(a.at)}</td>
                    <td>
                      <code>{a.adapter}</code>
                    </td>
                    <td>
                      <code>{a.host || '-'}</code>
                    </td>
                    <td class="s">{a.why || '-'}</td>
                    <td class="s">{a.gateway || '-'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p class="s" style="margin:0">
            <Tag tone="ok" dot>
              {t('px.noAlerts')}
            </Tag>
          </p>
        )}
      </Panel>

      <Panel title={t('px.orgs')} style="margin-top:16px">
        <p class="hint">{t('px.orgsHint')}</p>
        {d.refusedOrgs.length ? (
          <div class="wx">
            <table class="tbl">
              <thead>
                <tr>
                  <th>{t('px.provider')}</th>
                  <th>{t('px.org')}</th>
                  <th class="r">{t('px.refusals')}</th>
                  <th class="r">{t('px.people')}</th>
                  <th>{t('px.last')}</th>
                </tr>
              </thead>
              <tbody>
                {d.refusedOrgs.map((o) => (
                  <tr key={`${o.provider}:${o.org}`}>
                    <td>{PROXY_APPS[o.provider] ?? o.provider}</td>
                    <td>
                      <code>{o.org || '-'}</code>
                    </td>
                    <td class="r">{num(o.events)}</td>
                    <td class="r">{num(o.people)}</td>
                    <td class="s">{ago(o.lastAt)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p class="s" style="margin:0">
            <Tag tone="ok" dot>
              {t('px.noOrgs')}
            </Tag>
          </p>
        )}
      </Panel>

      <SettingsPanel key={JSON.stringify(s.settings)} s={s} reload={reload} />

      <AiServicesPanel
        key={JSON.stringify([s.settings.value.block_ais, s.used, s.reads])}
        title={t('px.ais')}
        sub={t('px.aisSub')}
        saved={s.settings.value.block_ais}
        edit={s.canEdit}
        use={{ read: s.reads, spare: s.used }}
        spares="gateway"
        attempts={s.ais}
        tour="px-ais"
        done={t('px.sitesSavedSub')}
        save={async (block_ais) => {
          // The other settings go back as they apply now: a save replaces the whole console setting.
          const v = s.settings.value
          await proxy.save({ allowed_orgs: v.allowed_orgs, unidentified: v.unidentified, default_gateway: knownGateway(s), block_ais })
          await reload()
        }}
      />
      <SitesPanel key={JSON.stringify(s.settings.value.sites)} s={s} reload={reload} />

      <p class="hint" style="margin-top:16px">
        {t('px.setupHint')}
      </p>
    </div>
  )
}

/**
 * The legal checklist (docs/gateway-proxy.md): the proxy starts only once a deployment owner records that the
 * organisation completed it. A proxy that ran before the check keeps running, with this panel's warning.
 */
function LegalPanel({ s, reload }: { s: ProxyStatus; reload: () => Promise<void> }) {
  const l = s.legal
  const [ticked, setTicked] = useState<Set<string>>(() => new Set(l.acknowledged ? l.items : []))
  const [note, setNote] = useState(l.note)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const edit = s.canEdit
  const all = l.checklist.every((x) => ticked.has(x))
  const toggle = (x: string) =>
    setTicked((cur) => {
      const next = new Set(cur)
      if (next.has(x)) next.delete(x)
      else next.add(x)
      return next
    })
  const act = async (e: Event | undefined, run: () => Promise<unknown>, done: string) => {
    const btn = e?.currentTarget as Element | undefined
    setBusy(true)
    setError(null)
    try {
      await run()
      sparkle(btn)
      toast(done, t('px.legalSavedSub'), null)
      await reload()
    } catch (err) {
      setError(describe(err))
    } finally {
      setBusy(false)
    }
  }
  const record = (e: Event) => {
    if (!confirm(t('px.legalConfirm'))) return
    void act(e, () => proxy.recordLegal([...l.checklist], note), t('px.legalRecorded'))
  }
  const withdraw = (e: Event) => {
    if (!confirm(t('px.legalWithdrawConfirm'))) return
    void act(e, () => proxy.withdrawLegal(), t('px.legalWithdrawn'))
  }
  return (
    <Panel
      title={t('px.legal')}
      style="margin-top:16px"
      tour="px-legal"
      actions={
        l.acknowledged ? (
          <Tag tone="ok" dot>
            {t('px.legalDone')}
          </Tag>
        ) : (
          <Tag tone={l.warning ? 'bad' : 'warn'} dot>
            {t('px.legalMissing')}
          </Tag>
        )
      }
    >
      {l.acknowledged ? (
        <p class="hint">{t('px.legalDoneHint', { by: l.by ?? '-', at: l.at ? dateTime(l.at) : '-' })}</p>
      ) : l.warning ? (
        <p class="hint" role="alert" style="color:var(--s-bad)">
          {t(l.grandfathered ? 'px.legalGrandfathered' : 'px.legalRunning')}
        </p>
      ) : (
        <p class="hint">{t('px.legalHint')}</p>
      )}
      {l.acknowledged && l.note ? (
        <p class="s" style="margin:0 0 10px">
          {t('px.legalNote')}: {l.note}
        </p>
      ) : null}
      <div style="display:grid;gap:6px;margin-bottom:12px">
        {l.checklist.map((x) => (
          <label class="tick" key={x}>
            <input type="checkbox" checked={ticked.has(x)} disabled={!edit || l.acknowledged || busy} onChange={() => toggle(x)} />{' '}
            {has(`px.legalItem.${x}`) ? t(`px.legalItem.${x}` as TextKey) : x}
          </label>
        ))}
      </div>
      {edit && !l.acknowledged ? (
        <Field label={t('px.legalNote')} hint={t('px.legalNoteHint')} id="px-legal-note">
          <input id="px-legal-note" class="in" maxLength={500} value={note} onInput={(e) => setNote(e.currentTarget.value)} />
        </Field>
      ) : null}
      {error ? (
        <p class="hint" role="alert" style="color:var(--s-bad)">
          {error}
        </p>
      ) : null}
      {!edit ? (
        <p class="hint">{t('px.ownerOnlyLegal')}</p>
      ) : l.acknowledged ? (
        <Btn kind="ghost" disabled={busy} onClick={(e) => withdraw(e)}>
          {t('px.legalWithdraw')}
        </Btn>
      ) : (
        <Btn kind="pri" fx="confirm" disabled={!all} busy={busy ? t('common.saving') : false} onClick={(e) => record(e)}>
          {t('px.legalRecord')}
        </Btn>
      )}
    </Panel>
  )
}

const UNIDENTIFIED = ['block', 'record'] as const

const orgLines = (v: Record<string, string[]>, p: string): string => (v[p] ?? []).join('\n')

function SettingsPanel({ s, reload }: { s: ProxyStatus; reload: () => Promise<void> }) {
  const value = s.settings.value
  const savedOrgs = (): Record<string, string> => Object.fromEntries(s.catalogue.map((p) => [p, orgLines(value.allowed_orgs, p)]))
  const savedGateway = knownGateway(s) ?? ''
  const [orgs, setOrgs] = useState<Record<string, string>>(savedOrgs)
  const [mode, setMode] = useState<ProxySettings['unidentified']>(value.unidentified)
  const [gateway, setGateway] = useState<string>(savedGateway)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const edit = s.canEdit
  const before = savedOrgs()
  const orgChanged = (p: string) => (orgs[p] ?? '') !== (before[p] ?? '')
  const changed = edit && (s.catalogue.some(orgChanged) || mode !== value.unidentified || gateway !== savedGateway)
  const discard = () => {
    setOrgs(savedOrgs())
    setMode(value.unidentified)
    setGateway(savedGateway)
    setError(null)
  }
  const save = async (e?: Event): Promise<boolean> => {
    const btn = e?.currentTarget as Element | undefined
    setBusy(true)
    setError(null)
    try {
      const allowed: Record<string, string[]> = {}
      for (const [p, text] of Object.entries(orgs)) {
        const list = text
          .split(/[\s,]+/)
          .map((x) => x.trim())
          .filter(Boolean)
        if (list.length) allowed[p] = list
      }
      await proxy.save({ allowed_orgs: allowed, unidentified: mode, default_gateway: gateway || null })
      sparkle(btn)
      toast(t('px.saved'), t('px.savedSub'), null)
      await reload()
      return true
    } catch (err) {
      setError(describe(err))
      return false
    } finally {
      setBusy(false)
    }
  }
  useUnsaved(changed, { label: t('px.settings'), save: () => save(), discard })
  const reset = async () => {
    setBusy(true)
    setError(null)
    try {
      await proxy.reset()
      toast(t('px.resetDone'), t('px.savedSub'), null)
      await reload()
    } catch (err) {
      setError(describe(err))
    } finally {
      setBusy(false)
    }
  }
  return (
    <Panel
      title={t('px.settings')}
      style="margin-top:16px"
      tour="px-settings"
      changed={changed}
      actions={<Tag tone={s.settings.stored ? 'vi' : ''}>{s.settings.stored ? t('px.fromConsole') : t('px.fromEnv')}</Tag>}
    >
      {!edit ? <p class="hint">{t('px.ownerOnly')}</p> : <p class="hint">{t('px.settingsHint')}</p>}
      <Field label={t('px.allowedOrgs')} hint={t('px.allowedOrgsHint')}>
        <div class="grid g2">
          {s.catalogue.map((p) => (
            <Field key={p} label={PROXY_APPS[p] ?? p} id={`px-orgs-${p}`} changed={orgChanged(p)}>
              <textarea
                id={`px-orgs-${p}`}
                class="in mono"
                rows={3}
                style="min-height:0;height:76px"
                spellcheck={false}
                disabled={!edit}
                value={orgs[p] ?? ''}
                placeholder={t('px.orgsPlaceholder')}
                onInput={(e) => {
                  const text = e.currentTarget.value
                  setOrgs((o) => ({ ...o, [p]: text }))
                }}
              />
            </Field>
          ))}
        </div>
      </Field>
      <div class="grid g2">
        <Field label={t('px.unidentifiedMode')} hint={mode === 'block' ? t('px.blockHint') : t('px.recordHint')} changed={mode !== value.unidentified}>
          <Seg options={UNIDENTIFIED} value={mode} onChange={setMode} disabled={!edit} labels={{ block: t('px.block'), record: t('px.record') }} />
        </Field>
        <Field label={t('px.defaultGateway')} hint={t('px.defaultGatewayHint')} id="px-default" changed={gateway !== savedGateway}>
          <select id="px-default" class="in" disabled={!edit} value={gateway} onChange={(e) => setGateway(e.currentTarget.value)}>
            <option value="">{t('px.noDefault')}</option>
            {s.gateways.map((g) => (
              <option key={g.id} value={g.slug}>
                {g.name}
              </option>
            ))}
          </select>
        </Field>
      </div>
      {mode === 'record' && !gateway ? (
        <p class="hint" style="color:var(--s-warn)">
          {t('px.recordNeedsGateway')}
        </p>
      ) : null}
      {error ? (
        <p class="hint" role="alert" style="color:var(--s-bad)">
          {error}
        </p>
      ) : null}
      {edit ? (
        <div style="display:flex;gap:8px;flex-wrap:wrap">
          <Btn kind="pri" check disabled={!changed} busy={busy ? t('common.saving') : false} onClick={(e) => void save(e)}>
            {t('common.save')}
          </Btn>
          {changed ? (
            <Btn kind="ghost" disabled={busy} onClick={discard}>
              {t('unsaved.discard')}
            </Btn>
          ) : null}
          {s.settings.stored ? (
            <Btn kind="ghost" disabled={busy} onClick={() => void reset()}>
              {t('px.reset')}
            </Btn>
          ) : null}
        </div>
      ) : null}
    </Panel>
  )
}

const ACTIONS = ['block', 'pass'] as const
type Action = ProxySite['action']

/** The default gateway as the settings save sends it: a slug the service knows, or none. */
const knownGateway = (s: ProxyStatus): string | null => {
  const d = s.settings.value.default_gateway
  return s.gateways.find((g) => g.slug === d || g.id === d)?.slug ?? null
}

function SitesPanel({ s, reload }: { s: ProxyStatus; reload: () => Promise<void> }) {
  const [list, setList] = useState<ProxySite[]>(() => s.settings.value.sites.map((x) => ({ ...x })))
  const [host, setHost] = useState('')
  const [action, setAction] = useState<Action>('block')
  const [hostError, setHostError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const edit = s.canEdit
  const saved = s.settings.value.sites
  const changed = JSON.stringify(list) !== JSON.stringify(saved)
  const savedAction = (host: string): Action | null => saved.find((x) => siteKey(x.host) === siteKey(host))?.action ?? null
  const removed = saved.filter((x) => !list.some((y) => siteKey(y.host) === siteKey(x.host)))
  const discard = () => {
    setList(saved.map((x) => ({ ...x })))
    setError(null)
  }
  const add = (h: string, a: Action): boolean => {
    const name = h.trim()
    const problem = !name ? t('px.siteEmpty') : list.some((x) => siteKey(x.host) === siteKey(name)) ? t('px.siteDuplicate', { host: name }) : null
    setHostError(problem)
    if (problem) return false
    setList((l) => [...l, { host: name, action: a }])
    return true
  }
  const addTyped = () => {
    if (add(host, action)) setHost('')
  }
  const attempts = (entry: string): number => {
    const n = s.sites[siteKey(entry)] ?? {}
    return (n.block ?? 0) + (n.pass ?? 0)
  }
  const save = async (e?: Event): Promise<boolean> => {
    const btn = e?.currentTarget as Element | undefined
    setBusy(true)
    setError(null)
    try {
      // The other settings go back as they apply now: a save replaces the whole console setting.
      const v = s.settings.value
      await proxy.save({ allowed_orgs: v.allowed_orgs, unidentified: v.unidentified, default_gateway: knownGateway(s), sites: list })
      sparkle(btn)
      toast(t('px.sitesSaved'), t('px.sitesSavedSub'), null)
      await reload()
      return true
    } catch (err) {
      setError(describe(err))
      return false
    } finally {
      setBusy(false)
    }
  }
  useUnsaved(edit && changed, { label: t('px.sites'), save: () => save(), discard })
  const labels = { block: t('px.siteBlock'), pass: t('px.sitePass') }
  return (
    <Panel
      title={t('px.sites')}
      style="margin-top:16px"
      tour="px-sites"
      changed={edit && changed}
      actions={<Tag tone={s.settings.sitesStored ? 'vi' : ''}>{s.settings.sitesStored ? t('px.fromConsole') : t('px.fromEnv')}</Tag>}
    >
      <p class="hint">{t('px.sitesHint')}</p>
      <p class="hint">{t('px.sitesBrowserHint')}</p>
      {!edit ? <p class="hint">{t('px.ownerOnly')}</p> : null}
      {list.length || (edit && removed.length) ? (
        <div class="wx">
          <table class="tbl">
            <thead>
              <tr>
                <th>{t('px.site')}</th>
                <th>{t('px.action')}</th>
                <th>{t('px.siteNote')}</th>
                <th class="r">{t('px.attempts7d')}</th>
                {edit ? <th /> : null}
              </tr>
            </thead>
            <tbody>
              {list.map((x, i) => {
                const was = savedAction(x.host)
                const mark = !edit ? null : was === null ? t('unsaved.added') : was !== x.action ? t('unsaved.changed') : null
                return (
                <tr key={x.host} class={mark ? 'chg' : ''}>
                  <td>
                    <code>{x.host}</code>
                    {mark ? <ChangedMark text={mark} /> : null}
                  </td>
                  <td>
                    {edit ? (
                      <select
                        class="in"
                        aria-label={t('px.action')}
                        value={x.action}
                        onChange={(e) => {
                          const a = e.currentTarget.value as Action
                          setList((l) => l.map((y, j) => (j === i ? { ...y, action: a } : y)))
                        }}
                      >
                        {ACTIONS.map((a) => (
                          <option key={a} value={a}>
                            {labels[a]}
                          </option>
                        ))}
                      </select>
                    ) : (
                      <Tag tone={x.action === 'block' ? 'bad' : ''}>{labels[x.action]}</Tag>
                    )}
                  </td>
                  <td>
                    {edit ? (
                      <input
                        class="in"
                        aria-label={t('px.siteNote')}
                        maxLength={500}
                        value={x.description ?? ''}
                        placeholder={t('px.siteNoteHint')}
                        onInput={(e) => {
                          const note = e.currentTarget.value
                          setList((l) => l.map((y, j) => (j === i ? { ...y, description: note } : y)))
                        }}
                      />
                    ) : (
                      <span class="s">{x.description}</span>
                    )}
                  </td>
                  <td class="r">{num(attempts(x.host))}</td>
                  {edit ? (
                    <td class="r">
                      <Btn sm kind="ghost" onClick={() => setList((l) => l.filter((_, j) => j !== i))}>
                        {t('px.removeSite')}
                      </Btn>
                    </td>
                  ) : null}
                </tr>
                )
              })}
              {edit
                ? removed.map((x) => (
                    <tr key={`gone:${x.host}`} class="chg gone">
                      <td>
                        <code>{x.host}</code>
                        <ChangedMark text={t('unsaved.removed')} />
                      </td>
                      <td>
                        <Tag tone={x.action === 'block' ? 'bad' : ''}>{labels[x.action]}</Tag>
                      </td>
                      <td class="r">{num(attempts(x.host))}</td>
                      <td class="r">
                        <Btn sm kind="ghost" onClick={() => setList((l) => [...l, { ...x }])}>
                          {t('unsaved.restore')}
                        </Btn>
                      </td>
                    </tr>
                  ))
                : null}
            </tbody>
          </table>
        </div>
      ) : (
        <p class="s" style="margin:0 0 12px">{t('px.noSites')}</p>
      )}
      {edit ? (
        <>
          <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:flex-end;margin-top:12px">
            <Field label={t('px.siteHost')} id="px-site-host" error={hostError}>
              <input
                id="px-site-host"
                class="in mono"
                spellcheck={false}
                autocomplete="off"
                placeholder="chat.example.com"
                value={host}
                onInput={(e) => {
                  setHost(e.currentTarget.value)
                  setHostError(null)
                }}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') addTyped()
                }}
              />
            </Field>
            <Field label={t('px.action')} id="px-site-action">
              <select id="px-site-action" class="in" value={action} onChange={(e) => setAction(e.currentTarget.value as Action)}>
                {ACTIONS.map((a) => (
                  <option key={a} value={a}>
                    {labels[a]}
                  </option>
                ))}
              </select>
            </Field>
            <div style="margin-bottom:14px">
              <Btn kind="ghost" onClick={addTyped}>
                {t('px.addSite')}
              </Btn>
            </div>
          </div>
        </>
      ) : null}
      {error ? (
        <p class="hint" role="alert" style="color:var(--s-bad)">
          {error}
        </p>
      ) : null}
      {edit ? (
        <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
          <Btn kind="pri" check disabled={!changed} busy={busy ? t('common.saving') : false} onClick={(e) => void save(e)}>
            {t('common.save')}
          </Btn>
          {changed ? (
            <Btn kind="ghost" disabled={busy} onClick={discard}>
              {t('unsaved.discard')}
            </Btn>
          ) : null}
        </div>
      ) : null}
    </Panel>
  )
}
