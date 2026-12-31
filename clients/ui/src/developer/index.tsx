/** The developer panel of `<evokai-chat developer>`: downloaded only when the page and the token both allow it. */
import type { VNode } from 'preact'
import { useEffect, useLayoutEffect, useRef, useState } from 'preact/hooks'

import type { EvokaiSession } from '@evokai/evokai-client/browser'
import { useUi } from '../context'
import { recorderOf, type Entry } from './record'

const EN = {
  title: 'Developer',
  events: 'Events',
  tools: 'Tools',
  sent: 'Sent',
  errors: 'Errors',
  times: 'Times',
  copy: 'Copy all',
  copied: 'Copied',
  clear: 'Clear',
  none: 'Nothing yet.',
  page: 'The page runs it',
  service: 'The service runs it',
  first: 'First event',
  text: 'First text',
  end: 'End',
  turn: 'Message',
}
const IT: typeof EN = {
  title: 'Sviluppatore',
  events: 'Eventi',
  tools: 'Strumenti',
  sent: 'Inviato',
  errors: 'Errori',
  times: 'Tempi',
  copy: 'Copia tutto',
  copied: 'Copiato',
  clear: 'Svuota',
  none: 'Ancora niente.',
  page: 'Eseguito dalla pagina',
  service: 'Eseguito dal servizio',
  first: 'Primo evento',
  text: 'Primo testo',
  end: 'Fine',
  turn: 'Messaggio',
}

const CSS = `@layer evokai{
.dev{flex:none;border-top:1px solid var(--ek-border);font-size:12.5px;line-height:1.45;color:var(--ek-text);background:var(--ek-surface)}
.dev button{color:inherit;font:inherit}
.dev .dtop{display:flex;align-items:center;width:100%;padding:8px 18px;font-weight:600;text-align:left}
.dev .dtop::after{content:"";margin-left:auto;width:7px;height:7px;border:solid var(--ek-subtle);border-width:1.6px 1.6px 0 0;transform:rotate(-45deg)}
.dev .dtop[aria-expanded=true]::after{transform:rotate(135deg)}
.dev .dbar{display:flex;flex-wrap:wrap;align-items:center;gap:2px 12px;padding:0 18px}
.dev [role=tab]{padding:6px 0;border-bottom:2px solid transparent}
.dev [role=tab][aria-selected=true]{border-color:var(--ek-accent);font-weight:600}
.dev .dact{display:flex;gap:12px;margin-left:auto}.dev .dact button{padding:6px 0;color:var(--ek-subtle);text-decoration:underline;text-underline-offset:2px}
.dev .dview{height:min(230px,32vh);overflow:auto;padding:8px 18px 12px;border-top:1px solid var(--ek-border);scrollbar-width:thin}
.dev details{border-bottom:1px solid var(--ek-border)}
.dev summary{display:flex;gap:10px;padding:5px 0;cursor:pointer;list-style:none}.dev summary::-webkit-details-marker{display:none}
.dev summary b{font-weight:500;overflow-wrap:anywhere}.dev summary i{flex:none;margin-left:auto;font-style:normal;color:var(--ek-subtle);font-variant-numeric:tabular-nums}
.dev pre{margin:0 0 8px;padding:8px 10px;border-radius:8px;background:color-mix(in oklab,var(--ek-text) 5%,transparent);font:11.5px/1.5 ui-monospace,monospace;white-space:pre-wrap;overflow-wrap:anywhere}
.dev table{width:100%;border-collapse:collapse}.dev th,.dev td{padding:5px 8px 5px 0;text-align:right;font-variant-numeric:tabular-nums;border-bottom:1px solid var(--ek-border)}
.dev th{font-weight:500;color:var(--ek-subtle)}.dev :is(th,td):first-child{text-align:left}
}`

const dressed = new WeakSet<ShadowRoot>()

/** A constructed stylesheet, which a strict Content-Security-Policy allows; a `<style>` where the browser has none. */
function dress(root: Node): void {
  if (!(root instanceof ShadowRoot) || dressed.has(root)) return
  dressed.add(root)
  try {
    const sheet = new CSSStyleSheet()
    sheet.replaceSync(CSS)
    root.adoptedStyleSheets = [...root.adoptedStyleSheets, sheet]
  } catch {
    const el = document.createElement('style')
    el.textContent = CSS
    root.append(el)
  }
}

const json = (v: unknown) => JSON.stringify(v, null, 2) ?? ''
const ms = (n: number | undefined) => (n === undefined ? '-' : `${n} ms`)
const about = (e: Entry): string => {
  const d = e.data as Record<string, unknown>
  const more = d.name ?? d.phase ?? d.reason ?? d.component ?? d.code
  return `${e.type}${typeof more === 'string' ? ` ${more}` : ''}${e.count > 1 ? ` × ${e.count}` : ''}`
}

