/**
 * What a gateway shares with its people's own AI apps (Claude, ChatGPT, Claude Code, Codex): the calls that wait for a
 * yes, the tools chosen from the servers and knowledge bases of the owner's applications, how to connect an app, who
 * connected one. The same parts make a gateway's Data tab and Evokai Desktop's Data page.
 */
import type { ComponentChildren } from 'preact'
import { useEffect, useState } from 'preact/hooks'

import type { DataLimits, DataRequest, DataServerTools, DataSources, DataTool, DesktopData, Gateway, GatewayData } from '@client/core/types'
import { describe } from '../api'
import { type Ask, askOf, claudeDoor, codexDoor, dataDoor, onTheWeb, PROGRAMS, type SharedSource, toolFor } from '../dataDoor'
import { ago, bytes, clock, copy } from '../format'
import { gateways } from '../gateway'
import { num, t, type TextKey, tn } from '../i18n'
import { Empty, sparkle, toast } from '../magic'
import { Pick } from '../pop'
import { setTitle, useConsole, useLoad } from '../state'
import { Btn, Field, Hero, Icon, Modal, Panel, Tag, type Tone } from '../ui'
import { differs, useUnsaved } from '../unsaved'
import { Loads } from './common'

const POLL_MS = 5_000

/** Evokai Desktop's page: the same, for the one gateway of this computer. */
export function DesktopDataPage() {
  setTitle(t('page.data'))
  const load = useLoad(async () => {
    const door = await dataDoor.desktop()
    return { door, g: await gateways.get(door.gateway) }
  }, [])
  return (
    <>
      <Hero title={t('page.data')} sub={t('dd.desktopSub')} />
      <Loads load={load} what={t('what.data')}>
        {({ g, door }) => <DataDoor g={g} reload={load.reload} own={door} />}
      </Loads>
    </>
  )
}

export function DataDoor({ g, reload, own }: { g: Gateway; reload: () => Promise<void>; own?: DesktopData }) {
  const load = useLoad(() => dataDoor.get(g.id), [g.id])
  const again = async () => {
    await Promise.all([load.reload(), reload()])
  }
  return (
    <Loads load={load} what={t('what.data')}>
      {(d) => (
        <div class="dd">
          {own ? null : <p class="hint ddlead">{t('dd.sub')}</p>}
          {d.on ? null : (
            <p class="callout warn" role="note">
              <span>{t('dd.off')}</span>
            </p>
          )}
          <Waiting g={g} own={!!own} onDone={load.reload} />
          <Shared g={g} d={d} own={!!own} reload={again} />
          {d.sources.length ? <ConnectApp d={d} own={own} /> : null}
          {own ? null : <Connections g={g} d={d} reload={load.reload} />}
          {d.sources.length || d.calls.length ? <Calls d={d} own={!!own} /> : null}
        </div>
      )}
    </Loads>
  )
}

// The calls that wait

const STATE_TONE: Record<DataRequest['state'], Tone> = { pending: 'warn', running: 'vi', done: 'ok', failed: 'bad', refused: '', expired: '' }

function Waiting({ g, own, onDone }: { g: Gateway; own: boolean; onDone: () => Promise<void> }) {
  const load = useLoad(() => dataDoor.requests(g.id), [g.id])
  // They come while the page is open: look again, quietly.
  useEffect(() => {
    let live = true
    const id = setInterval(() => {
      if (document.hidden) return
      void dataDoor.requests(g.id).then(
        (x) => live && load.set(x),
        () => undefined,
      )
    }, POLL_MS)
    return () => {
      live = false
      clearInterval(id)
    }
  }, [g.id])
  const items = load.data?.items ?? []
  const mine = items.filter((r) => r.may)
  const others = items.filter((r) => !r.may).slice(0, 8)
  if (!items.length) return null
  return (
    <Panel title={t('dd.waiting')} actions={mine.length ? <Tag tone="warn" dot>{tn('dd.nWaiting', mine.length)}</Tag> : null}>
      <p class="hint">{t(own ? 'dd.waitingSubOwn' : 'dd.waitingSub')}</p>
      {mine.map((r) => (
        <Request
          key={r.id}
          g={g}
          r={r}
          onDone={async () => {
            await Promise.all([load.reload(), onDone()])
          }}
        />
      ))}
      {others.length ? (
        <ul class="dktools">
          {others.map((r) => (
            <li key={r.id}>
              <div>
                <b>{t('dd.toolOn', { tool: r.tool, server: r.server })}</b>
                <span class="dkline">
                  {who(r)}, {ago(r.createdAt)}
                </span>
              </div>
              <Tag tone={STATE_TONE[r.state]}>{r.state === 'pending' ? t(`dd.waits.${r.confirm}`) : t(`dd.state.${r.state}`)}</Tag>
            </li>
          ))}
        </ul>
      ) : null}
    </Panel>
  )
}

