/**
 * How the sites of the gateway proxy's list compare (the Proxy page). Kept apart from `gateway.ts` so it carries no API
 * client (and tests import it without a browser).
 */

/** A site as the list compares it: trimmed, lowercase, no trailing dot (the service also converts IDNA). */
export const siteKey = (host: string): string => host.trim().toLowerCase().replace(/\.$/, '')
