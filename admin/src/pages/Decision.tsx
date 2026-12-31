/**
 * One decision a workflow or a conversation's tool call waits for: the question, the steps of the run around it, the values it will use (they can be
 * corrected before approving), and at the foot the decision with an optional comment. `A` approves, `R` rejects,
 * `E` opens the correction.
 */
import { useEffect, useState } from 'preact/hooks'

import type { ConsoleApplication, WorkflowApproval, WorkflowApprovalPreview, WorkflowOutlineStep, WorkflowRunDetail } from '@client/core/types'
import { describe, EvokaiError, forApp } from '../api'
import { changedValues, diffValues } from '../correction'
import { ago, dateTime, toDate } from '../format'
import { sparkle, toast } from '../magic'
import { Orb } from '../orb'
import { Back, Pane, Part, StepMark, useKeys } from '../panes'
import { appHref, useConsole } from '../state'
import { Btn, Icon, Tag } from '../ui'
import { runHref, stepDetail } from '../workflows'
import { Changes, CorrectionForm } from './CorrectionForm'
import { num, t, type TextKey } from '../i18n'

/** How long is left before a decision expires, and whether that is soon. Null without an end. */
export function left(iso: string | null): { text: string; soon: boolean } | null {
  if (!iso) return null
  const min = Math.round((toDate(iso).getTime() - Date.now()) / 60_000)
  if (min <= 0) return { text: t('td.expired'), soon: true }
  const text = min < 60 ? t('td.min', { n: min }) : min < 48 * 60 ? t('td.hours', { n: Math.round(min / 60) }) : t('td.days', { n: Math.round(min / 1440) })
  return { text, soon: min < 180 }
}

/** Whose face a decision wears: the workflow's, until its run says which agent proposed it. */
export const agentBefore = (a: WorkflowApproval): string => PROPOSED.get(a.id) ?? a.workflow
const PROPOSED = new Map<string, string>()

const flat = (steps: WorkflowOutlineStep[]): WorkflowOutlineStep[] => steps.flatMap((s) => [s, ...(s.branches ?? []).flatMap((b) => flat(b.steps))])

function useRun(app: ConsoleApplication, a: WorkflowApproval): WorkflowRunDetail | null {
  const [run, setRun] = useState<WorkflowRunDetail | null>(null)
  useEffect(() => {
    if (a.kind === 'tool') return
    let live = true
    forApp(app.id)
      .admin.workflows.run(a.runId)
      .then((r) => {
        if (!live) return
        const steps = flat(r.outline)
        const i = steps.findIndex((s) => s.id === a.step)
        const from = steps.slice(0, Math.max(0, i)).reverse().find((s) => s.kind === 'agent')
        if (from?.agent) PROPOSED.set(a.id, from.agent)
        setRun(r)
      })
      // The decision can be taken without the steps of the run.
      .catch(() => {})
    return () => {
      live = false
    }
  }, [a.id])
  return run
}

/** A value that needs the whole width: several lines, or a long one. */
const isLong = (v: unknown): boolean => typeof v === 'string' && (v.length > 90 || v.includes('\n'))

/** A line of what will run: a long one starts short, says how much is left and opens whole. */
const LINE = 400
function RunItem({ text }: { text: string }) {
  if (text.length <= LINE) return <span>{text}</span>
  return (
    <span>
      {text.slice(0, LINE - 100).trimEnd()} [... {t('td.moreChars', { n: num(text.length - LINE + 100) })}]
      <details class="pgreason">
        <summary>{t('pg.confirmAll')}</summary>
        <div class="fulltext" tabIndex={0} role="group" aria-label={t('pg.confirmAll')}>
          {text}
        </div>
      </details>
    </span>
  )
}

