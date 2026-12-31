/**
 * The rules on models of a gateway: in order, the first that fits a request sends it to another model, stops it or
 * lets it go. A request can be tried against the rules on screen before they are saved: it goes nowhere.
 */
import { useId, useState } from 'preact/hooks'

import type { Gateway, GatewayPerson, ModelRule, ModelRules as Saved, ModelRuleTrial } from '@client/core/types'
import { describe, root } from '../api'
import { gateways } from '../gateway'
import { num, rich, t, tn, type TextKey } from '../i18n'
import { sparkle, toast } from '../magic'
import { Pick } from '../pop'
import { useLoad } from '../state'
import { differs, useUnsaved } from '../unsaved'
import { Btn, Field, Icon, Modal, Panel, Seg, Switch, Tag } from '../ui'
import { Loads } from './common'
import { typeName } from './Desktop'
import { toolName, toolsOf } from './GatewayRules'

const FORMATS: ReadonlyArray<readonly [string, string]> = [
  ['anthropic', 'claude_code'],
  ['responses', 'codex'],
  ['gemini', 'gemini_cli'],
  ['completions', 'vibe'],
]
const NEW = (): ModelRule => ({ name: '', on: true, when: { data: [], people: [], tools: [], models: [], over_chars: null }, then: 'send', to: [''], subscriptions: 'refuse' })
const dataName = (kind: string): string => (['personal', 'secrets', 'unread'].includes(kind) ? t(`mr.data.${kind}` as TextKey) : typeName(kind))
const words = (s: string): string[] => [...new Set(s.split(/[\s,]+/).filter(Boolean))]

/** What a rule looks at, in one line. */
function conditions(r: ModelRule, people: readonly GatewayPerson[]): string {
  const name = (id: string) => people.find((p) => p.id === id)?.label ?? t('mr.gone')
  const parts = [
    r.when.data.length ? t('mr.if.data', { what: r.when.data.map(dataName).join(', ') }) : '',
    r.when.people.length ? t('mr.if.people', { who: r.when.people.map(name).join(', ') }) : '',
    r.when.tools.length ? t('mr.if.tools', { tools: r.when.tools.map((x) => toolName(x)).join(', ') }) : '',
    r.when.models.length ? t('mr.if.models', { models: r.when.models.join(', ') }) : '',
    r.when.over_chars ? t('mr.if.chars', { n: num(r.when.over_chars) }) : '',
  ].filter(Boolean)
  return parts.length ? parts.join(' · ') : t('mr.if.all')
}

export function ModelRules({ g }: { g: Gateway }) {
  const load = useLoad(() => gateways.modelRules.get(g.id), [g.id])
  const people = useLoad(() => gateways.people(g.id), [g.id])
  return (
    <Loads load={load} what={t('what.modelRules')}>
      {(saved) => <Rules key={JSON.stringify(saved.items)} g={g} saved={saved} people={(people.data?.items ?? []).filter((p) => !p.revoked)} onSaved={(v) => load.set(v)} />}
    </Loads>
  )
}

