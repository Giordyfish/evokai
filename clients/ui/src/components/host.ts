/** What a component needs from the conversation it is shown in. */
import type { AttachmentOffer } from '@evokai/evokai-client/browser'
import { createContext } from 'preact'
import { useContext } from 'preact/hooks'

/** A component as the service sends it, or one inside another (without `text`). */
export interface Shown {
  component: string
  props: Record<string, unknown>
  text?: string | undefined
}

export interface ComponentHost {
  /** Send a message as the person, with files. False when it could not be sent. */
  send: (text: string, files?: File[]) => Promise<boolean>
  /** A turn is running: nothing can be sent now. */
  busy: boolean
  /** The conversation went on after this answer: what asks for something no longer takes it. */
  closed: boolean
  /** What the person wrote right after it: tells an answer that was sent from one left open, after a reload too. */
  next?: string | undefined
  /** What the person may attach (null: nothing). */
  files: AttachmentOffer | null
  /** Several components in one answer: long ones show fewer rows at first. */
  dense: boolean
}

export const Host = createContext<ComponentHost>({ send: async () => false, busy: false, closed: true, files: null, dense: false })

export const useHost = (): ComponentHost => useContext(Host)

/** Inside another component: the frame is the outer one's. */
export const Inside = createContext(false)
