/** The caps, one row each: who it binds, its period, its maximum, its reset and, for an application, the share used. */
import type { CapPeriod, ConsoleCapShare } from '@client/core/types'
import { type CapRow, PERIODS, WEEKDAYS, weekdayName, withPeriod } from '../caps'
import { sharePct } from '../format'
import { t } from '../i18n'
import { Btn } from '../ui'

export function CapsTable(p: { rows: CapRow[]; setRows: (r: CapRow[]) => void; currency: string; used?: (r: CapRow) => ConsoleCapShare | null }) {
  const { rows, setRows } = p
  const set = (i: number, r: CapRow) => setRows(rows.map((x, k) => (k === i ? r : x)))
  return (
    <>
      <table class="tbl stack caps-t" style="margin-top:8px">
        <thead>
          <tr>
            <th>{t('limits.capWho')}</th>
            <th>{t('limits.capPeriod')}</th>
            <th>{t('limits.capAmount', { currency: p.currency })}</th>
            <th>{t('limits.capResets')}</th>
            {p.used ? <th>{t('limits.capUsed')}</th> : null}
            <th />
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => {
            const used = p.used?.(r)
            return (
              <tr key={i}>
                <td data-l={t('limits.capWho')}>
                  <select class="in" aria-label={t('limits.capWho')} value={r.scope} onChange={(e) => set(i, { ...r, scope: e.currentTarget.value as CapRow['scope'] })}>
                    <option value="application">{t('limits.capApp')}</option>
                    <option value="subject">{t('limits.capUser')}</option>
                  </select>
                </td>
                <td data-l={t('limits.capPeriod')}>
                  <select class="in" aria-label={t('limits.capPeriod')} value={r.period} onChange={(e) => set(i, withPeriod(r, e.currentTarget.value as CapPeriod))}>
                    {PERIODS.map((x) => (
                      <option key={x} value={x}>
                        {t(`limits.period.${x}`)}
                      </option>
                    ))}
                  </select>
                </td>
                <td data-l={t('limits.capAmount', { currency: p.currency })}>
                  <input class="in num" inputMode="decimal" aria-label={t('limits.capAmount', { currency: p.currency })} value={r.amount} onInput={(e) => set(i, { ...r, amount: e.currentTarget.value, fromUsd: false })} />
                  {r.fromUsd ? <div class="hint">{t('limits.wasUsd', { currency: p.currency })}</div> : null}
                </td>
                <td data-l={t('limits.capResets')}>
                  {r.period === 'week' ? (
                    <select class="in" aria-label={t('limits.capResets')} value={r.resets} onChange={(e) => set(i, { ...r, resets: e.currentTarget.value })}>
                      {WEEKDAYS.map((d) => (
                        <option key={d} value={d}>
                          {weekdayName(d)}
                        </option>
                      ))}
                    </select>
                  ) : r.period === 'month' ? (
                    <input class="in num" inputMode="numeric" aria-label={t('limits.capMonthDayLabel')} title={t('limits.capMonthDayHint')} value={r.resets} onInput={(e) => set(i, { ...r, resets: e.currentTarget.value })} />
                  ) : (
                    <span class="hint">{t('limits.resetsDaily')}</span>
                  )}
                </td>
                {p.used ? (
                <td class="num" data-l={t('limits.capUsed')}>
                  {used ? (
                    <span title={r.scope === 'subject' ? t('limits.usedTop') : undefined}>
                      {sharePct(used.usedPct)}
                      {r.scope === 'subject' ? <span class="hint"> {t('limits.usedTopShort')}</span> : null}
                    </span>
                  ) : (
                    <span class="hint">{t('limits.capNew')}</span>
                  )}
                </td>
                ) : null}
                <td>
                  <Btn sm kind="ghost danger" onClick={() => setRows(rows.filter((_, k) => k !== i))}>
                    {t('limits.remove')}
                  </Btn>
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
      {!rows.length ? <p class="hint">{t('limits.noCaps')}</p> : null}
    </>
  )
}
