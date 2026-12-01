/**
 * Wait phrases: what an agent says while the person waits for its answer in voice mode. The agent editor and the
 * application settings share this form; every field left empty is inherited (agent, application, deployment).
 */
import { useState } from 'preact/hooks'

import type { Application, WaitPhrases } from '@client/core/types'
import { num, t, type TextKey } from './i18n'
import { Btn, DevNote, Field, Seg, Tag } from './ui'

/** What a level inherits: every setting filled in, the phrases by language. */
export interface WaitInherited {
  enabled: boolean
  answer_after_ms: number
  tool_after_ms: number
  repeat_ms: number
  quiet_ms: number
  phrases: Record<string, string[]>
}

export const WAIT_TIMES = ['answer_after_ms', 'tool_after_ms', 'repeat_ms', 'quiet_ms'] as const
export type WaitTime = (typeof WAIT_TIMES)[number]

/** A language of the phrases: its ISO 639 code. */
export const LANGUAGE = /^[a-z]{2,3}$/

type Mode = 'inherit' | 'on' | 'off'

/** Each delay's label and help. */
const TIME_TEXT: Record<WaitTime, [TextKey, TextKey]> = {
  answer_after_ms: ['wait.answerAfter', 'wait.answerAfterHint'],
  tool_after_ms: ['wait.toolAfter', 'wait.toolAfterHint'],
  repeat_ms: ['wait.repeat', 'wait.repeatHint'],
  quiet_ms: ['wait.quiet', 'wait.quietHint'],
}

/** The value to save: the fields set, or null when the level sets nothing (it inherits all). */
export function waitValue(v: WaitPhrases | null | undefined): WaitPhrases | null {
  if (!v) return null
  const out: WaitPhrases = {}
  if (v.enabled != null) out.enabled = v.enabled
  for (const k of WAIT_TIMES) if (v[k] != null) out[k] = v[k]
  const phrases: Record<string, string[]> = {}
  for (const [lang, list] of Object.entries(v.phrases ?? {})) {
    const kept = [...new Set((list ?? []).map((p) => p.trim()).filter(Boolean))]
    if (kept.length) phrases[lang] = kept
  }
  if (Object.keys(phrases).length) out.phrases = phrases
  return Object.keys(out).length ? out : null
}

const DEPLOYMENT: WaitInherited = { enabled: true, answer_after_ms: 4500, tool_after_ms: 2500, repeat_ms: 10000, quiet_ms: 3000, phrases: {} }

/** What an application inherits: the deployment's settings (a service without them: its defaults). */
export function appInherits(a: Pick<Application, 'waitPhrasesDefault'>): WaitInherited {
  const d = a.waitPhrasesDefault
  if (!d) return DEPLOYMENT
  const out: WaitInherited = { ...DEPLOYMENT, phrases: d.phrases ?? {} }
  if (d.enabled != null) out.enabled = d.enabled
  for (const k of WAIT_TIMES) if (d[k] != null) out[k] = d[k]
  return out
}

/** What an agent inherits: its application's settings over the deployment's, phrase lists by language. */
export function agentInherits(a: Pick<Application, 'waitPhrasesDefault' | 'wait_phrases'>): WaitInherited {
  const base = appInherits(a)
  const own = a.wait_phrases ?? {}
  const out: WaitInherited = { ...base, phrases: { ...base.phrases, ...(own.phrases ?? {}) } }
  if (own.enabled != null) out.enabled = own.enabled
  for (const k of WAIT_TIMES) {
    const x = own[k]
    if (x != null) out[k] = x
  }
  return out
}

/** Seconds as a person types them («4,5» or «4.5») to milliseconds; empty is null (inherited). */
export function msOf(text: string): number | null | 'bad' {
  const s = text.trim().replace(',', '.')
  if (!s) return null
  const n = Number(s)
  return Number.isFinite(n) && n >= 0 ? Math.round(n * 1000) : 'bad'
}

/** Milliseconds as seconds for an input (the browser's decimal point). */
const seconds = (ms: number | null | undefined): string => (ms == null ? '' : String(ms / 1000))

/** The phrases typed in a box, one per line. */
export const linesOf = (text: string): string[] => text.split('\n').map((l) => l.trim()).filter(Boolean)

/**
 * The form. `level` picks the wording: an agent inherits from its application, an application from the deployment.
 */
