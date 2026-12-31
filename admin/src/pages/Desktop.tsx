/**
 * Evokai Desktop's own pages: Protection (which AI tools of this computer Evokai looks after, and what it hides from
 * their providers) and Activity (counts of what passed, was hidden and was blocked). Each choice is saved as it is
 * made, like a setting of the computer: there is nothing to confirm at the bottom of the page.
 */
import NumberFlow from '@number-flow/react'
import type { ComponentChildren } from 'preact'
import { useEffect, useId, useRef, useState } from 'preact/hooks'

import type { AiBlocks, DesktopActivity, DesktopChoice, DesktopCompany, DesktopDoors, DesktopLevel, DesktopProgram, DesktopProtection, GatewayRules } from '@client/core/types'
import { newestOnly } from '../aiServices'
import { consoleJson, describe } from '../api'
import { ago, bytes, clock, copy, day as dayText } from '../format'
import { ownCount, ruler, supervising, type RulesProps } from '../controlRules'
import { DOORS, PROVIDERS } from '../gateway'
import { has, intlTag, num, rich, t, type TextKey, tn } from '../i18n'
import { Empty, toast } from '../magic'
import { Menu } from '../pop'
import { setTitle, useConsole, useLoad } from '../state'
import { proposes } from '../updates'
import { Bar, Btn, Field, Hero, Icon, Modal, Panel, Seg, Switch, Tag, type Tone } from '../ui'
import { AiServices } from './AiServices'
import { Loads } from './common'
import { ControlRules, Instructions, Supervisor } from './ControlRules'
import { DesktopModel } from './SupervisorModel'
import { CompanyPanel, CompanyRules, deciding } from './DesktopCompany'
import { DesktopSkills } from './DesktopSkills'
import { toolName } from './GatewayRules'
import { InheritRow } from './InheritRow'
import { PicturesPanel } from './DesktopPictures'
import { WordsPanel, inner } from './DesktopWords'
import { typeName as personalName } from './PersonalData'

const PATH = '/v1/desktop'
const CHOICES: readonly DesktopChoice[] = ['protect', 'pass', 'block']
const NO_PASS: readonly DesktopChoice[] = ['protect', 'block']
const LEVELS: readonly DesktopLevel[] = ['off', 'basic', 'light', 'strong']
type Tool = DesktopProtection['tools'][number]
type Hide = DesktopProtection['hide']

export const typeName = (id: string): string => (has(`dk.t.${id}`) ? t(`dk.t.${id}` as TextKey) : personalName(id))
const listed = (names: string[]): string => new Intl.ListFormat(intlTag(), { type: 'conjunction' }).format(names)
const levelName = (l: DesktopLevel): string => (l === 'off' ? t('dk.level.off') : t(`sec.pii.level.${l}`))

export function DesktopProtectionPage() {
  setTitle(t('page.protection'))
  const load = useLoad(() => consoleJson<DesktopProtection>('GET', `${PATH}/protection`), [])
  return (
    <Loads load={load} what={t('what.protection')}>
      {(v) => <Protection v={v} set={load.set} />}
    </Loads>
  )
}

