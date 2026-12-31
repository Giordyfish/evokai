/** Pure helpers of an agent's environments: what holds a promotion back, what test shares with production. */
import type { AgentEnvironments } from '@client/core/types'

import { num, t, type TextKey } from './i18n'

/** Why the version in test cannot go to production now; null when it can. The server decides again. */
export function heldBack(e: AgentEnvironments): string | null {
  if (!e.test) return t('env.testEmpty')
  if (e.test.version === e.production.version) return t('env.same')
  if (e.minPassRate == null) return null
  const { cases, passRate } = e.test.tests
  const min = num(e.minPassRate)
  if (!cases) return t('env.needsCases', { min })
  if (passRate == null) return t('env.needsRun', { min })
  return passRate < e.minPassRate ? t('env.below', { rate: num(passRate, { maximumFractionDigits: 1 }), min }) : null
}

/** What the version in test uses that production uses as it is, a line a kind. */
export const sharedLines = (e: AgentEnvironments): string[] =>
  Object.entries(e.test?.shared ?? {}).map(([kind, names]) => `${t(`env.kind.${kind}` as TextKey)}: ${names.join(', ')}`)
