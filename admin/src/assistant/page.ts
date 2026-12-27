/**
 * The assistant sees and moves the console page with the person: its `read_page` client tool reads what the page
 * shows (figures and their names as written there), `show_on_page` scrolls to a text and marks it, or scrolls by a
 * screen (the chat component does both, `clients/ui/src/page.ts`). The page is the `<main>` of the shell; the
 * assistant's own panel is outside it.
 */
import { cleanText } from '@ui/page'
import { pageContext } from './launcher'

export interface PageRead {
  path: string
  title: string
  /** The page's visible text, one line per block, cut at the component's maximum. */
  text: string
}

/** The `read_page` tool: the page the person is looking at. */
export function readPage(): PageRead {
  const { path, title } = pageContext(location.hash, document.title)
  return { path, title, text: cleanText(document.querySelector('main')?.innerText ?? '') }
}

/** What scrolls: a workspace does not, the pane being read does. */
export const scrollingPane = (page: HTMLElement): HTMLElement | null => page.querySelector<HTMLElement>('.pn.main .pn-b')