const TABS = ['events', 'tools', 'sent', 'errors', 'times'] as const
type Tab = (typeof TABS)[number]

export default function Developer({ session }: { session: EvokaiSession }): VNode {
  const { lang } = useUi()
  const w = lang.startsWith('it') ? IT : EN
  const rec = recorderOf(session)
  const [open, setOpen] = useState(false)
  const [tab, setTab] = useState<Tab>('events')
  const [copied, setCopied] = useState(false)
  const [, draw] = useState(0)
  const box = useRef<HTMLElement>(null)
  useLayoutEffect(() => {
    if (box.current) dress(box.current.getRootNode())
  }, [])
  useEffect(() => {
    if (!open) return
    // Many events arrive together: one drawing for all of them.
    let due = 0
    const off = rec.subscribe(() => {
      due ||= window.setTimeout(() => {
        due = 0
        draw((n) => n + 1)
      }, 100)
    })
    return () => {
      off()
      clearTimeout(due)
    }
  }, [open, rec])

  const row = (key: string | number, name: string, side: string, data: unknown) => (
    <details key={key}>
      <summary>
        <b>{name}</b>
        <i>{side}</i>
      </summary>
      <pre>{json(data)}</pre>
    </details>
  )
  const views: Record<Tab, () => VNode[]> = {
    events: () => rec.entries.map((e, i) => row(i, about(e), `+${e.at} ms`, e.data)).reverse(),
    tools: () =>
      rec.tools
        .map((x) => row(x.id, x.name, `${x.status}${x.ms === undefined ? '' : ` ${x.ms} ms`}`, { by: x.client ? w.page : w.service, args: x.args, result: x.result, error: x.error }))
        .reverse(),
    sent: () => (rec.sent ? [<pre key="sent">{json(rec.sent)}</pre>] : []),
    errors: () => rec.problems.map((x, i) => row(i, x.code, '', x.message)).reverse(),
    times: () =>
      rec.turns.length
        ? [
            <table key="times">
              <thead>
                <tr>
                  {[w.turn, w.first, w.text, w.end].map((x) => (
                    <th key={x} scope="col">
                      {x}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rec.turns
                  .map((x, i) => (
                    <tr key={i}>
                      <td title={x.turnId ?? undefined}>
                        {i + 1}
                        {x.reason ? `, ${x.reason}` : ''}
                      </td>
                      <td>{ms(x.first)}</td>
                      <td>{ms(x.text)}</td>
                      <td>{ms(x.end)}</td>
                    </tr>
                  ))
                  .reverse()}
              </tbody>
            </table>,
          ]
        : [],
  }
  const shown = open ? views[tab]() : []
  const move = (e: KeyboardEvent) => {
    const by = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0
    if (!by) return
    e.preventDefault()
    const next = TABS[(TABS.indexOf(tab) + by + TABS.length) % TABS.length] as Tab
    setTab(next)
    box.current?.querySelector<HTMLElement>(`[data-tab=${next}]`)?.focus()
  }
  return (
    <section ref={box} class="dev" part="developer" aria-label={w.title}>
      <button type="button" class="dtop" part="developer-toggle" aria-expanded={open} onClick={() => setOpen(!open)}>
        {w.title}
      </button>
      {open ? (
        <>
          <div class="dbar">
            <div role="tablist" aria-label={w.title} style={{ display: 'contents' }} onKeyDown={move}>
              {TABS.map((x) => (
                <button key={x} type="button" role="tab" data-tab={x} aria-selected={x === tab} tabIndex={x === tab ? 0 : -1} onClick={() => setTab(x)}>
                  {w[x]}
                  {x === 'errors' && rec.problems.length ? ` (${rec.problems.length})` : ''}
                </button>
              ))}
            </div>
            <div class="dact">
              <button
                type="button"
                onClick={() => {
                  void navigator.clipboard?.writeText(rec.report()).then(
                    () => {
                      setCopied(true)
                      setTimeout(() => setCopied(false), 1500)
                    },
                    () => undefined,
                  )
                }}
              >
                {copied ? w.copied : w.copy}
              </button>
              <button
                type="button"
                onClick={() => {
                  rec.clear()
                  draw((n) => n + 1)
                }}
              >
                {w.clear}
              </button>
            </div>
          </div>
          <div class="dview" part="developer-view" role="tabpanel" aria-label={w[tab]} tabIndex={0}>
            {shown.length ? shown : <p class="sub">{w.none}</p>}
          </div>
        </>
      ) : null}
    </section>
  )
}
