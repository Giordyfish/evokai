/**
 * The company's directory on the Access page (deployment owners): the address and the token it provisions people with
 * (SCIM 2.0), who may sign in, and the people it sent, with what each has here.
 */
import { useState } from 'preact/hooks'

import type { DirectoryPeople, DirectoryView } from '@client/core/types'
import { consoleJson, describe } from '../api'
import { ago, copy, dateTime } from '../format'
import { rich, t, tn } from '../i18n'
import { sparkle, toast } from '../magic'
import { Pick } from '../pop'
import { useLoad } from '../state'
import { Btn, Field, Modal, Panel, Switch, Tag } from '../ui'
import { Loads } from './common'

const BASE = '/v1/console/directory'
const PAGE = 50

const api = {
  read: () => consoleJson<DirectoryView>('GET', BASE),
  token: (groups: boolean, keep_hours: number) => consoleJson<{ token: string; read: DirectoryView }>('POST', `${BASE}/tokens`, { groups, keep_hours }),
  end: (id: string) => consoleJson<DirectoryView>('DELETE', `${BASE}/tokens/${encodeURIComponent(id)}`),
  only: (only: boolean) => consoleJson<DirectoryView>('PATCH', BASE, { only }),
  forget: () => consoleJson<DirectoryView>('DELETE', BASE),
  people: (q: string, inactive: boolean, start: number) => consoleJson<DirectoryPeople>('GET', `${BASE}/people?${new URLSearchParams({ q, inactive: String(inactive), start: String(start) })}`),
}

export function Directory() {
  const load = useLoad(api.read, [])
  return (
    <Loads load={load} what={t('what.directory')}>
      {(v) => <Connected v={v} set={(x) => load.set(x)} />}
    </Loads>
  )
}

type Ask = 'token' | 'end' | 'only' | 'forget'

