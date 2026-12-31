/**
 * Confirmation rules (ask rules): the editor shared by the agent editor and the Permissions page, and the application's
 * panel on Permissions. A rule only tightens (it asks the person, asks a manager, or refuses); the service checks every rule again when it is saved.
 */
import { useState } from 'preact/hooks'
import { useUnsaved } from '../unsaved'

import type { AskRule, AskRulesView, ConsoleApplication } from '@client/core/types'
import { describe, forApp } from '../api'
import { OPS, PERS, blankAmount, blankRow, moveRow, ruleProblems, rulesOf, toRow, type AmountOp, type AmountPer, type AmountProblem, type AmountRow, type Effect, type RuleRow } from '../askRules'
import { done, sparkle, toast } from '../magic'
import { useLoad } from '../state'
import { Btn, Field, Panel, Seg, Switch, Tag, type Tone } from '../ui'
import { Loads } from './common'
import { t } from '../i18n'

const EFFECTS = ['ask', 'manager', 'refuse', 'default'] as const satisfies readonly Effect[]
const TONES: Record<Effect, Tone> = { ask: 'gold', manager: 'vi', refuse: 'bad', default: '' }

/** The amount a rule compares: on the call, or on the person's total over a period. */
function AmountFields({ id, a, put }: { id: string; a: AmountRow; put: (patch: Partial<AmountRow>) => void }) {
  return (
    <div class="grid g2" style="gap:0 14px">
      <Field label={t('ask.amount.argument')} id={`${id}-amt`} hint={t('ask.amount.argumentHint')}>
        <input id={`${id}-amt`} class="in" spellcheck={false} value={a.argument} onInput={(e) => put({ argument: e.currentTarget.value })} />
      </Field>
      <Field label={t('ask.amount.value')} id={`${id}-value`} hint={t('ask.amount.valueHint')}>
        <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center">
          <select class="in" style="flex:0 1 150px;width:auto" aria-label={t('ask.amount.op')} value={a.op} onChange={(e) => put({ op: e.currentTarget.value as AmountOp })}>
            {OPS.map((o) => (
              <option key={o} value={o}>
                {t(`ask.op.${o}`)}
              </option>
            ))}
          </select>
          <input id={`${id}-value`} class="in" style="flex:1 1 90px;width:auto" inputMode="decimal" spellcheck={false} value={a.value} onInput={(e) => put({ value: e.currentTarget.value })} />
          {a.op === 'between' ? (
            <>
              <span>{t('ask.amount.and')}</span>
              <input class="in" style="flex:1 1 90px;width:auto" inputMode="decimal" spellcheck={false} aria-label={t('ask.amount.to')} value={a.to} onInput={(e) => put({ to: e.currentTarget.value })} />
            </>
          ) : null}
        </div>
      </Field>
      <Field label={t('ask.amount.currency')} id={`${id}-cur`} hint={t('ask.amount.currencyHint')}>
        <input id={`${id}-cur`} class="in" spellcheck={false} maxLength={3} placeholder="EUR" value={a.currency} onInput={(e) => put({ currency: e.currentTarget.value })} />
      </Field>
      <Field label={t('ask.amount.currencyArgument')} id={`${id}-curarg`} hint={t('ask.amount.currencyArgumentHint')}>
        <input id={`${id}-curarg`} class="in" spellcheck={false} placeholder="currency" value={a.currencyArgument} onInput={(e) => put({ currencyArgument: e.currentTarget.value })} />
      </Field>
      <Field label={t('ask.amount.per')} id={`${id}-per`} hint={t('ask.amount.perHint')}>
        <select id={`${id}-per`} class="in" value={a.per} onChange={(e) => put({ per: e.currentTarget.value as AmountPer })}>
          {PERS.map((x) => (
            <option key={x} value={x}>
              {t(`ask.per.${x}`)}
            </option>
          ))}
        </select>
      </Field>
    </div>
  )
}

