/**
 * What a person has, worked out from the settings: the agents, tools, rules and limits of a person of an application, and
 * what a console user may see and change. Read only: nobody signs in as the person, and every look is in the audit log.
 */
import { useState } from 'preact/hooks'

import type { ConsoleApplication, ConsoleUser, ConsoleUserView, PersonAgent, PersonItem, PersonReason, PersonView } from '@client/core/types'
import { adminJson, consoleJson, describe } from '../api'
import { ago, dateTime, modelName, sharePct } from '../format'
import { t, type TextKey } from '../i18n'
import { toast } from '../magic'
import { useLoad } from '../state'
import { Btn, Field, Modal, Panel, Tag, type Tone } from '../ui'
import { Loads } from './common'

const words = (text: string): string[] => text.split(',').map((x) => x.trim()).filter(Boolean)

/** Why, in words: the rule, then who set it when somebody did. */
export function whyText(w: PersonReason): string {
  const rule = t(`pv.why.${w.rule}` as TextKey, { name: w.name })
  return w.from === 'default' ? rule : `${rule} (${t(`pv.from.${w.from}` as TextKey)})`
}

/** On, asks first or off. */
function State({ state }: { state: 'on' | 'asks' | 'off' }) {
  const tone: Record<typeof state, Tone> = { on: 'ok', asks: 'warn', off: '' }
  return (
    <Tag tone={tone[state]} dot>
      {t(`pv.state.${state}`)}
    </Tag>
  )
}

/** The panel of the Permissions page: whose view, then what they have. */
export function PersonPanel({ app }: { app: ConsoleApplication }) {
  const [subject, setSubject] = useState('')
  const [tags, setTags] = useState('')
  const [groups, setGroups] = useState('')
  const [said, setSaid] = useState<PersonView | null>(null)
  const [busy, setBusy] = useState(false)
  if (app.role !== 'owner') return null
  const look = async (e: Event) => {
    e.preventDefault()
    if (!subject.trim()) return
    setBusy(true)
    try {
      setSaid(
        await adminJson<PersonView>(app.id, 'POST', '/v1/admin/person-view', {
          subject: subject.trim(),
          groups: words(groups),
          ...(tags.trim() ? { tags: words(tags) } : {}),
        }),
      )
    } catch (err) {
      toast(t('pv.failed'), describe(err), null)
    } finally {
      setBusy(false)
    }
  }
  return (
    <Panel title={t('pv.title')}>
      <p class="hint" style="margin-bottom:14px">{t('pv.sub')}</p>
      <form onSubmit={(e) => void look(e)}>
        <div class="grid2">
        <Field label={t('privacy.subject')} hint={t('privacy.subjectHint')}>
          <input class="in mono" value={subject} onInput={(e) => setSubject(e.currentTarget.value)} autocomplete="off" spellcheck={false} />
        </Field>
        <Field label={t('pv.tags')} hint={t('pv.tagsHint')}>
          <input class="in" value={tags} onInput={(e) => setTags(e.currentTarget.value)} autocomplete="off" spellcheck={false} />
        </Field>
        <Field label={t('pv.groups')} hint={t('pv.groupsHint')}>
          <input class="in" value={groups} onInput={(e) => setGroups(e.currentTarget.value)} autocomplete="off" spellcheck={false} />
        </Field>
        </div>
        <div style="margin-top:12px">
          <Btn type="submit" kind="pri" disabled={!subject.trim()} busy={busy ? t('pv.looking') : false}>
            {t('pv.look')}
          </Btn>
        </div>
      </form>
      {said ? <Has v={said} /> : null}
    </Panel>
  )
}

/** Everything a person of an application has. */
export function Has({ v }: { v: PersonView }) {
  return (
    <>
      <h3 style="margin-top:20px">{v.subject}</h3>
      <p class="hint">
        {t(v.known ? 'pv.known' : 'pv.unknown')} {v.tags.length ? t('pv.withTags', { tags: v.tags.join(', ') }) : t('pv.noTags')}
      </p>
      {v.limits.length ? (
        <>
          <h4 style="margin:14px 0 6px">{t('pv.limits')}</h4>
          <ul class="checks">
            {v.limits.map((x) => (
              <li key={x.limit}>
                <span>
                <b>
                  {t(x.scope === 'subject' ? 'pv.theirs' : 'limits.capApp')}, {t(`limits.period.${x.period}` as TextKey)}
                </b>
                : {t('pv.used', { share: sharePct(x.usedPct), when: dateTime(x.resetsAt) })} <span class="s">({t(`pv.from.${x.from}` as TextKey)})</span>
                </span>
              </li>
            ))}
          </ul>
        </>
      ) : (
        <p class="hint">{t('pv.noLimits')}</p>
      )}
      <h4 style="margin:14px 0 6px">{t('tab.agents')}</h4>
      {v.agents.length ? v.agents.map((a) => <Agent key={a.name} a={a} />) : <p class="hint">{t('pv.noAgents')}</p>}
    </>
  )
}