function Protection({ v, set }: { v: DesktopProtection; set: (v: DesktopProtection) => void }) {
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const alive = useRef(true)
  useEffect(() => () => void (alive.current = false), [])

  const put = async (path: string, body: unknown, what: string): Promise<void> => {
    setBusy(what)
    setError(null)
    try {
      const next = await consoleJson<DesktopProtection>('PUT', PATH + path, body)
      if (!alive.current) return
      set(next)
    } catch (e) {
      if (alive.current) setError(describe(e))
    } finally {
      if (alive.current) setBusy(null)
    }
  }
  // The pause ends, the model arrives, a tool is installed: the page follows by itself.
  const waiting = v.hide.model.downloading || v.pictures.downloading || v.pausedUntil !== null
  useEffect(() => {
    const look = () => {
      if (document.hidden || busy) return
      void consoleJson<DesktopProtection>('GET', `${PATH}/protection`).then(
        (x) => alive.current && set(x),
        () => undefined,
      )
    }
    const id = setInterval(look, waiting ? 2_000 : 15_000)
    return () => clearInterval(id)
  }, [waiting, busy])

  const [byHand, setByHand] = useState(false)
  const here = v.tools.filter((x) => x.state !== 'absent')
  const away = v.tools.filter((x) => x.state === 'absent')

  const c = deciding(v.company)
  const connected = v.tools.filter((x) => x.state === 'connected' && x.choice === 'protect' && !c?.refuses?.[x.id])
  // Connected is not protected: with nothing to hide (the person's choice, or the company's) the page says so.
  const hiding = (id: string): boolean => {
    const h = c ? c.hides[id] : v.hide
    return v.words.hide.length > 0 || (!!h && (h.level !== 'off' || h.secrets))
  }
  const active = connected.filter((x) => hiding(x.id)).length
  const bare = connected.length > 0 && !active
  const title = v.paused ? t('dk.paused') : bare ? t('dk.bare') : !active ? t('dk.idle') : active < connected.length ? t('dk.part') : t('dk.on')
  const sub = v.paused ? (v.pausedUntil ? t('dk.pausedUntil', { time: clock(v.pausedUntil * 1000) }) : t('dk.pausedOpen')) : bare ? (c ? t('dk.co.bareSub', { company: c.name }) : t('dk.bareSub')) : active ? (c ? t('dk.co.onSub', { company: c.name }) : t('dk.onSub')) : t('dk.idleSub')
  const mayPause = !c || c.pause
  const pause = (minutes: number | null) => void put('/pause', { paused: true, minutes }, 'pause')
  return (
    <>
      <Hero
        title={title}
        sub={sub}
        avatar={
          <span class={`dkmark ${v.paused ? 'paused' : active ? 'on' : ''}`} aria-hidden="true">
            <Icon name={v.paused ? 'pause' : 'security'} />
          </span>
        }
        actions={
          !mayPause ? undefined : v.paused ? (
            <Btn kind="pri" disabled={busy === 'pause'} onClick={() => void put('/pause', { paused: false }, 'pause')}>
              {t('dk.resume')}
            </Btn>
          ) : (
            <Menu
              align="end"
              items={[
                { label: t('dk.pause.15'), onClick: () => pause(15) },
                { label: t('dk.pause.60'), onClick: () => pause(60) },
                { label: t('dk.pause.open'), onClick: () => pause(null) },
              ]}
              trigger={
                <button class="btn" type="button" disabled={busy === 'pause'}>
                  {t('dk.pause')}
                  <Icon name="down" />
                </button>
              }
            />
          )
        }
      />
      {error ? (
        <p class="callout bad" role="alert">
          <span>{error}</span>
        </p>
      ) : null}
      {c ? (
        <p class="callout" role="note">
          <span>{t('dk.co.decides', { company: c.name })}</span>
          <span class="x">
            <a class="btn sm" href="#/program">
              {t('dk.co.more')}
            </a>
          </span>
        </p>
      ) : v.company && 'invited' in v.company ? (
        <p class="callout" role="note">
          <span>{t('dk.co.invited')}</span>
          <span class="x">
            <a class="btn sm pri" href="#/program">
              {t('dk.co.signin')}
            </a>
          </span>
        </p>
      ) : null}
      <div class="grid">
        <Panel title={t('dk.tools')} actions={active && !v.paused ? <Tag tone="ok" dot>{tn('dk.nProtected', active)}</Tag> : null}>
          <ul class="dktools">
            {here.map((x) => (
              <ToolRow key={x.id} tool={x} bare={!hiding(x.id)} by={c?.name ?? null} refused={c?.refuses?.[x.id]} choices={mayPause ? CHOICES : NO_PASS} paused={v.paused} busy={busy === x.id} onChoice={(choice) => void put(`/tools/${x.id}`, { choice }, x.id)} />
            ))}
          </ul>
          {away.length ? <p class="hint">{t('dk.st.absent', { names: listed(away.map((x) => x.name)) })}</p> : null}
          <p class="hint">{t('dk.toolsHint')}</p>
          <button type="button" class="btn sm ghost dkmore" onClick={() => setByHand(true)}>
            {t('dk.other')}
          </button>
          {byHand ? <OtherTools onClose={() => setByHand(false)} /> : null}
        </Panel>
        <ChatsPanel chats={v.chats} choices={mayPause ? CHOICES : NO_PASS} by={c && c.chats !== 'choice' ? c.name : null} company={c?.name ?? null} paused={v.paused} busy={busy} put={put} />
        <OtherAis v={v} by={c?.name ?? null} put={put} />
        {c ? (
          <>
            <CompanyRules c={c} tools={[...v.tools.filter((x) => x.state !== 'absent').map((x) => x.id), ...(v.chats.on ? v.chats.tools.map((x) => x.id) : [])]} />
            <DesktopSkills company={c.name} />
          </>
        ) : (
          <RulesPanels v={v} busy={busy} put={put} />
        )}
        <PicturesPanel p={v.pictures} by={c?.name ?? null} busy={busy === 'pictures'} put={(on) => put('/pictures', { on }, 'pictures')} />
        <WordsPanel words={v.words} by={c?.name ?? null} busy={busy === 'words'} put={(body) => put('/words', body, 'words')} />
        <DecidePanel d={v.decide} by={c?.name ?? null} busy={busy === 'decide'} onChange={(when) => void put('/decide', { when }, 'decide')} set={(decide) => set({ ...v, decide })} />
        <TryIt level={v.hide} words={v.words} tool={c ? (connected.find((x) => hiding(x.id)) ?? connected[0])?.id : undefined} rules={c?.hides} />
      </div>
    </>
  )
}

/** What holds for every tool, or for the one chosen: what is hidden, the other controls, the instructions. */
function RulesPanels({ v, busy, put }: { v: DesktopProtection; busy: string | null; put: (path: string, body: unknown, what: string) => Promise<void> }) {
  const [chosen, setScope] = useState('all')
  const tools = [...v.tools.filter((x) => x.state !== 'absent'), ...(v.chats.on ? v.chats.tools : [])]
  const names: Record<string, string> = Object.fromEntries([['all', t('dk.rules.all')], ...tools.map((x) => [x.id, x.name])])
  const scope = chosen in names ? chosen : 'all'
  const own = scope === 'all' ? null : (v.rules.tools[scope] ?? {})
  const n = ownCount(own ?? undefined)
  const rules: RulesProps = {
    up: v.rules.all,
    own,
    from: t('dk.rules.from'),
    disabled: busy === 'rules',
    onChange: (next) => void put(`/rules/${scope}`, next, 'rules'),
  }
  return (
    <>
      <Panel title={t('dk.rules.of')} actions={n ? <Tag tone="gold">{tn('dk.rules.nHere', n)}</Tag> : null}>
        <Seg options={Object.keys(names)} value={scope} label={t('dk.rules.of')} labels={names} onChange={setScope} />
        <p class="hint" style="margin-top:10px">
          {own ? t('dk.rules.toolSub', { name: names[scope]! }) : t('dk.rules.allSub')}
        </p>
      </Panel>
      {own ? <ToolHide key={scope} rules={rules} hide={v.hide} /> : <HidePanel hide={v.hide} busy={busy === 'hide'} put={(body) => put('/hide', body, 'hide')} />}
      <Panel title={t('gwc.title')}>
        <p class="hint">{t('gwc.sub')}</p>
        <ControlRules key={scope} {...rules} />
      </Panel>
      <Panel title={t('dk.rules.notes')}>
        <Instructions key={scope} {...rules} />
      </Panel>
      <Panel title={t('gwc.sup')}>
        <p class="hint">{t('gwc.sup.sub')}</p>
        <Supervisor key={scope} {...rules} model={(value, set) => <DesktopModel value={value} onChange={set} disabled={rules.disabled} supervisor={supervising(rules).now} />} />
      </Panel>
    </>
  )
}

