/** The data protection profile as the console's form edits it. */
import type { DataProtection } from '@client/core/types'

export const GEOS = ['eu', 'us', 'apac', 'global'] as const
export const RETENTION = ['any', 'no_training', 'zero_retention'] as const

const list = (s: string): string[] =>
  s
    .split(/[\s,]+/)
    .map((x) => x.trim())
    .filter(Boolean)

/** What the form holds: the lists as typed. */
export interface ProfileValues {
  geos: string[]
  countries: string
  eu: boolean
  jurisdictions: string
  retention: (typeof RETENTION)[number]
  voices: boolean
  recognition: boolean
  vendors: string
  /** Built-in tools may keep data at the provider (never with zero retention). */
  storage?: boolean
}

/** A stored profile as the form shows it. */
export function profileForm(p: DataProtection): ProfileValues {
  const j = p.jurisdiction ?? []
  return {
    geos: p.residency?.geographies ?? [],
    countries: (p.residency?.countries ?? []).join(', '),
    eu: j.includes('eu'),
    jurisdictions: j.filter((x) => x !== 'eu').join(', '),
    retention: (p.retention as ProfileValues['retention'] | undefined) ?? 'any',
    voices: Boolean(p.browser?.online_voices),
    recognition: Boolean(p.browser?.online_recognition),
    vendors: (p.browser?.vendors ?? []).join(', '),
    storage: Boolean(p.provider_tool_storage),
  }
}

/** The profile the form describes (null when nothing is set). */
export function profileFrom(f: ProfileValues): DataProtection | null {
  const out: DataProtection = {}
  const countries = list(f.countries).map((c) => c.toUpperCase())
  if (f.geos.length || countries.length) {
    out.residency = {}
    if (f.geos.length) out.residency.geographies = f.geos
    if (countries.length) out.residency.countries = countries
  }
  const j = [...(f.eu ? ['eu'] : []), ...list(f.jurisdictions).map((c) => c.toUpperCase())]
  if (j.length) out.jurisdiction = j
  if (f.retention !== 'any') out.retention = f.retention
  if (f.storage && f.retention !== 'zero_retention') out.provider_tool_storage = true
  const vendors = list(f.vendors)
  if (f.voices || f.recognition || vendors.length) {
    out.browser = { online_voices: f.voices, online_recognition: f.recognition }
    if (vendors.length) out.browser.vendors = vendors
  }
  return Object.keys(out).length ? out : null
}

