/**
 * Renaming and describing what a person names (docs/naming.md): the dialog, the row menu of lists and the shortened
 * description lists show. A rename keeps the resource's id; the dialog says, before the person confirms, who outside
 * Evokai may still use the old name.
 */
import type { ComponentChildren } from 'preact'
import { useEffect, useRef, useState } from 'preact/hooks'

import type { Renamed, ResourcePatch } from '@client/core/types'
import { describe } from '../api'
import { t, tn } from '../i18n'
import { toast } from '../magic'
import { MAX_DESCRIPTION, callersWarning, descriptionProblem, followed, nameProblem, nameRule, short, type NamedKind } from '../naming'
import { Btn, Field } from '../ui'

export interface NameTarget {
  kind: NamedKind
  name: string
  description: string
  /** Saved from the config file: the next start brings the old name back unless the file changes too. */
  fromConfig?: boolean
  /** A longer limit (a skill's description goes into prompts: 1,024) or a shorter one. */
  descriptionMax?: number
  /** The description may not be empty (a skill's). */
  descriptionRequired?: boolean
  /** Only the description can change here. */
  descriptionOnly?: boolean
}

export interface NameRequest {
  target: NameTarget
  /** The names other resources of the kind have. */
  taken?: readonly string[]
  focus?: 'name' | 'description'
  save: (patch: ResourcePatch) => Promise<Renamed | void>
  /** After a save: reload, or go to the new name's page. */
  onDone?: (result: Renamed | void, patch: ResourcePatch) => void
}

