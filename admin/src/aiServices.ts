/**
 * Which AI services a choice blocks, as the service decides it (`evokai.gateway.ai_services.blocked`): the lists on the
 * Gateway proxy page, on a gateway's Rules page and on Evokai Desktop's Protection page show it before it is saved.
 */
import type { AiBlocks, AiService } from '@client/core/types'

export const NOTHING: AiBlocks = { all: false, regions: [], kinds: [], services: [], allowed: [] }

/** Who is in use, for what a choice leaves open. */
export interface InUse {
  /** The providers whose traffic Evokai reads: its own rules decide there. */
  read: readonly string[]
  /** The providers a group never blocks: only a service's own switch does. */
  spare: readonly string[]
}

const isRead = (s: AiService, use: InUse): boolean => !!s.provider && use.read.includes(s.provider)
const isSpare = (s: AiService, use: InUse): boolean => !!s.provider && use.spare.includes(s.provider)
/** Only programs use it. */
const isBase = (s: AiService): boolean => s.kinds.length === 1 && s.kinds[0] === 'developer'

export const isBlocked = (c: AiBlocks, s: AiService, use: InUse): boolean => {
  if (c.allowed.includes(s.id) || isRead(s, use)) return false
  if (c.services.includes(s.id)) return true
  if (isSpare(s, use)) return false
  if (isBase(s)) return c.kinds.includes('developer')
  return c.all || c.regions.includes(s.region) || s.kinds.some((k) => c.kinds.includes(k))
}

/** Why a service stays open though a group it belongs to is blocked. */
export const openWhy = (c: AiBlocks, s: AiService, use: InUse): 'read' | 'spare' | 'base' | null => {
  if (isRead(s, use)) return 'read'
  const grouped = c.all || c.regions.includes(s.region) || s.kinds.some((k) => c.kinds.includes(k))
  if (!grouped || isBlocked(c, s, use) || c.allowed.includes(s.id)) return null
  return isSpare(s, use) ? 'spare' : isBase(s) ? 'base' : null
}

/** The choice with one service blocked or open, by name only where the groups do not already say so. */
export const flip = (c: AiBlocks, s: AiService, on: boolean, use: InUse): AiBlocks => {
  const plain = { ...c, services: c.services.filter((x) => x !== s.id), allowed: c.allowed.filter((x) => x !== s.id) }
  if (isBlocked(plain, s, use) === on) return plain
  return on ? { ...plain, services: [...plain.services, s.id] } : { ...plain, allowed: [...plain.allowed, s.id] }
}

export const toggled = <T>(list: readonly T[], x: T, on: boolean): T[] => (on ? [...list.filter((y) => y !== x), x] : list.filter((y) => y !== x))

/** The same choice, whatever the order it was made in. */
export const sameChoice = (a: AiBlocks, b: AiBlocks): boolean => {
  const flat = (c: AiBlocks) => JSON.stringify([c.all, ...[c.regions, c.kinds, c.services, c.allowed].map((x) => [...x].sort())])
  return flat(a) === flat(b)
}

/** The services a search finds: by name, company, address, or the words given for each (its country, its kinds). */
export const found = (items: readonly AiService[], query: string, words: (s: AiService) => string): AiService[] => {
  const q = query.trim().toLowerCase()
  return q ? items.filter((s) => `${s.name} ${s.company} ${s.domains.join(' ')} ${words(s)}`.toLowerCase().includes(q)) : [...items]
}
