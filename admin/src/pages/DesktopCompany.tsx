/**
 * A computer in a company, on Evokai Desktop's pages: joining with the code the company gave, what it decides and what
 * it sees, and leaving. While it decides, the Protection page shows its rules in place of the person's choices.
 */
import { toolName } from './GatewayRules'
import { useEffect, useState } from 'preact/hooks'

import type { DesktopCompany, DesktopLook, DesktopMcpServer, DesktopProtection, DesktopSignIn } from '@client/core/types'
import { consoleJson, describe, EvokaiError } from '../api'
import { ago, day } from '../format'
import { has, t, tn, type TextKey } from '../i18n'
import { toast } from '../magic'
import { Btn, Field, Modal, Panel, Tag } from '../ui'
import { CONTROL_IDS, controlName } from '../controlRules'
import { modeName } from './SecurityControls'

const PATH = '/v1/desktop/company'
const SIGN_IN = `${PATH}/sign-in`
const HOW = ['signin', 'code', 'hand'] as const

/** The company that decides, or null (none, or one that has just let this computer go). */
export const deciding = (c: DesktopProtection['company']): DesktopCompany | null => (c && 'name' in c ? c : null)

const why = (e: unknown): string => {
  const key = e instanceof EvokaiError ? `dk.co.e.${e.code}` : ''
  return has(key) ? t(key as TextKey) : describe(e)
}

/** One line for what a tool's requests hide: `Names, addresses… and passwords are hidden`. */
function hides(h: DesktopCompany['hides'][string]): string {
  const personal = h.level !== 'off'
  if (!personal && !h.secrets) return t('dk.co.h.none')
  const what = personal && h.secrets ? 'both' : personal ? 'personal' : 'secrets'
  return t(`dk.co.h.${what}.${h.action}`, { level: personal ? t(`sec.pii.level.${h.level as 'basic'}`) : '' })
}

export function CompanyRules({ c, tools }: { c: DesktopCompany; tools: string[] }) {
  return (
    <Panel title={t('dk.hide')} actions={<Tag>{t('dk.co.by', { company: c.name })}</Tag>}>
      <ul class="dktools">
        {tools.map((id) => (
          <li key={id}>
            <div>
              <b>{toolName(id)}</b>
              <span class="dkline">{c.refuses?.[id] ? t(`dk.co.no.${c.refuses[id]}`, { company: c.name }) : c.hides[id] ? hides(c.hides[id]) : null}</span>
              {!c.refuses?.[id] && c.hides[id] && Object.keys(c.hides[id].controls ?? {}).length ? (
                <span class="dkline">
                  {Object.entries(c.hides[id].controls)
                    .filter(([k]) => CONTROL_IDS.includes(k))
                    .map(([k, mode]) => `${controlName(k)}: ${modeName(mode)}`)
                    .join(' · ')}
                </span>
              ) : null}
              {!c.refuses?.[id] && c.hides[id]?.supervisor ? <span class="dkline">{t('dk.co.sup', { mode: modeName(c.hides[id].supervisor) })}</span> : null}
            </div>
          </li>
        ))}
      </ul>
      {c.mcp ? <p class="hint">{t('dk.co.w.mcp')}</p> : null}
      <p class="hint">{t('dk.co.ask', { contact: c.contact })}</p>
    </Panel>
  )
}

/** The company's place on the Program page. */
export function CompanyPanel({ company, set }: { company: DesktopProtection['company']; set: (v: DesktopProtection) => void }) {
  const c = deciding(company)
  const said = company && !('name' in company) ? company : null
  return c ? <Joined c={c} set={set} /> : <Join ended={said?.ended ?? ''} invited={said?.invited ?? ''} set={set} />
}

type How = 'signin' | 'code' | 'hand'