/** What one tool hides, over what every tool does. */
function ToolHide({ rules, hide }: { rules: RulesProps; hide: Hide }) {
  const r = ruler({ ...rules, up: { level: hide.level, secrets: hide.secrets } as GatewayRules })
  const level = r.get('level') ?? 'off'
  const why = hide.model.ready ? undefined : { strong: t('dk.rules.strong') }
  return (
    <Panel title={t('dk.hide')}>
      <div class="inhs">
        <InheritRow name={t('dk.level')} help={t(`dk.level.d.${level}`)} reason={why?.strong} {...r.row('level')}>
          <Seg options={LEVELS} value={level} off={why} soft={rules.own?.level === undefined} disabled={rules.disabled} label={t('dk.level')} labels={Object.fromEntries(LEVELS.map((l) => [l, levelName(l)]))} onChange={(x) => r.set({ level: x })} />
        </InheritRow>
        <InheritRow name={t('dk.secrets')} help={t('dk.secretsHint')} {...r.row('secrets')}>
          <Switch on={!!r.get('secrets')} disabled={rules.disabled} aria={t('dk.secrets')} onChange={(secrets) => r.set({ secrets })} />
        </InheritRow>
      </div>
    </Panel>
  )
}

function ChatsPanel({ chats, choices, by, company, paused, busy, put }: { chats: DesktopProtection['chats']; choices: readonly DesktopChoice[]; by: string | null; company: string | null; paused: boolean; busy: string | null; put: (path: string, body: unknown, what: string) => Promise<void> }) {
  const [asking, setAsking] = useState(false)
  const turn = (on: boolean) => void put('/chats', { on }, 'chats')
  return (
    <Panel title={t('dk.chats')} actions={chats.running && !paused ? <Tag tone="ok" dot>{t('dk.chats.on')}</Tag> : null}>
      <div class="dkswitch">
        <Switch on={chats.on} disabled={busy === 'chats' || !!by} aria={t('dk.chats.switch')} onChange={(on) => (on ? setAsking(true) : turn(false))} />
        <div>
          <b>{t('dk.chats.switch')}</b>
          <p class="hint">{by ? t('dk.co.chats', { company: by }) : t('dk.chats.hint')}</p>
        </div>
      </div>
      {busy === 'chats' ? (
        <p class="hint" role="status">
          {t('dk.chats.working')}
        </p>
      ) : chats.problem ? (
        <p class="callout warn" role="alert">
          <span>
            {t(`dk.chats.p.${chats.problem}`)}
            {chats.problem === 'refused' && chats.detail ? <code class="dkwhy">{chats.detail}</code> : null}
          </span>
        </p>
      ) : null}
      {chats.on ? (
        <>
          <ul class="dktools">
            {chats.tools.map((x) => (
              <li key={x.id}>
                <div>
                  <b>{x.name}</b>
                  {x.refused && company ? (
                    <span class="dkline warn">{t('dk.co.no.tool', { company })}</span>
                  ) : x.bypass && x.choice !== 'pass' && !paused ? (
                    <>
                      <span class={`dkline ${x.bypass.why === 'company' ? '' : 'warn'}`}>{t(`dk.chats.by.${x.bypass.why === 'company' ? 'there' : x.choice}`, { name: x.name })}</span>
                      <span class="dkline">{t(`dk.chats.by.${x.bypass.why}`, { ...x.bypass, name: x.name })}</span>
                    </>
                  ) : (
                    <span class={`dkline ${x.choice === 'protect' && !paused ? 'ok' : ''}`}>{paused ? t('dk.st.paused') : t(`dk.chats.st.${x.choice}`)}</span>
                  )}
                  {x.reload && x.choice === 'protect' && !paused ? <span class="dkline warn">{t('dk.chats.reload', { name: x.name })}</span> : null}
                </div>
                <Seg
                  options={choices}
                  value={x.choice}
                  disabled={busy === x.id}
                  soft={paused}
                  label={t('dk.choice', { name: x.name })}
                  labels={{ protect: t('dk.choice.protect'), pass: t('dk.choice.pass'), block: t('dk.choice.block') }}
                  onChange={(choice) => void put(`/tools/${x.id}`, { choice }, x.id)}
                />
              </li>
            ))}
          </ul>
          <p class="hint">{t('dk.chats.limits')}</p>
        </>
      ) : null}
      {asking ? (
        <Modal label={t('dk.chats.ask')} onClose={() => setAsking(false)} cls="dlg">
          <h2>{t('dk.chats.ask')}</h2>
          <p>{t('dk.chats.ask1')}</p>
          <p>{t('dk.chats.ask2')}</p>
          <p class="hint">{t('dk.chats.ask3')}</p>
          <p class="hint">{t('dk.chats.ask4')}</p>
          <div class="acts">
            <Btn onClick={() => setAsking(false)}>{t('common.cancel')}</Btn>
            <Btn
              kind="pri"
              onClick={() => {
                setAsking(false)
                turn(true)
              }}
            >
              {t('dk.chats.go')}
            </Btn>
          </div>
        </Modal>
      ) : null}
    </Panel>
  )
}

/** The AI services this computer does not reach: the person's own choice, over their company's. */
function OtherAis({ v, by, put }: { v: DesktopProtection; by: string | null; put: (path: string, body: unknown, what: string) => Promise<void> }) {
  const a = v.ais
  const above = by && a.company ? { name: by, choice: a.company, use: { read: [], spare: a.allowed } } : null
  // What was just chosen shows at once, and nothing is disabled while it is saved: the keyboard stays where it is.
  const [chosen, setChosen] = useState<AiBlocks | null>(null)
  const send = useRef(put)
  send.current = put
  const [save] = useState(() => newestOnly<AiBlocks>((c) => send.current('/ais', c, 'ais'), () => setChosen(null)))
  return (
    <Panel title={t('dk.ais')} actions={a.running ? <Tag tone="ok" dot>{t('dk.ais.on')}</Tag> : null}>
      <p class="hint">{by ? t('dk.ais.company', { company: by }) : t('dk.ais.sub')}</p>
      {a.problem ? (
        <p class="callout warn" role="alert">
          <span>
            {t(`dk.ais.p.${a.problem}`)}
            {a.problem === 'refused' && a.detail ? <code class="dkwhy">{a.detail}</code> : null}
          </span>
        </p>
      ) : null}
      <AiServices
        choice={chosen ?? a.choice}
        onChange={(c) => {
          setChosen(c)
          void save(c)
        }}
        use={{ read: a.read, spare: PROVIDERS }}
        spares="computer"
        attempts={a.attempts}
        above={above}
      />
    </Panel>
  )
}

