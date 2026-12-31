/** Whether what was read supports an answer: the outcome of a turn, for the conversation and the trace. */
import type { SourceCheckView } from '@client/core/types'

import { ms } from './format'
import { t, tn, type TextKey } from './i18n'
import { Part } from './panes'
import { Tag } from './ui'

const WHY = new Set(['none', 'contradicted', 'number', 'date', 'negation'])
const REASONS = new Set(['model', 'limit', 'protection', 'timeout', 'reply', 'error'])

export const whyText = (why: string) => t(`sc.why.${WHY.has(why) ? why : 'none'}` as TextKey)

/** The outcome in one tag: how many sentences no source supports, all of them supported, or not checked. */
export function SourceCheckTag({ x }: { x: SourceCheckView }) {
  if (x.status !== 'checked') return <Tag>{t('sc.notChecked')}</Tag>
  if (x.unsupported) return <Tag tone="warn">{tn('sc.unsupported', x.unsupported)}</Tag>
  return x.supported && !x.unchecked ? <Tag tone="ok">{t('sc.supported')}</Tag> : null
}

/** The outcome in full: the counts, why it was not checked, each unsupported sentence with its reason. */
export function SourceCheckPart({ x }: { x: SourceCheckView | null | undefined }) {
  if (!x) return null
  const kept = x.sentences.filter((s) => s.text)
  return (
    <Part title={t('sc.title')}>
      <p>
        {x.status === 'checked'
          ? t('sc.counts', { supported: x.supported, unsupported: x.unsupported, unchecked: x.unchecked })
          : t(`sc.reason.${REASONS.has(x.reason ?? '') ? x.reason : 'error'}` as TextKey)}
      </p>
      {kept.length ? (
        <ul class="notes" style="margin-top:10px">
          {kept.map((s, i) => (
            <li key={i}>
              <p>{s.text}</p>
              <small>{s.source ? t('sc.source', { why: whyText(s.why), n: s.source }) : whyText(s.why)}</small>
              {s.note ? <small>{t('sc.note', { note: s.note })}</small> : null}
            </li>
          ))}
        </ul>
      ) : x.unsupported ? (
        <p class="hint">{t('sc.noText')}</p>
      ) : null}
      {x.model ? <p class="hint">{t('sc.by', { model: x.model, time: ms(x.latencyMs) })}</p> : null}
    </Part>
  )
}
