// The bundle size budget: everything a page downloads for the chat, gzipped (the components, Preact and the headless
// client). The build fails over the ceiling: do not raise it, load later what the first screen does not need. A release
// that adds more than NOTICE_KB to the last one says so here: write why in the pull request, or find what came in.
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { gzipSync } from 'node:zlib'

const dist = new URL('../dist/', import.meta.url)
const client = new URL('../../typescript/dist/browser/', import.meta.url)
const CEILING_KB = 150
const NOTICE_KB = 5
// The last release, measured by this script: update it with the version.
const RELEASED = { version: '0.20.0', kb: { 'index.js': 114.1, 'react.js': 114.7 } }

const gz = (url) => gzipSync(readFileSync(url)).length / 1024

/** An entry and every chunk it imports, transitively (static imports only). */
function closure(dir, file, seen = new Set()) {
  const url = new URL(file, dir).href
  if (seen.has(url)) return seen
  seen.add(url)
  const text = readFileSync(new URL(url), 'utf8')
  for (const m of text.matchAll(/(?:import|export)\s*(?:[^'"]*?from\s*)?["'](\.\.?\/[^"']+\.js)["']/g)) closure(new URL('.', url), m[1], seen)
  return seen
}

const weigh = (dir, file) => [...closure(dir, file)].reduce((t, f) => t + gz(new URL(f)), 0)

try {
  statSync(new URL('index.js', client))
} catch {
  console.error('build the client first (clients/typescript): its size is part of the budget')
  process.exit(1)
}
const shared = weigh(client, 'index.js')
let failed = false
for (const [entry, before] of Object.entries(RELEASED.kb)) {
  const own = weigh(dist, entry)
  const all = own + shared
  const more = all - before
  failed ||= all > CEILING_KB
  console.log(`${all <= CEILING_KB ? 'ok  ' : 'OVER'} ${entry.padEnd(9)} ${all.toFixed(1)} KB gzip (components ${own.toFixed(1)}, client ${shared.toFixed(1)}; ceiling ${CEILING_KB}), ${more < 0 ? '' : '+'}${more.toFixed(1)} since ${RELEASED.version}`)
  if (more > NOTICE_KB) console.log(`NOTE ${entry} grew more than ${NOTICE_KB} KB since ${RELEASED.version}: say why in the pull request`)
}
for (const f of readdirSync(dist)) if (f.endsWith('.js') && !f.startsWith('chunk-') && !(f in RELEASED.kb)) console.log(`     ${f} (not budgeted)`)
if (failed) {
  console.error('bundle size ceiling exceeded')
  process.exit(1)
}
