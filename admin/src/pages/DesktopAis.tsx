/**
 * The first panel of Evokai Desktop's Protection page: each AI of this computer on one row, whatever the ways to use
 * it, what sends one of them past Evokai with the button that puts it right, and all the other AIs in one row.
 */
import { useMemo, useRef, useState } from 'preact/hooks'

import type { AiBlocks, AiCatalogue, AiKind, AiRegion, AiService, DesktopChoice, DesktopDoors, DesktopFix, DesktopFixed, DesktopProtection } from '@client/core/types'
import { flip, found, type InUse, isBlocked, newestOnly, NOTHING, openWhy, readIn } from '../aiServices'
import { consoleJson, describe } from '../api'
import { choiceOf, chooses, families, type Family, goesPast, group, type Mode, modeOf, type Place, standing, told } from '../desktopAis'
import { clock, copy } from '../format'
import { DOORS, PROVIDERS } from '../gateway'
import { has, intlTag, num, t, type TextKey, tn } from '../i18n'
import { toast } from '../magic'
import { useLoad } from '../state'
import { Btn, Icon, Modal, Panel, Seg, Switch, Tag, type Tone } from '../ui'
import { Loads } from './common'
import { deciding } from './DesktopCompany'

const PATH = '/v1/desktop'
const CHOICES: readonly DesktopChoice[] = ['protect', 'pass', 'block']
const NO_PASS: readonly DesktopChoice[] = ['protect', 'block']
const ABOUT = ['dk.od.how1', 'dk.od.how2', 'dk.od.how3', 'dk.od.how4', 'dk.od.how5'] as const satisfies readonly TextKey[]
const MODES: readonly Mode[] = ['open', 'some', 'all']
const listed = (names: string[]): string => new Intl.ListFormat(intlTag(), { type: 'conjunction' }).format(names)

type Put = (path: string, body: unknown, what: string) => Promise<void>
interface Props {
  v: DesktopProtection
  /** Whether something is hidden in what a tool sends. */
  hiding: (id: string) => boolean
  mayPause: boolean
  busy: string | null
  put: Put
  set: (v: DesktopProtection) => void
}

export function YourAis({ v, hiding, mayPause, busy, put, set }: Props) {
  const [byHand, setByHand] = useState(false)
  const [wrong, setWrong] = useState<{ place: Place; fix: DesktopFix } | null>(null)
  const [fixed, setFixed] = useState<Record<string, string>>({})
  const company = deciding(v.company)
  const all = families(v)
  const away = v.tools.filter((x) => x.state === 'absent').map((x) => x.name)
  const count = { protect: 0, pass: 0, block: 0, fix: 0 }
  for (const f of all) count[standing(f)] += 1
  const said = (['protect', 'pass', 'block', 'fix'] as const).filter((k) => count[k]).map((k) => tn(`dk.sum.${k}`, count[k]))
  const open = all.flatMap((f) => f.places).filter((p) => chooses(p) && p.tool.choice === 'pass')
  const choose = (places: Place[], choice: DesktopChoice, what: string) => {
    const tools = Object.fromEntries(places.filter(chooses).map((p) => [p.id, choice]))
    if (Object.keys(tools).length) void put('/tools', { tools }, what)
  }
  return (
    <Panel
      cls="dkais"
      title={t('dk.tools')}
      actions={
        <>
          <span class="s">{v.paused ? t('dk.st.paused') : said.join(', ')}</span>
          {open.length && !v.paused ? (
            <Btn sm disabled={busy !== null} onClick={() => choose(open, 'protect', 'all')}>
              {t('dk.protectAll')}
            </Btn>
          ) : null}
        </>
      }
    >
      <ul class="dkrows">
        {all.map((f) => (
          <Row
            key={f.id}
            f={f}
            v={v}
            company={company ? { name: company.name, refuses: company.refuses } : null}
            hiding={hiding}
            choices={mayPause ? CHOICES : NO_PASS}
            busy={busy === f.id || busy === 'all'}
            fixed={fixed}
            onChoice={(places, choice) => choose(places, choice, f.id)}
            onFix={(place, fix) => setWrong({ place, fix })}
            set={set}
          />
        ))}
      </ul>
      <Chats v={v} by={company && company.chats !== 'choice' ? company.name : null} busy={busy === 'chats'} put={put} />
      <Others v={v} by={company?.name ?? null} put={put} />
      <p class="hint">
        {t('dk.toolsHint')} {away.length ? t('dk.st.absent', { names: listed(away) }) : null}
      </p>
      <button type="button" class="btn sm ghost dkmore" onClick={() => setByHand(true)}>
        {t('dk.other')}
      </button>
      {byHand ? <OtherTools onClose={() => setByHand(false)} /> : null}
      {wrong ? (
        <Fixing
          {...wrong}
          onClose={() => setWrong(null)}
          onDone={(x) => {
            setFixed({ ...fixed, [wrong.place.id]: [fixed[wrong.place.id], x.copy].filter(Boolean).join(', ') })
            setWrong(null)
            set(x.protection)
          }}
        />
      ) : null}
    </Panel>
  )
}

