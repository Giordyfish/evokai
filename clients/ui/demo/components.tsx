// Every component of an answer at one width (`window.draw(width, font size)`), for e2e/drawings.mjs: the samples the
// service's tests write (test/components.json), and the same ones with data that is hard to fit. Open it in the demo
// to look at them: components.html?lang=it&scheme=dark&width=360&columns
import { render } from 'preact'

import '../src/components/all'
import { Host } from '../src/components/host'
import { ComponentView } from '../src/components/index'
import { defaultFormat, Ui } from '../src/context'
import { stringsFor } from '../src/strings'
import { CSS } from '../src/styles'
import samples from '../test/components.json'

interface Sample {
  component: string
  props: Record<string, unknown>
  text: string
}

const asked = new URLSearchParams(location.search)
const lang = asked.get('lang') === 'it' ? 'it-IT' : 'en-GB'
const only = asked.get('only')?.split(',')
const at = document.getElementById('at') as HTMLElement
if (asked.get('scheme')) at.setAttribute('scheme', asked.get('scheme') as string)
const root = at.attachShadow({ mode: 'open' })

/** A drawn picture in place of an address nothing answers at. */
const picture = (i: number) =>
  `data:image/svg+xml,${encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300"><rect width="400" height="300" fill="hsl(${(i * 67) % 360} 30% 82%)"/><circle cx="200" cy="160" r="90" fill="hsl(${(i * 67) % 360} 28% 58%)"/><ellipse cx="200" cy="120" rx="90" ry="26" fill="hsl(${(i * 67) % 360} 30% 42%)"/></svg>`)}`
let pictures = 0
const shown = (v: unknown): unknown => {
  if (typeof v === 'string') return /^https:.*\.jpg$/.test(v) ? picture(++pictures) : v
  if (Array.isArray(v)) return v.map(shown)
  if (v && typeof v === 'object') return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, shown(x)]))
  return v
}

const LONG = 'Donaudampfschifffahrtsgesellschaft and the other shipping companies of the river'
/** The same data with long names, long figures and long states. */
const hard = (v: unknown, key = ''): unknown => {
  if (typeof v === 'number') return /value|amount|total|subtotal|unit_price|price|previous|cost|sales/.test(key) ? v * 1000 + 0.45 : v
  if (typeof v === 'string') {
    if (/^(title|name|description|detail|subtitle|note)$/.test(key)) return `${v}, ${LONG}`
    if (key === 'label') return `${v} of the company`
    return v
  }
  if (Array.isArray(v)) return v.map((x) => hard(x, key))
  if (v && typeof v === 'object') return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, k === 'columns' || k === 'values' || k === 'distribution' ? x : hard(x, k)]))
  return v
}

const all = (samples as unknown as Sample[]).filter((x) => !only || only.includes(x.component)).map((x) => ({ ...x, props: shown(x.props) as Record<string, unknown> }))
// Two whose data has links between its texts: made longer they would no longer be what the service sends.
const long = all.filter((x) => x.component !== 'chart' && x.component !== 'comparison').map((x) => ({ ...x, props: hard(x.props) as Record<string, unknown> }))
const cases = asked.has('hard') ? long : asked.has('columns') ? all : [...all, ...long]
const none = async () => true

function All({ width }: { width: number }) {
  const columns = asked.has('columns')
  return (
    <Ui.Provider value={{ s: stringsFor(lang), lang, fmt: defaultFormat, toolLabel: (n) => n, names: { title: 'Ada', app: '' } }}>
      <Host.Provider value={{ send: none, busy: false, closed: false, dense: false, files: { kinds: ['png', 'jpeg', 'pdf'], mediaTypes: ['image/png', 'image/jpeg', 'application/pdf'], maxFileBytes: 1e7, maxFiles: 5 } }}>
        <div
          class="msg assistant"
          style={{ ...(columns ? { display: 'block', columns: `${width}px`, columnGap: '18px', padding: '18px' } : { width: `${width}px` }), color: 'var(--ek-text)', background: 'var(--ek-ground)', fontFamily: 'var(--ek-font)' }}
        >
          {cases.map((x, i) => (
            <div key={i} class="case" data-name={x.component} style={columns ? { breakInside: 'avoid', marginBottom: '18px' } : {}}>
              <ComponentView part={x} />
            </div>
          ))}
        </div>
      </Host.Provider>
    </Ui.Provider>
  )
}
root.innerHTML = `<style>${CSS}</style><div></div>`
const draw = (width: number, font = 16) => {
  document.documentElement.style.fontSize = `${font}px`
  render(<All width={width} />, root.lastElementChild as HTMLElement)
}
Object.assign(window, { draw })
if (asked.has('width')) draw(Number(asked.get('width')))
