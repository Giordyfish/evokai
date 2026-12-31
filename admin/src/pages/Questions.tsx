/**
 * The questions the knowledge bases could not answer, by subject: how many people asked, when and why it is here; and
 * what to do with it: solved, ignored, a test case, a document to write. The conversation opens on its own page.
 */
import { useState } from 'preact/hooks'

import type { ConsoleApplication, QuestionGroupDetail, QuestionStatus } from '@client/core/types'
import { describe, forApp } from '../api'
import { caseName } from '../evals'
import { ago, dateTime } from '../format'
import { done, Empty, toast } from '../magic'
import { Back, Mark, Pane, Panes, Part, Row, useKeys } from '../panes'
import { draftFile, groupTitle, signalsText, signalText, statusOf, STATUSES } from '../questions'
import { appHref, go, setTitle, useLoad } from '../state'
import { Btn, Field, Hero, KV, Seg, Tag } from '../ui'
import { useSaved, useUnsaved } from '../unsaved'
import { Loads } from './common'
import { CaseEditor } from './Evals'
import { t, tn, type TextKey } from '../i18n'

const href = (app: ConsoleApplication, status: QuestionStatus, id?: string) =>
  `${appHref(app.slug, 'questions', id)}${status === 'open' ? '' : `?status=${status}`}`

export function Questions({ app, id, q }: { app: ConsoleApplication; id: string | null; q: URLSearchParams }) {
  setTitle(t('tab.questions'), app.name)
  const status = statusOf(q)
  const load = useLoad(() => forApp(app.id).admin.questions.list({ status }), [app.id, status])
  const items = load.data?.items ?? []
  const now = id ?? items[0]?.id ?? null
  const move = (n: number) => {
    const to = items[items.findIndex((x) => x.id === now) + n]
    if (to) go(href(app, status, to.id))
  }
  useKeys({ j: () => move(1), k: () => move(-1) })
  return (
    <Panes open={!!id}>
      <Pane
        kind="list"
        label={t('tab.questions')}
        head={
          <Seg
            options={STATUSES}
            value={status}
            labels={{ open: t('uq.st.open'), solved: t('uq.st.solved'), ignored: t('uq.st.ignored') }}
            onChange={(v) => go(href(app, v))}
          />
        }
      >
        <Loads load={load} what={t('what.questions')} panel={false}>
          {(data) => (
            <>
              {!data.enabled ? (
                <p class="hint" style="padding:12px">
                  {t('uq.off')} <a href={appHref(app.slug, 'limits')}>{t('uq.turnOn')}</a>
                </p>
              ) : null}
              {data.items.length
                ? data.items.map((x) => (
                    <Row
                      key={x.id}
                      on={x.id === now}
                      href={href(app, status, x.id)}
                      lead={<Mark icon="search" tone={x.askedAgain ? 'warn' : undefined} />}
                      top={ago(x.lastAt)}
                      meta={x.people ? tn('uq.people', x.people) : undefined}
                    >
                      {groupTitle(x)}
                    </Row>
                  ))
                : data.enabled || status !== 'open'
                  ? <p class="hint" style="padding:12px">{t(`uq.none.${status}` as TextKey)}</p>
                  : null}
            </>
          )}
        </Loads>
      </Pane>
      {now ? (
        <Detail key={now} app={app} id={now} back={() => go(href(app, status))} reload={load.reload} />
      ) : (
        <Pane kind="main" label={t('tab.questions')}>
          <Empty>
            <b>{t('uq.empty')}</b>
            <br />
            {t('uq.emptyText')}
          </Empty>
        </Pane>
      )}
    </Panes>
  )
}