/** The editor of an ordered list of rules. `tools`: names offered as suggestions, with whether each changes data. */
export function RulesEditor(p: {
  rows: RuleRow[]
  onChange: (rows: RuleRow[]) => void
  tools: Array<{ name: string; mutating: boolean }>
  idPrefix: string
}) {
  const mutating = new Set(p.tools.filter((x) => x.mutating).map((x) => x.name))
  const problems = ruleProblems(p.rows, mutating)
  const listId = `${p.idPrefix}-tools`
  const put = (i: number, patch: Partial<RuleRow>) => p.onChange(p.rows.map((r, k) => (k === i ? { ...r, ...patch } : r)))
  return (
    <div class="askrules">
      <datalist id={listId}>
        {p.tools.map((x) => (
          <option key={x.name} value={x.name} />
        ))}
      </datalist>
      {p.rows.length ? null : <p class="hint">{t('ask.empty')}</p>}
      {p.rows.map((r, i) => {
        const id = `${p.idPrefix}-${i}`
        return (
          <div key={i} class="askrule" style="border-top:1px solid var(--hair);padding:12px 0">
            <div style="display:flex;align-items:center;gap:8px;margin-bottom:6px">
              <b>{t('ask.rule', { n: i + 1 })}</b>
              {mutating.has(r.action.trim()) ? <Tag tone="gold">{t('ask.writes')}</Tag> : null}
              <span style="flex:1" />
              <Btn sm disabled={i === 0} onClick={() => p.onChange(moveRow(p.rows, i, -1))}>
                {t('ask.up')}
              </Btn>
              <Btn sm disabled={i === p.rows.length - 1} onClick={() => p.onChange(moveRow(p.rows, i, 1))}>
                {t('ask.down')}
              </Btn>
              <Btn sm onClick={() => p.onChange(p.rows.filter((_, k) => k !== i))}>
                {t('ask.remove')}
              </Btn>
            </div>
            <div class="grid g2" style="gap:0 14px">
              <Field label={t('ask.action')} id={`${id}-action`} hint={t('ask.actionHint')}>
                <input id={`${id}-action`} class="in" list={listId} spellcheck={false} value={r.action} onInput={(e) => put(i, { action: e.currentTarget.value })} />
              </Field>
              <Field label={t('ask.effect')} hint={t('ask.effectHint')}>
                <Seg
                  options={EFFECTS}
                  labels={{ ask: t('ask.effect.ask'), manager: t('ask.effect.manager'), refuse: t('ask.effect.refuse'), default: t('ask.effect.default') }}
                  value={r.effect}
                  onChange={(v) => put(i, { effect: v })}
                />
              </Field>
              <Field label={t('ask.argument')} id={`${id}-arg`} hint={t('ask.argumentHint')}>
                <input id={`${id}-arg`} class="in" spellcheck={false} value={r.argument} onInput={(e) => put(i, { argument: e.currentTarget.value })} />
              </Field>
              <Field label={t('ask.resource')} id={`${id}-res`} hint={t('ask.resourceHint')}>
                <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center">
                  <input id={`${id}-res`} class="in" style="flex:1 1 140px;width:auto" spellcheck={false} value={r.resource} onInput={(e) => put(i, { resource: e.currentTarget.value })} />
                  <Seg
                    options={['value', 'host'] as const}
                    labels={{ value: t('ask.part.value'), host: t('ask.part.host') }}
                    value={r.part}
                    disabled={!r.argument.trim()}
                    onChange={(v) => put(i, { part: v })}
                  />
                </div>
              </Field>
            </div>
            {r.effect === 'manager' ? (
              <div class="grid g2" style="gap:0 14px">
                <Field label={t('ask.manager.role')} hint={t('ask.manager.roleHint')}>
                  <Seg
                    options={['operator', 'owner'] as const}
                    labels={{ operator: t('ask.manager.operator'), owner: t('ask.manager.owner') }}
                    value={r.role}
                    onChange={(v) => put(i, { role: v })}
                  />
                </Field>
                <Field label={t('ask.manager.wait')} id={`${id}-wait`} hint={t('ask.manager.waitHint')}>
                  <input id={`${id}-wait`} class="in" inputMode="numeric" maxLength={3} placeholder="168" value={r.waitHours} onInput={(e) => put(i, { waitHours: e.currentTarget.value })} />
                </Field>
                <Field label={t('ask.manager.groups')} id={`${id}-groups`} hint={t('ask.manager.groupsHint')}>
                  <input id={`${id}-groups`} class="in" spellcheck={false} value={r.groups} onInput={(e) => put(i, { groups: e.currentTarget.value })} />
                </Field>
              </div>
            ) : null}
            <div style="margin:2px 0 12px">
              <Switch on={r.amount !== null} label={t('ask.amount')} onChange={(on) => put(i, { amount: on ? blankAmount() : null })} />
            </div>
            {r.amount ? <AmountFields id={id} a={r.amount} put={(patch) => put(i, { amount: { ...r.amount!, ...patch } })} /> : null}
            <div class="grid g2" style="gap:0 14px">
              <Field label={t('ask.labelEn')} id={`${id}-en`} hint={t('ask.labelHint')}>
                <input id={`${id}-en`} class="in" value={r.labelEn} onInput={(e) => put(i, { labelEn: e.currentTarget.value })} />
              </Field>
              <Field label={t('ask.labelIt')} id={`${id}-it`}>
                <input id={`${id}-it`} class="in" value={r.labelIt} onInput={(e) => put(i, { labelIt: e.currentTarget.value })} />
              </Field>
              <Field label={t('ask.tags')} id={`${id}-tags`} hint={t('ask.tagsHint')}>
                <input id={`${id}-tags`} class="in" spellcheck={false} value={r.tags} onInput={(e) => put(i, { tags: e.currentTarget.value })} />
              </Field>
              <Field label={t('ask.id')} id={`${id}-id`} hint={t('ask.idHint')}>
                <input id={`${id}-id`} class="in" spellcheck={false} value={r.id} onInput={(e) => put(i, { id: e.currentTarget.value })} />
              </Field>
            </div>
          </div>
        )
      })}
      {problems.map((x) => (
        <p key={`${x.n}${x.kind}`} class="hint" role="alert" style="color:var(--s-bad)">
          {x.kind === 'lifts'
            ? t('ask.liftsWrite', { n: x.n, tool: x.tool })
            : x.kind === 'orphan'
              ? t('ask.orphanDefault', { n: x.n })
              : x.kind === 'argument'
                ? t('ask.needsArgument', { n: x.n })
                : x.kind === 'wait'
                  ? t('ask.problem.wait', { n: x.n })
                  : t(`ask.problem.${x.kind.slice(7) as AmountProblem}`, { n: x.n })}
        </p>
      ))}
      <Btn sm onClick={() => p.onChange([...p.rows, blankRow()])}>
        {t('ask.add')}
      </Btn>
    </div>
  )
}

