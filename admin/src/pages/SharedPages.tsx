/**
 * Pages of an agent that open with a link, under the channels: made, changed and closed here. The link is shown once,
 * when the page is made; what a visitor may do is decided by the service.
 */
import { useRef, useState } from 'preact/hooks'

import type { ConsoleApplication } from '@client/core/types'
import { adminJson, describe } from '../api'
import { copy, day } from '../format'
import { sparkle, toast } from '../magic'
import { num, t } from '../i18n'
import { bodyOf, type Draft, draftOf, LOGO_TYPES, MAX_LOGO_BYTES, problems, type SharedPage, type SharedPages as View } from '../sharedPages'
import { appHref, useLoad } from '../state'
import { Btn, Field, Panel, Seg, Switch, Tag } from '../ui'
import { useSaved, useUnsaved } from '../unsaved'
import { Loads } from './common'

const PATH = '/v1/admin/shared-pages'

const read = (file: File): Promise<string> =>
  new Promise((resolve, reject) => {
    const r = new FileReader()
    r.onload = () => resolve(String(r.result))
    r.onerror = () => reject(r.error)
    r.readAsDataURL(file)
  })

function Editor(p: { app: ConsoleApplication; agents: string[]; sso: boolean; page: SharedPage | null; onSaved: (url: string | null) => Promise<void>; onClose: () => void }) {
  const [d, setD] = useState<Draft>(() => draftOf(p.page, p.agents[0] ?? ''))
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const logo = useRef<HTMLInputElement>(null)
  const set = (patch: Partial<Draft>) => setD((x) => ({ ...x, ...patch }))
  const wrong = problems(d)
  const { changed } = useSaved(d)
  const save = async (e?: Event): Promise<boolean> => {
    if (wrong.size) return false
    const btn = e?.currentTarget as Element | undefined
    setSaving(true)
    setError('')
    try {
      const path = p.page ? `${PATH}/${encodeURIComponent(p.page.id)}` : PATH
      const r = await adminJson<SharedPage & { url?: string }>(p.app.id, p.page ? 'PATCH' : 'POST', path, bodyOf(d, !p.page))
      sparkle(btn)
      toast(p.page ? t('sp.saved') : t('sp.made'), r.title, null)
      await p.onSaved(r.url ?? null)
      return true
    } catch (err) {
      setError(describe(err))
      return false
    } finally {
      setSaving(false)
    }
  }
  useUnsaved(changed, { label: p.page?.title ?? t('sp.new'), save: () => save(), discard: p.onClose })
  const pickLogo = async (e: Event) => {
    const input = e.currentTarget as HTMLInputElement
    const file = input.files?.[0]
    input.value = ''
    if (!file) return
    if (!LOGO_TYPES.includes(file.type) || file.size > MAX_LOGO_BYTES) setError(t('sp.logoBad'))
    else {
      setError('')
      set({ logo: await read(file) })
    }
  }
  const colour = (key: 'brand' | 'accent', label: string) => (
    <Field label={label} id={`sp-${key}`} error={wrong.has('colour') && d[key] && !/^#[0-9a-f]{6}$/i.test(d[key]) ? t('sp.colourBad') : null}>
      <input id={`sp-${key}`} class="in mono" placeholder="#0055aa" maxLength={7} value={d[key]} onInput={(e) => set({ [key]: e.currentTarget.value.trim() })} />
    </Field>
  )
  return (
    <Panel title={p.page ? t('sp.editTitle', { title: p.page.title }) : t('sp.new')}>
      <div class="grid2">
        <Field label={t('ch.agent')} id="sp-agent">
          <select id="sp-agent" class="in" value={d.agent} disabled={!!p.page} onChange={(e) => set({ agent: e.currentTarget.value })}>
            {(p.page ? [p.page.agent] : p.agents).map((a) => (
              <option key={a} value={a}>
                {a}
              </option>
            ))}
          </select>
        </Field>
        <Field label={t('sp.title')} id="sp-title" hint={t('sp.titleHint')}>
          <input id="sp-title" class="in" maxLength={80} value={d.title} onInput={(e) => set({ title: e.currentTarget.value })} />
        </Field>
      </div>
      <Field label={t('sp.welcome')} id="sp-welcome" hint={t('sp.welcomeHint')}>
        <textarea id="sp-welcome" class="in prose" rows={2} maxLength={600} value={d.welcome} onInput={(e) => set({ welcome: e.currentTarget.value })} />
      </Field>
      <div class="grid2">
        {colour('brand', t('sp.brand'))}
        {colour('accent', t('sp.accent'))}
        <Field label={t('sp.scheme')}>
          <Seg
            options={['auto', 'light', 'dark'] as const}
            value={d.scheme}
            label={t('sp.scheme')}
            labels={{ auto: t('sp.schemeAuto'), light: t('sp.schemeLight'), dark: t('sp.schemeDark') }}
            onChange={(scheme) => set({ scheme })}
          />
        </Field>
        <Field label={t('sp.logo')} id="sp-logo" hint={t('sp.logoHint')}>
          <span style="display:flex;gap:10px;align-items:center;flex-wrap:wrap">
            {d.logo ? <img src={d.logo} alt={t('sp.logo')} style="max-height:36px;max-width:120px" /> : null}
            <Btn sm onClick={() => logo.current?.click()}>
              {t('sp.logoChoose')}
            </Btn>
            <input ref={logo} id="sp-logo" type="file" hidden accept={LOGO_TYPES.join(',')} onChange={(e) => void pickLogo(e)} />
            {d.logo ? (
              <Btn sm kind="ghost" onClick={() => set({ logo: '' })}>
                {t('sp.logoRemove')}
              </Btn>
            ) : null}
          </span>
        </Field>
        <Field label={t('sp.visitor')} id="sp-visitor" hint={t('sp.visitorHint')} error={wrong.has('visitor') ? t('sp.numberBad', { max: num(500) }) : null}>
          <input id="sp-visitor" class="in" inputMode="numeric" value={d.messagesPerVisitor} onInput={(e) => set({ messagesPerVisitor: e.currentTarget.value.trim() })} />
        </Field>
        <Field label={t('sp.address')} id="sp-address" hint={t('sp.addressHint')} error={wrong.has('address') ? t('sp.numberBad', { max: num(100_000) }) : null}>
          <input id="sp-address" class="in" inputMode="numeric" value={d.messagesPerAddress} onInput={(e) => set({ messagesPerAddress: e.currentTarget.value.trim() })} />
        </Field>
        <Field label={t('sp.day')} id="sp-day" hint={t('sp.dayHint')} error={wrong.has('day') ? t('sp.numberBad', { max: num(100_000) }) : null}>
          <input id="sp-day" class="in" inputMode="numeric" value={d.messagesPerDay} onInput={(e) => set({ messagesPerDay: e.currentTarget.value.trim() })} />
        </Field>
        <Field label={t('sp.until')} id="sp-until" hint={t('sp.untilHint')} error={wrong.has('until') ? t('sp.untilBad') : null}>
          <input id="sp-until" class="in" type="date" value={d.until} onInput={(e) => set({ until: e.currentTarget.value })} />
        </Field>
        <Field label={t('sp.notice')} id="sp-notice" hint={t('sp.noticeHint')} error={wrong.has('notice') ? t('sp.noticeBad') : null}>
          <input id="sp-notice" class="in" type="url" placeholder="https://" value={d.noticeUrl} onInput={(e) => set({ noticeUrl: e.currentTarget.value.trim() })} />
        </Field>
      </div>
      <Field label={t('sp.signIn')} hint={p.sso ? t('sp.signInHint') : t('sp.noSso')}>
        <Switch on={d.signIn} disabled={!p.sso && !d.signIn} onChange={(signIn) => set({ signIn })} label={d.signIn ? t('sp.signInOn') : t('sp.signInOff')} />
      </Field>
      <Field label={t('sp.changes')} hint={t('sp.changesHint')}>
        <Switch on={d.changes} onChange={(changes) => set({ changes })} label={d.changes ? t('sp.changesOn') : t('sp.changesOff')} />
      </Field>
      {error ? (
        <p class="hint bad" role="alert">
          {error}
        </p>
      ) : null}
      <div style="display:flex;gap:8px;justify-content:flex-end">
        <Btn kind="ghost" onClick={p.onClose}>
          {t('common.cancel')}
        </Btn>
        <Btn kind="pri" check busy={saving ? t('ch.saving') : false} disabled={!d.agent || wrong.size > 0} onClick={(e) => void save(e)}>
          {p.page ? t('sp.save') : t('sp.make')}
        </Btn>
      </div>
    </Panel>
  )
}

function Row({ app, page, onEdit, onChanged }: { app: ConsoleApplication; page: SharedPage; onEdit: () => void; onChanged: () => Promise<void> }) {
  const [arming, setArming] = useState(false)
  const close = async () => {
    if (!arming) {
      setArming(true)
      setTimeout(() => setArming(false), 3000)
      return
    }
    try {
      await adminJson(app.id, 'DELETE', `${PATH}/${encodeURIComponent(page.id)}`)
      toast(t('sp.closed'), page.title, null)
      await onChanged()
    } catch (e) {
      toast(t('sp.notClosed'), describe(e), null)
    }
  }
  const open = page.status === 'open'
  return (
    <li>
      <div>
        <b>{page.title}</b>{' '}
        <Tag tone={open ? 'ok' : undefined} dot={open}>
          {open ? t('sp.open') : page.status === 'expired' ? t('sp.expired') : t('sp.revoked')}
        </Tag>{' '}
        {page.signIn ? <Tag>{t('sp.withSignIn')}</Tag> : null} {page.changes ? <Tag tone="warn">{t('sp.withChanges')}</Tag> : null}
        <div class="s">
          <a href={appHref(app.slug, 'agents', page.agent)}>{page.agent}</a>
          {', '}
          {t('sp.limits', { visitor: num(page.messagesPerVisitor), day: num(page.messagesPerDay) })}
          {', '}
          {page.expiresAt ? t('sp.untilDay', { day: day(page.expiresAt) }) : t('sp.noEnd')}
        </div>
      </div>
      {page.status === 'revoked' ? null : (
        <span style="display:flex;gap:8px">
          <Btn sm kind="ghost" onClick={onEdit}>
            {t('ch.edit')}
          </Btn>
          <Btn sm kind="ghost danger" onClick={() => void close()}>
            {arming ? t('sp.confirmClose') : t('sp.close')}
          </Btn>
        </span>
      )}
    </li>
  )
}

export function SharedPages({ app, agents }: { app: ConsoleApplication; agents: string[] }) {
  const load = useLoad(() => adminJson<View>(app.id, 'GET', PATH), [app.id])
  const [editing, setEditing] = useState<SharedPage | 'new' | null>(null)
  const [link, setLink] = useState<string | null>(null)
  return (
    <Loads load={load} what={t('what.sharedPages')}>
      {(v) => (
        <>
          <Panel
            title={t('sp.heading')}
            actions={
              v.granted && agents.length ? (
                <Btn sm onClick={() => setEditing('new')}>
                  {t('sp.add')}
                </Btn>
              ) : null
            }
          >
            <p class="hint">{t('sp.sub')}</p>
            {!v.granted ? (
              <p class="hint warn">
                {t('sp.notGranted')} <a href={appHref(app.slug, 'perms')}>{t('tab.perms')}</a>
              </p>
            ) : null}
            {link ? (
              <div class="copyrow" role="status">
                <span class="s">{t('sp.linkOnce')}</span>
                <code>{link}</code>
                <Btn sm kind="pri" check onClick={async () => toast((await copy(link)) ? t('conn.copied') : t('common.copyByHand'), t('sp.linkOnce'), null)}>
                  {t('conn.copy')}
                </Btn>
              </div>
            ) : null}
            {v.items.length ? (
              <ul class="sharedpages">
                {v.items.map((p) => (
                  <Row key={p.id} app={app} page={p} onEdit={() => setEditing(p)} onChanged={load.reload} />
                ))}
              </ul>
            ) : null}
          </Panel>
          {editing ? (
            <Editor
              key={editing === 'new' ? 'new' : editing.id}
              app={app}
              agents={agents}
              sso={v.sso}
              page={editing === 'new' ? null : editing}
              onClose={() => setEditing(null)}
              onSaved={async (url) => {
                if (url) setLink(url)
                setEditing(null)
                await load.reload()
              }}
            />
          ) : null}
        </>
      )}
    </Loads>
  )
}