function Detail({ app, id, back, reload }: { app: ConsoleApplication; id: string; back: () => void; reload: () => Promise<void> }) {
  const api = forApp(app.id)
  const load = useLoad(() => api.admin.questions.get(id), [app.id, id])
  const [open, setOpen] = useState<'case' | 'draft' | null>(null)
  const viewer = app.role === 'viewer'
  const mark = async (status: QuestionStatus) => {
    try {
      await api.admin.questions.setStatus(id, status)
      toast(t(`uq.did.${status}` as TextKey))
      back()
      await reload()
    } catch (err) {
      toast(t('uq.notChanged'), describe(err), null)
    }
  }
  const remove = async () => {
    if (!confirm(t('uq.confirmRemove'))) return
    try {
      await api.admin.questions.delete(id)
      toast(t('uq.removed'), undefined, null)
      back()
      await reload()
    } catch (err) {
      toast(t('uq.notChanged'), describe(err), null)
    }
  }
  return (
    <Pane kind="main" label={t('uq.one')}>
      <Loads load={load} what={t('what.questions')}>
        {(x) => (
          <>
            <Back onClick={back} label={t('tab.questions')} />
            <Hero
              title={groupTitle(x)}
              sub={x.askedAgain ? <Tag tone="warn">{t('uq.askedAgain')}</Tag> : x.status !== 'open' ? <Tag>{t(`uq.st.${x.status}` as TextKey)}</Tag> : undefined}
              actions={
                <>
                  {x.status === 'open' ? (
                    <>
                      <Btn disabled={viewer} onClick={() => void mark('ignored')}>{t('uq.ignore')}</Btn>
                      <Btn kind="pri" disabled={viewer} onClick={() => void mark('solved')}>{t('uq.solve')}</Btn>
                    </>
                  ) : (
                    <Btn disabled={viewer} onClick={() => void mark('open')}>{t('uq.reopen')}</Btn>
                  )}
                </>
              }
            />
            <KV
              rows={[
                [t('uq.asked'), x.questions ? t('uq.askedBy', { questions: tn('uq.times', x.questions), people: tn('uq.people', x.people) }) : t('uq.gone')],
                [t('uq.when'), t('uq.fromTo', { from: dateTime(x.firstAt), to: dateTime(x.lastAt) })],
                [t('uq.why'), signalsText(x) || '-'],
                [t('uq.agents'), x.agents.join(', ') || '-'],
                ...(x.decidedAt ? [[t('uq.decided'), t('uq.decidedBy', { by: x.decidedBy ?? '-', at: dateTime(x.decidedAt) })] as [string, string]] : []),
              ]}
            />
            {x.items.length ? (
              <Part title={t('uq.items')}>
                <ul class="notes">
                  {x.items.map((i) => (
                    <li key={i.id}>
                      <p>{i.question}</p>
                      <small>
                        {dateTime(i.at)}, {i.agent}, {i.signals.map(signalText).join(', ')}.{' '}
                        <a class="lnk" href={appHref(app.slug, 'conversations', i.conversationId)}>{t('uq.openConversation')}</a>
                      </small>
                    </li>
                  ))}
                </ul>
                <p class="hint">{t('uq.masked')}</p>
              </Part>
            ) : null}
            <Part title={t('uq.do')}>
              {open === 'case' ? (
                <NewCase app={app} x={x} onClose={() => setOpen(null)} />
              ) : open === 'draft' || (x.draft && open === null) ? (
                <Draft
                  app={app}
                  x={x}
                  onClose={() => setOpen(null)}
                  onChanged={async () => {
                    setOpen(null)
                    await Promise.all([load.reload(), reload()])
                  }}
                  onPublished={async () => {
                    back()
                    await reload()
                  }}
                />
              ) : (
                <div style="display:flex;gap:8px;flex-wrap:wrap">
                  {x.agents.length ? <Btn disabled={viewer} onClick={() => setOpen('case')}>{t('uq.makeCase')}</Btn> : null}
                  <Btn disabled={viewer} onClick={() => setOpen('draft')}>{t('uq.makeDraft')}</Btn>
                  <span style="flex:1" />
                  <Btn kind="ghost danger" disabled={viewer} onClick={() => void remove()}>{t('uq.remove')}</Btn>
                </div>
              )}
            </Part>
          </>
        )}
      </Loads>
    </Pane>
  )
}

/** The question as a test case of one of its agents, in the editor the Evals page uses. */
function NewCase({ app, x, onClose }: { app: ConsoleApplication; x: QuestionGroupDetail; onClose: () => void }) {
  const [agent, setAgent] = useState(x.items[0]?.agent ?? x.agents[0] ?? '')
  const load = useLoad(async () => (await forApp(app.id).admin.evals.cases(agent)).map((c) => c.name), [app.id, agent])
  return (
    <>
      {x.agents.length > 1 ? (
        <Field label={t('uq.agent')} id="uq-agent">
          <select id="uq-agent" class="in" value={agent} onChange={(e) => setAgent(e.currentTarget.value)}>
            {x.agents.map((a) => (
              <option key={a} value={a}>{a}</option>
            ))}
          </select>
        </Field>
      ) : null}
      <p class="hint">{t('uq.caseHint')}</p>
      <Loads load={load} what={t('what.evals')}>
        {(names) => (
          <CaseEditor
            key={agent}
            app={app}
            agent={agent}
            initial={null}
            names={names}
            start={{ name: caseName(x.question, names), input: x.question, checks: [{ type: 'contains', value: '' }, { type: 'sources', allow: 0 }] }}
            onClose={async () => onClose()}
          />
        )}
      </Loads>
    </>
  )
}

