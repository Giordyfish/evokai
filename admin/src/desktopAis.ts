/**
 * The AIs of this computer as the Protection page shows them: one row for each, however many ways there are to use it
 * (a coding tool, an app, a site), and what the person chose for all the others.
 */
import type { AiBlocks, AiService, DesktopChoice, DesktopProtection } from '@client/core/types'
import { isException, isBlocked, type InUse } from './aiServices'

type Tool = DesktopProtection['tools'][number]
type Chat = DesktopProtection['chats']['tools'][number]

/** One way to use an AI. */
export type Place = { id: string; chat: false; tool: Tool } | { id: string; chat: true; tool: Chat }

/** Each AI, with the ids of its places: the coding tool first. */
export const FAMILIES: ReadonlyArray<{ id: string; name: string; places: readonly string[] }> = [
  { id: 'claude', name: 'Claude', places: ['claude_code', 'claude'] },
  { id: 'chatgpt', name: 'ChatGPT', places: ['codex', 'chatgpt'] },
  { id: 'gemini', name: 'Gemini', places: ['gemini_cli', 'gemini'] },
  { id: 'microsoft', name: 'Microsoft Copilot', places: ['m365_copilot'] },
  { id: 'github', name: 'GitHub Copilot', places: ['copilot'] },
  { id: 'mistral', name: 'Mistral', places: ['vibe', 'le_chat'] },
  { id: 'grok', name: 'Grok', places: ['grok'] },
  { id: 'cursor', name: 'Cursor', places: ['cursor'] },
  { id: 'windsurf', name: 'Windsurf', places: ['windsurf'] },
  { id: 'amp', name: 'Amp', places: ['amp'] },
  { id: 'kiro', name: 'Kiro', places: ['kiro'] },
  { id: 'opencode', name: 'OpenCode', places: ['opencode'] },
]

export interface Family {
  id: string
  name: string
  places: Place[]
}

/** The AIs to show: the coding tools that are here, and the chats and editors when they are read. */
export function families(v: Pick<DesktopProtection, 'tools' | 'chats'>): Family[] {
  const places = new Map<string, Place>()
  for (const tool of v.tools) if (tool.state !== 'absent') places.set(tool.id, { id: tool.id, chat: false, tool })
  if (v.chats.on) for (const tool of v.chats.tools) places.set(tool.id, { id: tool.id, chat: true, tool })
  const known = new Set(FAMILIES.flatMap((f) => f.places))
  const alone = [...places.values()].filter((p) => !known.has(p.id)).map((p) => ({ id: p.id, name: p.tool.name, places: [p.id] }))
  return [...FAMILIES, ...alone]
    .map((f) => ({ id: f.id, name: f.name, places: f.places.flatMap((id) => places.get(id) ?? []) }))
    .filter((f) => f.places.length > 0)
}

/** Whether a choice means something: a tool whose settings Evokai cannot use has none. */
export const chooses = (p: Place): boolean => p.chat || p.tool.state === 'connected' || p.tool.state === 'disconnected' || !!p.tool.fix

/** The choice of all its places, or null when they differ. */
export function choiceOf(f: Family): DesktopChoice | null {
  const said = new Set(f.places.filter(chooses).map((p) => p.tool.choice))
  return said.size === 1 ? [...said][0]! : null
}

/** Whether a place that should be protected goes past Evokai. */
export function goesPast(p: Place): boolean {
  if (p.tool.choice === 'pass') return false
  if (p.chat) return !!p.tool.bypass && p.tool.bypass.why !== 'company'
  return !!p.tool.fix || !!p.tool.problem || ['other', 'unreadable', 'login', 'nokey'].includes(p.tool.state)
}

export type Standing = 'fix' | 'protect' | 'pass' | 'block'

/** What the head of the list counts an AI as: one with a place that is open is open. */
export function standing(f: Family): Standing {
  const mine = f.places.filter((p) => chooses(p) || goesPast(p))
  if (!mine.length) return f.places.every((p) => p.tool.choice === 'block') ? 'block' : 'pass'
  if (mine.some((p) => goesPast(p) && (p.chat || !['login', 'nokey'].includes(p.tool.state)))) return 'fix'
  if (mine.some((p) => p.tool.choice === 'pass' || goesPast(p))) return 'pass'
  return mine.every((p) => p.tool.choice === 'block') ? 'block' : 'protect'
}

export type Mode = 'open' | 'some' | 'all'

export const modeOf = (c: AiBlocks): Mode => (c.all ? 'all' : c.regions.length + c.kinds.length + c.services.length ? 'some' : 'open')

/** What is blocked among the others: how many, the groups chosen, and what was left open in them. */
export function told(c: AiBlocks, items: readonly AiService[], use: InUse): { n: number; groups: string[]; but: string[] } {
  return {
    n: items.filter((s) => isBlocked(c, s, use)).length,
    groups: [...c.regions, ...c.kinds],
    but: items.filter((s) => isException(c, s)).map((s) => s.name),
  }
}

/** The choice with a whole group blocked (those added to the list later too), or open. */
export function group(c: AiBlocks, items: readonly AiService[], what: 'regions' | 'kinds', id: string, on: boolean): AiBlocks {
  const mine = new Set(items.filter((s) => (what === 'regions' ? s.region === id : (s.kinds as string[]).includes(id))).map((s) => s.id))
  const rest = (c[what] as string[]).filter((x) => x !== id)
  return {
    ...c,
    [what]: on ? [...rest, id] : rest,
    services: on ? c.services : c.services.filter((x) => !mine.has(x)),
    allowed: c.allowed.filter((x) => !mine.has(x)),
  }
}
