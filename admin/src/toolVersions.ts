/** The versions of an MCP server's tools as the console shows them: what changed, before and after. */
import type { ToolChangeField, ToolDefinition, ToolVersion, ToolVersionRef, ToolVersions } from '@client/core/types'

export const TOO_LARGE = 'too_large'
type Item = ToolVersions['items'][number]
type Waiting = Item['waiting'][number]

/** What a version has to show: all of a new tool (its schemas and what it says it does), else what changed. */
export function shownFields(v: Waiting, before: ToolDefinition | null): ToolChangeField[] {
  if (before) return v.changed
  const all: ToolChangeField[] = ['description', 'input', 'output', 'readOnly', 'destructive']
  return all.filter((f) => f !== 'output' || v.definition.output !== null)
}

/** A field as text, for the comparison; `flag` words a yes, a no and a silence. */
export function fieldText(d: ToolDefinition | null, field: ToolChangeField, flag: (v: boolean | null) => string): string {
  if (!d) return ''
  const v = d[field]
  if (field === 'readOnly' || field === 'destructive') return flag((v ?? null) as boolean | null)
  if (field === 'description' || field === 'target') return String(v ?? '')
  return v ? JSON.stringify(v, null, 2) : ''
}

/** The rules a person has to read about, without the mark of a definition too long to keep. */
export const rulesOf = (v: ToolVersion): string[] => v.findings.filter((f) => f !== TOO_LARGE)

/** The newest waiting version of each tool, but for those that must be read one by one. */
export const approvable = (items: readonly Item[]): ToolVersionRef[] =>
  items.flatMap((x) => {
    const v = x.waiting[0]
    return v && !v.findings.length ? [{ tool: x.tool, fingerprint: v.fingerprint }] : []
  })