interface RowProps {
  f: Family
  v: DesktopProtection
  company: { name: string; refuses?: Record<string, 'tool' | 'provider'> } | null
  hiding: (id: string) => boolean
  choices: readonly DesktopChoice[]
  busy: boolean
  fixed: Record<string, string>
  onChoice: (places: Place[], c: DesktopChoice) => void
  onFix: (p: Place, fix: DesktopFix) => void
  set: (v: DesktopProtection) => void
}

/** Why it was not possible, in the person's language when Evokai knows the reason. */
const why = (e: unknown): string => {
  const code = (e as { code?: string }).code ?? ''
  return has(`dk.fix.e.${code}`) ? t(`dk.fix.e.${code}` as TextKey) : describe(e)
}

const LABELS = () => ({ protect: t('dk.choice.protect'), pass: t('dk.choice.pass'), block: t('dk.choice.block') })
const placeName = (p: Place): string => (has(`dk.place.${p.id}`) ? t(`dk.place.${p.id}` as TextKey) : p.tool.name)

/** What a place says of itself: in a word on the row, and in full when the row is opened. */
function says(p: Place, { v, company, hiding }: Pick<RowProps, 'v' | 'company' | 'hiding'>): { tone: Tone; past: boolean; text: string } {
  const name = p.tool.name
  const refused = p.chat ? (p.tool.refused ? 'tool' : undefined) : company?.refuses?.[p.id]
  const past = goesPast(p) && !v.paused
  if (company && refused) return { tone: 'warn', past: false, text: t(`dk.co.no.${refused}`, { company: company.name }) }
  if (p.chat) {
    const b = p.tool.bypass
    if (b && b.why === 'setting' && !b.proxy && p.tool.choice !== 'pass' && !v.paused) return { tone: 'warn', past, text: t('dk.fix.straight', { name }) }
    if (b && p.tool.choice !== 'pass' && !v.paused) return { tone: b.why === 'company' ? '' : 'warn', past, text: t(`dk.chats.by.${b.why}`, { ...b, name }) }
    if (v.paused) return { tone: '', past: false, text: t('dk.st.paused') }
    return { tone: p.tool.choice === 'protect' ? 'ok' : '', past: false, text: t(`dk.chats.st.${p.tool.choice}`) }
  }
  const x = p.tool
  if (x.problem) return { tone: 'bad', past, text: t('dk.st.problem', { why: x.problem }) }
  if (x.fix) return { tone: 'warn', past, text: t('dk.fix.where', { key: x.fix.key, where: x.fix.where, proxy: x.fix.proxy }) }
  if (x.state === 'other' || x.state === 'unreadable') return { tone: 'warn', past, text: t(`dk.st.${x.state}`, { file: x.file }) }
  if (x.state === 'login' || x.state === 'nokey') return { tone: x.state === 'login' ? 'warn' : '', past, text: t(`dk.st.${x.state}.${x.id}` as TextKey) }
  if (v.paused) return { tone: '', past: false, text: t('dk.st.paused') }
  if (x.choice !== 'protect') return { tone: '', past: false, text: t(`dk.st.${x.choice}`) }
  if (!hiding(x.id)) return { tone: 'warn', past: false, text: t('dk.st.bare') }
  return { tone: 'ok', past: false, text: company ? t('dk.co.st', { company: company.name }) : t('dk.st.protect') }
}