function toolLine(x: Tool, paused: boolean): { text: string; tone: Tone } {
  if (x.problem) return { text: t('dk.st.problem', { why: x.problem }), tone: 'bad' }
  if (x.state === 'other') return { text: t('dk.st.other', { file: x.file }), tone: 'warn' }
  if (x.state === 'unreadable') return { text: t('dk.st.unreadable', { file: x.file }), tone: 'warn' }
  if (x.state === 'login' || x.state === 'nokey') return { text: t(`dk.st.${x.state}.${x.id}` as TextKey), tone: x.state === 'login' ? 'warn' : '' }
  if (paused) return { text: t('dk.st.paused'), tone: '' }
  return { text: t(`dk.st.${x.choice}`), tone: x.choice === 'protect' ? 'ok' : '' }
}

function ToolRow({ tool, bare, by, refused, choices, paused, busy, onChoice }: { tool: Tool; bare: boolean; by: string | null; refused?: 'tool' | 'provider'; choices: readonly DesktopChoice[]; paused: boolean; busy: boolean; onChoice: (c: DesktopChoice) => void }) {
  const usual = toolLine(tool, paused)
  const protects = tool.state === 'connected' && tool.choice === 'protect' && !paused && !tool.problem
  const line = !protects ? usual : refused && by ? { text: t(`dk.co.no.${refused}`, { company: by }), tone: 'warn' } : bare ? { text: t('dk.st.bare'), tone: 'warn' } : by ? { text: t('dk.co.st', { company: by }), tone: 'ok' } : usual
  const fixed = tool.state !== 'connected' && tool.state !== 'disconnected'
  const notes = tool.choice === 'protect' && !fixed && !paused ? (tool.notes ?? []).filter((n) => has(`dk.note.${n}`)) : []
  return (
    <li>
      <div>
        <b>{tool.name}</b>
        <span class={`dkline ${line.tone}`}>{line.text}</span>
        {notes.map((n) => (
          <span key={n} class="dkline">
            {t(`dk.note.${n}` as TextKey)}
          </span>
        ))}
      </div>
      {fixed ? null : (
        <Seg
          options={choices}
          value={tool.choice}
          disabled={busy}
          soft={paused}
          label={t('dk.choice', { name: tool.name })}
          labels={{ protect: t('dk.choice.protect'), pass: t('dk.choice.pass'), block: t('dk.choice.block') }}
          onChange={onChoice}
        />
      )}
    </li>
  )
}

/** The address, the key and the header for a tool Evokai does not connect by itself. */
function OtherTools({ onClose }: { onClose: () => void }) {
  const load = useLoad(() => consoleJson<DesktopDoors>('GET', `${PATH}/doors`), [])
  const [keyed, setKeyed] = useState(false)
  return (
    <Modal label={t('dk.other.title')} onClose={onClose} cls="dlg gwrdlg">
      <h2>{t('dk.other.title')}</h2>
      <p>{t('dk.other.sub')}</p>
      <Loads load={load} what={t('dk.other.title')}>
        {(d) => (
          <>
            <Seg options={['header', 'address'] as const} value={keyed ? 'address' : 'header'} label={t('dk.other.how')} labels={{ header: t('dk.other.header'), address: t('dk.other.address') }} onChange={(x) => setKeyed(x === 'address')} />
            <p class="hint" style="margin-top:10px">
              {keyed ? t('dk.other.addressHint') : t('dk.other.headerHint')}
            </p>
            <ul class="dkdoors">
              {DOORS.map((x) => (
                <Copied key={x.provider} name={x.name} text={(keyed ? d.keyed : d.base) + x.path} secret={keyed ? d.key : undefined} />
              ))}
              {keyed ? null : <Copied name={t('dk.other.extra')} text={`x-evokai-key: ${d.key}`} secret={d.key} />}
            </ul>
            <p class="hint">{t('dk.other.limits')}</p>
          </>
        )}
      </Loads>
      <div class="acts">
        <Btn onClick={onClose}>{t('common.close')}</Btn>
      </div>
    </Modal>
  )
}

/** A line to copy; the key in it is not written on the screen. */
function Copied({ name, text, secret }: { name: string; text: string; secret?: string }) {
  return (
    <li>
      <b>{name}</b>
      <code>{secret ? text.replace(secret, '••••••') : text}</code>
      <Btn sm check label={t('dk.other.copy', { name })} onClick={async () => toast((await copy(text)) ? t('gw.copied') : t('common.copyByHand'), name, null)}>
        {t('common.copy')}
      </Btn>
    </li>
  )
}