const who = (r: DataRequest): string => (r.app ? t('dd.whoApp', { person: r.person, app: r.app }) : t('dd.whoKey', { person: r.person }))

function Request({ g, r, onDone }: { g: Gateway; r: DataRequest; onDone: () => Promise<void> }) {
  const [busy, setBusy] = useState<'yes' | 'no' | null>(null)
  const [error, setError] = useState<string | null>(null)
  const decide = async (yes: boolean) => {
    setBusy(yes ? 'yes' : 'no')
    setError(null)
    try {
      const { state } = await dataDoor.decide(g.id, r.id, yes)
      toast(t(`dd.state.${state as DataRequest['state']}`), t('dd.toolOn', { tool: r.tool, server: r.server }), null)
      await onDone()
    } catch (e) {
      setError(describe(e))
      setBusy(null)
    }
  }
  return (
    <section class="ddreq" aria-label={t('dd.toolOn', { tool: r.tool, server: r.server })}>
      <h4>{t('dd.toolOn', { tool: r.tool, server: r.server })}</h4>
      <p class="hint">
        {who(r)}. {t('dd.until', { time: clock(r.expiresAt) })}
      </p>
      {r.known ? null : (
        <p class="callout warn">
          <span>{r.host ? t('dd.selfNamed', { host: r.host }) : t('dd.selfNamedKey')}</span>
        </p>
      )}
      {r.about ? <p class="hint">{t('dd.about', { text: r.about })}</p> : null}
      {r.arguments?.length ? (
        <dl>
          {r.arguments.map((a) => (
            <div key={a.name}>
              <dt>{a.name}</dt>
              {a.size ? <dd class="ddsize">{t('dd.valueSize', { chars: num(a.size.chars), lines: num(a.size.lines) })}</dd> : null}
              <dd>
                {a.value.map((p) =>
                  'text' in p ? (
                    p.text
                  ) : (
                    <>
                      <mark>{t(p.of === 'lines' ? 'dd.emptyLines' : 'dd.spaces', { n: num(p.empty) })}</mark>
                      {p.of === 'lines' ? '\n' : null}
                    </>
                  ),
                )}
              </dd>
            </div>
          ))}
        </dl>
      ) : (
        <p class="hint">{t('dd.noValues')}</p>
      )}
      {error ? (
        <p class="callout bad" role="alert">
          <span>{error}</span>
        </p>
      ) : null}
      <div class="acts">
        <Btn kind="pri" fx="confirm" busy={busy === 'yes' ? t('dd.running') : false} disabled={!!busy} onClick={() => void decide(true)}>
          {t('dd.confirm')}
        </Btn>
        <Btn disabled={!!busy} onClick={() => void decide(false)}>
          {t('dd.refuse')}
        </Btn>
      </div>
    </section>
  )
}

// What is shared

type Source = GatewayData['sources'][number]
const keyOf = (s: { application: string; server?: string | null; knowledge?: string | null }): string => `${s.application}/${s.server ?? s.knowledge}`
const stored = (s: Source): SharedSource => (s.server ? { application: s.application, server: s.server, tools: s.tools } : { application: s.application, knowledge: s.knowledge ?? '' })
const LIMITS = ['calls_per_minute', 'pending', 'result_chars', 'timeout_seconds'] as const
const BOUNDS: Record<(typeof LIMITS)[number], [number, number]> = { calls_per_minute: [1, 1_000], pending: [1, 100], result_chars: [500, 200_000], timeout_seconds: [1, 300] }