function Row(p: RowProps) {
  const { f, v, choices, busy, fixed } = p
  const [open, setOpen] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [closing, setClosing] = useState(false)
  const choice = choiceOf(f)
  const reopen = async () => {
    setClosing(true)
    setError(null)
    try {
      p.set(await consoleJson<DesktopProtection>('POST', `${PATH}/tools/claude/reopen`, {}))
    } catch (e) {
      setError(why(e))
    } finally {
      setClosing(false)
    }
  }
  return (
    <li>
      <span class="dklogo" aria-hidden="true">
        {f.name[0]}
      </span>
      <div>
        <button type="button" class="dkname" aria-expanded={open} onClick={() => setOpen(!open)}>
          {f.name}
          <Icon name="down" />
        </button>
        <div class="dkplaces">
          {f.places.map((x) => {
            const said = says(x, p)
            const dot = v.paused || (x.tool.choice === 'pass' && !said.past) ? 'o' : said.tone === 'ok' ? 'ok' : x.tool.choice === 'block' && !said.past ? 'x' : said.tone || 'o'
            return (
              <span key={x.id}>
                <i class={dot} />
                {said.past ? t('dk.place.past', { name: placeName(x) }) : placeName(x)}
              </span>
            )
          })}
        </div>
      </div>
      {f.places.some(chooses) ? (
        <Seg options={choices} value={(choice ?? '') as DesktopChoice} disabled={busy} soft={v.paused} label={t('dk.choice', { name: f.name })} labels={LABELS()} onChange={(c) => p.onChoice(f.places, c)} />
      ) : (
        <span />
      )}
      {f.places.map((x) => {
        const fix = x.tool.choice === 'pass' || v.paused ? null : x.tool.fix
        const chat = x.chat && x.tool.choice === 'protect' && !v.paused ? x.tool : null
        return (
          <>
            {fixed[x.id] ? (
              <p key={`${x.id}:done`} class="dkfix done" role="status">
                <span>{t(fix ? 'dk.fix.more' : 'dk.fix.done', { copy: fixed[x.id]! })}</span>
              </p>
            ) : null}
            {fix ? (
              <div key={`${x.id}:fix`} class="dkfix">
                <span>{fix.proxy ? t('dk.fix.line', { name: placeName(x), proxy: fix.proxy }) : t('dk.fix.straight', { name: placeName(x) })}</span>
                <Btn sm label={t('dk.fix.of', { name: x.tool.name })} onClick={() => p.onFix(x, fix)}>
                  {t('dk.fix')}
                </Btn>
              </div>
            ) : chat?.reopen ? (
              <div key={`${x.id}:reopen`} class="dkfix">
                <span>{error ?? t('dk.fix.reopenLine', { name: x.tool.name })}</span>
                <Btn sm busy={closing ? t('dk.fix.reopening') : false} onClick={() => void reopen()}>
                  {t('dk.fix.reopen')}
                </Btn>
              </div>
            ) : chat?.reload ? (
              <div key={`${x.id}:reload`} class="dkfix">
                <span>{t('dk.chats.reload', { name: x.tool.name })}</span>
              </div>
            ) : null}
          </>
        )
      })}
      {open ? (
        <ul class="dktools dkdeep">
          {f.places.map((x) => {
            const said = says(x, p)
            const notes = !x.chat && x.tool.choice === 'protect' && chooses(x) && !v.paused ? (x.tool.notes ?? []).filter((n) => has(`dk.note.${n}`)) : []
            return (
              <li key={x.id}>
                <div>
                  <b>{placeName(x)}</b>
                  <span class={`dkline ${said.tone}`}>{said.text}</span>
                  {notes.map((n) => (
                    <span key={n} class="dkline">
                      {t(`dk.note.${n}` as TextKey)}
                    </span>
                  ))}
                </div>
                {f.places.length > 1 && chooses(x) ? (
                  <Seg options={choices} value={x.tool.choice} disabled={busy} soft={v.paused} label={t('dk.choice', { name: x.tool.name })} labels={LABELS()} onChange={(c) => p.onChoice([x], c)} />
                ) : null}
              </li>
            )
          })}
        </ul>
      ) : null}
    </li>
  )
}

