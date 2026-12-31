/**
 * The components of an answer (`component` events). Only this file travels with the chat: the drawings are downloaded
 * by group the first time one of them appears, so an agent without components costs nothing. Until then, and for a
 * component that cannot be drawn (an unknown name, a failed download, data an older version does not know), the words
 * the service sent with it are shown: never an empty space.
 */
import { Component as Base, type ComponentChildren, type FunctionComponent, type VNode } from 'preact'
import { useContext, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'preact/hooks'

import type { Chart } from '@evokai/evokai-client/browser'
import { useUi } from '../context'
import { OwnPart } from '../own'
import { ChartView } from '../visuals'
import { Gate, Inside, ownSite, siteOf, type MediaGate, type Shown } from './host'

// Each component reads the shape the service checked: the props' types are the drawings' own.
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type Drawing = FunctionComponent<{ p: any }>
/** What a group's file exports: its drawings by component name. */
export type Drawings = Record<string, Drawing>

const LOAD: Record<string, () => Promise<{ default: Drawings }>> = {
  structure: () => import('./structure'),
  data: () => import('./data'),
  forms: () => import('./forms'),
  media: () => import('./media'),
  numbers: () => import('./numbers'),
  comparisons: () => import('./comparisons'),
  time: () => import('./time'),
  business: () => import('./business'),
  people: () => import('./people'),
}

/** Which file draws each component. `chart` is the chart the chat already has. */
const GROUPS: Record<string, string> = {
  structure: 'box grid tabs carousel dialog divider',
  data: 'table list map card status',
  forms: 'form text_field long_text single_choice multiple_choice slider date_time button',
  media: 'image gallery video audio',
  numbers: 'figure indicators goal sparkline traffic_light',
  comparisons: 'comparison before_after pros_cons ranking rating',
  time: 'steps timeline calendar gantt kanban',
  business: 'document customer product order shipment due_dates',
  people: 'person org_chart document_preview checklist file_upload',
}
const FILE_OF: Record<string, string> = Object.fromEntries(Object.entries(GROUPS).flatMap(([g, names]) => names.split(' ').map((n) => [n, g])))

const ready: Drawings = {}
let install: ((root: Node) => void) | null = null
const loading = new Map<string, Promise<void>>()

/** Make drawings available without a download (`@evokai/evokai-ui/components` does it for all of them). */
export function addDrawings(drawings: Drawings, style: (root: Node) => void): void {
  Object.assign(ready, drawings)
  install = style
}

function load(group: string): Promise<void> {
  let p = loading.get(group)
  const get = LOAD[group]
  if (!p && get) {
    p = Promise.all([get(), import('./styles')]).then(([m, css]) => addDrawings(m.default, css.installStyles))
    // A failed download is tried again the next time one appears.
    p.catch(() => loading.delete(group))
    loading.set(group, p)
  }
  return p ?? Promise.reject(new Error(group))
}

/** The texts in a component's data, for one without words of its own (a part of another). */
export function wordsOf(v: unknown, depth = 0): string {
  if (typeof v === 'string' || typeof v === 'number') return String(v)
  if (depth > 6 || !v || typeof v !== 'object') return ''
  if (Array.isArray(v)) return v.map((x) => wordsOf(x, depth + 1)).filter(Boolean).join('\n')
  const o = v as Record<string, unknown>
  if (typeof o.component === 'string') return wordsOf(o.props, depth + 1)
  return Object.entries(o)
    .filter(([k]) => !/^(key|type|url|image|poster|component|tone|style|state|sort)$/.test(k))
    .map(([, x]) => wordsOf(x, depth + 1))
    .filter(Boolean)
    .join(typeof o.label === 'string' ? ': ' : '\n')
}

function Words({ part }: { part: Shown }): VNode {
  return (
    <div class="cwords" part="component-text">
      {part.text?.trim() || wordsOf(part.props)}
    </div>
  )
}

/** Data a drawing cannot read must not take the conversation away: its words instead. */
class Safe extends Base<{ instead: VNode; children: ComponentChildren }, { failed: boolean }> {
  override state = { failed: false }
  static override getDerivedStateFromError() {
    return { failed: true }
  }
  override render() {
    return this.state.failed ? this.props.instead : this.props.children
  }
}

/** What the parts of one component may load: the service's list, and the sites the person said yes to. */
function Gated({ load, children }: { load: string[] | undefined; children: VNode }): VNode {
  const [sites, setSites] = useState<string[]>([])
  const gate = useMemo<MediaGate>(
    () => ({
      may: (url) => ownSite(url) || !!load?.includes(url) || sites.includes(siteOf(url)),
      allow: (url) => setSites((x) => [...x, siteOf(url)]),
    }),
    [load, sites],
  )
  return <Gate.Provider value={gate}>{children}</Gate.Provider>
}

/** One component of an answer, or one inside another. */
export function ComponentView({ part, callId }: { part: Shown; callId?: string | undefined }): VNode {
  const { toolRenderer } = useUi()
  const name = part.component
  const own = toolRenderer?.(`component_${name}`)
  const inside = useContext(Inside)
  const drawn = <Drawn key={name} part={part} />
  const view = inside ? drawn : <Gated load={part.load}>{drawn}</Gated>
  if (!own) return view
  return (
    <OwnPart render={own} part={{ name: `component_${name}`, status: 'done', ...(callId ? { callId } : {}), result: part.props, ...(part.load ? { load: part.load } : {}) }}>
      {view}
    </OwnPart>
  )
}

function Drawn({ part }: { part: Shown }): VNode {
  const name = part.component
  const inside = useContext(Inside)
  const file = Object.hasOwn(FILE_OF, name) ? FILE_OF[name] : undefined
  const [, again] = useState(0)
  // The words show at once only when nothing better can come soon.
  const [late, setLate] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  const Draw = Object.hasOwn(ready, name) ? ready[name] : undefined
  useEffect(() => {
    if (!file || ready[name]) return
    let on = true
    const t = setTimeout(() => setLate(true), 250)
    const done = () => on && again((n) => n + 1)
    load(file).then(done, () => on && setLate(true))
    return () => {
      on = false
      clearTimeout(t)
    }
  }, [file, name])
  useLayoutEffect(() => {
    if (Draw && box.current) install?.(box.current.getRootNode())
  }, [Draw])
  const body = useMemo(() => <Words part={part} />, [part])
  if (name === 'chart') {
    return (
      <Safe instead={body}>
        <ChartView chart={part.props as unknown as Chart} />
      </Safe>
    )
  }
  if (name === 'text') return <p class="ctext">{String(part.props.text ?? '')}</p>
  if (!Draw) return file && !late ? <div class="cwait" aria-busy="true" /> : body
  return (
    <div ref={box} class={inside ? 'c in' : 'c'} data-component={name} part={`component component-${name}`}>
      <Safe instead={body}>
        <Draw p={part.props} />
      </Safe>
    </div>
  )
}
