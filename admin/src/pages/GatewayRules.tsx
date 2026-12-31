/**
 * What holds for one tool or one person of a gateway, over the gateway's policy, and what the gateway decides for the
 * computers with Evokai Desktop. The nearest rule wins (person, tool, gateway); the system policy's minimums and what
 * is locked hold whatever is chosen here.
 */
import { useState } from 'preact/hooks'

import type { Gateway, GatewayDesktop, GatewayPerson, GatewayPersonRules, GatewayRules, PeopleDecide } from '@client/core/types'
import { describe } from '../api'
import { ago } from '../format'
import { gateways } from '../gateway'
import { num, t, tn } from '../i18n'
import { sparkle, toast } from '../magic'
import { Pick } from '../pop'
import { differs, useUnsaved } from '../unsaved'
import { Btn, Field, Modal, Panel, Seg, Switch, Tag } from '../ui'
import { ownCount } from '../controlRules'
import { NOTHING } from '../aiServices'
import { AiServicesPanel } from './AiServices'
import { ControlRules, Instructions, Supervisor } from './ControlRules'
import { PersonSkills } from './GatewaySkills'
import { ServerModel } from './SupervisorModel'

/** The tools a gateway knows, with the providers each talks to. */
export const TOOLS: ReadonlyArray<{ id: string; name: string; providers: readonly string[] }> = [
  { id: 'claude_code', name: 'Claude Code', providers: ['anthropic'] },
  { id: 'claude', name: 'Claude', providers: ['anthropic'] },
  { id: 'codex', name: 'Codex', providers: ['openai'] },
  { id: 'chatgpt', name: 'ChatGPT', providers: ['openai'] },
  { id: 'gemini_cli', name: 'Gemini CLI', providers: ['google'] },
  { id: 'vibe', name: 'Mistral Vibe', providers: ['mistral'] },
  { id: 'opencode', name: 'OpenCode', providers: ['anthropic', 'openai', 'google', 'mistral'] },
  { id: 'copilot', name: 'GitHub Copilot', providers: ['github'] },
  { id: 'm365_copilot', name: 'Microsoft 365 Copilot', providers: ['microsoft'] },
  { id: 'gemini', name: 'Gemini', providers: ['google'] },
  { id: 'le_chat', name: 'Le Chat', providers: ['mistral'] },
  { id: 'grok', name: 'Grok', providers: ['xai'] },
  { id: 'cursor', name: 'Cursor', providers: ['cursor'] },
  { id: 'windsurf', name: 'Windsurf', providers: ['windsurf'] },
  { id: 'amp', name: 'Amp', providers: ['amp'] },
  { id: 'kiro', name: 'Kiro', providers: ['kiro'] },
  { id: 'other', name: '', providers: ['anthropic', 'openai', 'google', 'mistral'] },
]
/** A tool as people read it: the name of a product, or the words for all the others. */
export const toolName = (id: string, name?: string): string => (id === 'other' ? t('tool.other') : (TOOLS.find((x) => x.id === id)?.name ?? name ?? id))
/** The tools of a gateway's providers. */
export const toolsOf = (providers: readonly string[]): ReadonlyArray<{ id: string; name: string }> => TOOLS.filter((x) => x.providers.some((p) => providers.includes(p))).map((x) => ({ id: x.id, name: toolName(x.id) }))
const LEVELS = ['off', 'basic', 'light', 'strong'] as const
const levelName = (l: (typeof LEVELS)[number]): string => (l === 'off' ? t('gwr.notHidden') : t(`sec.pii.level.${l}`))

/** Drops what is not set, so that nothing chosen is `{}`. */
const tidy = <T extends object>(r: T): T => Object.fromEntries(Object.entries(r).filter(([, v]) => v !== undefined)) as T

