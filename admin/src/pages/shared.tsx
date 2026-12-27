/** Pieces several pages show: a chart or a diagram of an answer, the button that opens the filters of a list. */
import type { ComponentChildren } from 'preact'
import { useState } from 'preact/hooks'

import type { Chart, ConsoleApplication, Diagram } from '@client/core/types'
import { describe, forApp } from '../api'
import { caseName } from '../evals'
import { sparkle, toast } from '../magic'
import { Pop } from '../pop'
import { appHref } from '../state'
import { Btn, Icon } from '../ui'
import { num, t } from '../i18n'

/** A chart or a diagram as the console draws it (the playground, a conversation under review). */
export function Visual({ v }: { v: { chart?: Chart; diagram?: Diagram } }) {
  if (v.chart?.type === 'kpi')
    return (
      <div class="kpis">
        {v.chart.items.map((k) => (
          <div key={k.label}>
            <span>{k.label}</span>
            <b>{num(k.value)}</b>
            {k.delta != null ? <em class={k.delta < 0 ? 'dn' : ''}>{`${k.delta > 0 ? '+' : ''}${num(k.delta)}%`}</em> : null}
          </div>
        ))}
      </div>
    )
  if (v.chart?.type === 'image')
    return (
      <div class="pgchart">
        <b>{v.chart.title}</b>
        <img class="pgimg" src={`data:${v.chart.mediaType === 'image/jpeg' ? 'image/jpeg' : 'image/png'};base64,${v.chart.data}`} alt={v.chart.title} />
      </div>
    )
  if (v.chart) {
    const pts = v.chart.points
    const max = Math.max(1e-9, ...pts.map((p) => Math.abs(p.value)))
    return (
      <div class="pgchart">
        <b>{v.chart.title}</b> <small>{v.chart.subtitle}</small>
        {pts.map((p) => (
          <div key={p.label} class="pgrow">
            <span>{p.label}</span>
            <div class="bar1">
              <i style={{ width: `${(Math.abs(p.value) / max) * 100}%` }} />
            </div>
            <code>{num(p.value)}</code>
          </div>
        ))}
      </div>
    )
  }
  if (v.diagram) {
    const d = v.diagram
    const rows =
      d.kind === 'steps'
        ? d.steps.map((s) => `${t(s.state === 'done' ? 'pg.step.done' : s.state === 'current' ? 'pg.step.now' : 'pg.step.next')}: ${s.label}`)
        : d.kind === 'tree'
          ? [d.root.label, ...d.children.map((c) => `  ${c.label}`)]
          : d.rows.map((r) => `${r.label}: ${r.left} / ${r.right}`)
    return (
      <div class="pgchart">
        <b>{d.title}</b> <small>{d.kind}</small>
        <pre>{rows.join('\n')}</pre>
      </div>
    )
  }
  return null
}

/** The filters that do not fit the head of a list: a button with how many are on, the fields in a small panel. */
export function Filters(p: { active: number; onClear: () => void; children: ComponentChildren; tour?: string }) {
  return (
    <Pop
      label={t('tr.filters')}
      align="end"
      trigger={
        <button type="button" class={`btn sq ${p.active ? 'on' : ''}`} aria-label={t('tr.filters')} title={t('tr.filters')} data-tour={p.tour}>
          <Icon name="settings" />
          {p.active ? <b>{num(p.active)}</b> : null}
        </button>
      }
    >
      {p.children}
      {p.active ? (
        <Btn sm kind="ghost" onClick={p.onClear}>
          {t('tr.clear')}
        </Btn>
      ) : null}
    </Pop>
  )
}

/** A turn just tried, kept as a test case of the agent: the question, and a check for each tool it used. */
export function SaveCase({ app, agent, turn }: { app: ConsoleApplication; agent: string; turn: { said: string; tools: string[] } }) {
  const [state, setState] = useState<'no' | 'busy' | 'yes'>('no')
  const save = async (e: Event) => {
    const el = e.currentTarget as Element
    setState('busy')
    try {
      const name = caseName(turn.said, (await forApp(app.id).admin.evals.cases(agent)).map((c) => c.name))
      await forApp(app.id).admin.evals.putCase(agent, name, {
        input: turn.said,
        checks: [...new Set(turn.tools)].map((tool) => ({ type: 'tool_called' as const, tool })),
        enabled: true,
      })
      sparkle(el)
      toast(t('sc.saved'), name)
      setState('yes')
    } catch (err) {
      setState('no')
      toast(t('evals.notSaved'), describe(err), null)
    }
  }
  return state === 'yes' ? (
    <a class="lnk" href={appHref(app.slug, 'evals', agent)}>
      {t('sc.open')}
    </a>
  ) : (
    <Btn sm kind="ghost" busy={state === 'busy' ? t('common.saving') : false} disabled={app.role === 'viewer'} onClick={(e) => void save(e)}>
      <Icon name="evals" />
      {t('sc.save')}
    </Btn>
  )
}
