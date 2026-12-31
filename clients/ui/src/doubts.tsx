/**
 * The sentences of an answer that nothing read in the conversation supports (`source_check` of the agent, mode
 * `show`): a small mark after each, in the place and look of a citation, whose card says why. The answer itself is
 * shown as it is.
 */
import type { SourceCheck, UnsupportedSentence } from '@evokai/evokai-client/browser'
import { useRef, useState } from 'preact/hooks'

import { useUi } from './context'
import { fill, type Strings } from './strings'

/** Where the marks go in a text: private-use characters, one per sentence, which `Markdown` hands to `Doubt`. */
export const DOUBT = 0xe000
const MOST = 0x100

/** A text with a mark after each of its unsupported sentences (one that is not in it, as in another part, is skipped). */
export function withDoubts(text: string, sentences: UnsupportedSentence[] | undefined): string {
  // Nobody but this function writes marks.
  let out = text.replace(/[\ue000-\ue0ff]/g, '')
  let from = 0
  sentences?.slice(0, MOST).forEach((s, i) => {
    if (!s.text) return
    const at = out.indexOf(s.text, from)
    const start = at < 0 ? out.indexOf(s.text) : at
    if (start < 0) return
    // In a table the mark stays inside the last cell of the row.
    const row = /\s*\|\s*$/.exec(s.text)
    const end = start + s.text.length - (row ? row[0].length : 0)
    out = out.slice(0, end) + String.fromCharCode(DOUBT + i) + out.slice(end)
    from = end + 1
  })
  return out
}

function reason(s: Strings, d: UnsupportedSentence): string {
  const why: Record<string, string> = {
    contradicted: d.source ? fill(s.doubtSource, { n: String(d.source) }) : s.doubtContradicted,
    number: s.doubtNumber,
    date: s.doubtDate,
    negation: s.doubtNegation,
  }
  return why[d.why] ?? s.doubtNone
}

/** The mark: «?» in superscript; pointing at it, focusing it or tapping it opens why. */
export function Doubt({ d }: { d: UnsupportedSentence }) {
  const { s } = useUi()
  const mark = useRef<HTMLElement>(null)
  const [at, setAt] = useState<{ left: number; bottom: number; width: number } | null>(null)
  const why = reason(s, d)
  const show = () => {
    const el = mark.current
    const room = el?.closest('.list,.slist')?.getBoundingClientRect()
    if (!el || !room) return
    const r = el.getBoundingClientRect()
    const width = Math.min(260, room.width - 24)
    setAt({ width, left: Math.max(room.left + 12, Math.min(r.left + r.width / 2 - width / 2, room.right - 12 - width)), bottom: innerHeight - r.top + 6 })
  }
  const hide = () => setAt(null)
  return (
    <sup ref={mark} class="cite doubt" part="doubt" onPointerEnter={show} onPointerLeave={hide} onFocusIn={show} onFocusOut={hide}>
      <button type="button" aria-label={why} onClick={show} onKeyDown={(e) => e.key === 'Escape' && at && (e.stopPropagation(), hide())}>
        ?
      </button>
      {at ? (
        <span class="citecard" part="doubt-card" aria-hidden="true" style={{ left: `${at.left}px`, bottom: `${at.bottom}px`, width: `${at.width}px` }}>
          {why}
        </span>
      ) : null}
    </sup>
  )
}

/** Under an answer that could not be compared with its sources: said, since no mark would look like «all supported». */
export function NotChecked({ check }: { check: SourceCheck | undefined }) {
  const { s } = useUi()
  return check?.status === 'not_checked' ? (
    <p class="unchecked" part="source-check">
      {s.sourcesNotChecked}
    </p>
  ) : null
}