function Agent({ a }: { a: PersonAgent }) {
  return (
    <details class="more">
      <summary>
        {a.title || a.name} <Tag tone={a.reachable ? 'ok' : ''}>{t(a.reachable ? 'pv.reachable' : 'pv.unreachable')}</Tag>
      </summary>
      <div class="wx">
        <table class="tbl">
          <thead>
            <tr>
              <th>{t('gwp.thing')}</th>
              <th>{t('dir.state')}</th>
              <th>{t('pv.why')}</th>
            </tr>
          </thead>
          <tbody>
            <Items title={t('perms.g.channels')} items={a.channels} />
            <Items title={t('gwp.models')} items={a.models} name={modelName} />
            {a.servers.flatMap((s) => [
              <Head key={s.name} title={s.name} note={[s.listedAt ? t('pv.listed', { when: ago(s.listedAt) }) : t('pv.neverListed'), s.perPerson ? t('pv.perPerson') : ''].filter(Boolean).join(' ')} />,
              ...s.tools.map((x) => <Row key={`${s.name}/${x.name}`} name={x.name} state={x.state} why={x.why} />),
            ])}
            <Items title={t('perms.g.skills')} items={a.skills} />
            <Items title={t('perms.g.knowledge')} items={a.knowledge} />
            <Items title={t('perms.g.client')} items={a.client} />
          </tbody>
        </table>
      </div>
      {a.controls.length ? (
        <details class="more">
          <summary>{t('pv.controls')}</summary>
          <ul class="checks">
            {a.controls.map((c) => (
              <li key={c.control}>
                <span>
                <b>{t(`ctl.${c.control}` as TextKey)}</b>: {c.mode} {c.from === 'default' ? null : <span class="s">({t(`pv.from.${c.from}` as TextKey)})</span>} {c.locked ? <Tag>{t('gwp.locked')}</Tag> : null}
                </span>
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </details>
  )
}

function Head({ title, note }: { title: string; note?: string }) {
  return (
    <tr>
      <th colSpan={3} scope="rowgroup">
        {title} {note ? <span class="s">{note}</span> : null}
      </th>
    </tr>
  )
}

function Items({ title, items, name = (n) => n }: { title: string; items: PersonItem[]; name?: (n: string) => string }) {
  if (!items.length) return null
  return (
    <>
      <Head title={title} />
      {items.map((x) => (
        <Row key={x.name} name={name(x.name)} state={x.on ? 'on' : 'off'} why={x.why} />
      ))}
    </>
  )
}

function Row({ name, state, why }: { name: string; state: 'on' | 'asks' | 'off'; why: PersonReason }) {
  return (
    <tr>
      <td style="overflow-wrap:anywhere">{name}</td>
      <td>
        <State state={state} />
      </td>
      <td class="s">{state === 'on' && why.from === 'default' ? t('pv.why.default') : whyText(why)}</td>
    </tr>
  )
}

/** What a console user may see and change (Access page). */
export function UserView({ u, onClose }: { u: ConsoleUser; onClose: () => void }) {
  const load = useLoad(() => consoleJson<ConsoleUserView>('POST', `/v1/console/users/${encodeURIComponent(u.id)}/view`), [u.id])
  const title = t('pv.userTitle', { name: u.name || u.email })
  return (
    <Modal label={title} onClose={onClose} cls="dlg gwrdlg wide">
      <h2>{title}</h2>
      <p class="hint">{t('pv.userSub')}</p>
      <Loads load={load} what={title}>
        {(v) => (
          <>
            <p>
              <Tag tone={v.entry === 'open' ? 'ok' : 'warn'} dot>
                {t(`pv.entry.${v.entry}`)}
              </Tag>{' '}
              {v.keptByDirectory ? t('pv.kept') : ''} {v.deploymentOwner ? t('pv.deployment') : ''}
            </p>
            {v.items.length ? (
              <div class="wx">
                <table class="tbl">
                  <thead>
                    <tr>
                      <th>{t('pv.where')}</th>
                      <th>{t('access.roles')}</th>
                      <th>{t('pv.may')}</th>
                      <th>{t('pv.why')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {v.items.map((x) => (
                      <tr key={x.slug}>
                        <td>
                          {x.name}
                          <div class="s">{t(`pv.kind.${x.kind}`)}</div>
                        </td>
                        <td>{x.role}</td>
                        <td class="s">{t(`pv.role.${x.role}`)}</td>
                        <td class="s">{x.from === '*' ? t('pv.role.every') : t('pv.role.here')}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p class="hint">{t('pv.nothing')}</p>
            )}
            <p class="hint">{t('pv.asOf', { when: ago(v.lastLoginAt) })}</p>
          </>
        )}
      </Loads>
      <div class="acts">
        <Btn onClick={onClose}>{t('common.close')}</Btn>
      </div>
    </Modal>
  )
}
