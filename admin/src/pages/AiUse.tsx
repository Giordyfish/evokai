/**
 * All the AI in use, on one page: the people's tools whichever way they go (the gateway's address, the company network,
 * Evokai Desktop) and the applications' agents. Counts only: no text, and never an amount.
 */
import { useState } from 'preact/hooks'

import type { AiUse, AiUseCounts } from '@client/core/types'
import { consoleJson } from '../api'
import { ago } from '../format'
import { gwHref } from '../gateway'
import { num, t, tn } from '../i18n'
import { Empty } from '../magic'
import { appHref, setTitle, useLoad } from '../state'
import { Hero, Panel, Seg, Tag } from '../ui'
import { Loads } from './common'
import { typeName } from './Desktop'
import { TOOLS } from './GatewayRules'

const DAYS = ['7', '30', '90'] as const

export function AiUsePage() {
  setTitle(t('page.aiUse'))
  const [days, setDays] = useState<(typeof DAYS)[number]>('30')
  const load = useLoad(() => consoleJson<AiUse>('GET', `/v1/admin/ai-use?days=${days}`), [days])
  return (
    <>
      <Hero
        title={t('page.aiUse')}
        sub={t('aiu.sub')}
        actions={<Seg options={DAYS} value={days} onChange={setDays} label={t('aiu.period')} labels={{ '7': t('gw.days', { n: 7 }), '30': t('gw.days', { n: 30 }), '90': t('gw.days', { n: 90 }) }} />}
      />
      <Loads load={load} what={t('what.aiUse')}>
        {(u) => <Tables u={u} />}
      </Loads>
    </>
  )
}

function Counts({ r }: { r: AiUseCounts }) {
  return (
    <>
      <td class="r">{num(r.requests)}</td>
      <td class="r">{num(r.tokens)}</td>
      <td class="r">{num(r.hidden)}</td>
      <td class="r">{r.blocked ? <Tag tone="bad">{num(r.blocked)}</Tag> : num(0)}</td>
      <td class="s">{ago(r.last)}</td>
    </>
  )
}

function Head({ first, second }: { first: string; second?: string }) {
  return (
    <thead>
      <tr>
        <th>{first}</th>
        {second ? <th>{second}</th> : null}
        <th class="r">{t('gw.requests')}</th>
        <th class="r">{t('aiu.tokens')}</th>
        <th class="r">{t('aiu.hidden')}</th>
        <th class="r">{t('gw.blocked')}</th>
        <th>{t('aiu.last')}</th>
      </tr>
    </thead>
  )
}

const toolName = (id: string): string => TOOLS.find((x) => x.id === id)?.name ?? id

function Tables({ u }: { u: AiUse }) {
  if (!u.tools.length && !u.agents.length)
    return (
      <Panel>
        <Empty k="ember">
          <b>{t('aiu.empty')}</b>
          <br />
          {t('aiu.emptyText')}
        </Empty>
      </Panel>
    )
  return (
    <div class="grid">
      {u.tools.length ? (
        <Panel title={t('aiu.tools')} cls="flat">
          <div class="wx">
            <table class="tbl">
              <Head first={t('gwr.tool')} />
              <tbody>
                {u.tools.map((r) => (
                  <tr key={r.tool}>
                    <td>
                      <b>{r.name}</b>
                    </td>
                    <Counts r={r} />
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {u.hidden.length ? (
            <p class="hint">
              {t('aiu.kinds')} {u.hidden.map((x) => `${typeName(x.type)} ${num(x.count)}`).join(' · ')}
            </p>
          ) : null}
        </Panel>
      ) : null}
      {u.agents.length ? (
        <Panel title={t('aiu.agents')} cls="flat">
          <div class="wx">
            <table class="tbl">
              <thead>
                <tr>
                  <th>{t('aiu.agent')}</th>
                  <th>{t('aiu.application')}</th>
                  <th class="r">{t('gw.people')}</th>
                  <th class="r">{t('gw.requests')}</th>
                  <th class="r">{t('aiu.tokens')}</th>
                  <th>{t('aiu.last')}</th>
                </tr>
              </thead>
              <tbody>
                {u.agents.map((r) => (
                  <tr key={`${r.slug}/${r.agent}`}>
                    <td>
                      <b>{r.agent || '-'}</b>
                    </td>
                    <td>
                      <a href={appHref(r.slug, 'usage')}>{r.application}</a>
                    </td>
                    <td class="r">{num(r.people)}</td>
                    <td class="r">{num(r.requests)}</td>
                    <td class="r">{num(r.tokens)}</td>
                    <td class="s">{ago(r.last)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>
      ) : null}
      {u.people.length ? (
        <Panel title={t('aiu.people')} cls="flat" actions={<Tag>{tn('aiu.nPeople', u.people.length)}</Tag>}>
          <div class="wx">
            <table class="tbl">
              <Head first={t('gw.person')} second={t('aiu.with')} />
              <tbody>
                {u.people.map((r) => (
                  <tr key={`${r.slug}/${r.person}`}>
                    <td>
                      <b>{r.person || '-'}</b>
                      <div class="s">
                        <a href={gwHref(r.slug, 'usage')}>{r.group}</a>
                      </div>
                    </td>
                    <td class="s">{r.tools.map(toolName).join(', ')}</td>
                    <Counts r={r} />
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>
      ) : null}
      {u.groups.length > 1 ? (
        <Panel title={t('aiu.groups')} cls="flat">
          <div class="wx">
            <table class="tbl">
              <Head first={t('gw.name')} />
              <tbody>
                {u.groups.map((r) => (
                  <tr key={r.slug}>
                    <td>
                      <a href={gwHref(r.slug, 'usage')}>
                        <b>{r.name}</b>
                      </a>
                    </td>
                    <Counts r={r} />
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>
      ) : null}
    </div>
  )
}