function HidePanel({ hide, busy, put }: { hide: Hide; busy: boolean; put: (body: unknown) => Promise<void> }) {
  const [types, setTypes] = useState(false)
  const now = { level: hide.level, secrets: hide.secrets, types: hide.types, notice: hide.notice }
  const save = (patch: Partial<typeof now>) => void put({ ...now, ...patch })
  const m = hide.model
  const shown = hide.available.filter((x) => hide.level === 'strong' || !x.strongOnly)
  const chosen = new Set(hide.types ?? hide.available.filter((x) => !x.optIn).map((x) => x.id))
  const toggle = (id: string) => {
    const next = new Set(chosen)
    if (!next.delete(id)) next.add(id)
    save({ types: hide.available.map((x) => x.id).filter((x) => next.has(x)) })
  }
  const deep = hide.level === 'light' || hide.level === 'strong'
  return (
    <Panel title={t('dk.hide')}>
      <Field label={t('dk.level')} hint={t(`dk.level.d.${hide.level}`)}>
        <Seg options={LEVELS} value={hide.level} disabled={busy} label={t('dk.level')} labels={Object.fromEntries(LEVELS.map((l) => [l, levelName(l)]))} onChange={(level) => save({ level })} />
      </Field>
      {hide.level === 'strong' && !m.ready ? (
        <div class="dkmodel" role="status">
          {m.downloading ? (
            <>
              <Bar value={(m.done / m.size) * 100} />
              <p class="hint">{t('dk.model.getting', { done: bytes(m.done), size: bytes(m.size) })}</p>
            </>
          ) : (
            <p class="callout warn">
              <span>{t('dk.model.failed', { why: m.error || '?' })}</span>
              <span class="x">
                <Btn sm onClick={() => save({ level: 'strong' })}>
                  {t('dk.model.retry')}
                </Btn>
              </span>
            </p>
          )}
        </div>
      ) : hide.level !== 'strong' && !m.ready ? (
        <p class="hint">
          {levelName('strong')}: {t('dk.model.get', { size: bytes(m.size) })}
        </p>
      ) : null}
      <div class="dkswitch">
        <Switch on={hide.secrets} disabled={busy} aria={t('dk.secrets')} onChange={(secrets) => save({ secrets })} />
        <div>
          <b>{t('dk.secrets')}</b>
          <p class="hint">{t('dk.secretsHint')}</p>
        </div>
      </div>
      {deep ? (
        <>
          <button type="button" class="btn sm ghost dkmore" aria-expanded={types} onClick={() => setTypes(!types)}>
            {t('dk.types')}
            <Icon name="down" />
          </button>
          {types ? (
            <fieldset class="bare dktypes" disabled={busy} aria-label={t('dk.types')}>
              {shown.map((x) => (
                <label key={x.id}>
                  <input type="checkbox" checked={chosen.has(x.id)} onChange={() => toggle(x.id)} />
                  <span>{typeName(x.id)}</span>
                </label>
              ))}
            </fieldset>
          ) : null}
        </>
      ) : null}
      <div class="dkswitch">
        <Switch on={hide.notice === 'on'} disabled={busy} aria={t('dk.notice')} onChange={(on) => save({ notice: on ? 'on' : 'off' })} />
        <div>
          <b>{t('dk.notice')}</b>
          <p class="hint">{rich('dk.noticeHint', { wand: <img class="dkwand" src="brand/wand.svg" alt="" /> })}</p>
        </div>
      </div>
    </Panel>
  )
}

const WHEN = ['never', 'stopped', 'hiding'] as const

/** When Evokai asks what to do with a message, and what it does not ask about any more. */
function DecidePanel({ d, by, busy, onChange, set }: { d: DesktopProtection['decide']; by: string | null; busy: boolean; onChange: (when: DesktopProtection['decide']['when']) => void; set: (d: DesktopProtection['decide']) => void }) {
  const [error, setError] = useState<string | null>(null)
  const send = (path: string, body: unknown) => void consoleJson<DesktopProtection['decide']>('PUT', `${PATH}${path}`, body).then(set, (e) => setError(describe(e)))
  const known = [
    { title: 'dk.decide.sent', undo: 'dk.decide.hideAgain', undoOf: 'dk.decide.hideAgainOf', rows: d.sent, onUndo: (name: string) => send('/sent', { name, on: false }) },
    { title: 'dk.decide.hidden', undo: 'dk.decide.askAgain', undoOf: 'dk.decide.askAgainOf', rows: by || d.when !== 'hiding' ? [] : d.hidden, onUndo: (name: string) => send('/ask-again', { name }) },
  ] as const
  return (
    <Panel title={t('dk.decide')}>
      {by ? (
        <p class="hint">{d.on ? t('dk.decide.co', { company: by, what: listed(d.controls.map((x) => t(`dk.decide.${x}`))) }) : t('dk.decide.coNone', { company: by })}</p>
      ) : (
        <>
          <Seg options={WHEN} value={d.when} disabled={busy} label={t('dk.decide')} labels={Object.fromEntries(WHEN.map((x) => [x, t(`dk.decide.${x}`)]))} onChange={onChange} />
          <p class="hint">{t(d.window ? `dk.decide.${d.when}.hint` : 'dk.decide.noWindow')}</p>
        </>
      )}
      {known.map((k) =>
        k.rows.length ? (
          <div key={k.title}>
            <h3 class="dksent">{t(k.title)}</h3>
            <ul class="dknamed">
              {k.rows.map((x) => (
                <li key={x.name}>
                  <code>{inner(x.name)}</code>
                  <small class="hint">{t('dk.decide.since', { when: ago(new Date(x.at * 1000).toISOString()) })}</small>
                  <Btn sm onClick={() => k.onUndo(x.name)} label={t(k.undoOf, { name: inner(x.name) })}>
                    {t(k.undo)}
                  </Btn>
                </li>
              ))}
            </ul>
          </div>
        ) : null,
      )}
      {error ? (
        <p class="hint bad" role="alert">
          {error}
        </p>
      ) : null}
    </Panel>
  )
}

/** The placeholders of a masked text, marked. */
function Marked({ text }: { text: string }) {
  return (
    <>
      {text.split(/(\[[A-Z][A-Z0-9_]*_[0-9a-f]{6,}\])/).map((x, i) =>
        i % 2 ? (
          <mark key={i}>{x}</mark>
        ) : (
          x
        ),
      )}
    </>
  )
}

interface Sampled {
  text: string
  counts: Record<string, number>
  /** The company's rules refuse the message. */
  stopped?: boolean
}

function TryIt({ level, words, tool, rules }: { level: Hide; words: DesktopProtection['words']; tool?: string; rules?: DesktopCompany['hides'] }) {
  const [text, setText] = useState(() => t('dk.trySample'))
  const [out, setOut] = useState<Sampled | null>(null)
  const [error, setError] = useState<string | null>(null)
  const id = useId()
  const at = `${level.active}/${level.secrets}/${level.types?.join() ?? ''}/${JSON.stringify(words)}/${tool ?? ''}/${JSON.stringify(rules ?? '')}`
  useEffect(() => {
    let last = true
    const wait = setTimeout(() => {
      if (!text.trim()) return setOut(null)
      consoleJson<Sampled>('POST', `${PATH}/sample`, { text, tool }).then(
        (r) => {
          if (!last) return
          setOut(r)
          setError(null)
        },
        (e) => last && setError(describe(e)),
      )
    }, 250)
    return () => {
      last = false
      clearTimeout(wait)
    }
  }, [text, at])
  return (
    <Panel title={t('dk.try')}>
      <p class="hint" style="margin:-6px 0 12px">
        {t('dk.tryHint')}
      </p>
      <div class="dktry">
        <Field label={t('dk.tryText')} id={id}>
          <textarea id={id} class="in" rows={5} maxLength={5000} value={text} onInput={(e) => setText(e.currentTarget.value)} />
        </Field>
        <div class="fld">
          <span class="lbl">{t('dk.tryOut')}</span>
          <output for={id} class="dkout">
            {error ?? (out?.stopped ? t('dk.co.stopped') : out ? <Marked text={out.text} /> : '')}
          </output>
          <p class="hint">
            {out
              ? Object.keys(out.counts).length
                ? Object.entries(out.counts)
                    .map(([k, n]) => `${typeName(k)}: ${num(n)}`)
                    .join(' · ')
                : t('dk.tryNone')
              : ''}
          </p>
        </div>
      </div>
    </Panel>
  )
}

