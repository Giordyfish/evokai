/** The company's skills on a person's computer: read everything, then yes or no; or what its rule installed. */
import { useEffect, useState } from 'preact/hooks'

import type { DesktopSkill, DesktopSkills as View, DesktopSkillText } from '@client/core/types'
import { consoleJson, describe, EvokaiError } from '../api'
import { has, t, type TextKey } from '../i18n'
import { toast } from '../magic'
import { useLoad } from '../state'
import { Btn, Modal, Panel, Tag } from '../ui'
import { Loads } from './common'
import { toolName } from './GatewayRules'
import { SkillReader } from './SkillReader'

const PATH = '/v1/desktop/skills'
const TONE: Partial<Record<DesktopSkill['state'], 'ok' | 'warn' | 'bad'>> = { installed: 'ok', update: 'warn', offered: 'warn', failed: 'bad' }

const why = (e: unknown): string => {
  const key = e instanceof EvokaiError ? `dsk.e.${e.code}` : ''
  return has(key) ? t(key as TextKey) : describe(e)
}

export function DesktopSkills({ company }: { company: string }) {
  const load = useLoad(() => consoleJson<View>('GET', PATH), [])
  const [open, setOpen] = useState<DesktopSkill | null>(null)
  useEffect(() => {
    const id = setInterval(() => !document.hidden && void consoleJson<View>('GET', PATH).then(load.set, () => undefined), 15_000)
    return () => clearInterval(id)
  }, [])
  const v = load.data
  if (!v?.items.length) return null
  const refuse = async (s: DesktopSkill) => {
    try {
      load.set(await consoleJson<View>('DELETE', `${PATH}/${s.name}`))
    } catch (e) {
      toast(t('dsk.notDone'), why(e), null)
    }
  }
  return (
    <Panel title={t('dsk.title')} actions={<Tag>{t('dk.co.by', { company })}</Tag>}>
      {v.news.length ? (
        <p class="callout" role="status">
          <span>{t('dsk.news', { company, names: v.news.join(', ') })}</span>
          <span class="x">
            <Btn sm onClick={() => void consoleJson<View>('POST', `${PATH}/seen`).then(load.set, () => undefined)}>
              {t('dk.co.ok')}
            </Btn>
          </span>
        </p>
      ) : null}
      <p class="hint">{t(!v.readers ? 'dsk.noTools' : v.auto ? 'dsk.autoSub' : 'dsk.askSub')}</p>
      <ul class="dktools">
        {v.items.map((s) => (
          <li key={s.name}>
            <div>
              <b>{s.name}</b> <Tag tone={TONE[s.state]}>{t(`dsk.s.${s.state}`)}</Tag>
              <span class="dkline">{s.description}</span>
              {s.state === 'failed' ? <span class="dkline">{t(`dsk.e.${s.why || 'skill_not_written'}` as TextKey)}</span> : null}
              {s.state === 'theirs' ? <span class="dkline">{t('dsk.theirsSub')}</span> : null}
              {s.tools.length && s.state !== 'theirs' ? <span class="dkline">{s.tools.map((x) => toolName(x)).join(', ')}</span> : null}
            </div>
            <span style="display:inline-flex;gap:6px;flex-wrap:wrap">
              <Btn sm kind={s.state === 'offered' || s.state === 'update' ? 'pri' : 'ghost'} onClick={() => setOpen(s)}>
                {t('csk.read')}
              </Btn>
              {!v.auto && ['offered', 'update', 'installed'].includes(s.state) ? (
                <Btn sm kind="ghost" onClick={() => void refuse(s)}>
                  {t(s.state === 'offered' ? 'dsk.no' : 'dsk.remove')}
                </Btn>
              ) : null}
            </span>
          </li>
        ))}
      </ul>
      {open ? <Reading s={open} auto={v.auto} readers={v.readers} onClose={() => setOpen(null)} set={load.set} /> : null}
    </Panel>
  )
}

function Reading({ s, auto, readers, onClose, set }: { s: DesktopSkill; auto: boolean; readers: boolean; onClose: () => void; set: (v: View) => void }) {
  const load = useLoad(() => consoleJson<DesktopSkillText>('GET', `${PATH}/${s.name}?version=${s.version}`), [s.name, s.version])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const may = !auto && readers && !!load.data && ['offered', 'update', 'declined', 'failed'].includes(s.state)
  const install = async () => {
    if (!load.data) return
    setBusy(true)
    setError(null)
    try {
      set(await consoleJson<View>('PUT', `${PATH}/${s.name}`, { version: s.version, sha256: load.data.sha256 }))
      toast(t('dsk.installed'), s.name)
      onClose()
    } catch (e) {
      setError(why(e))
      setBusy(false)
    }
  }
  return (
    <Modal label={s.name} onClose={() => (busy ? undefined : onClose())} cls="dlg gwrdlg">
      <h2>
        {s.name}, {t('csk.version', { n: s.version })}
      </h2>
      <p>{s.description}</p>
      <Loads load={load} what={t('what.companySkills')} panel={false}>
        {(x) => <SkillReader files={x.files} runs={x.runs} />}
      </Loads>
      {error ? (
        <p class="callout bad" role="alert">
          <span>{error}</span>
        </p>
      ) : null}
      <div class="acts">
        <Btn disabled={busy} onClick={onClose}>
          {t('common.close')}
        </Btn>
        {may ? (
          <Btn kind="pri" busy={busy ? t('dsk.installing') : false} onClick={() => void install()}>
            {t(s.state === 'update' ? 'dsk.update' : 'dsk.install')}
          </Btn>
        ) : null}
      </div>
    </Modal>
  )
}