function LevelPick({ label, value, same, disabled, onChange }: { label: string; value: GatewayRules['level']; same: string; disabled?: boolean; onChange: (v: GatewayRules['level']) => void }) {
  return (
    <Pick
      label={label}
      value={value ?? 'same'}
      disabled={disabled}
      options={[{ value: 'same', label: same }, ...LEVELS.map((l) => ({ value: l, label: levelName(l) }))]}
      onChange={(v) => onChange(v === 'same' ? undefined : (v as GatewayRules['level']))}
    />
  )
}

function SecretsPick({ label, value, same, disabled, onChange }: { label: string; value: boolean | undefined; same: string; disabled?: boolean; onChange: (v: boolean | undefined) => void }) {
  return (
    <Pick
      label={label}
      value={value === undefined ? 'same' : value ? 'on' : 'off'}
      disabled={disabled}
      options={[
        { value: 'same', label: same },
        { value: 'on', label: t('gwr.checked') },
        { value: 'off', label: t('gwr.notChecked') },
      ]}
      onChange={(v) => onChange(v === 'same' ? undefined : v === 'on')}
    />
  )
}

/** How many choices a level has besides personal data and secrets. */
const others = (r: GatewayRules | undefined): number => {
  const { level: _, secrets: __, ...rest } = r ?? {}
  return ownCount(rest)
}

