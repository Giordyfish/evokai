/** New versions of Evokai: how the console reads what the service says of them. */
import type { DesktopProgram, ServerUpdate, UpdatesView } from '@client/core/types'
import { has, t } from './i18n'

/** The steps a person sees, in order; `asked` and `finish` are the ends of the first and the last. */
export const STEPS = ['check', 'download', 'backup', 'replace', 'wait'] as const

/** Whether an update is being installed. */
export const running = (v: UpdatesView | null): boolean => !!v?.install?.update && !v.install.update.outcome

/** How far an update is: the index of the step at work, `STEPS.length` when they are all done. */
export function stepAt(u: ServerUpdate): number {
  if (u.step === 'finish') return STEPS.length
  return Math.max(0, STEPS.indexOf(u.step as (typeof STEPS)[number]))
}

/** The last update when it did not work and still matters: that version is still newer and was not skipped. */
export function failed(v: UpdatesView): ServerUpdate | null {
  const u = v.install?.update
  if (!u?.outcome || u.outcome === 'installed' || !v.notice) return null
  return v.releases.some((r) => r.version === u.to) ? u : null
}

const known = (key: string, fallback: 'updates.error.internal' | 'updates.reason.other'): string => t(has(key) ? key : fallback)
/** Why an update did not work. */
export const errorText = (code: string | null | undefined): string => known(`updates.error.${code ?? ''}`, 'updates.error.internal')
/** Why the updater cannot install now. */
export const reasonText = (code: string | null | undefined): string => known(`updates.reason.${code ?? ''}`, 'updates.reason.other')

/** Whether to propose the new version: not when it installs itself, a company decides or the person said «not now». */
export const proposes = (p: DesktopProgram | null, put: string): boolean =>
  Boolean(p?.window && !p.managed && p.updates !== 'auto' && p.update.state === 'available' && p.update.version && p.update.version !== put)