function Join({ ended, invited, set }: { ended: string; invited: string; set: (v: DesktopProtection) => void }) {
  const [how, setHow] = useState<How>('signin')
  const [code, setCode] = useState('')
  const [address, setAddress] = useState(invited)
  /** The page the person signs in on, while the program waits for it. */
  const [page, setPage] = useState('')
  const [key, setKey] = useState('')
  const [look, setLook] = useState<DesktopLook | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const body = how === 'signin' ? { signed: true } : how === 'hand' ? { address: address.trim(), key: key.trim() } : { code: code.trim() }
  const full = how === 'signin' ? !!address.trim() : how === 'hand' ? !!address.trim() && !!key.trim() : !!code.trim()
  useEffect(() => {
    if (!page) return
    let live = true
    let timer = 0
    const look = async () => {
      let now: DesktopSignIn | null = null
      let failed = ''
      try {
        now = await consoleJson<DesktopSignIn>('GET', SIGN_IN)
      } catch (e) {
        failed = why(e)
      }
      if (!live) return // cancelled meanwhile
      if (now?.state === 'waiting') {
        timer = window.setTimeout(look, 1500)
        return
      }
      setPage('')
      if (now?.look) setLook(now.look)
      else setError(failed || t(now?.why === 'company_computers' || now?.why === 'company_elsewhere' ? `dk.co.e.${now.why}` : 'dk.co.e.company_signin_failed'))
    }
    timer = window.setTimeout(look, 1500)
    return () => {
      live = false
      clearTimeout(timer)
    }
  }, [page])
  const signIn = async () => {
    setBusy(true)
    setError(null)
    try {
      const r = await consoleJson<{ url: string; opened: boolean }>('POST', SIGN_IN, { address: address.trim() })
      if (!r.opened) window.open(r.url, '_blank', 'noopener')
      setPage(r.url)
    } catch (e) {
      setError(why(e))
    } finally {
      setBusy(false)
    }
  }
  const stop = () => {
    if (busy) return // joining: it is too late to give up, leaving is one click away
    setPage('')
    setLook(null)
    if (how === 'signin') void consoleJson('DELETE', SIGN_IN).catch(() => undefined)
  }
  const change = (to: How) => {
    if (busy) return
    stop()
    setError(null)
    setHow(to)
  }
  const act = async (join: boolean) => {
    setBusy(true)
    setError(null)
    try {
      if (join) {
        const v = await consoleJson<DesktopProtection>('POST', PATH, body)
        toast(t('dk.co.joined', { company: look?.company ?? '' }), t('dk.co.joinedSub'))
        set(v)
      } else setLook(await consoleJson<DesktopLook>('POST', `${PATH}/look`, body))
    } catch (e) {
      setLook(null)
      setError(why(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <Panel title={t('dk.co.title')}>
      {ended ? (
        <p class="callout warn" role="status">
          <span>{t('dk.co.ended', { company: ended })}</span>
          <span class="x">
            <Btn sm onClick={() => void consoleJson<DesktopProtection>('DELETE', PATH).then(set, () => undefined)}>
              {t('dk.co.ok')}
            </Btn>
          </span>
        </p>
      ) : null}
      {invited ? (
        <p class="callout" role="note">
          <span>{t('dk.co.invited')}</span>
        </p>
      ) : (
        <p class="hint">{t('dk.co.intro')}</p>
      )}
      <form
        class="dkjoin"
        onSubmit={(e) => {
          e.preventDefault()
          if (full && !busy && !page) void (how === 'signin' ? signIn() : act(false))
        }}
      >
        {how === 'signin' ? (
          <Field label={t('dk.co.address')} id="dk-co-server" hint={t('dk.co.signinHint')}>
            <input id="dk-co-server" class="in" value={address} placeholder="https://evokai.example.com" autocomplete="off" spellcheck={false} disabled={!!page} onInput={(e) => setAddress(e.currentTarget.value)} />
          </Field>
        ) : how === 'hand' ? (
          <div class="grid g2">
            <Field label={t('dk.co.address')} id="dk-co-address">
              <input id="dk-co-address" class="in" value={address} placeholder="https://evokai.example.com" autocomplete="off" spellcheck={false} onInput={(e) => setAddress(e.currentTarget.value)} />
            </Field>
            <Field label={t('dk.co.key')} id="dk-co-key">
              <input id="dk-co-key" class="in mono" type="password" value={key} placeholder="evk_gw_..." autocomplete="off" onInput={(e) => setKey(e.currentTarget.value)} />
            </Field>
          </div>
        ) : (
          <Field label={t('dk.co.code')} id="dk-co-code">
            <input id="dk-co-code" class="in mono" value={code} placeholder="evokai-join:..." autocomplete="off" spellcheck={false} onInput={(e) => setCode(e.currentTarget.value)} />
          </Field>
        )}
        {error ? (
          <p class="callout bad" role="alert">
            <span>{error}</span>
          </p>
        ) : null}
        {page ? (
          <p class="hint" role="status">
            {t('dk.co.waiting')}{' '}
            <a href={page} target="_blank" rel="noopener noreferrer">
              {t('dk.co.openAgain')}
            </a>
          </p>
        ) : null}
        <div class="dkacts">
          {page ? (
            <Btn onClick={stop}>{t('common.cancel')}</Btn>
          ) : (
            <Btn type="submit" kind="pri" disabled={!full} busy={busy && !look ? t('dk.co.looking') : false}>
              {t(how === 'signin' ? 'dk.co.signin' : 'dk.co.next')}
            </Btn>
          )}
          {HOW.filter((x) => x !== how).map((x) => (
            <Btn key={x} kind="ghost" onClick={() => change(x)}>
              {t(`dk.co.how.${x}`)}
            </Btn>
          ))}
        </div>
      </form>
      {look ? (
        <Modal label={t('dk.co.confirm', { company: look.company })} onClose={stop} cls="dlg">
          <h2>{t('dk.co.confirm', { company: look.company })}</h2>
          <p class="hint">{t('dk.co.from', { server: look.server, group: look.group, person: look.person })}</p>
          <ul class="dkbul">
            <li>{t('dk.co.w.rules')}</li>
            <li>{t(look.desktop.pause ? 'dk.co.w.pause' : 'dk.co.w.noPause')}</li>
            <li>{t('dk.co.w.sees')}</li>
            {look.mcp ? <li>{t('dk.co.w.mcp')}</li> : null}
            {look.skills ? <li>{t('dk.co.w.skills')}</li> : null}
            <Does d={look} />
            <li>{t('dk.co.w.leave')}</li>
          </ul>
          <div class="acts">
            <Btn onClick={stop}>{t('common.cancel')}</Btn>
            <Btn kind="pri" busy={busy ? t('dk.co.joining') : false} onClick={() => void act(true)}>
              {t('dk.co.join')}
            </Btn>
          </div>
        </Modal>
      ) : null}
    </Panel>
  )
}

/** What the company's rules add to the work of the coding tools, and what its server reads. */
function Does({ d }: { d: Pick<DesktopLook, 'supervisor' | 'instructions'> }) {
  return (
    <>
      {d.instructions?.length ? (
        <li>
          {t('dk.co.w.instructions')}
          <details>
            <summary>{t('dk.co.w.instructionsRead')}</summary>
            {d.instructions.map((x) => (
              <pre key={x} class="mono" style="white-space:pre-wrap;font-size:12px">
                {x}
              </pre>
            ))}
          </details>
        </li>
      ) : null}
      {d.supervisor ? <li>{t('dk.co.w.supervisor')}</li> : null}
      <li>{t(d.supervisor ? 'dk.co.w.neverElse' : 'dk.co.w.never')}</li>
    </>
  )
}

/** The MCP servers the company is told about, word for word. */
function Sent({ servers }: { servers: DesktopMcpServer[] }) {
  return (
    <details>
      <summary>{tn('dk.co.mcp', servers.length)}</summary>
      {servers.length ? (
        <div class="wx">
          <table class="tbl">
            <thead>
              <tr>
                <th>{t('gwr.tool')}</th>
                <th>{t('dk.co.mcp.name')}</th>
                <th>{t('dk.co.mcp.target')}</th>
                <th>{t('dk.co.mcp.state')}</th>
              </tr>
            </thead>
            <tbody>
              {servers.map((s) => (
                <tr key={`${s.tool}/${s.kind}/${s.target}/${s.name}`}>
                  <td>{toolName(s.tool)}</td>
                  <td>{s.name}</td>
                  <td>
                    {t(`aiu.mcp.${s.kind}`)} <code>{s.target}</code>
                  </td>
                  <td class="s">{t(`dk.co.mcp.${s.state}`)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </details>
  )
}

function Joined({ c, set }: { c: DesktopCompany; set: (v: DesktopProtection) => void }) {
  const [asking, setAsking] = useState(false)
  const [busy, setBusy] = useState(false)
  const read = async () => {
    try {
      set(await consoleJson<DesktopProtection>('POST', `${PATH}/agree`, { shown: c.shown }))
    } catch {
      set(await consoleJson<DesktopProtection>('GET', '/v1/desktop/protection')) // the rules changed: read them again
    }
  }
  const leave = async () => {
    setBusy(true)
    try {
      set(await consoleJson<DesktopProtection>('DELETE', PATH))
      toast(t('dk.co.left', { company: c.name }), t('dk.co.leftSub'))
    } catch (e) {
      toast(t('dk.co.notLeft'), describe(e), null)
      setBusy(false)
    }
  }
  return (
    <Panel title={t('dk.co.title')} actions={c.reached ? <Tag tone="ok" dot>{t('dk.co.linked')}</Tag> : <Tag tone="warn" dot>{t('dk.co.offline')}</Tag>}>
      <div class="dkprog">
        <div>
          <b>{c.name}</b>
          <p class="hint">
            {t('dk.co.since', { group: c.group, person: c.person, date: day(c.since, true) })} <code>{c.server}</code>
          </p>
          {c.live ? <p class="hint">{t('dk.co.live')}</p> : null}
          {c.reached ? null : <p class="hint warn">{t('dk.co.offlineSub', { when: ago(c.seen) })}</p>}
        </div>
        <Btn onClick={() => setAsking(true)}>{t('dk.co.leave')}</Btn>
      </div>
      <ul class="dkbul">
        <li>{t(c.pause ? 'dk.co.w.pause' : 'dk.co.w.noPause')}</li>
        <li>{t('dk.co.w.sees')}</li>
        {c.mcp ? <li>{t('dk.co.w.mcp')}</li> : null}
        <Does d={c} />
      </ul>
      {c.news?.length ? (
        <div class="callout" role="status">
          <span>
            {t('dk.co.news', { company: c.name })}
            {c.news.map((x) => (
              <span key={x} class="dkline">
                {t(`dk.co.news.${x}`)}
              </span>
            ))}
          </span>
          <span class="x">
            <Btn sm onClick={() => void read().catch(() => undefined)}>
              {t('dk.co.ok')}
            </Btn>
          </span>
        </div>
      ) : null}
      {c.mcp ? <Sent servers={c.mcp} /> : null}
      {asking ? (
        <Modal label={t('dk.co.leaveAsk', { company: c.name })} onClose={() => setAsking(false)} cls="dlg">
          <h2>{t('dk.co.leaveAsk', { company: c.name })}</h2>
          <p>{t('dk.co.leaveSub')}</p>
          <div class="acts">
            <Btn onClick={() => setAsking(false)}>{t('common.cancel')}</Btn>
            <Btn kind="danger" busy={busy ? t('dk.co.leaving') : false} onClick={() => void leave()}>
              {t('dk.co.leave')}
            </Btn>
          </div>
        </Modal>
      ) : null}
    </Panel>
  )
}