export function WaitPhrasesForm(p: {
  value: WaitPhrases | null | undefined
  inherited: WaitInherited
  level: 'agent' | 'app'
  onChange: (v: WaitPhrases | null) => void
}) {
  const v = p.value ?? {}
  const [newLang, setNewLang] = useState('')
  // What is typed stays as typed (blank lines while writing); the value keeps the phrases only.
  const [lines, setLines] = useState<Record<string, string>>(() =>
    Object.fromEntries(Object.entries(v.phrases ?? {}).map(([lang, list]) => [lang, (list ?? []).join('\n')])),
  )
  const [badLang, setBadLang] = useState(false)
  const [texts, setTexts] = useState<Partial<Record<WaitTime, string>>>(() =>
    Object.fromEntries(WAIT_TIMES.map((k) => [k, seconds(v[k])])),
  )
  const set = (patch: Partial<WaitPhrases>) => p.onChange(waitValue({ ...v, ...patch }))
  const mode: Mode = v.enabled == null ? 'inherit' : v.enabled ? 'on' : 'off'
  const from = p.level === 'agent' ? t('wait.fromApp') : t('wait.fromServer')
  const inheritedOn = p.inherited.enabled ? t('wait.on') : t('wait.off')
  const on = v.enabled ?? p.inherited.enabled
  const langs = [...new Set([...Object.keys(p.inherited.phrases), ...Object.keys(lines)])].sort()
  const setTime = (k: WaitTime, text: string) => {
    setTexts({ ...texts, [k]: text })
    const ms = msOf(text)
    if (ms !== 'bad') set({ [k]: ms })
  }
  const setPhrases = (lang: string, text: string) => {
    const all = { ...lines, [lang]: text }
    setLines(all)
    set({ phrases: Object.fromEntries(Object.entries(all).map(([l, x]) => [l, linesOf(x)])) })
  }
  const addLang = () => {
    const lang = newLang.trim().toLowerCase()
    if (!LANGUAGE.test(lang)) return setBadLang(true)
    setBadLang(false)
    setNewLang('')
    if (!langs.includes(lang)) setLines({ ...lines, [lang]: '' })
  }
  return (
    <div>
      <Field
        label={t('wait.title')}
        hint={
          <>
            {t('wait.hint')}
            <DevNote>{p.level === 'agent' ? t('wait.devAgent') : t('wait.devApp')}</DevNote>
          </>
        }
      >
        <Seg<Mode>
          options={['inherit', 'on', 'off']}
          value={mode}
          onChange={(m) => set({ enabled: m === 'inherit' ? null : m === 'on' })}
          labels={{ inherit: t('wait.inherit', { from, value: inheritedOn }), on: t('wait.on'), off: t('wait.off') }}
        />
      </Field>
      {on ? (
        <>
          <div class="grid g2" style="gap:0 14px">
            {WAIT_TIMES.map((k) => (
              <Field key={k} label={t(TIME_TEXT[k][0])} hint={t(TIME_TEXT[k][1], { from })} id={`wait-${p.level}-${k}`}>
                <div class="affix">
                  <input
                    id={`wait-${p.level}-${k}`}
                    class="in num"
                    inputMode="decimal"
                    value={texts[k] ?? ''}
                    placeholder={num(p.inherited[k] / 1000)}
                    onInput={(e) => setTime(k, e.currentTarget.value)}
                  />
                  <span>{t('wait.seconds')}</span>
                </div>
                {msOf(texts[k] ?? '') === 'bad' ? (
                  <p class="hint" style="color:var(--s-bad)">
                    {t('wait.badSeconds')}
                  </p>
                ) : null}
              </Field>
            ))}
          </div>
          <Field label={t('wait.phrases')} hint={t('wait.phrasesHint', { from })}>
            {langs.map((lang) => {
              return (
                <div key={lang} style="display:grid;grid-template-columns:56px 1fr;gap:10px;margin-bottom:8px;align-items:start">
                  <Tag>{lang}</Tag>
                  <textarea
                    class="in"
                    aria-label={t('wait.phrasesOf', { lang })}
                    style="min-height:84px;font:14px/1.5 var(--ui)"
                    value={lines[lang] ?? ''}
                    placeholder={(p.inherited.phrases[lang] ?? []).join('\n')}
                    onInput={(e) => setPhrases(lang, e.currentTarget.value)}
                  />
                </div>
              )
            })}
            <div style="display:flex;gap:8px;align-items:center">
              <input
                class="in mono"
                style="max-width:120px"
                value={newLang}
                placeholder={t('wait.langPh')}
                aria-label={t('wait.addLang')}
                onInput={(e) => setNewLang(e.currentTarget.value)}
              />
              <Btn sm onClick={addLang}>
                {t('wait.addLang')}
              </Btn>
            </div>
            {badLang ? (
              <p class="hint" style="color:var(--s-bad)">
                {t('wait.badLang')}
              </p>
            ) : null}
          </Field>
        </>
      ) : null}
    </div>
  )
}