function Rules({ g, saved, people, onSaved }: { g: Gateway; saved: Saved; people: GatewayPerson[]; onSaved: (v: Saved) => void }) {
  const owner = g.role === 'owner'
  const [items, setItems] = useState<ModelRule[]>(saved.items)
  const [editing, setEditing] = useState<{ at: number; rule: ModelRule } | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const changed = owner && differs(items, saved.items)
  const save = async (e?: Event): Promise<boolean> => {
    const btn = e?.currentTarget as Element | undefined
    setBusy(true)
    setError(null)
    try {
      const next = await gateways.modelRules.put(g.id, items)
      sparkle(btn)
      toast(t('mr.saved'), g.name)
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
  const put = (rule: ModelRule) => {
    if (!editing) return
    setItems(editing.at < items.length ? items.map((r, i) => (i === editing.at ? rule : r)) : [...items, rule])
    setEditing(null)
  }
  return (
    <Panel
      title={t('mr.title')}
      changed={changed}
      style="margin-bottom:16px"
      actions={
        owner ? (
          <>
            <Btn sm onClick={() => setEditing({ at: items.length, rule: NEW() })}>
              {t('mr.add')}
            </Btn>
            <Btn sm kind="pri" check busy={busy ? t('common.saving') : false} disabled={!changed} onClick={(e) => void save(e)}>
              {t('common.save')}
            </Btn>
          </>
        ) : null
      }
    >
      <p class="hint">{t('mr.sub')}</p>
      <p class="hint">{t('mr.keys')}</p>
      {saved.readable ? null : (
        <p class="callout bad" role="alert">
          <span>{t('mr.unreadable')}</span>
        </p>
      )}
      {items.length ? (
        <ol class="mrules">
          {items.map((r, i) => (
            <li key={`${i}:${r.name}`} class={r.on ? '' : 'off'}>
              <div>
                <b>{r.name}</b>
                <div class="s">{conditions(r, people)}</div>
                <div>
                  {r.then === 'send' ? rich('mr.then.send', { model: <code>{r.to.join(', ')}</code> }) : t(r.then === 'refuse' ? 'mr.then.refuse' : 'mr.then.pass')}
                  {r.then === 'send' ? <div class="s">{t(r.subscriptions === 'refuse' ? 'mr.subs.refused' : 'mr.subs.passed')}</div> : null}
                </div>
                {r.then === 'send' ? <Reached rule={r} states={saved.models} /> : null}
              </div>
              {owner ? (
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
              ) : null}
            </li>
          ))}
        </ol>
      ) : (
        <p class="hint">{t('mr.none')}</p>
      )}
      {error ? (
        <p class="callout bad" role="alert">
          <span>{error}</span>
        </p>
      ) : null}
      {g.role === 'viewer' ? null : <Try g={g} items={items} draft={changed} people={people} />}
      {editing ? <Edit g={g} rule={editing.rule} data={saved.data} people={people} onClose={() => setEditing(null)} onDone={put} /> : null}
    </Panel>
  )
}

/** Which tools the saved models of a rule can answer, and why not the others. */
function Reached({ rule, states }: { rule: ModelRule; states: Saved['models'] }) {
  const known = rule.to.filter((m) => states[m])
  if (known.length !== rule.to.length) return null
  const missing = FORMATS.filter(([kind]) => known.every((m) => states[m]?.[kind]))
  const why = [...new Set(known.map((m) => states[m]?.anthropic ?? states[m]?.completions).filter((x) => x && x !== 'format'))]
  if (!missing.length) return null
  return (
    <div class="s">
      <Tag tone={missing.length === FORMATS.length ? 'bad' : 'warn'} dot>
        {missing.length === FORMATS.length ? t('mr.cannot') : t('mr.notFor', { tools: missing.map(([, tool]) => toolName(tool)).join(', ') })}
      </Tag>{' '}
      {why.map((x) => t(`mr.why.${x}` as TextKey)).join(' ')}
    </div>
  )
}

function Checks({ legend, hint, options, value, onChange }: { legend: string; hint?: string; options: ReadonlyArray<{ id: string; name: string }>; value: readonly string[]; onChange: (v: string[]) => void }) {
  return (
    <fieldset class="mrchecks">
      <legend class="lbl">{legend}</legend>
      <div>
        {options.map((x) => (
          <label key={x.id}>
            <input type="checkbox" checked={value.includes(x.id)} onChange={(e) => onChange(e.currentTarget.checked ? [...value, x.id] : value.filter((y) => y !== x.id))} />
            <span>{x.name}</span>
          </label>
        ))}
      </div>
      {hint ? <p class="hint">{hint}</p> : null}
    </fieldset>
  )
}

function Edit({ g, rule, data, people, onClose, onDone }: { g: Gateway; rule: ModelRule; data: readonly string[]; people: GatewayPerson[]; onClose: () => void; onDone: (r: ModelRule) => void }) {
  const [r, setR] = useState(rule)
  const [asked, setAsked] = useState(rule.when.models.join(', '))
  const [chars, setChars] = useState(rule.when.over_chars ? String(rule.when.over_chars) : '')
  const list = useId()
  const models = useLoad(() => root.models(), [])
  const when = (patch: Partial<ModelRule['when']>) => setR({ ...r, when: { ...r.when, ...patch } })
  const size = Number(chars.replace(/[\s.,]/g, ''))
  const badSize = chars.trim() !== '' && !(Number.isInteger(size) && size > 0)
  const to = r.to.map((x) => x.trim()).filter(Boolean)
  const ready = r.name.trim() !== '' && !badSize && (r.then !== 'send' || (to.length > 0 && to.every((x) => /^[^:\s]+:\S+$/.test(x))))
  const major = ['personal', 'secrets', 'unread']
  const done = () => onDone({ ...r, name: r.name.trim(), to: r.then === 'send' ? to : [], when: { ...r.when, models: words(asked), over_chars: chars.trim() ? size : null } })
  return (
    <Modal label={t('mr.rule')} onClose={onClose} cls="dlg gwrdlg">
      <h2>{t('mr.rule')}</h2>
      <Field label={t('common.name')} id="mr-name" hint={t('mr.nameHint')}>
        <input id="mr-name" class="in" maxLength={80} value={r.name} onInput={(e) => setR({ ...r, name: e.currentTarget.value })} />
      </Field>
      <h3>{t('mr.when')}</h3>
      <p class="hint">{t('mr.whenSub')}</p>
      <Checks legend={t('mr.data')} hint={t('mr.dataHint')} options={major.map((id) => ({ id, name: dataName(id) }))} value={r.when.data} onChange={(v) => when({ data: v })} />
      <details class="more" open={r.when.data.some((x) => !major.includes(x))}>
        <summary>{t('mr.oneKind')}</summary>
        <Checks legend={t('mr.kinds')} options={data.filter((x) => !major.includes(x)).map((id) => ({ id, name: dataName(id) }))} value={r.when.data} onChange={(v) => when({ data: v })} />
      </details>
      {people.length ? <Checks legend={t('mr.people')} options={people.map((p) => ({ id: p.id, name: p.label }))} value={r.when.people} onChange={(v) => when({ people: v })} /> : null}
      <Checks legend={t('mr.tools')} options={toolsOf(g.providers)} value={r.when.tools} onChange={(v) => when({ tools: v })} />
      <div class="grid g2">
        <Field label={t('mr.models')} id="mr-models" hint={t('mr.modelsHint')}>
          <input id="mr-models" class="in mono" placeholder="claude-opus-*" value={asked} onInput={(e) => setAsked(e.currentTarget.value)} />
        </Field>
        <Field label={t('mr.chars')} id="mr-chars" hint={t('mr.charsHint')} error={badSize ? t('mr.charsBad') : null}>
          <input id="mr-chars" class="in" inputMode="numeric" value={chars} onInput={(e) => setChars(e.currentTarget.value)} />
        </Field>
      </div>
      <h3>{t('mr.then')}</h3>
      <Seg options={['send', 'refuse', 'pass'] as const} value={r.then} label={t('mr.then')} labels={{ send: t('mr.do.send'), refuse: t('mr.do.refuse'), pass: t('mr.do.pass') }} onChange={(then) => setR({ ...r, then, to: r.to.length ? r.to : [''] })} />
      <p class="hint">{t(`mr.do.${r.then}Sub`)}</p>
      {r.then === 'send' ? (
        <>
          <Field label={t('mr.to')} hint={t('mr.toHint')}>
            <div class="mrto">
              {r.to.map((m, i) => (
                <div class="inrow" key={i}>
                  <input class="in mono" list={list} aria-label={t('mr.toN', { n: i + 1 })} placeholder="provider:model" maxLength={200} value={m} onInput={(e) => setR({ ...r, to: r.to.map((x, j) => (j === i ? e.currentTarget.value : x)) })} />
                  {r.to.length > 1 ? (
                    <Btn sm kind="ghost" label={t('mr.toRemove', { n: i + 1 })} onClick={() => setR({ ...r, to: r.to.filter((_, j) => j !== i) })}>
                      <Icon name="trash" />
                    </Btn>
                  ) : null}
                </div>
              ))}
              {r.to.length < 5 ? (
                <Btn sm onClick={() => setR({ ...r, to: [...r.to, ''] })}>
                  {t('mr.toAdd')}
                </Btn>
              ) : null}
              <datalist id={list}>
                {(models.data?.items ?? []).map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.label}
                  </option>
                ))}
              </datalist>
            </div>
          </Field>
          <Field label={t('mr.subs')} hint={t('mr.subsHint')}>
            <Seg options={['refuse', 'pass'] as const} value={r.subscriptions} label={t('mr.subs')} labels={{ refuse: t('mr.subs.refuse'), pass: t('mr.subs.pass') }} onChange={(subscriptions) => setR({ ...r, subscriptions })} />
          </Field>
        </>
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

/** What would happen to a request, by the rules on screen. */
function Try({ g, items, draft, people }: { g: Gateway; items: ModelRule[]; draft: boolean; people: GatewayPerson[] }) {
  const tools = toolsOf(g.providers)
  const [text, setText] = useState('')
  const [tool, setTool] = useState(tools[0]?.id ?? 'claude_code')
  const [model, setModel] = useState('')
  const [person, setPerson] = useState('')
  const [subscription, setSubscription] = useState(true)
  const [said, setSaid] = useState<ModelRuleTrial | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const ask = async () => {
    setBusy(true)
    setError(null)
    setSaid(null)
    try {
      setSaid(await gateways.modelRules.try(g.id, { text, tool, model: model.trim(), person: person || null, subscription, ...(draft ? { items } : {}) }))
    } catch (e) {
      setError(describe(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <details class="more">
      <summary>{t('mr.try')}</summary>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          void ask()
        }}
      >
        <p class="hint">{t(draft ? 'mr.try.draft' : 'mr.try.sub')}</p>
        <Field label={t('mr.try.text')} id="mr-try">
          <textarea id="mr-try" class="in" rows={3} maxLength={200_000} value={text} onInput={(e) => setText(e.currentTarget.value)} />
        </Field>
        <div class="grid g2">
          <Field label={t('gwr.tool')}>
            <Pick label={t('gwr.tool')} value={tool} options={tools.map((x) => ({ value: x.id, label: x.name }))} onChange={setTool} />
          </Field>
          <Field label={t('mr.try.model')} id="mr-try-model">
            <input id="mr-try-model" class="in mono" maxLength={120} value={model} onInput={(e) => setModel(e.currentTarget.value)} />
          </Field>
          <Field label={t('mr.try.person')}>
            <Pick label={t('mr.try.person')} value={person} options={[{ value: '', label: t('mr.try.anyone') }, ...people.map((p) => ({ value: p.id, label: p.label }))]} onChange={setPerson} />
          </Field>
          <Field label={t('mr.try.login')}>
            <Seg options={['subscription', 'key'] as const} value={subscription ? 'subscription' : 'key'} label={t('mr.try.login')} labels={{ subscription: t('mr.try.subscription'), key: 'API key' }} onChange={(v) => setSubscription(v === 'subscription')} />
          </Field>
        </div>
        <Btn sm type="submit" busy={busy ? t('mr.try.busy') : false} disabled={!text.trim()}>
          {t('mr.try.go')}
        </Btn>
      </form>
      <div aria-live="polite">{error ? <p class="hint bad">{error}</p> : said ? <Outcome said={said} /> : null}</div>
    </details>
  )
}

function Outcome({ said }: { said: ModelRuleTrial }) {
  const found = Object.entries(said.found).map(([k, n]) => `${dataName(k)} (${num(n)})`)
  return (
    <div class="mrout">
      <p>
        <Tag tone={said.outcome === 'refused' ? 'bad' : 'ok'} dot>
          {t(`mr.out.${said.outcome}`)}
        </Tag>{' '}
        {said.outcome === 'sent' ? <code>{said.model}</code> : null}
      </p>
      {said.message ? <p class="hint">{said.message}</p> : null}
      <p class="hint">{said.rule ? t('mr.out.rule', { name: said.rule }) : t('mr.out.noRule')}</p>
      {found.length ? <p class="hint">{t('mr.out.found', { what: found.join(', ') })}</p> : null}
      {said.subscriptionKept ? <p class="hint">{t('mr.out.kept')}</p> : null}
      {said.hides && said.outcome !== 'refused' ? <p class="hint">{t('mr.out.hides')}</p> : null}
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
