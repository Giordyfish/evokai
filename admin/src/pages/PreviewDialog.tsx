/** Before a save that reaches others: which applications and agents change, what they have now and what they will have. */
import type { ComponentChildren } from 'preact'
import { useRef, useState } from 'preact/hooks'

import { t, tn } from '../i18n'
import { byThing, type Change, type Item, nameOf, valueText } from '../settings'
import { Btn, Field, Modal } from '../ui'

/** The things shown whole; the rest open one by one. */
const OPEN = 6

/** An agent that goes back to following: nothing is saved yet, and some values stay the same today. */
export interface Following {
  same: string[]
}

function PreviewDialog(p: { changes: Change[]; items: Item[]; following?: Following; onNote: (s: string) => void; onAnswer: (ok: boolean) => void }) {
  const things = byThing(p.changes)
  const apps = things.filter((x) => x.scope === 'application').length
  const agents = things.length - apps
  const item = (id: string) => p.items.find((i) => i.id === id)
  const f = p.following
  if (f)
    return (
      <Modal label={t('agi.follow')} onClose={() => p.onAnswer(false)} cls="dlg pvw">
        <h2>{t('agi.follow')}</h2>
        <p class="hint">{t(p.changes.length ? 'agi.pvChanges' : 'agi.pvNone')}</p>
        <div class="pvl">
          {p.changes.length ? <Lines changes={p.changes} item={item} /> : null}
          {f.same.length ? (
            <details>
              <summary>{tn('agi.pvSame', f.same.length)}</summary>
              <ul class="plain samel">
                {f.same.map((id) => (
                  <li key={id}>{nameOf(id)}</li>
                ))}
              </ul>
            </details>
          ) : null}
        </div>
        <div class="acts">
          <Btn onClick={() => p.onAnswer(false)}>{t('common.cancel')}</Btn>
          <Btn kind="pri" onClick={() => p.onAnswer(true)}>
            {t('agi.follow')}
          </Btn>
        </div>
      </Modal>
    )
  return (
    <Modal label={t('inh.pv.title')} onClose={() => p.onAnswer(false)} cls="dlg pvw">
      <h2>{t('inh.pv.title')}</h2>
      {things.length ? (
        <>
          <p class="hint">
            {[apps ? tn('n.application', apps) : '', agents ? tn('n.agent', agents) : ''].filter(Boolean).join(', ')}. {t('inh.pv.sub')}
          </p>
          <div class="pvl">
            {things.map((x, i) => (
              <details key={`${x.scope}/${x.application}/${x.name}`} open={i < OPEN}>
                <summary>
                  <b>{x.name}</b> <small>{x.scope === 'application' ? t('inh.pv.application') : t('inh.pv.agentOf', { app: x.application })}</small>
                </summary>
                <Lines changes={x.changes} item={item} />
              </details>
            ))}
          </div>
        </>
      ) : (
        <p>{t('inh.pv.none')}</p>
      )}
      <Field label={t('pol.note')} id="pv-note" hint={t('pol.noteHint')}>
        <input id="pv-note" class="in" maxLength={500} onInput={(e) => p.onNote(e.currentTarget.value)} />
      </Field>
      <div class="acts">
        <Btn onClick={() => p.onAnswer(false)}>{t('common.cancel')}</Btn>
        <Btn kind="pri" check onClick={() => p.onAnswer(true)}>
          {t('inh.pv.save')}
        </Btn>
      </div>
    </Modal>
  )
}

/** What each setting has now and what it will have. */
function Lines({ changes, item }: { changes: Change[]; item: (id: string) => Item | undefined }) {
  return (
    <dl>
      {changes.map((c) => (
        <div key={c.id}>
          <dt>{nameOf(c.id)}</dt>
          <dd>
            <span class="was">{valueText(item(c.id), c.before)}</span> <span aria-hidden="true">→</span>
            <span class="sr">{t('inh.pv.becomes')}</span> <b>{valueText(item(c.id), c.after)}</b>
          </dd>
        </div>
      ))}
    </dl>
  )
}

/**
 * Asks before a save: `confirm` shows what would change and answers with the note written there, or null when the
 * person goes back. The page renders `dialog`.
 */
export function usePreview(items: Item[]): { dialog: ComponentChildren; confirm: (preview: Promise<{ changes: Change[]; following?: Following }>) => Promise<{ note: string | null } | null> } {
  const [ask, setAsk] = useState<{ changes: Change[]; following?: Following; answer: (ok: boolean) => void } | null>(null)
  const note = useRef('')
  return {
    dialog: ask ? <PreviewDialog changes={ask.changes} following={ask.following} items={items} onNote={(s) => (note.current = s)} onAnswer={ask.answer} /> : null,
    confirm: async (preview) => {
      const { changes, following } = await preview
      note.current = ''
      const ok = await new Promise<boolean>((answer) => setAsk({ changes, following, answer }))
      setAsk(null)
      return ok ? { note: note.current.trim() || null } : null
    },
  }
}