/** What Evokai is about to take out of an app's settings: nothing is done before the person agrees. */
function Fixing({ place, fix, onClose, onDone }: { place: Place; fix: DesktopFix; onClose: () => void; onDone: (x: DesktopFixed) => void }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const name = place.tool.name
  const go = async () => {
    setBusy(true)
    setError(null)
    try {
      onDone(await consoleJson<DesktopFixed>('POST', `${PATH}/tools/${place.id}/fix`, {}))
    } catch (e) {
      setError(why(e))
      setBusy(false)
    }
  }
  return (
    <Modal label={t('dk.fix.title', { name })} onClose={busy ? () => undefined : onClose} cls="dlg">
      <h2>{t('dk.fix.title', { name })}</h2>
      <p>{t('dk.fix.sub')}</p>
      <dl class="dkwrong">
        <dt>{t('dk.fix.file')}</dt>
        <dd>
          <code>{fix.where}</code>
        </dd>
        <dt>{t('dk.fix.key')}</dt>
        <dd>
          <code>{fix.key}</code>
        </dd>
        <dt>{t('dk.fix.to')}</dt>
        <dd>
          {fix.proxy ? <code>{fix.proxy}</code> : t('dk.fix.provider')}
        </dd>
      </dl>
      <p>{t('dk.fix.how')}</p>
      {fix.admin ? <p class="hint">{t('dk.fix.admin')}</p> : null}
      {error ? (
        <p class="callout bad" role="alert">
          <span>{error}</span>
        </p>
      ) : null}
      <div class="acts">
        <Btn disabled={busy} onClick={onClose}>
          {t('common.cancel')}
        </Btn>
        <Btn kind="pri" busy={busy ? t(fix.admin ? 'dk.fix.asking' : 'common.saving') : false} onClick={() => void go()}>
          {t('dk.fix')}
        </Btn>
      </div>
    </Modal>
  )
}

