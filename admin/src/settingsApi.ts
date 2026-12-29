/** The settings of a level on the service: read, preview a change, save it. */
import { adminJson, consoleJson } from './api'
import type { SettingsApi } from './settings'

const settingsApi = (call: <T>(method: string, path: string, body?: unknown) => Promise<T>, base: string): SettingsApi => ({
  get: () => call('GET', base),
  put: (body) => call('PUT', base, body),
  preview: (body) => call('POST', `${base}/preview`, body),
})

/** The settings of an application: its own and the ones it gives its agents. */
export const appSettings = (applicationId: string): SettingsApi => settingsApi((m, p, b) => adminJson(applicationId, m, p, b), '/v1/admin/settings')
/** The settings of the whole deployment (deployment owners). */
export const systemSettings = (): SettingsApi => settingsApi((m, p, b) => consoleJson(m, p, b), '/v1/console/system-settings')