/** The rename and description dialog. */
export function NameDialog(p: NameRequest & { onClose: () => void }) {
  const { target } = p
  const [name, setName] = useState(target.name)
  const [text, setText] = useState(target.description)
  const [understood, setUnderstood] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const first = useRef<HTMLInputElement | HTMLTextAreaElement>(null)
  useEffect(() => first.current?.focus(), [])
  const max = target.descriptionMax ?? MAX_DESCRIPTION
  const renaming = !target.descriptionOnly && name.trim() !== target.name
  const describing = text.trim() !== target.description.trim()
  const warning = renaming ? callersWarning(target.kind) : null
  const nameError = renaming ? nameProblem(target.kind, name, (p.taken ?? []).filter((x) => x !== target.name)) : null
  const textError = descriptionProblem(text, max) ?? (target.descriptionRequired && !text.trim() ? t('name.descriptionNeeded') : null)
  const blocked = !!nameError || !!textError || (!!warning && !understood) || !(renaming || describing)

  const submit = async (e?: Event) => {
    e?.preventDefault()
    if (blocked || busy) return
    const patch: ResourcePatch = {}
    if (renaming) patch.name = name.trim()
    if (describing) patch.description = text.trim()
    setBusy(true)
    setError(null)
    try {
      const out = await p.save(patch)
      const moved = out ? followed(out.references).length : 0
      toast(renaming ? t('name.renamed', { name: patch.name ?? '' }) : t('name.described'), moved ? tn('name.followed', moved) : undefined)
      p.onClose()
      p.onDone?.(out, patch)
    } catch (err) {
      setError(describe(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div class="scrim on" onClick={(e) => (e.target as Element).classList.contains('scrim') && p.onClose()}>
      <div class="pal namedlg" role="dialog" aria-modal="true" aria-label={target.descriptionOnly ? t('name.describeTitle') : t('name.title')}>
      <form onSubmit={submit} onKeyDown={(e) => e.key === 'Escape' && p.onClose()}>
        <h3>{target.descriptionOnly ? t('name.describeTitle') : t('name.title')}</h3>
        {target.descriptionOnly ? null : (
          <Field label={t('name.name')} id="nd-name" hint={nameError ?? nameRule(target.kind)}>
            <input
              id="nd-name"
              class={`in ${nameError ? 'bad' : ''}`}
              ref={p.focus === 'description' ? undefined : (first as never)}
              value={name}
              autocomplete="off"
              onInput={(e) => setName(e.currentTarget.value)}
            />
          </Field>
        )}
        <Field
          label={t('name.description')}
          id="nd-desc"
          hint={textError ?? t('name.descriptionHint', { n: text.trim().length, max })}
        >
          <textarea
            id="nd-desc"
            class={`in prose ${textError ? 'bad' : ''}`}
            ref={p.focus === 'description' || target.descriptionOnly ? (first as never) : undefined}
            rows={4}
            value={text}
            onInput={(e) => setText(e.currentTarget.value)}
          />
        </Field>
        {renaming ? (
          <div class={`callout ${warning || target.fromConfig ? 'warn' : ''} namewarn`} role="note">
            <span>{t('name.keepsId')}</span>
            {warning ? <b>{warning}</b> : null}
            {target.fromConfig ? <span>{t('name.warnConfig')}</span> : null}
            {warning ? (
              <label>
                <input type="checkbox" checked={understood} onChange={(e) => setUnderstood(e.currentTarget.checked)} /> {t('name.understood')}
              </label>
            ) : null}
          </div>
        ) : null}
        {error ? <div class="callout bad">{error}</div> : null}
        <div class="nd-acts">
          <Btn kind="ghost" onClick={p.onClose}>
            {t('common.cancel')}
          </Btn>
          <Btn kind="pri" type="submit" disabled={blocked} busy={busy ? t('common.saving') : false} check>
            {renaming ? t('name.rename') : t('common.save')}
          </Btn>
        </div>
      </form>
      </div>
    </div>
  )
}

/** A dialog a page opens on demand: `open` shows it, `dialog` is where it renders. */
export function useNaming(): { dialog: ComponentChildren; open: (r: NameRequest) => void } {
  const [req, setReq] = useState<NameRequest | null>(null)
  return {
    dialog: req ? <NameDialog {...req} onClose={() => setReq(null)} /> : null,
    open: setReq,
  }
}

/** The "more" menu of a list row; a click in it never opens the row. */
export function RowMenu(p: { label: string; items: Array<{ label: string; onClick: () => void }> }) {
  const [open, setOpen] = useState(false)
  const [at, setAt] = useState('')
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const r = box.current?.getBoundingClientRect()
    // Fixed to the window: a list's panel clips what overflows it.
    if (r) setAt(`top:${Math.round(r.bottom + 4)}px;right:${Math.round(window.innerWidth - r.right)}px`)
    const away = (e: Event) => box.current && !box.current.contains(e.target as Node) && setOpen(false)
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false)
    document.addEventListener('click', away)
    document.addEventListener('keydown', esc)
    return () => {
      document.removeEventListener('click', away)
      document.removeEventListener('keydown', esc)
    }
  }, [open])
  return (
    <div class="rowmenu" ref={box} onClick={(e) => e.stopPropagation()}>
      <button type="button" class="btn ghost sm" aria-label={p.label} aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen(!open)}>
        ⋯
      </button>
      {open ? (
        <ul class="menu" role="menu" style={at}>
          {p.items.map((i) => (
            <li key={i.label} role="none">
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setOpen(false)
                  i.onClick()
                }}
              >
                {i.label}
              </button>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  )
}

/** The usual row menu: rename, and change the description. */
export function NameMenu(p: { name: string; onRename?: () => void; onDescribe: () => void }) {
  const items = [
    ...(p.onRename ? [{ label: t('name.renameMenu'), onClick: p.onRename }] : []),
    { label: t('name.describeMenu'), onClick: p.onDescribe },
  ]
  return <RowMenu label={t('name.more', { name: p.name })} items={items} />
}

/** A description in a list: its first line, shortened, the whole text on hover. */
export function Desc({ text, n }: { text?: string | null; n?: number }) {
  const s = short(text, n)
  return s ? (
    <div class="s desc" title={text ?? ''}>
      {s}
    </div>
  ) : null
}

/** A heading's rename button, for detail pages and editors. */
export function RenameButton(p: { onClick: () => void; disabled?: boolean }) {
  return (
    <Btn kind="ghost" sm onClick={p.onClick} disabled={p.disabled}>
      {t('name.renameMenu')}
    </Btn>
  )
}