/** The gateway's rules tool by tool. */
export function ToolRules({ g, reload }: { g: Gateway; reload: () => Promise<void> }) {
  const isOwner = g.role === 'owner'
  const saved = { rules: g.toolRules ?? {}, blocked: g.blockedTools ?? [] }
  const [rules, setRules] = useState<Record<string, GatewayRules>>(saved.rules)
  const [blocked, setBlocked] = useState<string[]>(saved.blocked)
  const [open, setOpen] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const clean = Object.fromEntries(Object.entries(rules).filter(([, r]) => Object.keys(tidy(r)).length))
  const changed = isOwner && differs({ rules: clean, blocked: [...blocked].sort() }, { rules: saved.rules, blocked: [...saved.blocked].sort() })
  const set = (id: string, patch: GatewayRules) => setRules({ ...rules, [id]: tidy({ ...rules[id], ...patch }) })
  const save = async (e?: Event): Promise<boolean> => {
    const btn = e?.currentTarget as Element | undefined
    setBusy(true)
    setError(null)
    try {
      await gateways.patch(g.id, { tool_rules: clean, blocked_tools: blocked })
      sparkle(btn)
      toast(t('gwr.toolsSaved'), g.name)
      await reload()
      return true
    } catch (err) {
      setError(describe(err))
      return false
    } finally {
      setBusy(false)
    }
  }
  useUnsaved(changed, {
    label: t('gwr.tools'),
    save: () => save(),
    discard: () => {
      setRules(saved.rules)
      setBlocked(saved.blocked)
    },
  })
  return (
    <Panel
      title={t('gwr.tools')}
      changed={changed}
      style="margin-bottom:16px"
      actions={
        isOwner ? (
          <Btn sm kind="pri" check busy={busy ? t('common.saving') : false} disabled={!changed} onClick={(e) => void save(e)}>
            {t('common.save')}
          </Btn>
        ) : null
      }
    >
      <p class="hint">{t('gwr.toolsSub')}</p>
      <div class="wx">
        <table class="tbl">
          <thead>
            <tr>
              <th>{t('gwr.tool')}</th>
              <th>{t('gwr.personal')}</th>
              <th>{t('gwr.secrets')}</th>
              <th>{t('gwr.others')}</th>
              <th class="r">{t('gwr.allowed')}</th>
            </tr>
          </thead>
          <tbody>
            {toolsOf(g.providers).map((x) => {
              const off = blocked.includes(x.id)
              return (
                <tr key={x.id}>
                  <td>
                    <b>{x.name}</b>
                  </td>
                  <td>
                    <LevelPick label={t('gwr.personalOf', { name: x.name })} value={rules[x.id]?.level} same={t('gwr.asGateway')} disabled={!isOwner || off} onChange={(level) => set(x.id, { level })} />
                  </td>
                  <td>
                    <SecretsPick label={t('gwr.secretsOf', { name: x.name })} value={rules[x.id]?.secrets} same={t('gwr.asGateway')} disabled={!isOwner || off} onChange={(secrets) => set(x.id, { secrets })} />
                  </td>
                  <td>
                    <Btn sm disabled={off} label={t('gwr.othersOf', { name: x.name })} onClick={() => setOpen(x.id)}>
                      {others(rules[x.id]) ? tn('dk.rules.nHere', others(rules[x.id])) : t('gwr.asGateway')}
                    </Btn>
                  </td>
                  <td class="r">
                    <Switch on={!off} disabled={!isOwner} aria={t('gwr.allowedOf', { name: x.name })} onChange={(on) => setBlocked(on ? blocked.filter((b) => b !== x.id) : [...blocked, x.id])} />
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      <p class="hint">{t('gwr.minimums')}</p>
      {open ? (
        <Modal label={t('gwr.othersOf', { name: toolName(open) })} onClose={() => setOpen(null)} cls="dlg gwrdlg">
          <h2>{t('gwr.othersOf', { name: toolName(open) })}</h2>
          <p class="hint">{t('gwc.sub')}</p>
          <ControlRules up={g.rules ?? {}} own={rules[open] ?? {}} from={t('gwr.asGateway')} live disabled={!isOwner} onChange={(next) => setRules({ ...rules, [open]: next })} />
          <h3>{t('gwr.notes')}</h3>
          <Instructions up={g.rules ?? {}} own={rules[open] ?? {}} from={t('gwr.asGateway')} live disabled={!isOwner} onChange={(next) => setRules({ ...rules, [open]: next })} />
          <h3>{t('gwc.sup')}</h3>
          <p class="hint">{t('gwc.sup.sub')}</p>
          <Supervisor up={g.rules ?? {}} own={rules[open] ?? {}} from={t('gwr.asGateway')} live disabled={!isOwner} onChange={(next) => setRules({ ...rules, [open]: next })} model={(value, set) => <ServerModel value={value} onChange={set} disabled={!isOwner} />} />
          <div class="acts">
            <Btn kind="pri" onClick={() => setOpen(null)}>
              {t('common.close')}
            </Btn>
          </div>
        </Modal>
      ) : null}
      {error ? (
        <p class="callout bad" role="alert">
          <span>{error}</span>
        </p>
      ) : null}
    </Panel>
  )
}

/** What the gateway decides for the computers that join it. */
export function DesktopSettings({ g, reload }: { g: Gateway; reload: () => Promise<void> }) {
  const isOwner = g.role === 'owner'
  const saved: GatewayDesktop = g.desktop ?? { company: '', pause: true, chats: 'choice', version: 'person' }
  const [d, setD] = useState(saved)
  const [own, setOwn] = useState(/^\d/.test(saved.version) ? saved.version : '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const changed = isOwner && differs(d, saved)
  const kind = d.version === 'person' || d.version === 'latest' || d.version === 'hold' ? d.version : 'this'
  const bad = kind === 'this' && !/^\d{1,4}\.\d{1,4}\.\d{1,4}$/.test(d.version)
  const save = async (e?: Event): Promise<boolean> => {
    if (bad) return false
    const btn = e?.currentTarget as Element | undefined
    setBusy(true)
    setError(null)
    try {
      await gateways.patch(g.id, { desktop: d })
      sparkle(btn)
      toast(t('gwr.desktopSaved'), t('gwr.desktopSavedSub'))
      await reload()
      return true
    } catch (err) {
      setError(describe(err))
      return false
    } finally {
      setBusy(false)
    }
  }
  useUnsaved(changed, { label: t('gwr.desktop'), save: () => save(), discard: () => setD(saved) })
  return (
    <Panel
      title={t('gwr.desktop')}
      changed={changed}
      style="margin-bottom:16px"
      actions={
        isOwner ? (
          <Btn sm kind="pri" check busy={busy ? t('common.saving') : false} disabled={!changed || bad} onClick={(e) => void save(e)}>
            {t('common.save')}
          </Btn>
        ) : null
      }
    >
      <p class="hint gwrlead">{t('gwr.desktopSub')}</p>
      <div class="grid g2">
        <Field label={t('gwr.company')} hint={t('gwr.companyHint')} id="gwr-company">
          <input id="gwr-company" class="in" maxLength={80} value={d.company} disabled={!isOwner} onInput={(e) => setD({ ...d, company: e.currentTarget.value })} />
        </Field>
        <Field label={t('gwr.pause')} hint={t('gwr.pauseHint')}>
          <Switch on={d.pause} disabled={!isOwner} label={t(d.pause ? 'gwr.pauseOn' : 'gwr.pauseOff')} onChange={(pause) => setD({ ...d, pause })} />
        </Field>
        <Field label={t('gwr.chats')} hint={t('gwr.chatsHint')}>
          <Seg options={['choice', 'on', 'off'] as const} value={d.chats} disabled={!isOwner} label={t('gwr.chats')} labels={{ choice: t('gwr.chats.choice'), on: t('gwr.chats.on'), off: t('gwr.chats.off') }} onChange={(chats) => setD({ ...d, chats })} />
        </Field>
        <Field label={t('gwr.version')} hint={t(`gwr.version.d.${kind}`)} error={bad ? t('gwr.versionBad') : null}>
          <div class="gwrver">
            <Seg
              options={['person', 'latest', 'hold', 'this'] as const}
              value={kind}
              disabled={!isOwner}
              label={t('gwr.version')}
              labels={{ person: t('gwr.version.person'), latest: t('gwr.version.latest'), hold: t('gwr.version.hold'), this: t('gwr.version.this') }}
              onChange={(v) => setD({ ...d, version: v === 'this' ? own : v })}
            />
            {kind === 'this' ? (
              <input
                class="in mono"
                value={d.version}
                placeholder="1.2.3"
                aria-label={t('gwr.version.this')}
                disabled={!isOwner}
                onInput={(e) => {
                  setOwn(e.currentTarget.value.trim())
                  setD({ ...d, version: e.currentTarget.value.trim() })
                }}
              />
            ) : null}
          </div>
        </Field>
      </div>
      {error ? (
        <p class="callout bad" role="alert">
          <span>{error}</span>
        </p>
      ) : null}
    </Panel>
  )
}

/** The AI services the computers that join the gateway do not reach. */
export function DesktopAis({ g, reload }: { g: Gateway; reload: () => Promise<void> }) {
  return (
    <AiServicesPanel
      title={t('gwr.ais')}
      sub={t('gwr.aisSub')}
      saved={g.blockAis ?? NOTHING}
      edit={g.role === 'owner'}
      use={{ read: [], spare: g.providers }}
      spares="gateway"
      done={t('gwr.desktopSavedSub')}
      save={async (block_ais) => {
        await gateways.patch(g.id, { block_ais })
        await reload()
      }}
    />
  )
}

const DECIDE: readonly PeopleDecide[] = ['input.secrets', 'pii.model', 'input.unread', 'input.size', 'scope']

/** For which controls a person may send a stopped message anyway, after they are asked. */
export function Deciders({ g, reload }: { g: Gateway; reload: () => Promise<void> }) {
  const isOwner = g.role === 'owner'
  const saved = g.peopleDecide ?? []
  const [on, setOn] = useState<PeopleDecide[]>(saved)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const changed = isOwner && differs(on, saved)
  const save = async (e?: Event): Promise<boolean> => {
    const btn = e?.currentTarget as Element | undefined
    setBusy(true)
    setError(null)
    try {
      await gateways.patch(g.id, { people_decide: on })
      sparkle(btn)
      toast(t('gwr.decideSaved'))
      await reload()
      return true
    } catch (err) {
      setError(describe(err))
      return false
    } finally {
      setBusy(false)
    }
  }
  useUnsaved(changed, { label: t('gwr.decide'), save: () => save(), discard: () => setOn(saved) })
  return (
    <Panel
      title={t('gwr.decide')}
      changed={changed}
      style="margin-bottom:16px"
      actions={
        isOwner ? (
          <Btn sm kind="pri" check busy={busy ? t('common.saving') : false} disabled={!changed} onClick={(e) => void save(e)}>
            {t('common.save')}
          </Btn>
        ) : null
      }
    >
      <p class="hint gwrlead">{t('gwr.decideSub')}</p>
      <fieldset class="bare dktypes" disabled={!isOwner} aria-label={t('gwr.decide')}>
        {DECIDE.map((c) => (
          <label key={c}>
            <input type="checkbox" checked={on.includes(c)} onChange={() => setOn(DECIDE.filter((x) => (x === c ? !on.includes(c) : on.includes(x))))} />
            <span>{t(`dk.decide.${c}`)}</span>
          </label>
        ))}
      </fieldset>
      <p class="hint">{t('gwr.decideHow')}</p>
      {error ? (
        <p class="callout bad" role="alert">
          <span>{error}</span>
        </p>
      ) : null}
    </Panel>
  )
}

/** A person's computers, in the People table: the version, and when it was last seen. */
/** How many computers already apply the rules of now. */
export function ComputersLine({ people }: { people: GatewayPerson[] }) {
  const all = people.flatMap((k) => k.computers ?? [])
  if (!all.length) return null
  const current = all.filter((x) => x.current).length
  const mute = all.filter((x) => x.current == null).length
  return (
    <p class="hint gwline">
      {tn('gwr.nCurrent', all.length, { ok: num(current) })} {current + mute < all.length ? t('gwr.notCurrent') : ''} {mute ? tn('gwr.mute', mute) : ''}
    </p>
  )
}

export function Computers({ k }: { k: GatewayPerson }) {
  const [first, ...more] = k.computers ?? []
  if (!first) return <span class="s">-</span>
  const system = { linux: 'Linux', windows: 'Windows', macos: 'macOS' }[first.system] ?? ''
  return (
    <>
      <span>
        {system} {first.version} {first.paused ? <Tag tone="warn">{t('gwr.paused')}</Tag> : null} {first.current === false ? <Tag tone="gold">{t('gwr.late')}</Tag> : null}
      </span>
      <div class="s">
        {ago(first.seenAt)}
        {more.length ? ` ${tn('gwr.more', more.length)}` : ''}
      </div>
    </>
  )
}

const caps = ['tokens_per_day', 'tokens_per_month'] as const

type Caps = Record<(typeof caps)[number], string>
/** The caps of some rules as they are typed. */
export const capsText = (r: GatewayPersonRules | undefined): Caps => Object.fromEntries(caps.map((c) => [c, r?.[c] === undefined ? '' : String(r[c])])) as Caps
/** The rules with the caps typed for them, without what is not set; null when a cap is not a number. */
export function withCaps(r: GatewayPersonRules, text: Caps): GatewayPersonRules | null {
  const numbers: Partial<GatewayPersonRules> = {}
  for (const c of caps) {
    const raw = text[c].replace(/[\s.,]/g, '')
    if (raw && !/^\d+$/.test(raw)) return null
    numbers[c] = raw ? Number(raw) : undefined
  }
  return tidy({ ...r, ...numbers, tools: r.tools && Object.keys(r.tools).length ? r.tools : undefined })
}

/** The fields of what holds for a person, or for everybody with a profile. */
export function PersonFields({ g, r, setR, text, setText }: { g: Gateway; r: GatewayPersonRules; setR: (r: GatewayPersonRules) => void; text: Caps; setText: (t: Caps) => void }) {
  const tool = (id: string, v: string) => {
    const next = { ...r.tools }
    if (v === 'same') delete next[id]
    else next[id] = v as 'allow' | 'block'
    setR({ ...r, tools: next })
  }
  return (
    <>
      <Field label={t('gwr.personal')}>
        <LevelPick label={t('gwr.personal')} value={r.level} same={t('gwr.asGateway')} onChange={(level) => setR(tidy({ ...r, level }))} />
      </Field>
      <Field label={t('gwr.secrets')}>
        <SecretsPick label={t('gwr.secrets')} value={r.secrets} same={t('gwr.asGateway')} onChange={(secrets) => setR(tidy({ ...r, secrets }))} />
      </Field>
      <Field label={t('gwr.toolsMay')}>
        <ul class="gwrtools">
          {toolsOf(g.providers).map((x) => (
            <li key={x.id}>
              <span>{x.name}</span>
              <Pick
                label={x.name}
                value={r.tools?.[x.id] ?? 'same'}
                options={[
                  { value: 'same', label: t('gwr.asGateway') },
                  { value: 'allow', label: t('gwr.allow') },
                  { value: 'block', label: t('gwr.block') },
                ]}
                onChange={(v) => tool(x.id, v)}
              />
            </li>
          ))}
        </ul>
      </Field>
      <details class="more">
        <summary>{t('gwc.title')}</summary>
        <ControlRules up={g.rules ?? {}} own={r} from={t('gwr.asBefore')} live onChange={(next) => setR(next)} />
      </details>
      <details class="more">
        <summary>{t('gwr.notes')}</summary>
        <Instructions up={g.rules ?? {}} own={r} from={t('gwr.asBefore')} live onChange={(next) => setR(next)} />
      </details>
      <details class="more">
        <summary>{t('gwc.sup')}</summary>
        <p class="hint">{t('gwc.sup.sub')}</p>
        <Supervisor up={g.rules ?? {}} own={r} from={t('gwr.asBefore')} live onChange={(next) => setR(next)} model={(value, set) => <ServerModel value={value} onChange={set} />} />
      </details>
      <PersonSkills g={g} value={r.skills ?? []} onChange={(skills) => setR(tidy({ ...r, skills: skills.length ? skills : undefined }))} />
      <Field label={t('gw.caps')} hint={t('gwr.capsHint')}>
        <div class="gwrcaps">
          {caps.map((c) => (
            <input
              key={c}
              class="in"
              inputMode="numeric"
              value={text[c]}
              placeholder={t(c === 'tokens_per_day' ? 'gw.perDay' : 'gw.perMonth')}
              aria-label={t(c === 'tokens_per_day' ? 'gw.perDay' : 'gw.perMonth')}
              onInput={(e) => setText({ ...text, [c]: e.currentTarget.value })}
            />
          ))}
        </div>
      </Field>
    </>
  )
}

/** What holds for one person alone. */
export function PersonRulesDialog({ g, k, onClose, onSaved }: { g: Gateway; k: GatewayPerson; onClose: () => void; onSaved: () => Promise<void> }) {
  const [r, setR] = useState<GatewayPersonRules>(k.rules ?? {})
  const [text, setText] = useState(() => capsText(k.rules))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const save = async () => {
    const rules = withCaps(r, text)
    if (!rules) return setError(t('gw.capInvalid'))
    setBusy(true)
    setError(null)
    try {
      await gateways.changePerson(g.id, k.id, { rules })
      toast(t('gwr.personSaved'), k.label, null)
      onClose()
      await onSaved()
    } catch (err) {
      setError(describe(err))
      setBusy(false)
    }
  }
  return (
    <Modal label={t('gwr.personTitle', { name: k.label })} onClose={onClose} cls="dlg gwrdlg">
      <h2>{t('gwr.personTitle', { name: k.label })}</h2>
      <p class="hint">{t('gwr.personSub')}</p>
      <PersonFields g={g} r={r} setR={setR} text={text} setText={setText} />
      {error ? (
        <p class="callout bad" role="alert">
          <span>{error}</span>
        </p>
      ) : null}
      <div class="acts">
        <Btn onClick={onClose}>{t('common.cancel')}</Btn>
        <Btn kind="pri" busy={busy ? t('common.saving') : false} onClick={() => void save()}>
          {t('common.save')}
        </Btn>
      </div>
    </Modal>
  )
}

/** Whether a person has rules of their own, as the People table shows it. */
export const ownRules = (k: GatewayPerson): boolean => Object.keys(k.rules ?? {}).length > 0
