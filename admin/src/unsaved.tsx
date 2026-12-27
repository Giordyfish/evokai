/**
 * Unsaved changes, the same way on every page. A page with a draft calls `useUnsaved(dirty, { label, save, discard })`
 * while its draft differs from what is saved; the shell then shows the sticky «Unsaved changes» bar (save or discard
 * every draft of the page), and leaving the page (a link, the application switcher, Back, Go to, signing out, closing
 * the tab) asks first. Navigation the console does itself after an action (`go` in state.ts) is never held: a save
 * that moves to the new agent's page must not ask about the draft it just saved.
 */
import { useEffect, useRef, useState } from 'preact/hooks'

import { t } from './i18n'
import { toast } from './magic'
import { Btn, Modal } from './ui'

export interface Draft {
  /** What the person changed, in words: the panel or the thing (shown in the bar and the leave dialog). */
  label: string
  /** Saves the draft; false when it was not saved (the page shows why). */
  save: () => Promise<boolean>
  /** Puts the draft back to what is saved. */
  discard: () => void
  /** The page shows its own save and discard: the bar stays away (leaving still asks). */
  own?: boolean
}

const drafts = new Map<number, Draft>()
const subs = new Set<() => void>()
let seq = 0
const notify = () => subs.forEach((f) => f())

/** JSON with the keys of every object in order, so two equal values written in another order compare equal. */
export const stable = (v: unknown): string =>
  JSON.stringify(v, (_, x: unknown) =>
    x && typeof x === 'object' && !Array.isArray(x)
      ? Object.fromEntries(Object.entries(x as Record<string, unknown>).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0)))
      : x,
  )

/** Whether a draft differs from what is saved, both given as plain values in the form's own shape. */
export const differs = (draft: unknown, saved: unknown): boolean => stable(draft) !== stable(saved)

/**
 * A form's values as it opened or as last saved: `changed` while `now` differs from them, `saved` to put the fields
 * back, `mark(values)` after a save (the values sent, so a field cleared after the save, like a secret, still counts).
 */
export function useSaved<T>(now: T): { changed: boolean; saved: T; mark: (values: T) => void } {
  const [saved, setSaved] = useState(() => stable(now))
  return { changed: stable(now) !== saved, saved: JSON.parse(saved) as T, mark: (values: T) => setSaved(stable(values)) }
}

/** Whether any page holds unsaved changes now. */
export const hasUnsaved = (): boolean => drafts.size > 0

/** The labels of the drafts the bar stands for, each once. */
const barLabels = (): string[] => [...new Set([...drafts.values()].filter((d) => !d.own).map((d) => d.label))]

/** The labels of the unsaved drafts, each once. */
export const unsavedLabels = (): string[] => [...new Set([...drafts.values()].map((d) => d.label))]

/** Registers the page's draft while `dirty`; the latest `save` and `discard` are always the ones called. */
export function useUnsaved(dirty: boolean, draft: Draft): void {
  const latest = useRef(draft)
  latest.current = draft
  useEffect(() => {
    if (!dirty) return
    return registerDraft({
      own: latest.current.own,
      get label() {
        return latest.current.label
      },
      save: () => latest.current.save(),
      discard: () => latest.current.discard(),
    })
  }, [dirty])
}

/** Registers a draft until the returned function is called (what `useUnsaved` does while the draft is dirty). */
export function registerDraft(d: Draft): () => void {
  const me = ++seq
  drafts.set(me, d)
  notify()
  return () => {
    drafts.delete(me)
    notify()
  }
}

/**
 * Saves every draft in turn; stops at the first that is not saved. Between two saves the page renders again, so a
 * draft whose save sends the rest of a setting as saved reads it after the save before.
 */
export async function saveAll(): Promise<boolean> {
  let first = true
  for (const [id, d] of [...drafts.entries()]) {
    if (!first) await new Promise((r) => setTimeout(r, 30))
    first = false
    // A draft that the save before made clean (or whose page went away) is no longer there.
    if (!drafts.has(id)) continue
    let ok = false
    try {
      ok = await d.save()
    } catch {
      ok = false
    }
    if (!ok) return false
  }
  return true
}

/** Puts every draft back to what is saved. */
export function discardAll(): void {
  for (const d of [...drafts.values()]) d.discard()
}

/** Re-renders on every change of the drafts. */
export function useDrafts(): string[] {
  const [, bump] = useState(0)
  useEffect(() => {
    const f = () => bump((n) => n + 1)
    subs.add(f)
    return () => {
      subs.delete(f)
    }
  }, [])
  return unsavedLabels()
}

// ── leaving with unsaved changes ──────────────────────────────────────────────────────────────────────────────────

