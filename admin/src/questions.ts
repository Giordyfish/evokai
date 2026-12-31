/** Pure helpers of the questions nobody could answer: why one is there, and the document written to answer it. */
import type { QuestionGroup, QuestionSignal, QuestionStatus } from '@client/core/types'

import { caseName } from './evals'
import { has, num, t, type TextKey } from './i18n'

export const STATUSES: readonly QuestionStatus[] = ['open', 'solved', 'ignored']

/** The list a page's address asks for (open when it says nothing, or something else). */
export const statusOf = (q: URLSearchParams): QuestionStatus => STATUSES.find((s) => s === q.get('status')) ?? 'open'

/** Why a question is there, in words (one a newer service added, as it is). */
export const signalText = (s: string): string => (has(`uq.sig.${s}`) ? t(`uq.sig.${s}` as TextKey) : s)

/** The reasons of a group, the most frequent first: «nothing found (3), thumbs down (1)». */
export function signalsText(x: Pick<QuestionGroup, 'signals'>): string {
  return (Object.entries(x.signals) as Array<[QuestionSignal, number]>)
    .sort(([, a], [, b]) => b - a)
    .map(([s, n]) => `${signalText(s)} (${num(n)})`)
    .join(', ')
}

/** What a group is called in the list: its latest question, or its draft's title when no question is left. */
export const groupTitle = (x: Pick<QuestionGroup, 'question' | 'draft'>): string => x.question || x.draft?.title || t('uq.onlyDraft')

/** The file a draft becomes in a base: the same group always writes the same file, never another document's. */
export function draftFile(groupId: string, title: string, text: string): { filename: string; text: string } {
  const head = title.trim()
  return { filename: `${caseName(head, [])}-${groupId.slice(0, 8)}.md`, text: `${head ? `# ${head}\n\n` : ''}${text.trim()}\n` }
}