function Connected({ v, set }: { v: DirectoryView; set: (v: DirectoryView) => void }) {
  const [ask, setAsk] = useState<Ask | null>(null)
  const [people, setPeople] = useState(false)
  const act = async (what: Promise<DirectoryView>) => {
    try {
      set(await what)
      setAsk(null)
    } catch (e) {
      toast(t('access.notChanged'), describe(e), null)
    }
  }
  const on = v.tokens.length > 0
  const known = v.people > 0
  return (
    <Panel
      title={t('dir.title')}
      actions={
        <>
          <Tag tone={on ? 'ok' : ''} dot>
            {t(on ? 'dir.on' : 'access.off')}
          </Tag>
          <Btn sm kind={on ? '' : 'pri'} onClick={() => setAsk('token')}>
            {t(on ? 'dir.replace' : 'dir.connect')}
          </Btn>
        </>
      }
    >
      <p class="hint" style="margin-bottom:14px">{t('dir.sub')}</p>
      {on || known ? (
        <Field label={t('dir.url')} hint={t('dir.urlHint')}>
          <Copied value={v.url} />
        </Field>
      ) : null}
      {on ? (
        <div class="wx">
          <table class="tbl">
            <thead>
              <tr>
                <th>{t('dir.token')}</th>
                <th>{t('dir.covers')}</th>
                <th>{t('dir.lastUsed')}</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {v.tokens.map((x) => (
                <tr key={x.id}>
                  <td>
                    <code>{x.prefix}…</code>
                    <div class="s">{x.endsAt ? t('dir.ends', { when: dateTime(new Date(x.endsAt * 1000).toISOString()) }) : t('dir.by', { who: x.by, when: ago(x.createdAt) })}</div>
                  </td>
                  <td>{t(x.groups ? 'dir.both' : 'dir.peopleOnly')}</td>
                  <td>{x.lastUsedAt ? ago(new Date(x.lastUsedAt * 1000).toISOString()) : t('dir.never')}</td>
                  <td class="r">
                    <End x={x} act={act} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      {known ? (
        <>
          <p style="margin:12px 0">
            {tn('dir.people', v.people)}, {tn('dir.inactive', v.inactive)}, {tn('dir.groups', v.groups)}.{' '}
            <Btn sm kind="ghost" onClick={() => setPeople(true)}>
              {t('dir.see')}
            </Btn>
          </p>
          {v.kept.map((p) => (
            <p class="hint" key={p.id} style="color:var(--s-warn)">
              {p.name ? t('dir.kept', { name: p.name }) : t('dir.keptUnnamed')}
            </p>
          ))}
          {v.unlinked ? <p class="hint" style="margin-bottom:12px">{tn('dir.unlinked', v.unlinked)}</p> : null}
          <Switch on={v.only} label={t('dir.only')} onChange={(only) => (only ? setAsk('only') : void act(api.only(false)))} />
          <p class="hint">{t('dir.onlyHint')}</p>
        </>
      ) : null}
      {known && !on ? (
        <Btn sm kind="ghost danger" onClick={() => setAsk('forget')}>
          {t('dir.forget')}
        </Btn>
      ) : null}
      {ask === 'token' ? <NewToken replaces={on} onClose={() => setAsk(null)} onMade={set} /> : null}
      {ask === 'only' ? <Sure title={t('dir.only')} text={t('dir.onlySure')} go={t('dir.onlyGo')} onClose={() => setAsk(null)} onGo={() => act(api.only(true))} /> : null}
      {ask === 'forget' ? <Sure danger title={t('dir.forget')} text={t('dir.forgetSure')} go={t('dir.forget')} onClose={() => setAsk(null)} onGo={() => act(api.forget())} /> : null}
      {people ? <People onClose={() => setPeople(false)} /> : null}
    </Panel>
  )
}

function End({ x, act }: { x: DirectoryView['tokens'][number]; act: (what: Promise<DirectoryView>) => Promise<void> }) {
  const [sure, setSure] = useState(false)
  return (
    <>
      <Btn sm kind="ghost danger" label={t('dir.endOne', { token: x.prefix })} onClick={() => setSure(true)}>
        {t('dir.end')}
      </Btn>
      {sure ? <Sure danger title={t('dir.endTitle')} text={t('dir.endSure')} go={t('dir.end')} onClose={() => setSure(false)} onGo={() => act(api.end(x.id)).then(() => setSure(false))} /> : null}
    </>
  )
}

function Copied({ value }: { value: string }) {
  return (
    <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
      <code style="overflow-wrap:anywhere">{value}</code>
      <Btn sm kind="ghost" onClick={async () => toast((await copy(value)) ? t('access.copied') : t('common.copyByHand'), undefined, null)}>
        {t('common.copy')}
      </Btn>
    </div>
  )
}

function Sure(p: { title: string; text: string; go: string; danger?: boolean; onClose: () => void; onGo: () => Promise<void> }) {
  const [busy, setBusy] = useState(false)
  const go = async () => {
    setBusy(true)
    await p.onGo()
    setBusy(false)
  }
  return (
    <Modal label={p.title} onClose={p.onClose} cls="dlg">
      <h2>{p.title}</h2>
      <p>{p.text}</p>
      <div class="acts">
        <Btn kind="ghost" onClick={p.onClose}>
          {t('common.cancel')}
        </Btn>
        <Btn kind={p.danger ? 'danger' : 'pri'} busy={busy ? t('common.saving') : false} onClick={() => void go()}>
          {p.go}
        </Btn>
      </div>
    </Modal>
  )
}

function NewToken({ replaces, onClose, onMade }: { replaces: boolean; onClose: () => void; onMade: (v: DirectoryView) => void }) {
  const [groups, setGroups] = useState(true)
  const [keep, setKeep] = useState<'0' | '24'>('24')
  const [made, setMade] = useState<{ token: string; read: DirectoryView } | null>(null)
  const [busy, setBusy] = useState(false)
  const make = async (e: Event) => {
    const btn = e.currentTarget as Element
    setBusy(true)
    try {
      setMade(await api.token(groups, replaces ? Number(keep) : 0))
      sparkle(btn)
    } catch (err) {
      toast(t('dir.notMade'), describe(err), null)
    } finally {
      setBusy(false)
    }
  }
  const close = () => {
    if (made) onMade(made.read)
    onClose()
  }
  const title = t(replaces ? 'dir.replace' : 'dir.connect')
  return (
    <Modal label={title} onClose={close} cls="dlg gwrdlg">
      <h2>{title}</h2>
      {made ? (
        <>
          <Field label={t('dir.url')}>
            <Copied value={made.read.url} />
          </Field>
          <Field label={t('dir.token')} hint={t('dir.once')}>
            <Copied value={made.token} />
          </Field>
          <p class="hint">{rich('dir.match', { objectId: <code>objectId</code>, externalId: <code>externalId</code> })}</p>
          <div class="acts">
            <Btn kind="pri" onClick={close}>
              {t('common.close')}
            </Btn>
          </div>
        </>
      ) : (
        <>
          <p>{t('dir.what')}</p>
          <Switch on={groups} label={t('dir.withGroups')} onChange={setGroups} />
          <p class="hint">{t('dir.withGroupsHint')}</p>
          {replaces ? (
            <Field label={t('dir.old')}>
              <Pick
                label={t('dir.old')}
                value={keep}
                options={[
                  { value: '24', label: t('dir.old24') },
                  { value: '0', label: t('dir.old0') },
                ]}
                onChange={setKeep}
              />
            </Field>
          ) : null}
          <div class="acts">
            <Btn kind="ghost" onClick={close}>
              {t('common.cancel')}
            </Btn>
            <Btn kind="pri" busy={busy ? t('common.saving') : false} onClick={(e) => void make(e)}>
              {t('dir.make')}
            </Btn>
          </div>
        </>
      )}
    </Modal>
  )
}

function People({ onClose }: { onClose: () => void }) {
  const [text, setText] = useState('')
  const [q, setQ] = useState('')
  const [inactive, setInactive] = useState(false)
  const [start, setStart] = useState(1)
  const load = useLoad(() => api.people(q, inactive, start), [q, inactive, start])
  return (
    <Modal label={t('dir.peopleTitle')} onClose={onClose} cls="dlg gwrdlg wide">
      <h2>{t('dir.peopleTitle')}</h2>
      <form
        style="display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin-bottom:12px"
        onSubmit={(e) => {
          e.preventDefault()
          setStart(1)
          setQ(text)
        }}
      >
        <input class="in" style="max-width:280px" type="search" aria-label={t('dir.search')} placeholder={t('dir.search')} value={text} onInput={(e) => setText(e.currentTarget.value)} />
        <Switch
          on={inactive}
          label={t('dir.onlyInactive')}
          onChange={(v) => {
            setStart(1)
            setInactive(v)
          }}
        />
      </form>
      <Loads load={load} what={t('dir.peopleTitle')}>
        {(d) =>
          d.items.length ? (
            <>
              <div class="wx">
                <table class="tbl">
                  <thead>
                    <tr>
                      <th>{t('audit.who')}</th>
                      <th>{t('dir.state')}</th>
                      <th>{t('dir.has')}</th>
                      <th>{t('dir.groupsCol')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {d.items.map((p) => (
                      <tr key={p.id}>
                        <td>
                          {p.name}
                          <div class="s">{p.email || p.userName}</div>
                        </td>
                        <td>
                          <Tag tone={p.active ? 'ok' : p.kept ? 'warn' : ''} dot>
                            {t(p.active ? 'dir.active' : p.kept ? 'dir.consoleOnly' : 'dir.left')}
                          </Tag>
                        </td>
                        <td class="s">{[p.console ? t('dir.console') : '', p.gateways ? tn('dir.keys', p.gateways) : ''].filter(Boolean).join(', ') || t('dir.nothing')}</td>
                        <td class="s">{p.groups.join(', ')}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {d.total > PAGE ? (
                <div class="acts">
                  <Btn sm kind="ghost" disabled={start === 1} onClick={() => setStart(start - PAGE)}>
                    {t('dir.before')}
                  </Btn>
                  <Btn sm kind="ghost" disabled={start + PAGE > d.total} onClick={() => setStart(start + PAGE)}>
                    {t('dir.after')}
                  </Btn>
                </div>
              ) : null}
            </>
          ) : (
            <p class="hint">{t('dir.none')}</p>
          )
        }
      </Loads>
      <div class="acts">
        <Btn onClick={onClose}>{t('common.close')}</Btn>
      </div>
    </Modal>
  )
}