// ── Activity ───────────────────────────────────────────────────────────────────────────────────────────────────────

const PERIODS = ['1', '7', '30', '90'] as const

export function DesktopActivityPage() {
  setTitle(t('page.activity'))
  const [days, setDays] = useState<(typeof PERIODS)[number]>('7')
  const load = useLoad(() => consoleJson<DesktopActivity>('GET', `${PATH}/activity?days=${days}`), [days])
  useEffect(() => {
    const id = setInterval(() => !document.hidden && void consoleJson<DesktopActivity>('GET', `${PATH}/activity?days=${days}`).then(load.set, () => undefined), 10_000)
    return () => clearInterval(id)
  }, [days])
  return (
    <>
      <Hero
        title={t('page.activity')}
        sub={t('dk.act.sub')}
        actions={
          <Seg options={PERIODS} value={days} label={t('dk.act.period')} labels={{ '1': t('dk.act.d1'), '7': t('dk.act.d7'), '30': t('dk.act.d30'), '90': t('dk.act.d90') }} onChange={setDays} />
        }
      />
      <Loads load={load} what={t('what.activity')}>
        {(a) => <Activity a={a} reload={load.reload} />}
      </Loads>
    </>
  )
}

const ROW_TEXT = { sent: 'dk.act.rowSent', blocked: 'dk.act.rowBlocked', stopped: 'dk.act.rowStopped', cleaned: 'dk.act.rowCleaned', noted: 'dk.act.rowNoted' } as const
const ROW_TONE: Record<keyof typeof ROW_TEXT, Tone> = { sent: 'warn', blocked: 'bad', stopped: 'bad', cleaned: 'ok', noted: 'gold' }

const why = (control: string | null): string => (control && has(`dk.why.${control}`) ? t(`dk.why.${control}` as TextKey) : t('dk.why.other'))

