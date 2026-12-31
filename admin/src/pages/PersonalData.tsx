/**
 * How much personal data the model provider reads (`pii.model`): the level, the types, the declared fields, the words
 * never hidden and what happens when the local model cannot read a text. The settings JSON it is given stays the one
 * source of what is saved, so the same panel serves the application's policy and an agent's own.
 */
import { useId, useState } from 'preact/hooks'

import type { SecurityMode, SecurityPiiType, SecurityView } from '@client/core/types'
import { has, t, type TextKey } from '../i18n'
import { defaultPiiTypes, FIELD_AS_WRITTEN, ON_ERROR, type OnError, PII_LEVELS, type PiiLevel, piiModelIn, piiModelOf, UNSET, withPiiModel } from '../security'
import { Btn, Field, Panel, Seg, Tag } from '../ui'

export const typeName = (id: string): string => (has(`sec.pii.t.${id}`) ? t(`sec.pii.t.${id}` as TextKey) : id)

export function PersonalDataPanel({
  json,
  setJson,
  now,
  inherited,
  mode,
  extraTypes,
  localModel,
  pictures,
  readOnly,
}: {
  /** The settings JSON of this scope, and its setter. */
  json: string
  setJson: (v: string) => void
  /** The settings that apply now (without them, what this scope would inherit). */
  now: Record<string, unknown>
  /** The settings of the scopes above, when known: their fields and words are listed as inherited. */
  inherited?: Record<string, unknown>
  /** The mode of the control `pii.model`: nothing is hidden unless it is enforced. */
  mode?: SecurityMode
  extraTypes: SecurityPiiType[]
  localModel?: SecurityView['piiModel']
  /** Whether this deployment can read pictures. */
  pictures?: SecurityView['pictures']
  /** Everything is shown, nothing can be changed. */
  readOnly?: boolean
}) {
  const current = piiModelIn(json)
  const applies = piiModelOf(now)
  const above = piiModelOf(inherited ?? {})
  const set = (patch: Parameters<typeof withPiiModel>[1]) => {
    const next = withPiiModel(json, patch)
    if (next !== null) setJson(next)
  }
  const nowLevel = applies.level ?? 'basic'
  const title = t('sec.pii.title')
  const tag = <Tag tone={nowLevel === 'basic' ? '' : 'ok'}>{t('sec.pii.now', { name: t(`sec.pii.level.${nowLevel}`) })}</Tag>
  if (!current)
    return (
      <Panel title={title} actions={tag}>
        <p class="hint">{t('sec.pii.sub')}</p>
        <p class="hint" style="color:var(--s-bad)">
          {t('sec.pii.invalidJson')}
        </p>
      </Panel>
    )

  const level = current.level ?? nowLevel
  const shown = extraTypes.filter((x) => level === 'strong' || !x.strongOnly)
  const chosen = new Set(current.types ?? above.types ?? defaultPiiTypes(extraTypes, level))
  const toggle = (id: string) => {
    if (chosen.has(id)) chosen.delete(id)
    else chosen.add(id)
    set({ types: extraTypes.map((x) => x.id).filter((x) => chosen.has(x)) })
  }
  const levelLabels = { [UNSET]: t('sec.inherit'), ...Object.fromEntries(PII_LEVELS.map((l) => [l, t(`sec.pii.level.${l}`)])) } as Record<PiiLevel | typeof UNSET, string>
  const onErrorLabels = { [UNSET]: t('sec.inherit'), open: t('sec.pii.onError.open'), closed: t('sec.pii.onError.closed') } as Record<OnError | typeof UNSET, string>

  return (
    <Panel tour="sec-pii" title={title} actions={tag}>
      <p class="hint" style="margin-bottom:14px">
        {t('sec.pii.sub')}
      </p>
      <fieldset class="bare" disabled={readOnly}>
        <Field label={t('sec.pii.level')} hint={t(`sec.pii.d.${level}`)}>
          <Seg options={[UNSET, ...PII_LEVELS] as const} value={current.level ?? UNSET} labels={levelLabels} onChange={(v) => set({ level: v === UNSET ? null : v })} />
        </Field>
        {level !== 'basic' && mode && mode !== 'enforce' ? (
          <p class="hint" style="color:var(--s-warn);margin-bottom:14px">
            {t('sec.pii.notEnforced', { mode: t(`mode.${mode}`) })}
          </p>
        ) : null}
        {level === 'strong' && localModel ? (
          <div style="margin:0 0 14px">
            <span class="lbl">{t('sec.pii.localModel')}</span>{' '}
            <Tag tone={localModel.available ? 'ok' : 'warn'} dot>
              {localModel.available ? t('sec.pii.available') : t('sec.pii.unavailable')}
            </Tag>
            {localModel.available ? null : <p class="hint">{t('sec.pii.missing')}</p>}
            <Reason text={localModel.reason} />
          </div>
        ) : null}
        {level === 'basic' ? null : (
          <>
            <fieldset style="border:0;padding:0;margin:0 0 14px;min-width:0">
              <legend class="lbl">{t('sec.pii.types')}</legend>
              <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,220px),1fr));gap:8px 14px;margin:6px 0">
                {shown.map((x) => (
                  <label key={x.id} style="display:flex;gap:8px;align-items:baseline">
                    <input type="checkbox" style="accent-color:var(--vi)" checked={chosen.has(x.id)} onChange={() => toggle(x.id)} />
                    <span>{typeName(x.id)}</span>
                  </label>
                ))}
              </div>
              <p class="hint">{t('sec.pii.typesHint')}</p>
              {current.types ? (
                <Btn sm kind="ghost" onClick={() => set({ types: null })}>
                  {t('sec.pii.typesDefault')}
                </Btn>
              ) : null}
            </fieldset>
            <DeclaredFields fields={current.fields} above={above.fields} types={extraTypes} onChange={(fields) => set({ fields })} />
            <KeptWords words={current.keep} above={above.keep} onChange={(keep) => set({ keep })} />
          </>
        )}
        {level === 'strong' ? (
          <Field label={t('sec.pii.onError')} hint={t('sec.pii.onErrorHint', { now: onErrorLabels[applies.onError ?? 'open'] })}>
            <Seg options={[UNSET, ...ON_ERROR] as const} value={current.onError ?? UNSET} labels={onErrorLabels} onChange={(v) => set({ onError: v === UNSET ? null : v })} />
          </Field>
        ) : null}
        <Field label={t('sec.pii.pictures')} hint={t('sec.pii.picturesHint', { now: t(applies.pictures ? 'sec.pii.pictures.on' : 'sec.pii.pictures.off') })}>
          <Seg
            options={[UNSET, 'on', 'off'] as const}
            value={current.pictures === null ? UNSET : current.pictures ? 'on' : 'off'}
            labels={{ [UNSET]: t('sec.inherit'), on: t('sec.pii.pictures.on'), off: t('sec.pii.pictures.off') } as Record<'on' | 'off' | typeof UNSET, string>}
            onChange={(v) => set({ pictures: v === UNSET ? null : v === 'on' })}
          />
        </Field>
        {(current.pictures ?? applies.pictures) && pictures && !pictures.available ? (
          <div role="status" style="margin:0 0 14px">
            <Tag tone="warn" dot>
              {t('sec.pii.unavailable')}
            </Tag>
            <p class="hint">{t('sec.pii.picturesMissing')}</p>
            <Reason text={pictures.reason} />
          </div>
        ) : null}
      </fieldset>
    </Panel>
  )
}

