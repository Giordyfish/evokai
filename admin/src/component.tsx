/**
 * A component of an answer (`component` events) as the person sees it: the chat's own drawing and look, in a shadow root
 * so the console's styles and the chat's do not meet. Without `send` it is only shown (a conversation of somebody else).
 */
import { render } from 'preact'
import { useEffect, useRef } from 'preact/hooks'

import type { ComponentEvent } from '@client/core/types'
import { ComponentView } from '@ui/components'
import { type ComponentHost, Host } from '@ui/components/host'
import { defaultFormat, Ui } from '@ui/context'
import { stringsFor } from '@ui/strings'
import { baseCss } from '@ui/styles'
import { locale } from './i18n'

export type ShownComponent = Pick<ComponentEvent, 'id' | 'component' | 'props' | 'text' | 'load'>

/** What one element shows of a `component` event. */
export const shownOf = (e: Record<string, unknown>): ShownComponent => ({
  id: String(e.id),
  component: String(e.component),
  props: (e.props ?? {}) as Record<string, unknown>,
  text: String(e.text ?? ''),
  ...(Array.isArray(e.load) ? { load: e.load.map(String) } : {}),
})

export function AnswerComponent({ part, send, busy = false }: { part: ShownComponent; send?: ((text: string) => void) | undefined; busy?: boolean }) {
  const box = useRef<HTMLDivElement>(null)
  const inside = useRef<HTMLElement | null>(null)
  useEffect(() => {
    const host = box.current!
    const root = host.shadowRoot ?? host.attachShadow({ mode: 'open' })
    const style = document.createElement('style')
    style.textContent = baseCss()
    const view = document.createElement('div')
    root.replaceChildren(style, view)
    inside.current = view
    // The console's theme, also when the person changes it.
    const scheme = () => {
      const theme = document.documentElement.dataset.theme
      if (theme) host.setAttribute('scheme', theme)
      else host.removeAttribute('scheme')
    }
    scheme()
    const seen = new MutationObserver(scheme)
    seen.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] })
    return () => {
      seen.disconnect()
      render(null, view)
    }
  }, [])
  const lang = locale()
  useEffect(() => {
    const host: ComponentHost = {
      send: async (text) => {
        send?.(text)
        return !!send
      },
      busy,
      closed: !send,
      files: null,
      dense: false,
    }
    const ui = { s: stringsFor(lang), lang, fmt: defaultFormat, toolLabel: (n: string) => n, names: { title: '', app: '' } }
    render(
      <Ui.Provider value={ui}>
        <Host.Provider value={host}>
          <ComponentView part={part} callId={part.id} />
        </Host.Provider>
      </Ui.Provider>,
      inside.current!,
    )
  }, [part, send, busy, lang])
  return <div ref={box} class="anscomp" />
}
