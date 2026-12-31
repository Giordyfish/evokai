/**
 * The company's skills for people's coding tools: publishing with the check's findings in view, who gets them, the
 * versions, and how they reach the computers with Evokai Desktop.
 */
import { useRef, useState } from 'preact/hooks'

import type { CompanySkill, CompanySkillCheck, CompanySkillFile, CompanySkills, CompanySkillVersion, Gateway } from '@client/core/types'
import { describe } from '../api'
import { day } from '../format'
import { gateways, gwHref } from '../gateway'
import { rich, t, tn, type TextKey } from '../i18n'
import { Empty, sparkle, toast } from '../magic'
import { Pick } from '../pop'
import { skillFiles } from '../skillFiles'
import { useLoad } from '../state'
import { Btn, Field, Modal, Panel, Switch, Tag } from '../ui'
import { Loads } from './common'
import { SkillReader } from './SkillReader'

const TEMPLATE = (): CompanySkillFile[] => [{ path: 'SKILL.md', content: `---\nname: new-skill\ndescription: ${t('skills.tplDescription')}\n---\n${t('skills.tplBody')}\n` }]

export function GatewaySkills({ g }: { g: Gateway }) {
  const load = useLoad(() => gateways.skills.list(g.id), [g.id])
  const [editing, setEditing] = useState<{ skill: CompanySkill | null; files: CompanySkillFile[] } | null>(null)
  const [reading, setReading] = useState<{ skill: CompanySkill; version: CompanySkillVersion } | null>(null)
  const owner = g.role === 'owner'
  const act = async (what: Promise<unknown>) => {
    try {
      await what
      await load.reload()
    } catch (e) {
      toast(t('aiu.mcp.notSaved'), describe(e), null)
    }
  }
  const renew = async (s: CompanySkill) => {
    try {
      setEditing({ skill: s, files: (await gateways.skills.get(g.id, s.name)).files })
    } catch (e) {
      toast(t('csk.notRead'), describe(e), null)
    }
  }
  return (
    <Loads load={load} what={t('what.companySkills')}>
      {(c) => (
        <>
          <Panel
            title={t('csk.title')}
            actions={
              owner ? (
                <Btn sm kind="pri" onClick={() => setEditing({ skill: null, files: TEMPLATE() })}>
                  {t('csk.publish')}
                </Btn>
              ) : undefined
            }
          >
            <p class="hint">{t('csk.sub')}</p>
            <Field label={t('csk.install')} hint={t(c.install === 'auto' ? 'csk.autoSub' : 'csk.askSub')}>
              <Pick
                label={t('csk.install')}
                value={c.install}
                disabled={!owner}
                options={[
                  { value: 'ask', label: t('csk.ask') },
                  { value: 'auto', label: t('csk.auto') },
                ]}
                onChange={(v) => void act(gateways.skills.install(g.id, v))}
              />
            </Field>
          </Panel>
          {c.items.length ? (
            c.items.map((s) => <Skill key={s.name} g={g} s={s} owner={owner} act={act} read={(version) => setReading({ skill: s, version })} renew={() => void renew(s)} />)
          ) : (
            <Panel>
              <Empty k="ember">
                <b>{t('csk.empty')}</b>
                <br />
                {t('csk.emptyText')}
              </Empty>
            </Panel>
          )}
          {editing ? <Publish g={g} skill={editing.skill} start={editing.files} onClose={() => setEditing(null)} onSaved={load.reload} /> : null}
          {reading ? <Read g={g} skill={reading.skill} version={reading.version} onClose={() => setReading(null)} /> : null}
        </>
      )}
    </Loads>
  )
}

