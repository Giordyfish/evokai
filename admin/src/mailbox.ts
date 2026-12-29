/** How a mailbox a workflow watches is, in words: its state, why it is not read, what started nothing. */
import type { MailboxWatch } from '@client/core/types'

import { has, t } from './i18n'
import type { Tone } from './ui'

export function mailboxText(w: MailboxWatch | null | undefined): { tone: Tone; text: string; why: string | null } {
  if (!w || w.status === 'new') return { tone: '', text: t('mbx.new'), why: null }
  if (w.status === 'held') return { tone: 'warn', text: t('mbx.held'), why: t('mbx.heldWhy') }
  if (w.status === 'error') {
    const key = `mbx.why.${w.errorCode}`
    return { tone: 'bad', text: t('mbx.down'), why: has(key) ? t(key) : t('mbx.why.other') }
  }
  return { tone: 'ok', text: t('mbx.ok'), why: null }
}

/** Why messages started nothing, most frequent first. */
export const skippedText = (w: MailboxWatch): string =>
  Object.entries(w.skipped)
    .sort((a, b) => b[1] - a[1])
    .map(([reason, n]) => {
      const key = `mbx.skip.${reason}`
      return `${has(key) ? t(key) : reason} ${n}`
    })
    .join(', ')