function Shared({ g, d, own, reload }: { g: Gateway; d: GatewayData; own: boolean; reload: () => Promise<void> }) {
  const isOwner = g.role === 'owner'
  const [sources, setSources] = useState<Source[]>(d.sources)
  const [limits, setLimits] = useState<Record<string, string>>(() => texts(d.limits))
  const [adding, setAdding] = useState(false)
  const [open, setOpen] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    setSources(d.sources)
    setLimits(texts(d.limits))
    // Only what was saved: a call confirmed above must not undo choices not saved yet.
  }, [JSON.stringify([d.sources, d.limits])])
  const now = { sources: sources.map(stored), limits: numbers(limits) }
  const bad = LIMITS.filter((k) => !within(k, limits[k] ?? ''))
  const changed = isOwner && (differs(now.sources, d.sources.map(stored)) || differs(limits, texts(d.limits)))
  const set = (s: Source, tools: Record<string, DataTool>) => setSources(sources.map((x) => (keyOf(x) === keyOf(s) ? { ...x, tools } : x)))
  const save = async (e?: Event): Promise<boolean> => {
    if (bad.length) return false
    const btn = e?.currentTarget as Element | undefined
    setBusy(true)
    setError(null)
    try {
      await dataDoor.save(g.id, now)
      sparkle(btn)
      toast(t('dd.saved'), t('dd.savedSub'))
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
    label: t('dd.shared'),
    save: () => save(),
    discard: () => {
      setSources(d.sources)
      setLimits(texts(d.limits))
    },
  })
  return (
    <Panel
      title={t('dd.shared')}
      changed={changed}
      actions={
        isOwner ? (
          <span class="ddacts">
            <Btn sm onClick={() => setAdding(true)}>
              {t('dd.add')}
            </Btn>
            <Btn sm kind="pri" check busy={busy ? t('common.saving') : false} disabled={!changed || bad.length > 0} onClick={(e) => void save(e)}>
              {t('common.save')}
            </Btn>
          </span>
        ) : null
      }
    >
      <p class="hint">{t(own ? 'dd.sharedSubOwn' : 'dd.sharedSub')}</p>
      {error ? (
        <p class="callout bad" role="alert">
          <span>{error}</span>
        </p>
      ) : null}
      {sources.length ? (
        <ul class="ddsrc">
          {sources.map((s) => (
            <li key={keyOf(s)}>
              <SourceHead
                s={s}
                own={own}
                open={open === keyOf(s)}
                onOpen={s.server ? () => setOpen(open === keyOf(s) ? null : keyOf(s)) : undefined}
                onRemove={isOwner ? () => setSources(sources.filter((x) => x !== s)) : undefined}
              />
              {open === keyOf(s) && s.server ? <ToolChoices g={g} s={s} own={own} edit={isOwner && s.mine} onChange={(tools) => set(s, tools)} /> : null}
            </li>
          ))}
        </ul>
      ) : (
        <Empty k="ember">
          <b>{t('dd.nothing')}</b>
          <br />
          {t(isOwner ? 'dd.nothingOwner' : 'dd.nothingText')}
        </Empty>
      )}
      {sources.length ? (
        <>
          <h4 class="ddh">{t(own ? 'dd.limitsOwn' : 'dd.limits')}</h4>
          <div class="ddlimits">
            {LIMITS.map((k) => (
              <Field key={k} id={`dd-${k}`} label={t(`dd.l.${k}`)} error={bad.includes(k) ? t('dd.lBad', { min: BOUNDS[k][0], max: BOUNDS[k][1] }) : null}>
                <input id={`dd-${k}`} class="in" inputMode="numeric" value={limits[k]} disabled={!isOwner} onInput={(e) => setLimits({ ...limits, [k]: e.currentTarget.value.trim() })} />
              </Field>
            ))}
          </div>
        </>
      ) : null}
      {adding ? (
        <AddSource
          g={g}
          taken={new Set(sources.map(keyOf))}
          onClose={() => setAdding(false)}
          onPick={(s) => {
            setSources([...sources, s])
            setOpen(keyOf(s))
            setAdding(false)
          }}
        />
      ) : null}
    </Panel>
  )
}

const texts = (l: DataLimits): Record<string, string> => Object.fromEntries(LIMITS.map((k) => [k, String(l[k])]))
const numbers = (l: Record<string, string>): DataLimits => Object.fromEntries(LIMITS.map((k) => [k, Number(l[k])])) as unknown as DataLimits
const within = (k: (typeof LIMITS)[number], text: string): boolean => /^\d{1,7}$/.test(text) && Number(text) >= BOUNDS[k][0] && Number(text) <= BOUNDS[k][1]

