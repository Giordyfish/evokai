/** The person's own words on Evokai Desktop's Protection page: always to hide, and never to hide. */
import type { DesktopProtection } from '@client/core/types'
import { intlTag, t } from '../i18n'
import { Panel, Switch } from '../ui'
import { KeptWords } from './PersonalData'

type Words = DesktopProtection['words']

/** A placeholder as an answer shows it: without its brackets. */
export const inner = (name: string): string => name.replace(/^\[|\]$/g, '')

const same = (a: string, b: string): boolean => a.trim().toLowerCase() === b.trim().toLowerCase()
/** A word is in one list only: the last one it was written in. */
const without = (words: string[], other: string[]): string[] => words.filter((w) => !other.some((o) => same(o, w)))

interface Props {
  words: Words
  /** The person's own e-mail and name, in Claude Code. */
  yours: DesktopProtection['yours']
  by: string | null
  busy: boolean
  put: (body: Words) => Promise<void>
  leave: (on: boolean) => Promise<void>
}

export function WordsPanel({ words, yours, by, busy, put, leave }: Props) {
  return (
    <Panel title={t('dk.words')}>
      <KeptWords title={t('dk.words.hide')} hint={t('dk.words.hideHint')} least={3} disabled={busy} words={words.hide} above={[]} onChange={(next) => void put({ hide: next, never: by ? words.never : without(words.never, next) })} />
      {by ? (
        <p class="hint">{t('dk.words.co', { company: by })}</p>
      ) : (
        <KeptWords title={t('dk.words.never')} hint={t('dk.words.neverHint')} least={3} disabled={busy} words={words.never} above={[]} onChange={(next) => void put({ hide: without(words.hide, next), never: next })} />
      )}
      {by ? null : (
        <div class="dkswitch">
          <Switch on={yours.on} disabled={busy} aria={t('dk.yours')} onChange={(on) => void leave(on)} />
          <div>
            <b>{t('dk.yours')}</b>
            <p class="hint">{t('dk.yours.hint')}</p>
            <p class="hint">{yours.values.length ? t('dk.yours.now', { values: new Intl.ListFormat(intlTag(), { type: 'conjunction' }).format(yours.values) }) : t('dk.yours.none')}</p>
          </div>
        </div>
      )}
    </Panel>
  )
}
