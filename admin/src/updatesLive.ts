/** Reading the versions from the service, and following an update while it restarts. */
import { useEffect, useRef, useState } from 'preact/hooks'

import type { UpdatesView } from '@client/core/types'
import { consoleJson, loggedOut } from './api'
import { running } from './updates'

export const UPDATES = '/v1/console/updates'
/** Sent with the new view when a page read or changed it (the mark in the sidebar follows). */
const CHANGED = 'evk:updates'

const share = (v: UpdatesView) => dispatchEvent(new CustomEvent(CHANGED, { detail: v }))

/** For the sidebar: whether to mark the administration. Read once for an owner; a failure only hides the mark. */
export function useUpdateMark(owner: boolean): boolean {
  const [view, setView] = useState<UpdatesView | null>(null)
  useEffect(() => {
    if (!owner) return
    let live = true
    consoleJson<UpdatesView>('GET', UPDATES)
      .then((v) => live && setView(v))
      .catch(() => {})
    const on = (e: Event) => setView((e as CustomEvent<UpdatesView>).detail)
    addEventListener(CHANGED, on)
    return () => {
      live = false
      removeEventListener(CHANGED, on)
    }
  }, [owner])
  return owner && !!view?.available && (view.notice || running(view))
}

/**
 * For the page: the versions, read again every few seconds while an update runs. The service stops half way through:
 * `away` is true while it does not answer, and what was known stays on the page.
 */
export function useUpdates(owner: boolean): { view: UpdatesView | null; away: boolean; set: (v: UpdatesView) => void } {
  const [view, setView] = useState<UpdatesView | null>(null)
  const [away, setAway] = useState(false)
  const [tick, setTick] = useState(0)
  const seq = useRef(0)
  const set = (v: UpdatesView) => {
    seq.current++
    setView(v)
    setAway(false)
    share(v)
  }
  useEffect(() => {
    if (!owner) return
    const n = ++seq.current
    let live = true
    consoleJson<UpdatesView>('GET', UPDATES)
      .then((v) => live && n === seq.current && set(v))
      .catch((e) => live && !loggedOut(e) && setAway(true))
    return () => {
      live = false
    }
  }, [owner, tick])
  const follow = running(view)
  useEffect(() => {
    if (!follow) return
    const id = setInterval(() => setTick((x) => x + 1), 2_000)
    return () => clearInterval(id)
  }, [follow])
  return { view: view?.available ? view : null, away: away && follow, set }
}