/** Whether the chats and the editors are read: they need a certificate and the computer's network settings. */
function Chats({ v, by, busy, put }: { v: DesktopProtection; by: string | null; busy: boolean; put: Put }) {
  const [asking, setAsking] = useState(false)
  const { chats } = v
  const turn = (on: boolean) => void put('/chats', { on }, 'chats')
  const copilot = chats.tools.find((x) => x.id === 'm365_copilot')
  return (
    <div class="dkfoot">
      <div class="dkswitch">
        <Switch on={chats.on} disabled={busy || !!by} aria={t('dk.chats.switch')} onChange={(on) => (on ? setAsking(true) : turn(false))} />
        <div>
          <b>{t('dk.chats.switch')}</b>
          <p class="hint">{by ? t('dk.co.chats', { company: by }) : t('dk.chats.hint')}</p>
          {chats.on ? (
            <details class="devnote">
              <summary>{t('dk.chats.what')}</summary>
              <div>{t('dk.chats.limits')}</div>
            </details>
          ) : null}
        </div>
      </div>
      {chats.on ? (
        <div class="dkswitch">
          <Switch on={chats.keeps} disabled={busy} aria={t('dk.chats.keep')} onChange={(on) => void put('/chats/values', { on }, 'chats')} />
          <div>
            <b>{t('dk.chats.keep')}</b>
            <p class="hint">{t(chats.keeps ? 'dk.chats.keepOn' : 'dk.chats.keepOff')}</p>
          </div>
        </div>
      ) : null}
      {chats.on && copilot && copilot.choice !== 'pass' && !copilot.refused ? <OneDrive o={chats.onedrive} paused={v.paused} busy={busy} put={put} /> : null}
      {busy ? (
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
    </div>
  )
}

/** The files given to Microsoft 365 Copilot: a choice apart, because it opens the connections to the person's OneDrive. */
function OneDrive({ o, paused, busy, put }: { o: DesktopProtection['chats']['onedrive']; paused: boolean; busy: boolean; put: Put }) {
  const [asking, setAsking] = useState(false)
  const turn = (on: boolean) => void put('/chats/onedrive', { on }, 'chats')
  return (
    <>
      <div class="dkswitch">
        <Switch on={o.on} disabled={busy || (paused && !o.on)} aria={t('dk.od.switch')} onChange={(on) => (on ? setAsking(true) : turn(false))} />
        <div>
          <b>{t('dk.od.switch')}</b>
          <p class="hint">{t(o.on && (o.running || paused) ? 'dk.od.on' : o.on ? 'dk.od.not' : 'dk.od.off')}</p>
          <details class="dkhow">
            <summary>{t('dk.od.how')}</summary>
            <ul>
              {ABOUT.map((k) => (
                <li key={k}>{t(k)}</li>
              ))}
            </ul>
          </details>
          {o.problem ? (
            <p class="callout warn" role="alert">
              <span>
                {t(o.on ? 'dk.od.broken' : 'dk.od.problem')}
                {o.detail ? <code class="dkwhy">{o.detail}</code> : null}
              </span>
            </p>
          ) : o.running && o.refusedAt ? (
            <p class="callout warn" role="status">
              <span>{t('dk.od.refused', { time: clock(o.refusedAt * 1000) })}</span>
            </p>
          ) : null}
        </div>
      </div>
      {asking ? (
        <Modal label={t('dk.od.ask')} onClose={() => setAsking(false)} cls="dlg">
          <h2>{t('dk.od.ask')}</h2>
          <p>{t('dk.od.ask1')}</p>
          <p>{t('dk.od.ask2')}</p>
          <p>{t('dk.od.ask3')}</p>
          <p class="hint">{t('dk.od.ask4')}</p>
          <div class="acts">
            <Btn onClick={() => setAsking(false)}>{t('common.cancel')}</Btn>
            <Btn
              kind="pri"
              onClick={() => {
                setAsking(false)
                turn(true)
              }}
            >
              {t('dk.od.go')}
            </Btn>
          </div>
        </Modal>
      ) : null}
    </>
  )
}

/** All the other AIs in one row: open, blocked, or some of them, chosen in a list that is searched. */
function Others({ v, by, put }: { v: DesktopProtection; by: string | null; put: Put }) {
  const a = v.ais
  const load = useLoad(() => consoleJson<AiCatalogue>('GET', '/v1/admin/ai-services'), [])
  const [searching, setSearching] = useState(false)
  // What was just chosen shows at once, and nothing is disabled while it is saved: the keyboard stays where it is.
  const [chosen, setChosen] = useState<AiBlocks | null>(null)
  const send = useRef(put)
  send.current = put
  const [save] = useState(() => newestOnly<AiBlocks>((c) => send.current('/ais', c, 'ais'), () => setChosen(null)))
  const choice = chosen ?? a.choice
  // The choice made one by one is not lost when all are opened, or blocked, for a while.
  const picked = useRef<AiBlocks>(modeOf(a.choice) === 'some' ? a.choice : NOTHING)
  if (modeOf(choice) === 'some') picked.current = choice
  const use: InUse = { read: a.read, spare: PROVIDERS }
  const above = by && a.company ? { name: by, choice: a.company, use: { read: [], spare: a.allowed } } : null
  const items = (load.data?.items ?? []).filter((s) => readIn(s, use).length < s.domains.length)
  const mode = above?.choice.all ? 'all' : modeOf(choice)
  const change = (c: AiBlocks) => {
    setChosen(c)
    void save(c)
  }
  const { n, groups, but } = told(choice, items, use)
  const names = groups.map((g) => (has(`ai.region.${g}`) ? t(`ai.region.${g}` as TextKey) : t(`ai.kind.${g}` as TextKey)))
  const except = but.length ? t('dk.ais.but', { names: listed(but.length > 3 ? [...but.slice(0, 3), t('dk.ais.more', { n: num(but.length - 3) })] : but) }) : ''
  const line = mode === 'open' ? t('dk.ais.open') : mode === 'all' ? t('dk.ais.all') : `${tn('dk.ais.n', n)}${names.length ? `: ${listed(names)}` : ''}`
  return (
    <div class="dkfoot">
      <div class="dkothers">
        <div>
          <b>{t('dk.ais')}</b>
          <p class="hint">
            {line}
            {except}
          </p>
        </div>
        <Seg
          options={MODES}
          value={mode}
          disabled={!!above?.choice.all}
          label={t('dk.ais')}
          labels={{ open: t('dk.ais.m.open'), some: t('dk.ais.m.some'), all: t('dk.ais.m.all') }}
          onChange={(m) => {
            if (m === 'some') {
              if (mode !== 'some') change(picked.current)
              setSearching(true)
            } else change(m === 'all' ? { ...choice, all: true } : NOTHING)
          }}
        />
        <Btn sm disabled={!load.data} onClick={() => setSearching(true)}>
          {t('dk.ais.search', { n: num(items.length) })}
        </Btn>
      </div>
      {by && a.company ? <p class="hint">{t('dk.ais.company', { company: by })}</p> : null}
      {a.problem ? (
        <p class="callout warn" role="alert">
          <span>
            {t(`dk.ais.p.${a.problem}`)}
            {a.problem === 'refused' && a.detail ? <code class="dkwhy">{a.detail}</code> : null}
          </span>
        </p>
      ) : null}
      {searching && load.data ? <Search c={load.data} items={items} choice={choice} use={use} above={above} attempts={a.attempts} onChange={change} onClose={() => setSearching(false)} /> : null}
    </div>
  )
}

interface SearchProps {
  c: AiCatalogue
  items: AiService[]
  choice: AiBlocks
  use: InUse
  above: { name: string; choice: AiBlocks; use: InUse } | null
  attempts?: Record<string, number>
  onChange: (c: AiBlocks) => void
  onClose: () => void
}

function Search({ c, items, choice, use, above, attempts, onChange, onClose }: SearchProps) {
  const [query, setQuery] = useState('')
  const [region, setRegion] = useState<AiRegion | ''>('')
  const [kind, setKind] = useState<AiKind | ''>('')
  const country = useMemo(() => {
    const names = new Intl.DisplayNames([intlTag()], { type: 'region' })
    return (s: AiService) => names.of(s.country) ?? s.country
  }, [])
  const kindName = (k: string): string => t(`ai.kind.${k}` as TextKey)
  const sorted = useMemo(() => [...items].sort((a, b) => a.name.localeCompare(b.name)), [items.length])
  const shown = found(sorted, query, (s) => `${country(s)} ${s.kinds.map(kindName).join(' ')}`).filter((s) => (!region || s.region === region) && (!kind || s.kinds.includes(kind)))
  const byAbove = (s: AiService): boolean => !!above && isBlocked(above.choice, s, above.use)
  const closed = (s: AiService): boolean => byAbove(s) || isBlocked(choice, s, use)
  const mine = shown.filter((s) => !byAbove(s))
  // A whole group holds for the services added to it later; a search, only for what it found.
  const whole = query || (region && kind) ? null : region ? (['regions', region] as const) : kind ? (['kinds', kind] as const) : ('all' as const)
  const on = whole === 'all' ? choice.all : whole ? choice.all || (choice[whole[0]] as string[]).includes(whole[1]) : mine.length > 0 && mine.every(closed)
  const act = () => {
    if (whole === 'all') return onChange(on ? NOTHING : { ...choice, all: true })
    if (whole && !choice.all) return onChange(group(choice, c.items, whole[0], whole[1], !on))
    onChange(mine.reduce((x, s) => (isBlocked(x, s, use) === on ? flip(x, s, !on, use) : x), choice))
  }
  const what = whole === 'all' ? t('dk.ais.every') : whole ? t(`ai.${whole[0] === 'regions' ? 'region' : 'kind'}.${whole[1]}` as TextKey) : tn('dk.ais.these', mine.length)
  return (
    <Modal label={t('dk.ais')} onClose={onClose} cls="dlg dkfind">
      <h2>{t('dk.ais')}</h2>
      <input class="in" type="search" data-autofocus value={query} placeholder={t('ai.find')} aria-label={t('ai.find')} onInput={(e) => setQuery(e.currentTarget.value)} />
      <div class="dkfilters">
        {(['', ...c.regions] as const).map((r) => (
          <button key={r} type="button" class={`btn sm ${region === r ? 'pri' : ''}`} aria-pressed={region === r} onClick={() => setRegion(r)}>
            {r ? t(`ai.region.${r}` as TextKey) : t('dk.ais.anywhere')}
          </button>
        ))}
        <select class="in" value={kind} aria-label={t('dk.ais.kind')} onChange={(e) => setKind(e.currentTarget.value as AiKind | '')}>
          <option value="">{t('dk.ais.anyKind')}</option>
          {c.kinds.map((k) => (
            <option key={k} value={k}>
              {kindName(k)}
            </option>
          ))}
        </select>
      </div>
      <ul class="dklist" tabIndex={-1}>
        {shown.map((s) => {
          const why = byAbove(s) ? null : openWhy(choice, s, use)
          const n = attempts?.[s.id] ?? 0
          return (
            <li key={s.id}>
              <div>
                <b>{s.name}</b>
                <small>
                  {s.company}, {country(s)}
                  {why === 'spare' || why === 'base' ? `. ${t(why === 'spare' ? 'dk.ais.spare' : 'ai.open.base')}` : ''}
                </small>
              </div>
              {n ? <Tag>{tn('ai.attempts', n)}</Tag> : null}
              {byAbove(s) ? <Tag>{t('ai.above', { company: above?.name ?? '' })}</Tag> : null}
              <Switch on={closed(s)} aria={t('ai.block', { name: s.name })} disabled={byAbove(s)} onChange={(x) => onChange(flip(choice, s, x, use))} />
            </li>
          )
        })}
        {shown.length ? null : <li class="s">{t('ai.none')}</li>}
      </ul>
      <p class="hint">{t('ai.where', { n: num(c.items.length) })}</p>
      <div class="acts">
        <Btn disabled={!mine.length || !!above?.choice.all} onClick={act}>
          {t(on ? 'dk.ais.unblock' : 'dk.ais.block', { what })}
        </Btn>
        <Btn kind="pri" onClick={onClose}>
          {t('dk.ais.done')}
        </Btn>
      </div>
    </Modal>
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

