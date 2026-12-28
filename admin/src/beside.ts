/**
 * The console's own scrolling while the assistant sits beside it. The window normally scrolls, so its scrollbar is at
 * the window's edge: with the panel there, the page's bar would show on the far side of the chat, next to the chat's
 * own. While the panel is beside the page the content column scrolls instead (`html[data-beside]` in workspace.css), and
 * the place moves over with it.
 */

const column = (): HTMLElement | null => document.querySelector<HTMLElement>('.shell > .content')

const beside = (): boolean => document.documentElement.hasAttribute('data-beside')

/** Where the page is scrolled to, and whether that is its end. */
export function pagePlace(): { top: number; end: boolean } {
  const el = beside() ? column() : null
  const top = el ? el.scrollTop : scrollY
  const box = el ?? document.documentElement
  return { top, end: top + box.clientHeight >= box.scrollHeight - 4 }
}

/** Scrolls the page, whichever box scrolls it now. */
export function scrollPage(top: number): void {
  ;(beside() ? column() : window)?.scrollTo({ top, behavior: 'instant' })
}

/** Calls back whenever the page scrolls, in the window or in its column; the returned function stops it. */
export function onPageScroll(call: () => void): () => void {
  const on = (e: Event) => {
    if (e.target === document || e.target === column()) call()
  }
  document.addEventListener('scroll', on, { capture: true, passive: true })
  return () => document.removeEventListener('scroll', on, true)
}

/** Follows the assistant's panel until the returned function is called. */
export function followPanel(): () => void {
  const root = document.documentElement
  const set = (on: boolean) => {
    if (on === beside()) return
    const { top } = pagePlace()
    root.toggleAttribute('data-beside', on)
    scrollPage(top)
  }
  // Written by <evokai-chat>: the width the open panel takes from the page, 0px in every other shape and on a phone.
  const read = () => set(parseFloat(root.style.getPropertyValue('--evokai-chat-space')) > 0)
  const seen = new MutationObserver(read)
  seen.observe(root, { attributes: true, attributeFilter: ['style'] })
  read()
  return () => {
    seen.disconnect()
    set(false)
  }
}
