// Every drawing of the chat at one width (`window.draw(width, font size)`), for e2e/drawings.mjs.
import { render } from 'preact'

import { defaultFormat, Ui } from '../src/context'
import { Markdown } from '../src/markdown'
import { it } from '../src/strings'
import { CSS } from '../src/styles'
import { AskCard, ChartView, ConfirmCard, DiagramView, FileCard } from '../src/visuals'
import { CHARTS, DIAGRAMS, TABLE } from './cases'

const root = (document.getElementById('at') as HTMLElement).attachShadow({ mode: 'open' })
const euros = (v: number, unit: string, lang: string) => (unit === 'eur' ? `${new Intl.NumberFormat(lang, { maximumFractionDigits: 2, useGrouping: true }).format(v)} €` : defaultFormat(v, unit as never, lang))
const none = () => undefined

function All({ width }: { width: number }) {
  return (
    <Ui.Provider value={{ s: it, lang: 'it-IT', fmt: euros, toolLabel: (n) => n, names: { title: 'Inkwell', app: '' } }}>
      <div class="root">
        <div class="msg assistant" style={{ width: `${width}px`, color: 'var(--ek-text)', background: 'var(--ek-ground)', fontFamily: 'var(--ek-font)' }}>
          {Object.entries(CHARTS).map(([k, c]) => (
            <ChartView key={k} chart={c} />
          ))}
          {Object.entries(DIAGRAMS).map(([k, d]) => (
            <DiagramView key={k} diagram={d} />
          ))}
          <Markdown text={TABLE} cites={new Map()} cite={() => null} />
          <AskCard question="Which difference do I look at first, the one of the shops or the one of the publishers?" options={['Replacement for a damaged parcel', 'Return']} multiple other answered={null} active={false} disabled={false} onAnswer={none} />
          <ConfirmCard items={['Close the November 2026 stocktaking for all the shops, with 3 differences still open']} state="open" disabled={false} onDecide={none} />
          <ConfirmCard
            items={['Close order 1042', 'Send to ada@example.com: Dear Ada, thank you for writing to the bookshop. [... 1840 more characters ...] Please pay within 30 days.']}
            details={[[], [{ name: 'body', value: 'Dear Ada, thank you for writing to the bookshop.\n\n' + 'Your parcel left this morning and the courier calls before the delivery. '.repeat(25) + '\n\nPlease pay within 30 days.' }, { name: 'link', value: 'https://books.example.com/' + 'orders'.repeat(20) }]]}
            state="open"
            disabled={false}
            onDecide={none}
          />
          <FileCard file={{ id: 'f', name: 'stocktaking-differences-november-2026-all-the-shops.xlsx', mediaType: '', size: 18400 } as never} onDownload={async () => undefined} />
        </div>
      </div>
    </Ui.Provider>
  )
}
root.innerHTML = `<style>${CSS}</style><div></div>`
Object.assign(window, { draw: (width: number, font = 16) => {
  document.documentElement.style.fontSize = `${font}px`
  render(<All width={width} />, root.lastElementChild as HTMLElement)
} })
