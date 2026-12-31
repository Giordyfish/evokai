/** The rows of an agent's own client tools or interface components: a name, a description for the model, a schema. */
import type { ComponentChildren } from 'preact'
import { blankTool, type ClientToolRow, MAX_TOOLS, type RowKind, toolProblems } from '../clientTools'
import { t } from '../i18n'
import { Btn, Field, Switch } from '../ui'

export function CustomRows(p: {
  kind: RowKind
  rows: ClientToolRow[]
  onChange: (rows: ClientToolRow[]) => void
  /** Draws a line with a name, a note and a control, as the page does. */
  row: (name: string, note: string, control: ComponentChildren) => ComponentChildren
}) {
  const issues = toolProblems(p.rows, p.kind)
  const own = p.kind === 'component'
  return (
    <>
      {p.rows.map((r, i) => {
        const edit = (patch: Partial<ClientToolRow>) => p.onChange(p.rows.map((x, j) => (j === i ? { ...x, ...patch } : x)))
        const issue = issues[i]
        return (
          <div key={i} class="opt" style="display:block">
            <Field label={t('ag.customNameLabel')}>
              <input class="in mono" value={r.name} onInput={(e) => edit({ name: e.currentTarget.value })} />
            </Field>
            <Field label={t('ag.customDescriptionLabel')}>
              <textarea class="in" value={r.description} onInput={(e) => edit({ description: e.currentTarget.value })} />
            </Field>
            <Field label={own ? t('cmp.data') : t('ag.customParameters')}>
              <textarea class="in mono" spellcheck={false} style="min-height:120px" value={r.parameters} onInput={(e) => edit({ parameters: e.currentTarget.value })} />
            </Field>
            {own ? null : p.row(t('ag.customWait'), t('ag.customWaitHint'), <Switch on={r.wait} aria={t('ag.customWait')} onChange={(v) => edit({ wait: v })} />)}
            {issue ? <p class="hint bad">{t(issue)}</p> : null}
            <Btn onClick={() => p.onChange(p.rows.filter((_, j) => j !== i))}>{t('ag.customRemove')}</Btn>
          </div>
        )
      })}
      {p.rows.length >= MAX_TOOLS ? (
        <p class="hint">{own ? t('cmp.tooMany') : t('ag.customTooMany')}</p>
      ) : (
        <Btn onClick={() => p.onChange([...p.rows, blankTool()])}>{own ? t('cmp.add') : t('ag.customAdd')}</Btn>
      )}
    </>
  )
}