function Activity({ a, reload }: { a: DesktopActivity; reload: () => Promise<void> }) {
  if (!a.totals.requests && !a.totals.hidden)
    return (
      <Panel>
        <Empty>
          <b>{t('dk.act.empty')}</b>
          <br />
          {t('dk.act.emptySub')}
        </Empty>
      </Panel>
    )
  const most = Math.max(1, ...a.hidden.map((x) => x.count))
  return (
    <div class="grid">
      <Panel>
        <dl class="dktotals">
          {(['requests', 'hidden', 'blocked', ...(a.totals.stopped ? (['stopped'] as const) : [])] as const).map((k) => (
            <div key={k}>
              <dt>{t(`dk.act.${k}`)}</dt>
              <dd>
                <NumberFlow value={a.totals[k]} locales={intlTag()} />
              </dd>
            </div>
          ))}
        </dl>
        {a.byDay.length > 1 ? <DayBars rows={a.byDay} /> : null}
      </Panel>
      <div class="dktwo">
        <Panel title={t('dk.act.kinds')}>
          {a.hidden.length ? (
            <ul class="dkkinds">
              {a.hidden.map((x) => (
                <li key={x.type}>
                  <span>{typeName(x.type)}</span>
                  <b>{num(x.count)}</b>
                  <Bar value={(x.count / most) * 100} />
                </li>
              ))}
            </ul>
          ) : (
            <p class="hint">{t('dk.act.noKinds')}</p>
          )}
        </Panel>
        <Panel title={t('dk.act.tools')}>
          <div class="wx">
            <table class="tbl">
              <thead>
                <tr>
                  <th>{t('dk.act.tool')}</th>
                  <th class="r">{t('dk.act.requests')}</th>
                  <th class="r">{t('dk.act.hidden')}</th>
                  <th class="r">{t('dk.act.blocked')}</th>
                </tr>
              </thead>
              <tbody>
                {a.byTool.map((x) => (
                  <tr key={x.tool}>
                    <td>{toolName(x.tool, x.name)}</td>
                    <td class="r">{num(x.requests)}</td>
                    <td class="r">{num(x.hidden)}</td>
                    <td class="r">{num(x.blocked)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>
      </div>
      <Panel title={t('dk.act.recent')} actions={<Clear reload={reload} />}>
        {a.recent.length ? (
          <div class="wx">
            <table class="tbl">
              <thead>
                <tr>
                  <th>{t('dk.act.when')}</th>
                  <th>{t('dk.act.tool')}</th>
                  <th>{t('dk.act.what')}</th>
                </tr>
              </thead>
              <tbody>
                {a.recent.map((x, i) => (
                  <tr key={`${x.at}${i}`}>
                    <td title={clock(x.at)}>{ago(x.at)}</td>
                    <td>{toolName(x.tool, x.name)}</td>
                    <td>
                      {x.kind === 'hidden' ? (
                        <>
                          {t('dk.act.rowHidden', {
                            what: Object.entries(x.types)
                              .map(([k, n]) => `${typeName(k)} (${num(n)})`)
                              .join(', '),
                          })}
                          {x.names?.length ? <Hidden names={x.names} /> : null}
                        </>
                      ) : (
                        <Tag tone={ROW_TONE[x.kind]} dot>
                          {t(ROW_TEXT[x.kind], { why: why(x.control) })}
                        </Tag>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p class="hint">{t('dk.act.noKinds')}</p>
        )}
      </Panel>
    </div>
  )
}

/** The placeholders of what was hidden in a message, each of which can go as it is from now on. */
function Hidden({ names }: { names: string[] }) {
  const [done, setDone] = useState<string[]>([])
  const [error, setError] = useState<string | null>(null)
  const send = async (name: string) => {
    setError(null)
    try {
      await consoleJson('PUT', `${PATH}/sent`, { name, on: true })
      setDone((d) => [...d, name])
      toast(t('dk.act.willSend', { name: inner(name) }), t('dk.act.willSendSub'))
    } catch (e) {
      setError(describe(e))
    }
  }
  return (
    <details class="dknames">
      <summary>{t('dk.act.names')}</summary>
      <ul class="dknamed">
        {names.map((x) => (
          <li key={x}>
            <code>{inner(x)}</code>
            <Btn sm kind="ghost" disabled={done.includes(x)} label={t('dk.act.sendOf', { name: inner(x) })} onClick={() => void send(x)}>
              {t(done.includes(x) ? 'dk.act.willSendShort' : 'dk.act.send')}
            </Btn>
          </li>
        ))}
      </ul>
      {error ? (
        <p class="hint bad" role="alert">
          {error}
        </p>
      ) : null}
    </details>
  )
}

/** Values hidden, a bar per day; the day and its number on hover and focus. */
function DayBars({ rows }: { rows: DesktopActivity['byDay'] }) {
  const [on, setOn] = useState<number | null>(null)
  const top = Math.max(1, ...rows.map((r) => r.hidden))
  const label = (r: DesktopActivity['byDay'][number]) => `${dayText(`${r.day}T12:00:00`)}: ${tn('dk.act.onDay', r.hidden)}`
  const picked = on === null ? null : rows[on]
  const step = Math.ceil(rows.length / 8)
  return (
    <figure class="dkbars">
      <figcaption>
        <span>{t('dk.act.byDay')}</span>
        <span aria-live="polite">{picked ? label(picked) : ''}</span>
      </figcaption>
      <ol onMouseLeave={() => setOn(null)} style={`--n:${rows.length}`}>
        {rows.map((r, i) => (
          <li key={r.day} class={on === i ? 'on' : ''} onMouseEnter={() => setOn(i)}>
            <button type="button" aria-label={label(r)} onFocus={() => setOn(i)} onBlur={() => setOn(null)}>
              <i style={{ height: `${(r.hidden / top) * 100}%` }} />
            </button>
            <small aria-hidden="true">{(rows.length - 1 - i) % step ? '' : dayText(`${r.day}T12:00:00`)}</small>
          </li>
        ))}
      </ol>
    </figure>
  )
}

function Clear({ reload }: { reload: () => Promise<void> }) {
  const [asking, setAsking] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const clear = async () => {
    setBusy(true)
    try {
      await consoleJson('DELETE', `${PATH}/activity`)
      setAsking(false)
      toast(t('dk.act.cleared'), undefined, null)
      await reload()
    } catch (e) {
      setError(describe(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <>
      <Btn sm kind="ghost" onClick={() => setAsking(true)}>
        {t('dk.act.clear')}
      </Btn>
      {asking ? (
        <Modal label={t('dk.act.clear')} onClose={() => setAsking(false)} cls="dlg">
          <h2>{t('dk.act.clear')}</h2>
          <p>{t('dk.act.clearAsk')}</p>
          {error ? (
            <p class="hint bad" role="alert">
              {error}
            </p>
          ) : null}
          <div class="acts">
            <Btn onClick={() => setAsking(false)}>{t('common.cancel')}</Btn>
            <Btn kind="danger" disabled={busy} onClick={() => void clear()}>
              {t('dk.act.clear')}
            </Btn>
          </div>
        </Modal>
      ) : null}
    </>
  )
}

// ── Program ────────────────────────────────────────────────────────────────────────────────────────────────────────

export function DesktopProgramPage() {
  setTitle(t('page.program'))
  const load = useLoad(() => consoleJson<DesktopProgram>('GET', `${PATH}/program`), [])
  const busy = ['checking', 'downloading', 'installing'].includes(load.data?.update.state ?? '')
  useEffect(() => {
    const id = setInterval(() => !document.hidden && void consoleJson<DesktopProgram>('GET', `${PATH}/program`).then(load.set, () => undefined), busy ? 700 : 10_000)
    return () => clearInterval(id)
  }, [busy])
  const protection = useLoad(() => consoleJson<DesktopProtection>('GET', `${PATH}/protection`), [])
  return (
    <>
      <Hero title={t('page.program')} sub={t('dk.pg.sub')} />
      <Loads load={load} what={t('what.program')}>
        {(p) => <Program p={p} set={load.set} company={protection.data ? <CompanyPanel company={protection.data.company} set={protection.set} /> : null} />}
      </Loads>
    </>
  )
}

function updateLine(p: DesktopProgram): string {
  const u = p.update
  const version = u.version ?? ''
  if (u.state === 'available') return t('dk.up.available', { version })
  if (u.state === 'downloading') return t('dk.up.downloading', { version })
  if (u.state === 'installing') return t('dk.up.installing', { version })
  if (u.state === 'checking') return t('dk.up.checking')
  if (u.state === 'unknown') return t('dk.up.unknown')
  if (u.state === 'back') return t('dk.up.back', { version })
  return t('dk.up.none')
}

const LATER = 'evk-update-later'

/** The version the person said «not now» to: not proposed again, the next one is. */
function later(): string {
  try {
    return localStorage.getItem(LATER) ?? ''
  } catch {
    return ''
  }
}

/** On every page: there is a new version, the person says whether to install it. */
export function UpdateNotice() {
  const [p, setP] = useState<DesktopProgram | null>(null)
  const [put, setPut] = useState(later)
  const [always, setAlways] = useState(false)
  const [asked, setAsked] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const working = asked && ['checking', 'downloading', 'installing'].includes(p?.update.state ?? '')
  useEffect(() => {
    const look = () => !document.hidden && void consoleJson<DesktopProgram>('GET', `${PATH}/program`).then(setP, () => undefined)
    look()
    const id = setInterval(look, asked ? 700 : 30_000)
    document.addEventListener('visibilitychange', look)
    return () => {
      clearInterval(id)
      document.removeEventListener('visibilitychange', look)
    }
  }, [asked])
  if (!p || !(working || asked || proposes(p, put))) return null
  const version = p.update.version ?? ''
  const install = async () => {
    setError(null)
    setAsked(true)
    try {
      if (always) await consoleJson('PUT', `${PATH}/program`, { updates: 'auto' })
      setP(await consoleJson<DesktopProgram>('POST', `${PATH}/program/update`))
    } catch (e) {
      setAsked(false)
      setError(describe(e))
    }
  }
  const notNow = () => {
    try {
      localStorage.setItem(LATER, version)
    } catch {
      /* storage blocked: proposed again at the next start */
    }
    setPut(version)
    setAsked(false)
  }
  const failed = error ?? (p.update.state === 'available' ? p.update.error : undefined)
  const going = asked && !failed
  return (
    <section class="tour-invite dkup" aria-label={t('dk.up.title')}>
      <Icon name="download" />
      <div>
        <b role="status">{going ? updateLine(p) : t('dk.up.available', { version })}</b>
        <p>{failed ? failed : t('dk.up.noticeHint')}</p>
        {going ? null : (
          <label class="check">
            <input type="checkbox" checked={always} onChange={(e) => setAlways(e.currentTarget.checked)} /> {t('dk.up.always')}
          </label>
        )}
        {p.update.state === 'downloading' ? <Bar value={p.update.size ? ((p.update.done ?? 0) / p.update.size) * 100 : 0} /> : null}
      </div>
      {going ? null : (
        <span class="x">
          <Btn sm kind="pri" onClick={() => void install()}>
            {t('dk.up.now')}
          </Btn>
          <Btn sm kind="ghost" onClick={notNow}>
            {t('dk.up.later')}
          </Btn>
        </span>
      )}
    </section>
  )
}

function Program({ p, set, company }: { p: DesktopProgram; set: (p: DesktopProgram) => void; company: ComponentChildren }) {
  const [error, setError] = useState<string | null>(null)
  const [sending, setSending] = useState(false)
  const send = async (method: 'PUT' | 'POST', path: string, body?: unknown) => {
    setSending(true)
    setError(null)
    try {
      set(await consoleJson<DesktopProgram>(method, PATH + path, body))
    } catch (e) {
      setError(describe(e))
    } finally {
      setSending(false)
    }
  }
  const u = p.update
  const working = ['checking', 'downloading', 'installing'].includes(u.state)
  return (
    <div class="grid">
      <Panel title={t('dk.up.title')}>
        <div class="dkprog">
          <div>
            <b>{t('dk.pg.version', { version: p.version })}</b>
            <p class="hint" role="status">
              {p.window ? updateLine(p) : t('dk.pg.terminal')}
            </p>
            {u.error && u.state !== 'none' ? <p class="hint warn">{u.error}</p> : null}
          </div>
          {!p.window ? null : u.state === 'available' ? (
            <Btn kind="pri" disabled={sending} onClick={() => void send('POST', '/program/update')}>
              {t('dk.up.now')}
            </Btn>
          ) : (
            <Btn disabled={sending || working} onClick={() => void send('POST', '/program/check')}>
              {t('dk.up.check')}
            </Btn>
          )}
        </div>
        {u.state === 'downloading' ? <Bar value={u.size ? ((u.done ?? 0) / u.size) * 100 : 0} /> : null}
        {!p.window ? null : p.managed ? (
          <p class="hint">{t('dk.up.managed', { company: p.managed })}</p>
        ) : (
          <Field label={t('dk.up.how')} hint={t(p.updates === 'auto' ? 'dk.up.autoHint' : 'dk.up.askHint')}>
            <Seg options={['ask', 'auto'] as const} value={p.updates ?? 'ask'} disabled={sending} label={t('dk.up.how')} labels={{ auto: t('dk.up.auto'), ask: t('dk.up.ask') }} onChange={(updates) => void send('PUT', '/program', { updates })} />
          </Field>
        )}
        <p class="hint">{t('dk.up.safe')}</p>
      </Panel>
      {error ? (
        <p class="callout bad" role="alert">
          <span>{error}</span>
        </p>
      ) : null}
      {p.window ? (
        <Panel title={t('dk.pg.running')}>
          <div class="dkswitch">
            <Switch on={p.autostart === true} disabled={sending} aria={t('dk.pg.autostart')} onChange={(autostart) => void send('PUT', '/program', { autostart })} />
            <div>
              <b>{t('dk.pg.autostart')}</b>
              <p class="hint">{t('dk.pg.autostartHint')}</p>
            </div>
          </div>
          <div class="dkprog">
            <div>
              <b>{t('dk.pg.quit')}</b>
              <p class="hint">{t('dk.pg.quitHint')}</p>
            </div>
            <Btn disabled={sending} onClick={() => void send('POST', '/program/quit')}>
              {t('dk.pg.quit')}
            </Btn>
          </div>
        </Panel>
      ) : null}
      {company}
      <Panel title={t('dk.pg.data')}>
        <p>{t('dk.pg.dataHint')}</p>
        <p class="hint">
          <code>{p.folder}</code>
        </p>
      </Panel>
    </div>
  )
}

// ── Agents ─────────────────────────────────────────────────────────────────────────────────────────────────────────

/** In place of the applications while they are off: what they add, and the button that turns them on. */
export function DesktopAgentsOff() {
  setTitle(t('page.myAgents'))
  const c = useConsole()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const turnOn = async () => {
    setBusy(true)
    try {
      await consoleJson('PUT', '/v1/console/modules', { enabled: ['applications', 'gateway'], confirm: true })
      await c.reloadMe()
      await c.reloadApps()
    } catch (e) {
      setError(describe(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <Empty
      action={
        <Btn kind="pri" disabled={busy} onClick={() => void turnOn()}>
          {t('dk.agents.on')}
        </Btn>
      }
    >
      <b>{t('dk.agents.title')}</b>
      <br />
      {error ?? t('dk.agents.body')}
    </Empty>
  )
}
