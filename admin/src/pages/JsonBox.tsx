/** «Advanced»: the same value as JSON, folded. What is typed here changes the form above, and the form changes this. */
import type { ComponentChildren } from 'preact'
import { useEffect, useId, useState } from 'preact/hooks'

import { t } from '../i18n'
import { Field } from '../ui'
import { differs } from '../unsaved'

type Json = Record<string, unknown>

/** The object a text holds, or null when it holds none. */
export function objectIn(text: string): Json | null {
  try {
    const v: unknown = text.trim() ? JSON.parse(text) : {}
    return v && typeof v === 'object' && !Array.isArray(v) ? (v as Json) : null
  } catch {
    return null
  }
}

export function JsonBox(p: { value: Json; onChange: (v: Json) => void; disabled?: boolean; hint?: ComponentChildren; label?: string }) {
  const id = useId()
  const [text, setText] = useState(() => JSON.stringify(p.value, null, 2))
  const bad = objectIn(text) === null
  useEffect(() => {
    const now = objectIn(text)
    if (now === null || differs(now, p.value)) setText(JSON.stringify(p.value, null, 2))
    // The text follows the form; what is typed here is already in the value.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [JSON.stringify(p.value)])
  return (
    <details class="more">
      <summary>{p.label ?? t('inh.advanced')}</summary>
      <Field label={t('inh.asJson')} id={id} hint={p.hint ?? t('inh.asJsonHint')} error={bad ? t('inh.badJson') : undefined}>
        <textarea
          id={id}
          class="in mono"
          rows={8}
          spellcheck={false}
          value={text}
          readOnly={p.disabled}
          aria-invalid={bad ? 'true' : undefined}
          onInput={(e) => {
            const next = e.currentTarget.value
            setText(next)
            const v = objectIn(next)
            if (v) p.onChange(v)
          }}
        />
      </Field>
    </details>
  )
}
