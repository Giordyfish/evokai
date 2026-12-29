/**
 * What a gateway shares with its people's AI apps: the API, the choices of a tool, and the snippets that connect an app
 * (see `src/pages/DataDoor.tsx` and the service's `docs/data-door.md`).
 */
import type { DataConfirm, DataLimits, DataRequest, DataServerTools, DataSources, DataTool, DesktopData, Gateway, GatewayData } from '@client/core/types'
import { consoleJson } from './api'
import { KEY_PLACEHOLDER } from './gateway'

const one = (id: string): string => `/v1/admin/gateways/${encodeURIComponent(id)}`

export interface SharedSource {
  application: string
  server?: string
  knowledge?: string
  tools?: Record<string, DataTool>
}

export const dataDoor = {
  get: (id: string) => consoleJson<GatewayData>('GET', `${one(id)}/data`),
  save: (id: string, data: { sources: SharedSource[]; limits: DataLimits }) => consoleJson<Gateway>('PATCH', one(id), { data }),
  sources: (id: string) => consoleJson<DataSources>('GET', `${one(id)}/data/sources`),
  tools: (id: string, application: string, server: string) =>
    consoleJson<DataServerTools>('GET', `${one(id)}/data/sources/${encodeURIComponent(application)}/${encodeURIComponent(server)}`),
  requests: (id: string) => consoleJson<{ items: DataRequest[] }>('GET', `${one(id)}/data/requests`),
  decide: (id: string, request: string, yes: boolean) =>
    consoleJson<{ state: string }>('POST', `${one(id)}/data/requests/${encodeURIComponent(request)}/${yes ? 'confirm' : 'refuse'}`),
  disconnect: (id: string, connection: string) => consoleJson<{ ok: boolean }>('DELETE', `${one(id)}/data/connections/${encodeURIComponent(connection)}`),
  desktop: () => consoleJson<DesktopData>('GET', '/v1/desktop/data'),
}

/** What the console lets an owner choose for a tool. */
export type Ask = 'off' | 'now' | 'person' | 'manager'

/** The choice a tool has now. `mutating`: its server says it changes data, or does not say. */
export function askOf(tool: DataTool | undefined, mutating: boolean): Ask {
  if (!tool) return 'off'
  if (tool.confirm === 'none') return 'now'
  if (tool.confirm) return tool.confirm
  return tool.changes || mutating ? 'person' : 'now'
}

/**
 * The tool as it is saved for a choice. A tool that may change data runs without asking only when that is written
 * (`none`); one that only reads keeps following its server: if it says one day that it changes data, it asks.
 */
export function toolFor(ask: Ask, mutating: boolean): DataTool | undefined {
  if (ask === 'off') return undefined
  const confirm: DataConfirm = ask === 'manager' ? 'manager' : ask === 'now' ? (mutating ? 'none' : null) : 'person'
  return { changes: mutating || ask !== 'now', confirm }
}

/** The name the apps show for this door. */
export const DOOR_NAME = 'company-data'

/** Product names: the same in every language. */
export const PROGRAMS = { claude: 'Claude Code', codex: 'Codex' }

/** Claude Code: with the key in a header, or without it (`/mcp` then opens the browser to sign in). */
export function claudeDoor(address: string, key: string | null = KEY_PLACEHOLDER): string {
  const add = `claude mcp add --transport http --scope user ${DOOR_NAME} ${address}`
  return key ? `${add} --header "x-evokai-key: ${key}"` : add
}

/** Codex: in `~/.codex/config.toml`. On a person's own computer the key is written there; else it stays in the environment. */
export function codexDoor(address: string, key?: string): string {
  return [
    `[mcp_servers.${DOOR_NAME}]`,
    `url = "${address}"`,
    key ? `http_headers = { "x-evokai-key" = "${key}" }` : 'env_http_headers = { "x-evokai-key" = "EVOKAI_GATEWAY_KEY" }',
  ].join('\n')
}

/** Whether apps on the web can reach an address: public HTTPS, not this computer. */
export function onTheWeb(address: string): boolean {
  try {
    const u = new URL(address)
    return u.protocol === 'https:' && !/^(localhost|127\.|\[::1\]|10\.|192\.168\.)/.test(u.hostname)
  } catch {
    return false
  }
}