function SourceHead({ s, own, open, onOpen, onRemove }: { s: Source; own: boolean; open: boolean; onOpen?: () => void; onRemove?: () => void }) {
  const n = Object.keys(s.tools).length
  return (
    <div class="ddhead">
      <div>
        <b>{s.name || t('dd.gone')}</b>
        <span class="dkline">
          {s.knowledge ? t('dd.kbOf', { app: s.applicationName }) : `${t('dd.serverOf', { app: s.applicationName })}, ${tn('dd.nTools', n)}`}
          {s.by && !own ? `. ${t('dd.by', { name: s.by })}` : ''}
        </span>
        {s.problem ? <span class="dkline warn">{t(`dd.p.${s.problem}`)}</span> : null}
      </div>
      <span class="ddacts">
        {onOpen ? (
          <button type="button" class="btn sm" aria-expanded={open} onClick={onOpen}>
            {t('dd.tools')}
            <Icon name="down" />
          </button>
        ) : null}
        {onRemove ? (
          <Btn sm kind="ghost" label={t('dd.stopOf', { name: s.name })} onClick={onRemove}>
            {t('dd.stop')}
          </Btn>
        ) : null}
      </span>
    </div>
  )
}

function ToolChoices({ g, s, own, edit, onChange }: { g: Gateway; s: Source; own: boolean; edit: boolean; onChange: (tools: Record<string, DataTool>) => void }) {
  if (!edit) return <ToolList s={s} own={own} />
  return <EditTools g={g} s={s} own={own} onChange={onChange} />
}

/** What is chosen, for who cannot change it. */
function ToolList({ s, own }: { s: Source; own: boolean }) {
  return (
    <>
      {s.mine ? null : <p class="hint">{t('dd.notYours')}</p>}
      <ul class="dktools ddtools">
        {Object.entries(s.tools).map(([name, x]) => (
          <li key={name}>
            <div>
              <b>{name}</b>
            </div>
            <span>{askLabel(askOf(x, x.changes), own)}</span>
          </li>
        ))}
      </ul>
    </>
  )
}

const askLabel = (a: Ask, own: boolean): string => t(a === 'person' && own ? 'dd.ask.you' : `dd.ask.${a}`)

function EditTools({ g, s, own, onChange }: { g: Gateway; s: Source; own: boolean; onChange: (tools: Record<string, DataTool>) => void }) {
  const load = useLoad(() => dataDoor.tools(g.id, s.application, s.server ?? ''), [g.id, s.application, s.server])
  return (
    <Loads load={load} what={t('what.dataTools')} panel={false}>
      {(live) => <Choices s={s} own={own} live={live} onChange={onChange} />}
    </Loads>
  )
}

function Choices({ s, own, live, onChange }: { s: Source; own: boolean; live: DataServerTools; onChange: (tools: Record<string, DataTool>) => void }) {
  const there = new Set(live.items.map((x) => x.name))
  const gone = Object.keys(s.tools).filter((x) => !there.has(x))
  const choose = (name: string, ask: Ask, mutating: boolean) => {
    const tools = { ...s.tools }
    const tool = toolFor(ask, mutating)
    if (tool) tools[name] = tool
    else delete tools[name]
    onChange(tools)
  }
  if (!live.answered)
    return (
      <p class="callout warn">
        <span>{t('dd.silent')}</span>
      </p>
    )
  const asks: Ask[] = own ? ['off', 'now', 'person'] : ['off', 'now', 'person', 'manager']
  const loose = live.items.filter((x) => x.mutating && s.tools[x.name]?.confirm === 'none')
  return (
    <>
      <p class="hint">{t('dd.toolsSub')}</p>
      <ul class="dktools ddtools">
        {live.items.map((x) => {
          const now = askOf(s.tools[x.name], x.mutating)
          return (
            <li key={x.name} class={now === 'off' ? 'off' : ''}>
              <div>
                <b>{x.name}</b>
                {x.description ? <span class="dkline">{x.description}</span> : null}
                <span class="dkline">{t(!x.mutating ? 'dd.says.reads' : x.readOnly === false || x.destructive ? 'dd.says.changes' : 'dd.says.nothing')}</span>
              </div>
              <Pick
                label={t('dd.askOf', { name: x.name })}
                value={now}
                options={asks.map((a) => ({ value: a, label: askLabel(a, own), note: a === 'now' && x.mutating ? t('dd.ask.nowWarn') : undefined }))}
                onChange={(a) => choose(x.name, a, x.mutating)}
              />
            </li>
          )
        })}
        {gone.map((name) => (
          <li key={name} class="off">
            <div>
              <b>{name}</b>
              <span class="dkline warn">{t('dd.toolGone')}</span>
            </div>
            <Btn sm kind="ghost" onClick={() => choose(name, 'off', true)}>
              {t('dd.stop')}
            </Btn>
          </li>
        ))}
      </ul>
      {loose.length ? (
        <p class="callout warn" role="note">
          <span>{t('dd.loose', { names: loose.map((x) => x.name).join(', ') })}</span>
        </p>
      ) : null}
    </>
  )
}

