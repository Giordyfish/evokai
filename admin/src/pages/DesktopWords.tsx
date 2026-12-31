/**
 * The person's own words on Evokai Desktop's Protection page, in one place: always to hide, never to hide, and the values
 * they chose to send as they are from now on (known by their placeholders only).
 */
import { useState } from 'preact/hooks'

import type { DesktopProtection } from '@client/core/types'
import { consoleJson, describe } from '../api'
import { ago } from '../format'
import { t } from '../i18n'
import { Btn, Panel } from '../ui'
import { KeptWords } from './PersonalData'

type Words = DesktopProtection['words']
type Sent = DesktopProtection['decide']

/** A placeholder as an answer shows it: without its brackets. */
export const inner = (name: string): string => name.replace(/^\[|\]$/g, '')

const same = (a: string, b: string): boolean => a.trim().toLowerCase() === b.trim().toLowerCase()
/** A word is in one list only: the last one it was written in. */
const without = (words: string[], other: string[]): string[] => words.filter((w) => !other.some((o) => same(o, w)))

export function WordsPanel({ words, sent, by, busy, put, set }: { words: Words; sent: Sent['sent']; by: string | null; busy: boolean; put: (body: Words) => Promise<void>; set: (d: Sent) => void }) {
  const [error, setError] = useState<string | null>(null)
  const hide = (name: string) =>
    consoleJson<Sent>('PUT', '/v1/desktop/sent', { name, on: false }).then(set, (e) => setError(describe(e)))
  return (
    <Panel title={t('dk.words')}>
      <KeptWords title={t('dk.words.hide')} hint={t('dk.words.hideHint')} least={3} disabled={busy} words={words.hide} above={[]} onChange={(next) => void put({ hide: next, never: by ? words.never : without(words.never, next) })} />
      {by ? (
        <p class="hint">{t('dk.words.co', { company: by })}</p>
      ) : (
        <KeptWords title={t('dk.words.never')} hint={t('dk.words.neverHint')} least={3} disabled={busy} words={words.never} above={[]} onChange={(next) => void put({ hide: without(words.hide, next), never: next })} />
      )}
      {sent.length ? (
        <>
          <h3 class="dksent">{t('dk.decide.sent')}</h3>
          <ul class="dknamed">
            {sent.map((x) => (
              <li key={x.name}>
                <code>{inner(x.name)}</code>
                <small class="hint">{t('dk.decide.since', { when: ago(new Date(x.at * 1000).toISOString()) })}</small>
                <Btn sm onClick={() => void hide(x.name)} label={t('dk.decide.hideAgainOf', { name: inner(x.name) })}>
                  {t('dk.decide.hideAgain')}
                </Btn>
              </li>
            ))}
          </ul>
        </>
      ) : null}
      {error ? (
        <p class="hint bad" role="alert">
          {error}
        </p>
      ) : null}
    </Panel>
  )
}
