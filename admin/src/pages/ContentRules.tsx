/**
 * The rules on models of an application: which models may receive what a request holds. The chain of an agent goes on
 * with the ones a rule allows. A text can be tried against the rules on screen before they are saved: it goes nowhere.
 */
import { useId, useState } from 'preact/hooks'

import type { AppModelRule, AppModelRules, AppModelRuleTrial, ConsoleApplication } from '@client/core/types'
import { describe, forApp, root } from '../api'
import { num, rich, t, tn, type TextKey } from '../i18n'
import { sparkle, toast } from '../magic'
import { useLoad } from '../state'
import { differs, useUnsaved } from '../unsaved'
import { Btn, Field, Icon, Modal, Panel, Seg, Switch, Tag } from '../ui'
import { Checks, Loads } from './common'
import { typeName } from './Desktop'

const MAJOR = ['personal', 'secrets', 'unread']
const MAX_TARGETS = 20
const NEW = (): AppModelRule => ({ name: '', on: true, when: { data: [], models: [], over_chars: null }, then: 'only', to: [] })
const dataName = (kind: string): string => (MAJOR.includes(kind) ? t(`mr.data.${kind}` as TextKey) : typeName(kind))
const words = (s: string): string[] => [...new Set(s.split(/[\s,]+/).filter(Boolean))]
const lines = (s: string): string[] => [...new Set(s.split(/[\n,]+/).map((x) => x.trim()).filter(Boolean))]

/** What a rule looks at, in one line. */
function conditions(r: AppModelRule): string {
  const parts = [
    r.when.data.length ? t('mr.if.data', { what: r.when.data.map(dataName).join(', ') }) : '',
    r.when.models.length ? t('cr.if.models', { models: r.when.models.join(', ') }) : '',
    r.when.over_chars ? t('mr.if.chars', { n: num(r.when.over_chars) }) : '',
  ].filter(Boolean)
  return parts.length ? parts.join(' · ') : t('mr.if.all')
}

/** The application's rules on models, on the Permissions page. */
export function ContentRulesPanel({ app }: { app: ConsoleApplication }) {
  const load = useLoad(() => forApp(app.id).admin.modelRules.get(), [app.id])
  return (
    <Loads load={load} what={t('what.modelRules')}>
      {(saved) => <Rules key={JSON.stringify(saved.items)} app={app} saved={saved} onSaved={(v) => load.set(v)} />}
    </Loads>
  )
}

function Rules({ app, saved, onSaved }: { app: ConsoleApplication; saved: AppModelRules; onSaved: (v: AppModelRules) => void }) {
  const [items, setItems] = useState<AppModelRule[]>(saved.items)
  const [editing, setEditing] = useState<{ at: number; rule: AppModelRule } | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const changed = differs(items, saved.items)
  const save = async (e?: Event): Promise<boolean> => {
    const btn = e?.currentTarget as Element | undefined
    setBusy(true)
    setError(null)
    try {
      const next = await forApp(app.id).admin.modelRules.put(items)
      sparkle(btn)
      toast(t('mr.saved'), app.name)
      onSaved(next)
      return true
    } catch (err) {
      setError(describe(err))
      return false
    } finally {
      setBusy(false)
    }
  }
  useUnsaved(changed, { label: t('mr.title'), save: () => save(), discard: () => setItems(saved.items) })
  const move = (at: number, by: number) => {
    const next = [...items]
    next.splice(at + by, 0, ...next.splice(at, 1))
    setItems(next)
  }
  const put = (rule: AppModelRule) => {
    if (!editing) return
    setItems(editing.at < items.length ? items.map((r, i) => (i === editing.at ? rule : r)) : [...items, rule])
    setEditing(null)
  }
  return (
    <Panel
      title={t('mr.title')}
      changed={changed}
      actions={
        <>
          <Btn sm onClick={() => setEditing({ at: items.length, rule: NEW() })}>
            {t('mr.add')}
          </Btn>
          <Btn sm kind="pri" check busy={busy ? t('common.saving') : false} disabled={!changed} onClick={(e) => void save(e)}>
            {t('common.save')}
          </Btn>
        </>
      }
    >
      <p class="hint">{t('cr.sub')}</p>
      <p class="hint">{t('cr.scope')}</p>
      {saved.readable ? null : (
        <p class="callout bad" role="alert">
          <span>{t('cr.unreadable')}</span>
        </p>
      )}
      {items.length ? (
        <ol class="mrules">
          {items.map((r, i) => (
            <li key={`${i}:${r.name}`} class={r.on ? '' : 'off'}>
              <div>
                <b>{r.name}</b>
                <div class="s">{conditions(r)}</div>
                <div>{r.then === 'only' ? rich('cr.then.only', { models: <code>{r.to.join(', ')}</code> }) : t(r.then === 'refuse' ? 'cr.then.refuse' : 'cr.then.pass')}</div>
              </div>
              <div class="mract">
                <Switch on={r.on} aria={t('mr.onOf', { name: r.name })} onChange={(on) => setItems(items.map((x, j) => (j === i ? { ...x, on } : x)))} />
                <Btn sm kind="ghost" label={t('mr.up', { name: r.name })} disabled={i === 0} onClick={() => move(i, -1)}>
                  <Icon name="up" />
                </Btn>
                <Btn sm kind="ghost" label={t('mr.down', { name: r.name })} disabled={i === items.length - 1} onClick={() => move(i, 1)}>
                  <Icon name="down" />
                </Btn>
                <Btn sm kind="ghost" label={t('mr.editOf', { name: r.name })} onClick={() => setEditing({ at: i, rule: r })}>
                  <Icon name="pencil" />
                </Btn>
                <Btn sm kind="ghost danger" label={t('mr.removeOf', { name: r.name })} onClick={() => setItems(items.filter((_, j) => j !== i))}>
                  <Icon name="trash" />
                </Btn>
              </div>
            </li>
          ))}
        </ol>
      ) : (
        <p class="hint">{t('cr.none')}</p>
      )}
      {error ? (
        <p class="callout bad" role="alert">
          <span>{error}</span>
        </p>
      ) : null}
      <Try app={app} items={items} draft={changed} />
      {editing ? <Edit rule={editing.rule} data={saved.data} onClose={() => setEditing(null)} onDone={put} /> : null}
    </Panel>
  )
}