/** Why the deployment cannot use something, in the service's words. */
function Reason({ text }: { text: string | null }) {
  return text ? (
    <div class="s mono" style="overflow-wrap:anywhere">
      {text}
    </div>
  ) : null
}

const ROW = 'display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:8px'

function TypeSelect({ value, types, label, onChange }: { value: string; types: SecurityPiiType[]; label: string; onChange: (v: string) => void }) {
  const known = [...types.map((x) => x.id), FIELD_AS_WRITTEN]
  return (
    <select class="in" style="flex:1 1 180px;width:auto;min-width:0" aria-label={label} value={value} onChange={(e) => onChange(e.currentTarget.value)}>
      {/* An identifier's type (a built-in or a declared one) can be written in the JSON: it is shown, not lost. */}
      {(known.includes(value) ? known : [value, ...known]).map((x) => (
        <option key={x} value={x}>
          {x === FIELD_AS_WRITTEN ? t('sec.pii.asWritten') : typeName(x)}
        </option>
      ))}
    </select>
  )
}

/** The fields whose values are always hidden: one row each, and one to add. */
function DeclaredFields(p: { fields: Record<string, string>; above: Record<string, string>; types: SecurityPiiType[]; onChange: (v: Record<string, string>) => void }) {
  const [name, setName] = useState('')
  const [kind, setKind] = useState('person_name')
  const id = useId()
  const add = () => {
    if (!name.trim()) return
    p.onChange({ ...p.fields, [name.trim()]: kind })
    setName('')
  }
  const without = (key: string) => Object.fromEntries(Object.entries(p.fields).filter(([k]) => k !== key))
  return (
    <div role="group" aria-labelledby={id} style="margin:0 0 14px">
      <span class="lbl" id={id}>
        {t('sec.pii.fields')}
      </span>
      <p class="hint">{t('sec.pii.fieldsHint')}</p>
      {Object.entries(p.above)
        .filter(([k]) => !(k in p.fields))
        .map(([k, v]) => (
          <div key={k} style={ROW}>
            <code style="flex:1 1 180px;overflow-wrap:anywhere">{k}</code>
            <span style="flex:1 1 180px">{v === FIELD_AS_WRITTEN ? t('sec.pii.asWritten') : typeName(v)}</span>
            <Tag>{t('sec.pii.fromAbove')}</Tag>
          </div>
        ))}
      {Object.entries(p.fields).map(([k, v]) => (
        <div key={k} style={ROW}>
          <code style="flex:1 1 180px;overflow-wrap:anywhere">{k}</code>
          <TypeSelect value={v} types={p.types} label={t('sec.pii.fieldType', { name: k })} onChange={(x) => p.onChange({ ...p.fields, [k]: x })} />
          <Btn sm label={t('sec.pii.remove', { name: k })} onClick={() => p.onChange(without(k))}>
            {t('ask.remove')}
          </Btn>
        </div>
      ))}
      <div style={ROW}>
        <input
          class="in mono"
          style="flex:1 1 180px;width:auto;min-width:0"
          spellcheck={false}
          value={name}
          placeholder={t('sec.pii.fieldName')}
          aria-label={t('sec.pii.fieldName')}
          onInput={(e) => setName(e.currentTarget.value)}
          onKeyDown={(e) => e.key === 'Enter' && (e.preventDefault(), add())}
        />
        <TypeSelect value={kind} types={p.types} label={t('sec.pii.fieldNewType')} onChange={setKind} />
        <Btn sm disabled={!name.trim()} onClick={add}>
          {t('sec.pii.add')}
        </Btn>
      </div>
    </div>
  )
}

