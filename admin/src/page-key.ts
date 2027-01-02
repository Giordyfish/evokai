/**
 * This page's own value, sent with every console request. The cookie works only with the value it was signed in with:
 * a browser sends a cookie to every port of a host, but keeps a page's storage for its own port.
 */
const KEY = 'evokai.console.page'
const SHAPE = /^[0-9a-f]{64}$/

const fresh = (): string => Array.from(crypto.getRandomValues(new Uint8Array(32)), (b) => b.toString(16).padStart(2, '0')).join('')

/** The value kept in this origin's storage, made the first time; without a storage, one for this page alone. */
export function readPageKey(storage: () => Storage): string {
  try {
    const store = storage()
    const kept = store.getItem(KEY)
    if (kept && SHAPE.test(kept)) return kept
    const made = fresh()
    store.setItem(KEY, made)
    return made
  } catch {
    return fresh()
  }
}

export const pageKey = readPageKey(() => localStorage)
