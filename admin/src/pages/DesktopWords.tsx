/** The person's own words on Evokai Desktop's Protection page: always to hide, and never to hide. */
import type { DesktopProtection } from '@client/core/types'
import { t } from '../i18n'
import { Panel } from '../ui'
import { KeptWords } from './PersonalData'

type Words = DesktopProtection['words']

/** A placeholder as an answer shows it: without its brackets. */
export const inner = (name: string): string => name.replace(/^\[|\]$/g, '')

const same = (a: string, b: string): boolean => a.trim().toLowerCase() === b.trim().toLowerCase()
/** A word is in one list only: the last one it was written in. */
const without = (words: string[], other: string[]): string[] => words.filter((w) => !other.some((o) => same(o, w)))

export function WordsPanel({ words, by, busy, put }: { words: Words; by: string | null; busy: boolean; put: (body: Words) => Promise<void> }) {
  return (
    <Panel title={t('dk.words')}>
      <KeptWords title={t('dk.words.hide')} hint={t('dk.words.hideHint')} least={3} disabled={busy} words={words.hide} above={[]} onChange={(next) => void put({ hide: next, never: by ? words.never : without(words.never, next) })} />
      {by ? (
        <p class="hint">{t('dk.words.co', { company: by })}</p>
      ) : (
        <KeptWords title={t('dk.words.never')} hint={t('dk.words.neverHint')} least={3} disabled={busy} words={words.never} above={[]} onChange={(next) => void put({ hide: without(words.hide, next), never: next })} />
      )}
    </Panel>
  )
}