/** Whether a word can be looked for on its own. */
const enough = (word: string, least: number): boolean => (word.match(/[\p{L}\p{N}]/gu)?.length ?? 0) >= least

/** The words a level never hides (or, under another title, any list of words). */
export function KeptWords(p: { words: string[]; above: string[]; title?: string; hint?: string; least?: number; disabled?: boolean; onChange: (v: string[]) => void }) {
  const [word, setWord] = useState('')
  const id = useId()
  const add = () => {
    const w = word.trim()
    if (!enough(w, p.least ?? 1)) return
    if (!p.words.includes(w)) p.onChange([...p.words, w])
    setWord('')
  }
  return (
    <div role="group" aria-labelledby={id} style="margin:0 0 14px">
      <span class="lbl" id={id}>
        {p.title ?? t('sec.pii.keep')}
      </span>
      <p class="hint">{p.hint ?? t('sec.pii.keepHint')}</p>
      {p.above
        .filter((w) => !p.words.includes(w))
        .map((w) => (
          <div key={w} style={ROW}>
            <span style="flex:1 1 180px;overflow-wrap:anywhere">{w}</span>
            <Tag>{t('sec.pii.fromAbove')}</Tag>
          </div>
        ))}
      {p.words.map((w) => (
        <div key={w} style={ROW}>
          <span style="flex:1 1 180px;overflow-wrap:anywhere">{w}</span>
          <Btn sm disabled={p.disabled} label={t('sec.pii.remove', { name: w })} onClick={() => p.onChange(p.words.filter((x) => x !== w))}>
            {t('ask.remove')}
          </Btn>
        </div>
      ))}
      <div style={ROW}>
        <input
          class="in"
          style="flex:1 1 180px;width:auto;min-width:0"
          value={word}
          placeholder={t('sec.pii.keepWord')}
          aria-label={p.title ? `${p.title}: ${t('sec.pii.keepWord')}` : t('sec.pii.keepWord')}
          maxLength={120}
          onInput={(e) => setWord(e.currentTarget.value)}
          onKeyDown={(e) => e.key === 'Enter' && (e.preventDefault(), add())}
        />
        <Btn sm disabled={p.disabled || !enough(word, p.least ?? 1)} onClick={add}>
          {t('sec.pii.add')}
        </Btn>
      </div>
    </div>
  )
}