function Edit({ rule, data, onClose, onDone }: { rule: AppModelRule; data: readonly string[]; onClose: () => void; onDone: (r: AppModelRule) => void }) {
  const [r, setR] = useState(rule)
  const [asked, setAsked] = useState(rule.when.models.join(', '))
  const [targets, setTargets] = useState(rule.to.join('\n'))
  const [chars, setChars] = useState(rule.when.over_chars ? String(rule.when.over_chars) : '')
  const when = (patch: Partial<AppModelRule['when']>) => setR({ ...r, when: { ...r.when, ...patch } })
  const size = Number(chars.replace(/[\s.,]/g, ''))
  const badSize = chars.trim() !== '' && !(Number.isInteger(size) && size > 0)
  const to = lines(targets)
  const badTo = to.some((x) => /\s/.test(x)) || to.length > MAX_TARGETS
  const ready = r.name.trim() !== '' && !badSize && (r.then !== 'only' || (to.length > 0 && !badTo))
  const done = () => onDone({ ...r, name: r.name.trim(), to: r.then === 'only' ? to : [], when: { ...r.when, models: words(asked), over_chars: chars.trim() ? size : null } })
  return (
    <Modal label={t('mr.rule')} onClose={onClose} cls="dlg gwrdlg">
      <h2>{t('mr.rule')}</h2>
      <Field label={t('common.name')} id="cr-name" hint={t('cr.nameHint')}>
        <input id="cr-name" class="in" maxLength={80} value={r.name} onInput={(e) => setR({ ...r, name: e.currentTarget.value })} />
      </Field>
      <h3>{t('mr.when')}</h3>
      <p class="hint">{t('mr.whenSub')}</p>
      <Checks legend={t('mr.data')} hint={t('cr.dataHint')} options={MAJOR.map((id) => ({ id, name: dataName(id) }))} value={r.when.data} onChange={(v) => when({ data: v })} />
      <details class="more" open={r.when.data.some((x) => !MAJOR.includes(x))}>
        <summary>{t('mr.oneKind')}</summary>
        <Checks legend={t('mr.kinds')} options={data.filter((x) => !MAJOR.includes(x)).map((id) => ({ id, name: dataName(id) }))} value={r.when.data} onChange={(v) => when({ data: v })} />
      </details>
      <div class="grid g2">
        <Field label={t('cr.models')} id="cr-models" hint={t('cr.modelsHint')}>
          <input id="cr-models" class="in mono" placeholder="provider:*" value={asked} onInput={(e) => setAsked(e.currentTarget.value)} />
        </Field>
        <Field label={t('mr.chars')} id="cr-chars" hint={t('cr.charsHint')} error={badSize ? t('mr.charsBad') : null}>
          <input id="cr-chars" class="in" inputMode="numeric" value={chars} onInput={(e) => setChars(e.currentTarget.value)} />
        </Field>
      </div>
      <h3>{t('mr.then')}</h3>
      <Seg options={['only', 'refuse', 'pass'] as const} value={r.then} label={t('mr.then')} labels={{ only: t('cr.do.only'), refuse: t('cr.do.refuse'), pass: t('mr.do.pass') }} onChange={(then) => setR({ ...r, then })} />
      <p class="hint">{t(r.then === 'only' ? 'cr.do.onlySub' : r.then === 'refuse' ? 'cr.do.refuseSub' : 'mr.do.passSub')}</p>
      {r.then === 'only' ? (
        <Field label={t('cr.to')} id="cr-to" hint={t('cr.toHint')} error={badTo ? t('cr.toBad') : null}>
          <textarea id="cr-to" class="in mono" style="min-height:96px" placeholder="provider:model" value={targets} onInput={(e) => setTargets(e.currentTarget.value)} />
        </Field>
      ) : null}
      <div class="acts">
        <Btn kind="ghost" onClick={onClose}>
          {t('common.cancel')}
        </Btn>
        <Btn kind="pri" disabled={!ready} onClick={done}>
          {t('mr.done')}
        </Btn>
      </div>
    </Modal>
  )
}

