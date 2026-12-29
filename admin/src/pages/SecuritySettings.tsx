/**
 * The settings of the security controls as a form, at any level: allowed links, refused topics, tool lists, rates and
 * limits. Each one says whether it is chosen here or comes from above, and goes back with one click. «Advanced» shows
 * the same settings as JSON.
 */
import type { ComponentChildren } from 'preact'
import { useState } from 'preact/hooks'

import { t } from '../i18n'
import { type Above, rates, readSetting, SECURITY_FIELDS, SECURITY_GROUPS, writeSetting } from '../securityFields'
import { equal, helpOf, inWords, type Level, nameOf, sourceText, valueText } from '../settings'
import { Btn, Icon } from '../ui'
import { InheritRow } from './InheritRow'
import { JsonBox } from './JsonBox'
import { NumberInput, SettingControl, wideControl } from './SettingControl'

type Json = Record<string, unknown>

export function SecuritySettings(p: {
  /** What this level says: only what differs from above. */
  value: Json
  onChange: (v: Json) => void
  /** What applies without this level, setting by setting, and who gives it. */
  above: Above
  /** The level being edited, to read the sources from there. */
  level: Level | 'agent'
  disabled?: boolean
  /** Settings another panel of the page edits, by the start of their path (`injection.classifier`). */
  skip?: string[]
  hint?: ComponentChildren
}) {
  return (
    <div class="secset inhs">
      {SECURITY_GROUPS.map((g) => {
        const fields = SECURITY_FIELDS[g].filter((f) => !p.skip?.some((x) => f.path.join('.').startsWith(x)))
        if (!fields.length) return null
        const own = fields.filter((f) => readSetting(p.value, f.path) !== undefined).length
        return (
          <details key={g} class="more secg" open={g === 'topics' || own > 0}>
            <summary>
              {t(`secg.${g}`)}
              {own ? <small>{t('inh.chosenHere', { n: own })}</small> : null}
            </summary>
            {fields.map((f) => {
              const mine = readSetting(p.value, f.path)
              const up = readSetting(p.above.settings, f.path) ?? null
              const set = (v: unknown) => p.onChange(writeSetting(p.value, f.path, v))
              const value = mine === undefined ? up : mine
              const from = sourceText(p.above.source(f.path.join('.')), p.level)
              return (
                <InheritRow
                  key={f.id}
                  name={nameOf(f.id)}
                  code={f.path.join('.')}
                  help={helpOf(f.id)}
                  own={mine !== undefined}
                  wide={wideControl(f) || f.kind === 'text' || (f.options?.length ?? 0) > 4}
                  source={mine === undefined ? from : p.level === 'agent' && equal(mine, up) ? t('inh.sameAsApp') : t('inh.src.here')}
                  above={mine === undefined ? undefined : p.level === 'agent' ? (equal(mine, up) ? undefined : t('inh.appHas', { value: valueText(f, up) })) : equal(mine, up) ? t('inh.sameWithout', { source: inWords(from) }) : t('inh.without', { value: valueText(f, up), source: inWords(from) })}
                  onInherit={p.disabled ? undefined : () => set(undefined)}
                >
                  {f.id === 'security.tools.rate_per_minute' ? (
                    <Rates value={value} disabled={p.disabled} onChange={set} />
                  ) : (
                    <SettingControl item={f} value={value} disabled={p.disabled} onChange={set} />
                  )}
                </InheritRow>
              )
            })}
          </details>
        )
      })}
      <JsonBox value={p.value} onChange={p.onChange} disabled={p.disabled} hint={p.hint} />
    </div>
  )
}

/** Calls per minute, for every tool and for single ones. */
function Rates(p: { value: unknown; disabled?: boolean; onChange: (v: Record<string, number>) => void }) {
  const [tool, setTool] = useState('')
  const now = rates(p.value)
  const put = (list: Array<[string, number]>) => p.onChange(Object.fromEntries(list))
  const add = () => {
    const name = tool.trim()
    if (name && !now.some(([k]) => k === name)) put([...now, [name, 10]])
    setTool('')
  }
  return (
    <div class="listin">
      {now.map(([k, n]) => (
        <div class="affix" key={k}>
          <span class="ratek">{k === '*' ? t('inh.everyTool') : <code>{k}</code>}</span>
          <NumberInput item={{ kind: 'int', min: 1, unit: 'per_minute' }} name={k === '*' ? t('inh.everyTool') : k} value={n} disabled={p.disabled} onChange={(v) => v && put(now.map(([a, b]) => [a, a === k ? v : b]))} />
          {p.disabled || k === '*' ? null : (
            <Btn sm kind="ghost ic" label={t('inh.removeX', { name: k })} onClick={() => put(now.filter(([a]) => a !== k))}>
              <Icon name="x" />
            </Btn>
          )}
        </div>
      ))}
      {p.disabled ? null : (
        <div class="affix">
          <input class="in mono" value={tool} placeholder={t('inh.toolPh')} aria-label={t('inh.toolPh')} onInput={(e) => setTool(e.currentTarget.value)} onKeyDown={(e) => e.key === 'Enter' && (e.preventDefault(), add())} />
          <Btn sm disabled={!tool.trim()} onClick={add}>
            {t('inh.add')}
          </Btn>
        </div>
      )}
    </div>
  )
}