function Skill({ g, s, owner, act, read, renew }: { g: Gateway; s: CompanySkill; owner: boolean; act: (what: Promise<unknown>) => Promise<void>; read: (v: CompanySkillVersion) => void; renew: () => void }) {
  const [leaving, setLeaving] = useState(false)
  return (
    <Panel
      title={s.name}
      actions={
        <>
          <Tag>{t('csk.version', { n: s.version })}</Tag>
          {owner ? (
            <Btn sm onClick={renew}>
              {t('csk.newVersion')}
            </Btn>
          ) : null}
        </>
      }
    >
      <p>{s.description}</p>
      <Switch on={s.everyone} disabled={!owner} label={t('csk.everyone')} onChange={(everyone) => void act(gateways.skills.offer(g.id, s.name, { everyone }))} />
      {s.everyone ? null : (
        <p class="hint">
          {s.people.length ? t('csk.people', { names: s.people.join(', ') }) : t('csk.nobody')} {rich('csk.choose', { people: <a href={gwHref(g.slug)}>{t('gw.tab.people')}</a> })}
        </p>
      )}
      <details class="more">
        <summary>{tn('csk.versions', s.versions.length)}</summary>
        <div class="wx">
          <table class="tbl">
            <tbody>
              {s.versions.map((v) => (
                <tr key={v.version}>
                  <td>
                    <b>{t('csk.version', { n: v.version })}</b>
                    <div class="s">{t('csk.by', { who: v.by, date: day(v.at, true) })}</div>
                  </td>
                  <td>
                    {v.note}
                    {v.findings.length ? <div class="s">{t('csk.accepted', { files: v.findings.map((f) => f.path).join(', ') })}</div> : null}
                  </td>
                  <td class="r">
                    {v.version === s.version ? (
                      <Tag tone="ok" dot>
                        {t('csk.now')}
                      </Tag>
                    ) : owner ? (
                      <Btn sm onClick={() => void act(gateways.skills.offer(g.id, s.name, { version: v.version }))}>
                        {t('csk.offer')}
                      </Btn>
                    ) : null}{' '}
                    <Btn sm kind="ghost" onClick={() => read(v)}>
                      {t('csk.read')}
                    </Btn>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
      {owner ? (
        <Btn sm kind="ghost danger" onClick={() => setLeaving(true)}>
          {t('csk.withdraw')}
        </Btn>
      ) : null}
      {leaving ? (
        <Modal label={t('csk.withdrawAsk', { name: s.name })} onClose={() => setLeaving(false)} cls="dlg">
          <h2>{t('csk.withdrawAsk', { name: s.name })}</h2>
          <p>{t('csk.withdrawSub')}</p>
          <div class="acts">
            <Btn onClick={() => setLeaving(false)}>{t('common.cancel')}</Btn>
            <Btn kind="danger" onClick={() => void act(gateways.skills.withdraw(g.id, s.name)).then(() => setLeaving(false))}>
              {t('csk.withdraw')}
            </Btn>
          </div>
        </Modal>
      ) : null}
    </Panel>
  )
}

function Read({ g, skill, version, onClose }: { g: Gateway; skill: CompanySkill; version: CompanySkillVersion; onClose: () => void }) {
  const load = useLoad(() => gateways.skills.get(g.id, skill.name, version.version), [skill.name, version.version])
  const title = `${skill.name}, ${t('csk.version', { n: version.version })}`
  return (
    <Modal label={title} onClose={onClose} cls="dlg gwrdlg">
      <h2>{title}</h2>
      <Loads load={load} what={t('what.companySkills')} panel={false}>
        {(v) => <SkillReader files={v.files} runs={v.runs} />}
      </Loads>
      <div class="acts">
        <Btn onClick={onClose}>{t('common.close')}</Btn>
      </div>
    </Modal>
  )
}

/** Two steps: the files, then what the check found and what would run, with the publish button. */
function Publish({ g, skill, start, onClose, onSaved }: { g: Gateway; skill: CompanySkill | null; start: CompanySkillFile[]; onClose: () => void; onSaved: () => Promise<void> }) {
  const [files, setFiles] = useState(start)
  const [note, setNote] = useState('')
  const [everyone, setEveryone] = useState(skill?.everyone ?? false)
  const [found, setFound] = useState<CompanySkillCheck | null>(null)
  const [accept, setAccept] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const picker = useRef<HTMLInputElement>(null)
  const main = files.find((f) => f.path === 'SKILL.md')?.content ?? ''
  const others = files.filter((f) => f.path !== 'SKILL.md')
  const secret = !!found?.findings.some((f) => f.kind === 'secret')
  const other = !!skill && !!found && found.name !== skill.name
  const step = async (what: () => Promise<void>) => {
    setBusy(true)
    setError(null)
    try {
      await what()
    } catch (e) {
      setError(describe(e))
    } finally {
      setBusy(false)
    }
  }
  const pick = (list: FileList | null) =>
    step(async () => {
      if (!list?.length) return
      const read = await skillFiles([...list])
      if (read.notText.length) setError(t('csk.notText', { files: read.notText.join(', ') }))
      else if (!read.files.some((f) => f.path === 'SKILL.md')) setError(t('csk.noMain'))
      else setFiles(read.files)
    })
  const publish = (btn: Element) =>
    step(async () => {
      if (!found) return
      const r = await gateways.skills.publish(g.id, found.name, { files, note: note.trim(), everyone, accept })
      sparkle(btn)
      toast(t(r.changed ? 'csk.published' : 'csk.same'), `${r.name}, ${t('csk.version', { n: r.version })}`)
      onClose()
      await onSaved()
    })
  const title = skill ? t('csk.newOf', { name: skill.name }) : t('csk.publish')
  return (
    <Modal label={title} onClose={() => (busy ? undefined : onClose())} cls="dlg gwrdlg">
      <h2>{title}</h2>
      {found ? (
        <>
          <p>
            <b>{found.name}</b>: {found.description}
          </p>
          {found.findings.length ? (
            <div class={`callout ${secret ? 'bad' : 'warn'}`} role="alert">
              <div>
                <b>{t(secret ? 'csk.secret' : 'csk.look')}</b>
                <ul class="dkbul">
                  {found.findings.map((f) => (
                    <li key={`${f.path}/${f.kind}`}>
                      <code>{f.path}</code>: {t(`csk.f.${f.kind}` as TextKey)}
                    </li>
                  ))}
                </ul>
                {secret ? null : <Switch on={accept} label={t('csk.accept')} onChange={setAccept} />}
              </div>
            </div>
          ) : (
            <p class="hint">{t('csk.clean')}</p>
          )}
          <SkillReader files={files} runs={found.runs} />
          <Field label={t('csk.note')} id="csk-note">
            <input id="csk-note" class="in" value={note} maxLength={500} onInput={(e) => setNote(e.currentTarget.value)} />
          </Field>
          <Switch on={everyone} label={t('csk.everyone')} onChange={setEveryone} />
        </>
      ) : (
        <>
          <p class="hint">{t('csk.folderSub')}</p>
          <Btn sm onClick={() => picker.current?.click()}>
            {t('csk.folder')}
          </Btn>
          <input
            ref={(el) => {
              picker.current = el
              el?.setAttribute('webkitdirectory', '')
            }}
            type="file"
            hidden
            multiple
            onChange={(e) => {
              const el = e.currentTarget
              void pick(el.files).then(() => {
                el.value = ''
              })
            }}
          />
          <Field label="SKILL.md" id="csk-main">
            <textarea id="csk-main" class="in mono" style="min-height:260px" spellcheck={false} value={main} onInput={(e) => setFiles([{ path: 'SKILL.md', content: e.currentTarget.value }, ...others])} />
          </Field>
          {others.length ? (
            <ul class="gwrtools">
              {others.map((f) => (
                <li key={f.path}>
                  <code>{f.path}</code>
                  <Btn sm kind="ghost danger" onClick={() => setFiles(files.filter((x) => x !== f))}>
                    {t('skills.removeFile')}
                  </Btn>
                </li>
              ))}
            </ul>
          ) : null}
        </>
      )}
      {error || other ? (
        <p class="callout bad" role="alert">
          <span>{error ?? t('csk.otherName', { name: skill?.name ?? '' })}</span>
        </p>
      ) : null}
      <div class="acts">
        <Btn disabled={busy} onClick={found ? () => { setFound(null); setAccept(false) } : onClose}>
          {t(found ? 'csk.back' : 'common.cancel')}
        </Btn>
        {found ? (
          <Btn kind="pri" busy={busy ? t('common.saving') : false} disabled={secret || other || (found.findings.length > 0 && !accept)} onClick={(e) => void publish(e.currentTarget as Element)}>
            {t('csk.publish')}
          </Btn>
        ) : (
          <Btn kind="pri" busy={busy ? t('csk.checking') : false} onClick={() => void step(async () => setFound(await gateways.skills.check(g.id, files)))}>
            {t('csk.check')}
          </Btn>
        )}
      </div>
    </Modal>
  )
}

/** The skills of one person, besides those for everyone. */
export function PersonSkills({ g, value, onChange }: { g: Gateway; value: string[]; onChange: (v: string[]) => void }) {
  const load = useLoad<CompanySkills>(() => gateways.skills.list(g.id), [g.id])
  const items = load.data?.items ?? []
  if (!items.length) return null
  return (
    <Field label={t('csk.title')} hint={t('csk.personHint')}>
      <div style="display:grid;gap:8px">
        {items.map((s) => (
          <Switch key={s.name} on={s.everyone || value.includes(s.name)} disabled={s.everyone} label={s.everyone ? t('csk.forAll', { name: s.name }) : s.name} onChange={(on) => onChange(on ? [...value, s.name] : value.filter((x) => x !== s.name))} />
        ))}
      </div>
    </Field>
  )
}
