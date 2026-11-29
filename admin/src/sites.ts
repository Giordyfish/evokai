/**
 * The gateway proxy's site list in the console (the Gateway proxy page): suggestions and how sites compare. Kept apart
 * from `gateway.ts` so it carries no API client (and tests import it without a browser).
 */

/**
 * Common AI services an owner may block in one click on the Gateway proxy page. None is a host of the proxy's
 * catalogue (the service refuses those). `*.domain` covers every subdomain but not the domain itself.
 */
export const SUGGESTED_SITES: readonly string[] = [
  'gemini.google.com',
  '*.deepseek.com',
  'chat.mistral.ai',
  'perplexity.ai',
  '*.perplexity.ai',
  'grok.com',
  'copilot.microsoft.com',
  'poe.com',
  'character.ai',
  'meta.ai',
  'pi.ai',
  'chat.qwen.ai',
]

/** A site as the list compares it: trimmed, lowercase, no trailing dot (the service also converts IDNA). */
export const siteKey = (host: string): string => host.trim().toLowerCase().replace(/\.$/, '')

/** The sites a suggestion list still offers: those not listed yet. */
export const unlisted = (suggested: readonly string[], listed: readonly { host: string }[]): string[] => {
  const have = new Set(listed.map((x) => siteKey(x.host)))
  return suggested.filter((h) => !have.has(siteKey(h)))
}
