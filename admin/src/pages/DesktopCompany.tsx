/**
 * A computer in a company, on Evokai Desktop's pages: joining with the code the company gave, what it decides and what
 * it sees, and leaving. While it decides, the Protection page shows its rules in place of the person's choices.
 */
import { useState } from 'preact/hooks'

import type { DesktopCompany, DesktopLook, DesktopProtection } from '@client/core/types'
import { consoleJson, describe, EvokaiError } from '../api'
import { ago, day } from '../format'
import { has, t, type TextKey } from '../i18n'
import { toast } from '../magic'
import { Btn, Field, Modal, Panel, Tag } from '../ui'
import { CONTROL_IDS, controlName } from '../controlRules'
import { modeName } from './SecurityControls'

const PATH = '/v1/desktop/company'
const TOOL_NAMES: Record<string, string> = { claude_code: 'Claude Code', codex: 'Codex', claude: 'Claude', chatgpt: 'ChatGPT', copilot: 'GitHub Copilot' }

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
              <b>{TOOL_NAMES[id] ?? id}</b>
              <span class="dkline">{c.hides[id] ? hides(c.hides[id]) : null}</span>
              {c.hides[id] && Object.keys(c.hides[id].controls ?? {}).length ? (
                <span class="dkline">
                  {Object.entries(c.hides[id].controls)
                    .filter(([k]) => CONTROL_IDS.includes(k))
                    .map(([k, mode]) => `${controlName(k)}: ${modeName(mode)}`)
                    .join(' · ')}
                </span>
              ) : null}
              {c.hides[id]?.supervisor ? <span class="dkline">{t('dk.co.sup', { mode: modeName(c.hides[id].supervisor) })}</span> : null}
            </div>
          </li>
        ))}
      </ul>
      <p class="hint">{t('dk.co.ask', { contact: c.contact })}</p>
    </Panel>
  )
}

/** The company's place on the Program page. */
export function CompanyPanel({ company, set }: { company: DesktopProtection['company']; set: (v: DesktopProtection) => void }) {
  const c = deciding(company)
  return c ? <Joined c={c} set={set} /> : <Join ended={company && 'ended' in company ? company.ended : ''} set={set} />
}

function Join({ ended, set }: { ended: string; set: (v: DesktopProtection) => void }) {
  const [code, setCode] = useState('')
  const [byHand, setByHand] = useState(false)
  const [address, setAddress] = useState('')
  const [key, setKey] = useState('')
  const [look, setLook] = useState<DesktopLook | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const body = byHand ? { address: address.trim(), key: key.trim() } : { code: code.trim() }
  const full = byHand ? !!address.trim() && !!key.trim() : !!code.trim()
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
      <p class="hint">{t('dk.co.intro')}</p>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          if (full && !busy) void act(false)
        }}
      >
        {byHand ? (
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
        <div class="dkacts">
          <Btn type="submit" kind="pri" disabled={!full} busy={busy && !look ? t('dk.co.looking') : false}>
            {t('dk.co.next')}
          </Btn>
          <Btn kind="ghost" onClick={() => setByHand(!byHand)}>
            {t(byHand ? 'dk.co.withCode' : 'dk.co.byHand')}
          </Btn>
        </div>
      </form>
      {look ? (
        <Modal label={t('dk.co.confirm', { company: look.company })} onClose={() => setLook(null)} cls="dlg">
          <h2>{t('dk.co.confirm', { company: look.company })}</h2>
          <p class="hint">{t('dk.co.from', { server: look.server, group: look.group, person: look.person })}</p>
          <ul class="dkbul">
            <li>{t('dk.co.w.rules')}</li>
            <li>{t(look.desktop.pause ? 'dk.co.w.pause' : 'dk.co.w.noPause')}</li>
            <li>{t('dk.co.w.sees')}</li>
            <li>{t('dk.co.w.never')}</li>
            <li>{t('dk.co.w.leave')}</li>
          </ul>
          <div class="acts">
            <Btn onClick={() => setLook(null)}>{t('common.cancel')}</Btn>
            <Btn kind="pri" busy={busy ? t('dk.co.joining') : false} onClick={() => void act(true)}>
              {t('dk.co.join')}
            </Btn>
          </div>
        </Modal>
      ) : null}
    </Panel>
  )
}

function Joined({ c, set }: { c: DesktopCompany; set: (v: DesktopProtection) => void }) {
  const [asking, setAsking] = useState(false)
  const [busy, setBusy] = useState(false)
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
          {c.reached ? null : <p class="hint warn">{t('dk.co.offlineSub', { when: ago(c.seen) })}</p>}
        </div>
        <Btn onClick={() => setAsking(true)}>{t('dk.co.leave')}</Btn>
      </div>
      <ul class="dkbul">
        <li>{t(c.pause ? 'dk.co.w.pause' : 'dk.co.w.noPause')}</li>
        <li>{t('dk.co.w.sees')}</li>
        <li>{t('dk.co.w.never')}</li>
      </ul>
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
