/**
 * The page a shared link opens (`{base}/p/#<secret>`): one agent, its application's look, and nothing else of Evokai.
 * The visitor's identity is a cookie this script cannot read; the session tokens stay in memory.
 */
import { type ComponentChildren, render } from 'preact'
import { useCallback, useEffect, useRef, useState } from 'preact/hooks'

import { defineElements } from '@ui/elements'
import { baseOf, PageApi, PageError, type PageView, secretOf, themeOf } from './link'
import { wordsFor } from './words'
import './page.css'

defineElements()

const language = navigator.language || 'en'
const w = wordsFor(language)
const secret = secretOf(location.hash)
const api = secret ? new PageApi(baseOf(location.pathname), secret) : null

type Now = { is: 'opening' } | { is: 'closed' } | { is: 'failed' } | { is: 'sign-in'; page: PageView } | { is: 'open'; page: PageView }

function Card({ title, text, children, alert }: { title: string; text: string; children?: ComponentChildren; alert?: string | null }) {
  return (
    <main class="card">
      <h1>{title}</h1>
      <p>{text}</p>
      {alert ? (
        <p class="alert" role="alert">
          {alert}
        </p>
      ) : null}
      {children}
    </main>
  )
}

function Chat({ page, onLost }: { page: PageView; onLost: (e: unknown) => void }) {
  const box = useRef<HTMLElement>(null)
  useEffect(() => {
    if (!api) return
    const chat = document.createElement('evokai-chat')
    const attributes = {
      'base-url': api.base,
      layout: 'page',
      title: page.title,
      greeting: page.welcome,
      locale: language,
      'storage-key': `evokai.page.${page.id}`,
      'page-context': 'off',
      voice: 'off',
      shortcut: 'none',
    }
    for (const [k, v] of Object.entries(attributes)) if (v) chat.setAttribute(k, v)
    chat.theme = themeOf(page.look)
    chat.getToken = async (ctx) => {
      try {
        return await api.session(ctx, language)
      } catch (e) {
        onLost(e)
        throw e
      }
    }
    // The page is alone at its address: an application's path in an answer leads nowhere here.
    chat.addEventListener('evokai-navigate', (e) => e.preventDefault())
    box.current?.append(chat)
    return () => chat.remove()
  }, [page, onLost])
  return <main ref={box} class="chat" />
}

function Page() {
  const [now, setNow] = useState<Now>({ is: api ? 'opening' : 'closed' })
  const [refused] = useState(() => new URLSearchParams(location.search).has('error'))
  const [leaving, setLeaving] = useState(false)

  const open = useCallback(async () => {
    if (!api) return
    setNow({ is: 'opening' })
    try {
      const page = await api.view()
      document.title = page.title
      if (page.look.scheme && page.look.scheme !== 'auto') document.documentElement.dataset.scheme = page.look.scheme
      setNow({ is: page.signIn && !page.signIn.signedIn ? 'sign-in' : 'open', page })
    } catch (e) {
      setNow({ is: e instanceof PageError && e.status === 404 ? 'closed' : 'failed' })
    }
  }, [])

  useEffect(() => {
    document.documentElement.lang = w === wordsFor('it') ? 'it' : 'en'
    // A refused sign-in is said once: a reload starts clean.
    if (location.search) history.replaceState(null, '', location.pathname + location.hash)
    const other = () => location.reload()
    addEventListener('hashchange', other)
    void open()
    return () => removeEventListener('hashchange', other)
  }, [open])

  // The link was withdrawn, or the person's sign-in ended, while the chat was open.
  const lost = useCallback(
    (e: unknown) => {
      if (e instanceof PageError && (e.status === 404 || e.code === 'sign_in')) void open()
    },
    [open],
  )

  if (now.is === 'opening')
    return (
      <p class="wait" role="status">
        {w.opening}
      </p>
    )
  if (now.is === 'closed') return <Card title={w.closedTitle} text={w.closedText} />
  if (now.is === 'failed')
    return (
      <Card title={w.failedTitle} text={w.failedText}>
        <button type="button" onClick={() => void open()}>
          {w.again}
        </button>
      </Card>
    )
  if (now.is === 'sign-in')
    return (
      <Card title={now.page.title} text={w.signInText} alert={refused ? w.refused : null}>
        <button
          type="button"
          disabled={leaving}
          onClick={async () => {
            setLeaving(true)
            try {
              location.assign((await api!.signIn()).url)
            } catch {
              setLeaving(false)
              setNow({ is: 'failed' })
            }
          }}
        >
          {now.page.signIn?.label || w.signIn}
        </button>
      </Card>
    )
  return (
    <>
      <Chat page={now.page} onLost={lost} />
      <footer>
        <span>{w.ai}</span>
        {now.page.noticeUrl ? (
          <a href={now.page.noticeUrl} target="_blank" rel="noreferrer noopener">
            {w.notice}
          </a>
        ) : null}
        {now.page.signIn ? (
          <button
            type="button"
            class="link"
            onClick={async () => {
              await api!.signOut().catch(() => undefined)
              location.reload()
            }}
          >
            {w.signOut}
          </button>
        ) : null}
      </footer>
    </>
  )
}

render(<Page />, document.getElementById('page') as HTMLElement)