/** What would happen to a text, by the rules on screen. */
function Try({ app, items, draft }: { app: ConsoleApplication; items: AppModelRule[]; draft: boolean }) {
  const [text, setText] = useState('')
  const [model, setModel] = useState('')
  const [unread, setUnread] = useState(false)
  const [said, setSaid] = useState<AppModelRuleTrial | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const list = useId()
  const models = useLoad(() => root.models(), [])
  const ask = async () => {
    setBusy(true)
    setError(null)
    setSaid(null)
    try {
      setSaid(await forApp(app.id).admin.modelRules.try({ text, model: model.trim(), unread, ...(draft ? { items } : {}) }))
    } catch (e) {
      setError(describe(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <details class="more">
      <summary>{t('cr.try')}</summary>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          void ask()
        }}
      >
        <p class="hint">{t(draft ? 'mr.try.draft' : 'mr.try.sub')}</p>
        <Field label={t('cr.try.text')} id="cr-try">
          <textarea id="cr-try" class="in" style="min-height:96px" maxLength={200_000} value={text} onInput={(e) => setText(e.currentTarget.value)} />
        </Field>
        <Field label={t('cr.try.model')} id="cr-try-model">
          <input id="cr-try-model" class="in mono" list={list} maxLength={200} placeholder="provider:model" value={model} onInput={(e) => setModel(e.currentTarget.value)} />
          <datalist id={list}>
            {(models.data?.items ?? []).map((m) => (
              <option key={m.id} value={m.id}>
                {m.label}
              </option>
            ))}
          </datalist>
        </Field>
        <label class="check">
          <input type="checkbox" checked={unread} onChange={(e) => setUnread(e.currentTarget.checked)} /> <span>{t('cr.try.unread')}</span>
        </label>
        <Btn sm type="submit" busy={busy ? t('mr.try.busy') : false} disabled={!model.trim() || !(text.trim() || unread)}>
          {t('mr.try.go')}
        </Btn>
      </form>
      <div aria-live="polite">{error ? <p class="hint bad">{error}</p> : said ? <Outcome said={said} /> : null}</div>
    </details>
  )
}

function Outcome({ said }: { said: AppModelRuleTrial }) {
  const found = Object.entries(said.found).map(([k, n]) => `${dataName(k)} (${num(n)})`)
  return (
    <div class="mrout">
      <p>
        <Tag tone={said.outcome === 'refused' ? 'bad' : 'ok'} dot>
          {t(`cr.out.${said.outcome}`)}
        </Tag>
      </p>
      <p class="hint">{said.here ? t('cr.out.here') : said.rule ? t('mr.out.rule', { name: said.rule }) : t('mr.out.noRule')}</p>
      {found.length ? <p class="hint">{t('mr.out.found', { what: found.join(', ') })}</p> : null}
      {said.steps.length ? (
        <details class="more">
          <summary>{tn('mr.out.steps', said.steps.length)}</summary>
          <ul class="checks">
            {said.steps.map((s, i) => (
              <li key={i}>
                <b>{s.name}</b> <span class="s">{s.fits ? t('mr.step.fits') : t(`mr.step.${s.missed}` as TextKey)}</span>
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </div>
  )
}