function AddSource({ g, taken, onPick, onClose }: { g: Gateway; taken: Set<string>; onPick: (s: Source) => void; onClose: () => void }) {
  const load = useLoad(() => dataDoor.sources(g.id), [g.id])
  return (
    <Modal label={t('dd.add')} onClose={onClose} cls="dlg gwrdlg">
      <h2>{t('dd.add')}</h2>
      <p>{t('dd.addSub')}</p>
      <Loads load={load} what={t('what.dataSources')} panel={false}>
        {(all) => <SourceOptions all={all} taken={taken} onPick={onPick} />}
      </Loads>
      <div class="acts">
        <Btn onClick={onClose}>{t('common.cancel')}</Btn>
      </div>
    </Modal>
  )
}

function SourceOptions({ all, taken, onPick }: { all: DataSources; taken: Set<string>; onPick: (s: Source) => void }) {
  const desktop = useConsole().me.desktop
  if (!all.applications)
    return (
      <p class="callout">
        <span>{t(desktop ? 'dd.noAgents' : 'dd.noModule')}</span>
        <span class="x">
          <a class="btn sm" href={desktop ? '#/apps' : '#/modules'}>
            {t(desktop ? 'page.myAgents' : 'page.modules')}
          </a>
        </span>
      </p>
    )
  const some = all.items.filter((a) => a.servers.length || a.knowledge.length)
  if (!some.length) return <p>{t('dd.noSources')}</p>
  return (
    <>
      {some.map((a) => {
        const base = { application: a.application, applicationName: a.name, tools: {}, by: '', mine: true, problem: null }
        return (
          <section key={a.application}>
            <h4 class="ddh">{a.name}</h4>
            <ul class="dktools">
              {a.servers.map((x) => {
                const s: Source = { ...base, server: x.id, knowledge: null, name: x.name }
                return <Option key={x.id} title={x.name} sub={x.never ? t(`dd.never.${x.never}`) : x.description || t('dd.server')} off={!!x.never} taken={taken.has(keyOf(s))} onPick={() => onPick(s)} />
              })}
              {a.knowledge.map((x) => {
                const s: Source = { ...base, server: null, knowledge: x.id, name: x.title }
                return <Option key={x.id} title={x.title} sub={t('dd.kb')} off={false} taken={taken.has(keyOf(s))} onPick={() => onPick(s)} />
              })}
            </ul>
          </section>
        )
      })}
    </>
  )
}

function Option({ title, sub, off, taken, onPick }: { title: string; sub: string; off: boolean; taken: boolean; onPick: () => void }) {
  return (
    <li class={off ? 'off' : ''}>
      <div>
        <b>{title}</b>
        <span class="dkline">{sub}</span>
      </div>
      {off ? null : taken ? (
        <Tag>{t('dd.already')}</Tag>
      ) : (
        <Btn sm label={t('dd.chooseOf', { name: title })} onClick={onPick}>
          {t('dd.choose')}
        </Btn>
      )}
    </li>
  )
}

// How to connect

function Copyable({ title, hint, text, secret }: { title: string; hint: ComponentChildren; text: string; secret?: string }) {
  return (
    <div class="ddsnip">
      <h4>{title}</h4>
      <p class="hint">{hint}</p>
      <div class="gwrcode">
        <code>{secret ? text.replaceAll(secret, `${secret.slice(0, 11)}...`) : text}</code>
        <Btn sm check label={t('dd.copyOf', { name: title })} onClick={async () => toast((await copy(text)) ? t('gw.copied') : t('common.copyByHand'), title, null)}>
          {t('common.copy')}
        </Btn>
      </div>
    </div>
  )
}