function Draft(p: { app: ConsoleApplication; x: QuestionGroupDetail; onClose: () => void; onChanged: () => Promise<void>; onPublished: () => Promise<void> }) {
  const { app, x } = p
  const api = forApp(app.id)
  const bases = useLoad(async () => (await api.admin.knowledge.list()).items.map((b) => b.name), [app.id])
  const [title, setName] = useState(x.draft?.title ?? '')
  const [text, setText] = useState(x.draft?.text ?? '')
  const [base, setBase] = useState(x.draft?.base ?? '')
  const [busy, setBusy] = useState<'save' | 'publish' | null>(null)
  const { changed } = useSaved({ title, text, base })
  const viewer = app.role === 'viewer'
  const to = base || bases.data?.[0] || ''
  const act = async (what: 'save' | 'publish', run: () => Promise<void>, e?: Event): Promise<boolean> => {
    const el = e?.currentTarget as Element | undefined
    setBusy(what)
    try {
      await run()
      done(el)
      return true
    } catch (err) {
      toast(t(what === 'save' ? 'uq.draftNotSaved' : 'uq.notPublished'), describe(err), null)
      return false
    } finally {
      setBusy(null)
    }
  }
  const save = (e?: Event) =>
    act('save', async () => {
      await api.admin.questions.putDraft(x.id, { title: title.trim(), text, base: to || null })
      toast(t('uq.draftSaved'))
      await p.onChanged()
    }, e)
  const publish = (e: Event) =>
    act('publish', async () => {
      const file = draftFile(x.id, title, text)
      await api.admin.knowledge.upload(to, new Blob([file.text], { type: 'text/markdown' }), { filename: file.filename, contentType: 'text/markdown', title: title.trim() || undefined })
      await api.admin.questions.setStatus(x.id, 'solved')
      await api.admin.questions.deleteDraft(x.id)
      toast(t('uq.published'), to)
      await p.onPublished()
    }, e)
  const drop = async () => {
    if (!x.draft) return p.onClose()
    if (!confirm(t('uq.confirmDrop'))) return
    try {
      await api.admin.questions.deleteDraft(x.id)
      await p.onChanged()
    } catch (err) {
      toast(t('uq.notChanged'), describe(err), null)
    }
  }
  useUnsaved(changed, { label: t('uq.draft'), save: () => save(), discard: p.onClose })
  return (
    <div class="evedit">
      <Field label={t('uq.draftTitle')} id="uq-title">
        <input id="uq-title" class="in" maxLength={300} value={title} disabled={viewer} onInput={(e) => setName(e.currentTarget.value)} />
      </Field>
      <Field label={t('uq.draftText')} id="uq-text" hint={t('uq.draftHint')}>
        <textarea id="uq-text" class="in" style="min-height:220px" maxLength={100_000} value={text} disabled={viewer} onInput={(e) => setText(e.currentTarget.value)} />
      </Field>
      <Field label={t('uq.base')} id="uq-base" hint={bases.data && !bases.data.length ? t('uq.noBases') : undefined}>
        <select id="uq-base" class="in" value={to} disabled={viewer || !bases.data?.length} onChange={(e) => setBase(e.currentTarget.value)}>
          {(bases.data ?? []).map((b) => (
            <option key={b} value={b}>{b}</option>
          ))}
        </select>
      </Field>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <Btn sm kind="ghost danger" disabled={viewer} onClick={() => void drop()}>{t(x.draft ? 'uq.dropDraft' : 'common.cancel')}</Btn>
        <span style="flex:1" />
        <Btn sm busy={busy === 'save' ? t('common.saving') : false} disabled={viewer || !text.trim()} onClick={(e) => void save(e)}>{t('uq.saveDraft')}</Btn>
        <Btn sm kind="pri" check busy={busy === 'publish' ? t('common.saving') : false} disabled={viewer || !text.trim() || !title.trim() || !to} onClick={(e) => void publish(e)}>
          {t('uq.publish')}
        </Btn>
      </div>
    </div>
  )
}
