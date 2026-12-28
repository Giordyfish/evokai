/** The line icons of the panel and the stage; each can be replaced (`icons` on the element). */
import type { VNode } from 'preact'

import { useUi } from './context'

const I = {
  history: <path d="M3 12a9 9 0 1 0 3-6.7M3 4v5h5M12 7v5l3 2" />,
  plus: <path d="M12 5v14M5 12h14" />,
  x: <path d="M6 6l12 12M18 6L6 18" />,
  mic: (
    <>
      <rect x="9" y="3" width="6" height="11" rx="3" />
      <path d="M5 11a7 7 0 0 0 14 0M12 18v3" />
    </>
  ),
  wave: <path d="M3 10v4M7 7v10M11 4v16M15 8v8M19 10v4" />,
  up: <path d="M12 19V5M5 12l7-7 7 7" />,
  stop: <rect x="7" y="7" width="10" height="10" rx="1.5" />,
  thumbUp: <path d="M7 10v11M3 11h4v10H3zM7 11l4-8a2 2 0 0 1 3 2l-1 5h6a2 2 0 0 1 2 2l-2 7a2 2 0 0 1-2 2H7" />,
  thumbDown: <path d="M17 14V3M21 13h-4V3h4zM17 13l-4 8a2 2 0 0 1-3-2l1-5H5a2 2 0 0 1-2-2l2-7a2 2 0 0 1 2-2h10" />,
  more: <path d="M5 12h.01M12 12h.01M19 12h.01" stroke-width="3" />,
  back: <path d="M19 12H5M11 18l-6-6 6-6" />,
  memory: <path d="M12 3a7 7 0 0 0-4 12.7V18a1 1 0 0 0 1 1h6a1 1 0 0 0 1-1v-2.3A7 7 0 0 0 12 3zM9.5 22h5" />,
  edit: <path d="M4 20h4L19 9a2.8 2.8 0 0 0-4-4L4 16v4zM13.5 6.5l4 4" />,
  again: <path d="M20 12a8 8 0 1 1-2.3-5.7M20 4v5h-5" />,
  link: <path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1" />,
  trash: <path d="M4 7h16M10 11v6M14 11v6M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12M9 7V4h6v3" />,
  // One family: an arrow into the orb's corner (voice goes on in the launcher) and out of it (back to the panel).
  minimize: (
    <>
      <path d="M4 4l9 9M13 7v6H7" />
      <circle cx="18.5" cy="18.5" r="2.6" fill="currentColor" stroke="none" />
    </>
  ),
  restore: (
    <>
      <path d="M13 13 4 4M4 10V4h6" />
      <circle cx="18.5" cy="18.5" r="2.6" fill="currentColor" stroke="none" />
    </>
  ),
  side: <path d="M5 4h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2zM15 4v16" />,
  float: (
    <>
      <rect x="3" y="4" width="18" height="16" rx="2" />
      <rect x="12" y="10" width="6" height="7" rx="1" fill="currentColor" stroke="none" />
    </>
  ),
  wide: <path d="M14 4h6v6M20 4l-7 7M10 20H4v-6M4 20l7-7" />,
  copy: <path d="M9 9h10a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H9a1 1 0 0 1-1-1V10a1 1 0 0 1 1-1zM5 15H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v1" />,
  check: <path d="M5 12.5l4.5 4.5L19 7.5" />,
  down: <path d="M6 9l6 6 6-6" />,
  chat: <path d="M21 12a8 8 0 0 1-8 8H4l2-3a8 8 0 1 1 15-5z" />,
  search: <path d="M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM20.5 20.5L16 16" />,
  code: <path d="M8 7l-5 5 5 5M16 7l5 5-5 5M13.5 5l-3 14" />,
  page: <path d="M5 4h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2zM3 9h18M7 13h7M7 16.5h4" />,
  point: <path d="M4 9V6a2 2 0 0 1 2-2h3M15 4h3a2 2 0 0 1 2 2v3M20 15v3a2 2 0 0 1-2 2h-3M9 20H6a2 2 0 0 1-2-2v-3M12 9.5v5M9.5 12h5" />,
  spark: <path d="M12 3l2 6.5 6.5 2.5-6.5 2.5L12 21l-2-6.5L3.5 12 10 9.5z" />,
  go: <path d="M5 12h14M13 6l6 6-6 6" />,
  mini: <path d="M5 19h14" />,
  chart: <path d="M3 3v18h18M7 16v-3M12 16V8M17 16v-6" />,
  clip: <path d="M20 11l-8 8a5 5 0 0 1-7-7l8.5-8.5a3.5 3.5 0 0 1 5 5L10 17a2 2 0 0 1-3-3l7.5-7.5" />,
  // Files the agent made: a page with a folded corner and what is on it, slides on a stand, a picture.
  fileSheet: <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8zM14 3v5h5M8 11h8v7H8zM8 14.5h8M11.5 11v7" />,
  fileDoc: <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8zM14 3v5h5M8 13h8M8 17h5" />,
  fileSlides: (
    <>
      <rect x="3" y="4" width="18" height="12" rx="1.5" />
      <path d="M12 16v4M8 20h8M7 12l3-3 2 2 4-4" />
    </>
  ),
  filePdf: <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8zM14 3v5h5M9 18v-6h2.5a1.8 1.8 0 0 1 0 3.6H9" />,
  fileCsv: <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8zM14 3v5h5M8 12h8M8 15h8M8 18h8" />,
  fileImage: (
    <>
      <rect x="3" y="4" width="18" height="16" rx="2" />
      <circle cx="9" cy="10" r="1.5" />
      <path d="M21 16l-5-5-9 9" />
    </>
  ),
  fileOther: <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8zM14 3v5h5" />,
  download: <path d="M12 4v11M7 10l5 5 5-5M5 20h14" />,
}

/** The names of the replaceable icons. */
export type IconName = keyof typeof I | 'keyboard'

export const ICON_NAMES: IconName[] = [...(Object.keys(I) as IconName[]), 'keyboard']

const KEYBOARD = (
  <>
    <rect x="2" y="5" width="20" height="14" rx="2" />
    <path d="M6 9h.01M10 9h.01M14 9h.01M18 9h.01M6 13h.01M18 13h.01M8 16h8" />
  </>
)

export function Icon({ d, size = 16 }: { d: IconName; size?: number }): VNode {
  const custom = useUi().icons?.[d]
  if (custom) {
    // Your own SVG: a whole <svg> element or only its content (drawn in a 24 by 24 box, stroked with currentColor).
    const whole = /^\s*<svg[\s>]/i.test(custom)
    return whole ? (
      <span class="icon" data-icon={d} style={{ display: 'inline-grid', width: `${size}px`, height: `${size}px` }} aria-hidden="true" dangerouslySetInnerHTML={{ __html: custom }} />
    ) : (
      <svg viewBox="0 0 24 24" width={size} height={size} fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" data-icon={d} dangerouslySetInnerHTML={{ __html: custom }} />
    )
  }
  return (
    <svg viewBox="0 0 24 24" width={size} height={size} fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
      {d === 'keyboard' ? KEYBOARD : I[d]}
    </svg>
  )
}
