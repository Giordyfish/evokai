/** Approvals: every decision of the workflows and of the tool calls sent to a manager, taken or still to take, and the one being read beside them. */
import { useState } from 'preact/hooks'

import type { ConsoleApplication } from '@client/core/types'
import { forApp } from '../api'
import { ago } from '../format'
import { Empty } from '../magic'
import { Orb } from '../orb'
import { Pane, Panes, Row, useKeys } from '../panes'
import { setTitle, useLoad } from '../state'
import { Seg } from '../ui'
import { Loads } from './common'
import { agentBefore, Decision, left } from './Decision'
import { t } from '../i18n'

const FILTERS = ['pending', 'approved', 'rejected', 'all'] as const
type Filter = (typeof FILTERS)[number]

export function Approvals({ app }: { app: ConsoleApplication }) {
  setTitle(t('tab.approvals'), app.name)
  const api = forApp(app.id)
  const [status, setStatus] = useState<Filter>('all')
  const [picked, setPicked] = useState<string | null>(null)
  const [open, setOpen] = useState(false)
  const list = useLoad(() => api.admin.workflows.approvals({ status }), [app.id, status])
  const items = list.data ?? []
  const at = Math.max(0, items.findIndex((a) => a.id === picked))
  const move = (n: number) => setPicked(items[Math.max(0, Math.min(items.length - 1, at + n))]?.id ?? null)
  useKeys({ j: () => move(1), ArrowDown: () => move(1), k: () => move(-1), ArrowUp: () => move(-1) })
  const labels = { pending: t('ap.f.pending'), approved: t('ap.f.approved'), rejected: t('ap.f.rejected'), all: t('ap.f.all') }
  const now = items[at]
  return (
    <Panes open={open}>
      <Pane kind="list" label={t('tab.approvals')} head={<Seg options={FILTERS} value={status} onChange={setStatus} labels={labels} />}>
        <Loads load={list} what={t('what.approvals')} panel={false}>
          {(rows) => (
            <>
              {rows.map((a) => {
                const l = a.status === 'pending' ? left(a.expiresAt) : null
                return (
                  <Row
                    key={a.id}
                    on={a.id === now?.id}
                    onClick={() => {
                      setPicked(a.id)
                      setOpen(true)
                    }}
                    lead={<Orb name={agentBefore(a)} size={30} state={a.status === 'pending' ? 'waiting' : 'idle'} />}
                    top={a.workflow}
                    meta={l ? l.text : a.decidedAt ? ago(a.decidedAt) : t('ap.s.cancelled')}
                    metaTone={l?.soon ? 'warn' : undefined}
                  >
                    {a.question}
                  </Row>
                )
              })}
              {!rows.length ? <p class="lgroup">{t(status === 'pending' ? 'ap.empty' : 'ap.emptyOther')}</p> : null}
            </>
          )}
        </Loads>
      </Pane>
      {now ? (
        <Decision key={now.id + now.status} app={app} a={now} onDecided={() => void list.reload()} back={() => setOpen(false)} />
      ) : (
        <Pane kind="main" label={t('tab.approvals')}>
          {list.data ? (
            <Empty k="blink">
              <b>{t(status === 'pending' ? 'ap.empty' : 'ap.emptyOther')}</b>
              <br />
              {t('ap.emptyText')}
            </Empty>
          ) : null}
        </Pane>
      )}
    </Panes>
  )
}