type Leave = { go: () => void } | null
let leave: Leave = null
const leaveSubs = new Set<() => void>()
const setLeave = (l: Leave) => {
  leave = l
  leaveSubs.forEach((f) => f())
}

/** Runs `then` now, or after the person chose to save or drop their changes. */
export function whenLeaving(then: () => void): void {
  if (!drafts.size) then()
  else setLeave({ go: then })
}

const path = (url: string): string => {
  try {
    return new URL(url).hash.split('?')[0] ?? ''
  } catch {
    return url
  }
}

/**
 * Called on every hash change the person made (a link, Back): with unsaved changes and another page as the target,
 * the address goes back to the page and the leave dialog opens. True when the change is held.
 */
export function holdLeave(e: { oldURL: string; newURL: string }): boolean {
  if (!drafts.size || !e.oldURL || !e.newURL) return false
  if (path(e.oldURL) === path(e.newURL)) return false
  const target = new URL(e.newURL).hash || '#/apps'
  history.replaceState(history.state, '', e.oldURL)
  setLeave({
    go: () => {
      location.hash = target
    },
  })
  return true
}

let installed = false
/** Closing or reloading the tab with unsaved changes asks the browser's own question. */
export function installLeaveGuard(): void {
  if (installed) return
  installed = true
  addEventListener('beforeunload', (e) => {
    if (!drafts.size) return
    e.preventDefault()
    e.returnValue = ''
  })
}

/** The sticky bar at the bottom of the page while it has unsaved changes. */
export function UnsavedBar() {
  useDrafts()
  const labels = barLabels()
  const [busy, setBusy] = useState(false)
  if (!labels.length) return null
  const save = async () => {
    setBusy(true)
    try {
      await saveAll()
    } finally {
      setBusy(false)
    }
  }
  const discard = () => {
    if (!confirm(t('unsaved.confirmDiscard'))) return
    discardAll()
    toast(t('unsaved.discarded'), labels.join(', '), null)
  }
  return (
    <div class="unsaved" role="region" aria-label={t('unsaved.title')} data-tour="unsaved-bar">
      <span class="ub" aria-hidden="true" />
      <span class="ut">
        <b>{t('unsaved.title')}</b>
        <span class="s">{t('unsaved.in', { list: labels.join(', ') })}</span>
      </span>
      <span class="x">
        <Btn kind="ghost" disabled={busy} onClick={discard}>
          {t('unsaved.discard')}
        </Btn>
        <Btn kind="pri" busy={busy ? t('common.saving') : false} onClick={() => void save()}>
          {t('unsaved.save')}
        </Btn>
      </span>
    </div>
  )
}

/** The question before leaving a page with unsaved changes: save and leave, leave without saving, or stay. */
export function LeaveDialog() {
  const [, bump] = useState(0)
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    const f = () => bump((n) => n + 1)
    leaveSubs.add(f)
    return () => {
      leaveSubs.delete(f)
    }
  }, [])
  const l = leave
  if (!l) return null
  const stay = () => setLeave(null)
  const saveAndGo = async () => {
    setBusy(true)
    try {
      const ok = await saveAll()
      if (!ok) {
        setLeave(null)
        toast(t('unsaved.notSaved'), unsavedLabels().join(', '), null)
        return
      }
      setLeave(null)
      l.go()
    } finally {
      setBusy(false)
    }
  }
  const drop = () => {
    discardAll()
    setLeave(null)
    l.go()
  }
  return (
    <Modal label={t('unsaved.leaveTitle')} onClose={stay} cls="dlg">
      <h2>{t('unsaved.leaveTitle')}</h2>
      <p>{t('unsaved.leaveText', { list: unsavedLabels().join(', ') })}</p>
      <div class="acts">
        <Btn kind="ghost" disabled={busy} onClick={stay}>
          {t('unsaved.stay')}
        </Btn>
        <Btn kind="ghost" disabled={busy} onClick={drop}>
          {t('unsaved.leave')}
        </Btn>
        <Btn kind="pri" busy={busy ? t('common.saving') : false} onClick={() => void saveAndGo()}>
          {t('unsaved.saveLeave')}
        </Btn>
      </div>
    </Modal>
  )
}

/** Drops the draft, for a page that shows its own save (`own`): beside it in the top bar. */
export function DiscardBtn({ onDiscard }: { onDiscard: () => void }) {
  return (
    <Btn
      sm
      kind="ghost"
      onClick={() => {
        if (confirm(t('unsaved.confirmDiscard'))) onDiscard()
      }}
    >
      {t('unsaved.discard')}
    </Btn>
  )
}