/** An amount limit in a few signs. */
function amountText(a: NonNullable<AskRule['amount']>): string {
  const end = a.op === 'between' ? ` … ${a.to}` : ''
  const sign = a.op === 'between' ? '' : `${a.op ?? '>'} `
  return `${a.argument}: ${sign}${a.value}${end}${a.currency ? ` ${a.currency}` : ''}${a.per ? ` (${t(`ask.per.${a.per}`)})` : ''}`
}

/** A read-only list of rules (the deployment's, an agent's). */
export function RuleList({ rules }: { rules: AskRule[] }) {
  return (
    <ul class="hint" style="margin:4px 0 0 18px">
      {rules.map((r, i) => (
        <li key={i}>
          <code>{r.action}</code>
          {r.argument ? (
            <>
              {' '}
              <code>{`${r.argument}${r.part === 'host' ? ` (${t('ask.part.host')})` : ''} = ${r.resource ?? '*'}`}</code>
            </>
          ) : null}{' '}
          {r.amount ? (
            <>
              <code>{amountText(r.amount)}</code>{' '}
            </>
          ) : null}
          <Tag tone={TONES[r.effect ?? 'ask']}>{t(`ask.effect.${r.effect ?? 'ask'}`)}</Tag>
          {r.tags?.length ? <> {r.tags.join(', ')}</> : null}
        </li>
      ))}
    </ul>
  )
}

/** The application's confirmation rules, on the Permissions page. */
export function AskRulesPanel({ app }: { app: ConsoleApplication }) {
  const api = forApp(app.id)
  const load = useLoad(() => api.admin.askRules.get(), [app.id])
  return (
    <Loads load={load} what={t('ask.title')}>
      {(view) => <AppRules key={JSON.stringify(view.rules)} app={app} view={view} onSaved={(v) => load.set(v)} />}
    </Loads>
  )
}

function AppRules({ app, view, onSaved }: { app: ConsoleApplication; view: AskRulesView; onSaved: (v: AskRulesView) => void }) {
  const api = forApp(app.id)
  const [rows, setRows] = useState<RuleRow[]>(view.rules.map(toRow))
  const [saving, setSaving] = useState(false)
  const dirty = JSON.stringify(rulesOf(rows)) !== JSON.stringify(rulesOf(view.rules.map(toRow)))
  const save = async (e?: Event): Promise<boolean> => {
    const btn = e?.currentTarget as HTMLElement | undefined
    setSaving(true)
    try {
      const next = await api.admin.askRules.put(rulesOf(rows))
      sparkle(btn)
      done(btn)
      toast(t('ask.saved'), t('ask.savedSub'))
      onSaved(next)
      return true
    } catch (err) {
      toast(t('ask.notSaved'), describe(err), null)
      return false
    } finally {
      setSaving(false)
    }
  }
  useUnsaved(dirty, { label: t('ask.title'), save: () => save(), discard: () => setRows(view.rules.map(toRow)) })
  return (
    <Panel
      title={t('ask.title')}
      actions={
        <Btn kind="pri" check busy={saving ? t('common.saving') : false} disabled={!dirty} onClick={(e) => void save(e)}>
          {t('ask.save')}
        </Btn>
      }
    >
      <p class="hint">{t('ask.note')}</p>
      {view.deployment.length ? (
        <>
          <p class="hint" style="margin-top:8px">
            <b>{t('ask.deployment')}</b>
          </p>
          <RuleList rules={view.deployment} />
        </>
      ) : null}
      <RulesEditor rows={rows} onChange={setRows} tools={view.tools} idPrefix="app-ask" />
      {view.agents.length ? (
        <>
          <p class="hint" style="margin-top:12px">
            <b>{t('ask.agents')}</b>
          </p>
          {view.agents.map((a) => (
            <div key={a.name} style="margin-top:6px">
              <code>{a.name}</code>
              <RuleList rules={a.rules} />
            </div>
          ))}
        </>
      ) : null}
    </Panel>
  )
}