export function Decision({ app, a, onDecided, back }: { app: ConsoleApplication; a: WorkflowApproval; onDecided: () => void; back: () => void }) {
  const c = useConsole()
  const api = forApp(app.id)
  const tool = a.kind === 'tool'
  const run = useRun(app, a)
  const [comment, setComment] = useState('')
  const [busy, setBusy] = useState<'approve' | 'reject' | null>(null)
  const [correcting, setCorrecting] = useState(false)
  const [noting, setNoting] = useState(false)
  const [draft, setDraft] = useState<unknown>(() => a.edit?.proposal)
  const [problems, setProblems] = useState<string[]>([])
  const [invalid, setInvalid] = useState<string[]>([])
  /** What approving with the corrections made so far would do; null while it is being worked out or cannot be. */
  const [preview, setPreview] = useState<WorkflowApprovalPreview | null>(null)
  const [previewFailed, setPreviewFailed] = useState(false)
  const onValidity = (path: string, ok: boolean) =>
    setInvalid((xs) => (ok ? xs.filter((x) => x !== path) : xs.includes(path) ? xs : [...xs, path]))
  const changes = a.edit && correcting ? diffValues(a.edit.proposal, draft) : []
  const corrected = changes.length > 0
  // What is approved is what the card says: with corrections, the button waits until the card says it.
  const blocked = correcting && (invalid.length > 0 || (corrected && !preview))
  const draftKey = corrected ? JSON.stringify(draft) : ''
  useEffect(() => {
    setPreview(null)
    setPreviewFailed(false)
    if (!draftKey || invalid.length || !a.edit) return
    let live = true
    const h = setTimeout(() => {
      api.admin.workflows
        .preview(a.id, changedValues(a.edit!.proposal, draft))
        .then((x) => {
          if (!live) return
          setPreview(x)
          setProblems([])
        })
        .catch((err: unknown) => {
          if (!live) return
          setPreviewFailed(true)
          setProblems(err instanceof EvokaiError ? ((err.body as { problems?: string[] } | undefined)?.problems ?? []) : [])
        })
    }, 300)
    return () => {
      live = false
      clearTimeout(h)
    }
  }, [a.id, draftKey, invalid.length])
  const shown = corrected && preview ? preview : a
  const decide = async (decision: 'approve' | 'reject', btn: Element | null) => {
    const withChanges = decision === 'approve' && corrected
    if (busy || (decision === 'approve' && blocked)) return
    setBusy(decision)
    setProblems([])
    try {
      const values = withChanges && a.edit ? changedValues(a.edit.proposal, draft) : undefined
      await api.admin.workflows.decide(a.id, { decision, comment: comment.trim() || undefined, values })
      if (decision === 'approve') sparkle(btn)
      toast(decision === 'approve' ? t(tool ? 'ap.tool.approved' : 'ap.approved') : t('ap.rejected'), a.workflow, decision === 'approve' ? 'flame' : null)
      await c.reloadApps()
      onDecided()
    } catch (err) {
      if (err instanceof EvokaiError) setProblems((err.body as { problems?: string[] } | undefined)?.problems ?? [])
      toast(t('ap.notDecided'), describe(err), null)
    } finally {
      setBusy(null)
    }
  }
  const pending = a.status === 'pending' && app.role !== 'viewer'
  const button = (which: string) => document.querySelector(`.decide [data-do=${which}]`)
  const correct = () => {
    setCorrecting(!correcting)
    setInvalid([])
  }
  useKeys(
    pending
      ? { a: () => void decide('approve', button('approve')), r: () => void decide('reject', null), ...(a.edit ? { e: correct } : {}) }
      : {},
  )
  const roles = a.approvers.roles?.length ? a.approvers.roles.join(', ') : 'operator'
  const groups = a.approvers.groups?.length ? a.approvers.groups.join(', ') : null
  const details = Object.entries(shown.details ?? {})
  const stale = corrected && !preview
  const l = left(a.expiresAt)
  const steps = run ? flat(run.outline) : []
  const stateOf = new Map((run?.steps ?? []).map((s) => [s.id, s.status]))
  return (
    <Pane
      kind="main"
      label={a.question}
      foot={
        pending ? (
          <div class="decide">
            <Btn kind="pri" fx="confirm" busy={busy === 'approve' ? t('ap.approving') : false} disabled={blocked || !!busy} onClick={(e) => void decide('approve', e.currentTarget)}>
              <span data-do="approve">{t(changes.length ? 'ap.approveCorrected' : 'ap.approve')}</span>
              <kbd>A</kbd>
            </Btn>
            <Btn busy={busy === 'reject' ? t('ap.rejecting') : false} disabled={!!busy} onClick={() => void decide('reject', null)}>
              {t('ap.reject')}
              <kbd>R</kbd>
            </Btn>
            {noting ? (
              <input
                class="in"
                autoFocus
                value={comment}
                maxLength={2000}
                placeholder={t('ap.comment')}
                aria-label={t('ap.comment')}
                onInput={(e) => setComment(e.currentTarget.value)}
              />
            ) : (
              <Btn kind="ghost" onClick={() => setNoting(true)}>
                <Icon name="note" />
                {t('td.addComment')}
              </Btn>
            )}
          </div>
        ) : null
      }
    >
      <div class="sheet">
        <Back onClick={back} label={t('td.back')} />
        <div class="sheet-h">
          <Orb name={agentBefore(a)} size={36} state={a.status === 'pending' ? 'waiting' : 'idle'} />
          <span>
            <b>{agentBefore(a)}</b>
            {tool ? (
              <code>{a.tool}</code>
            ) : (
              <a class="lnk" style="color:inherit" href={appHref(app.slug, 'workflows', a.workflow)}>
                {a.workflow}
              </a>
            )}
          </span>
          <span class="x">
            {a.status === 'pending' ? (
              l ? (
                <span title={dateTime(a.expiresAt ?? '')}>
                  <Tag tone={l.soon ? 'warn' : ''}>{t('td.expiresIn', { time: l.text })}</Tag>
                </span>
              ) : null
            ) : (
              <Tag tone={a.status === 'approved' ? 'ok' : a.status === 'rejected' ? 'warn' : ''} dot>
                {t((tool && a.state ? `ap.c.${a.state}` : `ap.s.${a.status}`) as TextKey)}
              </Tag>
            )}
          </span>
        </div>
        <h2>{shown.question}</h2>
        {a.status !== 'pending' ? (
          <p class="lead">
            {t('ap.decidedBy', { who: a.decidedBy ?? '', via: t(`ap.via.${a.decidedVia ?? 'console'}` as TextKey), when: a.decidedAt ? dateTime(a.decidedAt) : '' })}
            {a.comment ? ` ${t('ap.commentQuoted', { comment: a.comment })}` : ''}
          </p>
        ) : null}
        {tool ? (
          <p class="hint">
            {a.why ? `${a.why}. ` : ''}
            {t('ap.tool.note')}
            {a.runUntil ? ` ${t('ap.tool.runUntil', { when: dateTime(a.runUntil) })}` : ''}
          </p>
        ) : null}
        {shown.summary.length ? (
          <Part title={t('td.willRun')}>
            {stale ? (
              <p class={`hint ${previewFailed ? 'bad' : ''}`} style="margin:0 0 8px" role="status">
                {t(previewFailed || invalid.length ? 'ap.checkFailed' : 'ap.checking')}
              </p>
            ) : null}
            <ul class={`steps card ${stale ? 'stale' : ''}`}>
              {shown.summary.map((s, i) => (
                <li key={i}>
                  <StepMark state="pending" />
                  <RunItem text={s} />
                </li>
              ))}
            </ul>
          </Part>
        ) : null}
        {(shown.calls ?? []).map((call, i) =>
          call.arguments.length ? (
            <Part key={i} title={t('ap.call', { tool: call.tool })}>
              <dl class={`vals card ${stale ? 'stale' : ''}`}>
                {call.arguments.map((f, n) => (
                  <div key={n} class={isLong(f.value) ? 'wide' : undefined}>
                    <dt>{f.name}</dt>
                    <dd>{f.value}</dd>
                  </div>
                ))}
              </dl>
              {call.complete ? null : (
                <p class="hint" style="margin:8px 0 0">
                  {t('ap.callUnknown')}
                </p>
              )}
            </Part>
          ) : null,
        )}
        {details.length || a.edit ? (
          <Part
            title={t('td.values')}
            aside={
              pending && a.edit ? (
                <button type="button" class="lnk" onClick={correct} aria-expanded={correcting}>
                  {correcting ? t('ap.correctClose') : t('ap.correct')}
                  <kbd>E</kbd>
                </button>
              ) : null
            }
          >
            {details.length ? (
              <dl class={`vals card ${stale ? 'stale' : ''}`}>
                {details.map(([k, v]) => (
                  <div key={k} class={isLong(v) ? 'wide' : undefined}>
                    <dt>{k}</dt>
                    <dd>{typeof v === 'string' ? v : JSON.stringify(v)}</dd>
                  </div>
                ))}
              </dl>
            ) : null}
            {a.edit && correcting ? (
              <div class="card pad" style="margin-top:10px">
                <p class="hint" style="margin:0 0 10px">
                  {t('ap.correctHint', { step: a.step })}
                </p>
                <CorrectionForm
                  schema={a.edit.schema}
                  fields={a.edit.fields}
                  proposal={a.edit.proposal}
                  value={draft}
                  onChange={setDraft}
                  problems={problems}
                  idPrefix={`ap-${a.id}`}
                  onValidity={onValidity}
                />
                <Changes changes={changes} schema={a.edit.schema} />
              </div>
            ) : null}
            {a.status !== 'pending' && a.changes?.length ? <Changes changes={a.changes} schema={a.edit?.schema} /> : null}
          </Part>
        ) : null}
        {steps.length ? (
          <Part title={t('td.steps')}>
            <ul class="steps card">
              {steps.map((s) => {
                const st = s.id === a.step && a.status === 'pending' ? 'waiting' : (stateOf.get(s.id) ?? 'pending')
                const state = st === 'cancelled' ? 'skipped' : st
                return (
                  <li key={s.id} class={state}>
                    <StepMark state={state} />
                    <span>{s.title || s.id}</span>
                    <small>{s.kind === 'approval' || s.kind === 'condition' ? '' : stepDetail(s)}</small>
                  </li>
                )
              })}
            </ul>
          </Part>
        ) : null}
        <p class="hint" style="margin-top:14px">
          {t('ap.who', { roles })}
          {groups ? ` ${t('ap.groups', { groups })}` : ''} {a.createdAt ? ago(a.createdAt) : ''}
          {a.subjectKey ? (
            <>
              {' '}
              <code>{a.subjectKey}</code>
            </>
          ) : null}
        </p>
        {tool ? null : (
          <div class="links" style="margin-top:10px">
            <a class="lnk" href={runHref(app.slug, a.runId)}>
              {t('ap.openRun')}
              <Icon name="chev" />
            </a>
          </div>
        )}
      </div>
    </Pane>
  )
}
