/** A page's own element in the chat (`toolRenderers`), kept until its part changes. */
import type { ToolPart } from '@evokai/evokai-client/browser'
import type { VNode } from 'preact'
import { useEffect, useMemo, useRef } from 'preact/hooks'

import type { ToolRenderer } from './context'

function Own({ el }: { el: HTMLElement }) {
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    box.current?.replaceChildren(el)
  }, [el])
  return <div ref={box} part="tool-card" />
}

export function OwnPart({ render, part, children }: { render: ToolRenderer; part: ToolPart; children: VNode }) {
  const el = useMemo(() => {
    try {
      return render(part)
    } catch {
      return null
    }
    // The part is a new object on every render: its fields say whether it changed.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [render, part.name, part.status, part.callId, part.args, part.result, part.error, part.load])
  return el ? <Own el={el} /> : children
}