function ConnectApp({ d, own }: { d: GatewayData; own?: DesktopData }) {
  const at = d.address
  const web = !own && onTheWeb(at)
  return (
    <Panel title={t('dd.connect')}>
      <p class="hint">{t(own ? 'dd.connectSubOwn' : 'dd.connectSub')}</p>
      <Copyable title={t('dd.address')} hint={t('dd.addressHint')} text={at} />
      <Copyable
        title={PROGRAMS.claude}
        hint={t(own ? 'dd.claudeOwn' : d.signIn === 'sso' ? 'dd.claudeSso' : 'dd.claudeKey')}
        text={claudeDoor(at, own ? own.key : d.signIn === 'sso' ? null : undefined)}
        secret={own?.key}
      />
      <Copyable title={PROGRAMS.codex} hint={t(own ? 'dd.codexOwn' : 'dd.codexKey')} text={codexDoor(at, own?.key)} secret={own?.key} />
      <div class="ddsnip">
        <h4>{t('dd.web')}</h4>
        {own ? (
          <p class="hint">{t('dd.webOwn')}</p>
        ) : (
          <>
            {web ? null : (
              <p class="callout warn">
                <span>{t('dd.webNot')}</span>
              </p>
            )}
            <ol>
              {([1, 2, 3, 4] as const).map((n) => (
                <li key={n}>{t(`dd.web.${n}`)}</li>
              ))}
            </ol>
          </>
        )}
      </div>
      <p class="callout" role="note">
        <span>{t(own ? 'dd.limitOwn' : d.signIn === 'sso' ? 'dd.limitSso' : 'dd.limitKey')}</span>
      </p>
    </Panel>
  )
}

// Who connected what

function Connections({ g, d, reload }: { g: Gateway; d: GatewayData; reload: () => Promise<void> }) {
  const [arming, setArming] = useState<string | null>(null)
  const canEdit = g.role === 'owner' || g.role === 'operator'
  const remove = async (id: string, name: string) => {
    if (arming !== id) {
      setArming(id)
      setTimeout(() => setArming((x) => (x === id ? null : x)), 3000)
      return
    }
    setArming(null)
    try {
      await dataDoor.disconnect(g.id, id)
      toast(t('dd.removed'), name, null)
      await reload()
    } catch (e) {
      toast(t('dd.notRemoved'), describe(e), null)
    }
  }
  return (
    <Panel title={t('dd.apps')}>
      <p class="hint">{t('dd.appsSub')}</p>
      {d.connections.length ? (
        <ul class="dktools">
          {d.connections.map((c) => (
            <li key={c.id}>
              <div>
                <b>{c.app}</b>
                <span class="dkline">
                  {c.person}, {c.host}, {c.usedAt ? t('dd.used', { when: ago(c.usedAt) }) : t('dd.connected', { when: ago(c.createdAt) })}
                </span>
                {c.known ? null : <span class="dkline warn">{t('dd.unknownApp')}</span>}
              </div>
              {canEdit ? (
                <Btn sm kind={arming === c.id ? 'danger' : 'ghost'} label={t('dd.removeOf', { person: c.person, app: c.app })} onClick={() => void remove(c.id, c.app)}>
                  {t(arming === c.id ? 'dd.removeSure' : 'dd.remove')}
                </Btn>
              ) : null}
            </li>
          ))}
        </ul>
      ) : (
        <p class="hint">{t('dd.noApps')}</p>
      )}
    </Panel>
  )
}

const OUTCOMES = new Set(['forwarded', 'blocked', 'failed', 'upstream_error'])

function Calls({ d, own }: { d: GatewayData; own: boolean }) {
  return (
    <Panel title={t('dd.calls')}>
      <p class="hint">{t('dd.callsSub')}</p>
      {d.calls.length ? (
        <div class="wx">
          <table class="tbl">
            <thead>
              <tr>
                <th>{t('dd.c.when')}</th>
                {own ? null : <th>{t('dd.c.person')}</th>}
                <th>{t('dd.c.app')}</th>
                <th>{t('dd.c.tool')}</th>
                <th>{t('dd.c.outcome')}</th>
                <th class="r">{t('dd.c.back')}</th>
              </tr>
            </thead>
            <tbody>
              {d.calls.map((c, i) => (
                <tr key={i}>
                  <td class="s">{ago(c.at)}</td>
                  {own ? null : <td>{c.person}</td>}
                  <td>{c.app || t('dd.otherApp')}</td>
                  <td>
                    <code>{c.tool || '-'}</code>
                  </td>
                  <td>
                    <Tag tone={c.outcome === 'forwarded' ? 'ok' : c.outcome === 'blocked' ? 'warn' : 'bad'}>{OUTCOMES.has(c.outcome) ? t(`dd.o.${c.outcome}` as TextKey) : c.outcome}</Tag>
                  </td>
                  <td class="num">
                    {c.responseBytes ? bytes(c.responseBytes) : '-'}
                    {c.durationMs ? `, ${num(c.durationMs)} ms` : ''}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p class="hint">{t('dd.noCalls')}</p>
      )}
    </Panel>
  )
}
