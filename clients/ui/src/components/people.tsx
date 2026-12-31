/** Person, organisation chart, document pages, checklist, file upload. */
import type { VNode } from 'preact'
import { useRef, useState } from 'preact/hooks'

import { accept, size, useFiles } from '../attach'
import type { Drawings } from './index'
import { Options } from './fields'
import { Actions, Avatar, Badge, Card, Closed, Facts, fill, href, Ic, linkProps, pct, said, useAnswer, useHost, useKit, useMore, type Action, type Fact, type Status } from './kit'

function Person({ p }: { p: { name: string; role?: string; status?: Status; until?: string; fields?: Fact[]; actions?: Action[] } }) {
  return (
    <Card title={p.name} sub={p.role} lead={<Avatar name={p.name} />}>
      {p.status || p.until ? (
        <div class="c-row wrap">
          <Badge s={p.status} />
          {p.until ? <span class="c-s">{p.until}</span> : null}
        </div>
      ) : null}
      <Facts items={p.fields} />
      <Actions items={p.actions} />
    </Card>
  )
}

interface Member {
  name: string
  role?: string
  team?: Member[]
}

const Who = ({ x }: { x: Member }): VNode => (
  <>
    <Avatar name={x.name} />
    <span class="c-g">
      <span class="c-t">{x.name}</span>
      {x.role ? <span class="c-s">{x.role}</span> : null}
    </span>
  </>
)

function Team({ list, first }: { list: Member[]; first?: boolean }): VNode {
  return (
    <ul>
      {list.map((x, i) =>
        x.team?.length ? (
          <li key={i}>
            <details open={!!first && i === 0}>
              <summary class="c-row">
                <Who x={x} />
                <span class="c-s c-num">{x.team.length}</span>
                <Ic d="down" size={15} />
              </summary>
              <Team list={x.team} />
            </details>
          </li>
        ) : (
          <li key={i} class="c-row">
            <Who x={x} />
          </li>
        ),
      )}
    </ul>
  )
}

function OrgChart({ p }: { p: { title?: string; top: Member } }) {
  return (
    <Card title={p.title} label={p.top.name}>
      <div class="c-tree">
        <div class="c-row">
          <Who x={p.top} />
        </div>
        {p.top.team?.length ? <Team list={p.top.team} first /> : null}
      </div>
    </Card>
  )
}

function DocumentPreview({ p }: { p: { name: string; info?: string; url?: string; pages: Array<{ title?: string; text: string }> } }) {
  const { w } = useKit()
  const [at, setAt] = useState(0)
  const n = p.pages.length
  const x = p.pages[at] ?? { text: '' }
  const to = href(p.url)
  const count = fill(w.page, { n: String(at + 1), total: String(n) })
  return (
    <Card
      title={p.name}
      sub={p.info}
      lead={
        <span class="c-pic">
          <Ic d="doc" size={20} />
        </span>
      }
      aside={
        to ? (
          <a class="c-btn" {...linkProps(to)} aria-label={`${w.open}: ${p.name}`}>
            {w.open}
          </a>
        ) : null
      }
    >
      <div class="c-desk">
        <div class="c-sheet" tabIndex={0} role="group" aria-label={count}>
          {x.title ? <p class="h">{x.title}</p> : null}
          <p>{x.text}</p>
        </div>
      </div>
      {n > 1 ? (
        <div class="c-row">
          <button type="button" class="c-ib" aria-label={w.previous} disabled={at === 0} onClick={() => setAt(at - 1)}>
            <Ic d="left" />
          </button>
          <span class="c-s c-num c-g mid" aria-live="polite">
            {count}
          </span>
          <button type="button" class="c-ib" aria-label={w.next} disabled={at === n - 1} onClick={() => setAt(at + 1)}>
            <Ic d="right" />
          </button>
        </div>
      ) : null}
    </Card>
  )
}

function Checklist({ p }: { p: { title?: string; items: Array<{ label: string; detail?: string; done?: boolean }>; submit?: string } }) {
  const { w } = useKit()
  const a = useAnswer()
  const start = p.items.filter((x) => x.done).map((x) => x.label)
  const [v, setV] = useState(start)
  const can = !!p.submit && !a.done
  const { shown, more } = useMore(p.items, 8)
  const done = p.items.filter((x) => v.includes(x.label))
  const changed = done.length !== start.length || done.some((x) => !start.includes(x.label))
  const send = () => {
    const left = p.items.filter((x) => !v.includes(x.label))
    void a.send(
      [p.title ?? (p.submit as string), ...(done.length ? [said(w.done, done.map((x) => x.label).join(', '))] : []), ...(left.length ? [said(w.todo, left.map((x) => x.label).join(', '))] : [])].join('\n'),
    )
  }
  return (
    <Card title={p.title} aside={<span class="c-s c-num" aria-live="polite">{fill(w.of, { n: String(done.length), total: String(p.items.length) })}</span>}>
      <div class="c-track" aria-hidden="true">
        <span style={{ width: pct((done.length / p.items.length) * 100) }} />
      </div>
      {can ? (
        <div class="c-check">
          <Options name="check" type="checkbox" items={shown.map((x) => ({ label: x.label, ...(x.detail ? { detail: x.detail } : {}) }))} value={v} onValue={setV} />
        </div>
      ) : (
        <ul class="c-check">
          {shown.map((x, i) => {
            const on = v.includes(x.label)
            return (
              <li key={i} class="c-opt" data-on={on ? '' : undefined}>
                <i class="box">{on ? <Ic d="check" size={12} /> : null}</i>
                <span>
                  {x.label}
                  <span class="c-sr"> ({on ? w.stepStates.done : w.stepStates.todo})</span>
                  {x.detail ? <small>{x.detail}</small> : null}
                </span>
              </li>
            )
          })}
        </ul>
      )}
      {more}
      {can ? (
        <div class="c-acts end">
          <button type="button" class="c-btn primary" disabled={a.busy || !changed} onClick={send}>
            {p.submit}
          </button>
        </div>
      ) : a.sent ? (
        <p class="c-s" role="status">
          {w.sent}
        </p>
      ) : null}
    </Card>
  )
}

function FileUpload({ p }: { p: { label: string; hint?: string; submit?: string } }) {
  const { w } = useKit()
  const h = useHost()
  const a = useAnswer()
  const [over, setOver] = useState(false)
  const input = useRef<HTMLInputElement>(null)
  const picked = useFiles(h.files)
  if (a.done) return <Closed title={p.label} sent={a.sent} />
  if (!h.files) {
    return (
      <Card title={p.label} sub={p.hint}>
        <p class="c-s">{w.noFiles}</p>
      </Card>
    )
  }
  const offer = h.files
  return (
    <Card title={p.label} sub={p.hint}>
      <div
        class={`c-drop${over ? ' over' : ''}`}
        onDragOver={(e) => {
          e.preventDefault()
          // The panel takes dropped files for the message box: these are for the component.
          e.stopPropagation()
          setOver(true)
        }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => {
          e.preventDefault()
          e.stopPropagation()
          setOver(false)
          picked.add(e.dataTransfer?.files)
        }}
      >
        <input
          ref={input}
          type="file"
          multiple={offer.maxFiles > 1}
          accept={accept(offer)}
          aria-label={p.label}
          onChange={(e) => {
            picked.add(e.currentTarget.files)
            e.currentTarget.value = ''
          }}
        />
        <Ic d="upload" size={22} />
        <p class="c-t">{w.dropFiles}</p>
        <p class="c-s">{fill(w.filesUpTo, { n: String(offer.maxFiles), size: size(offer.maxFileBytes) })}</p>
      </div>
      {picked.files.length ? (
        <ul class="c-lines" aria-live="polite">
          {picked.files.map((x, i) => (
            <li key={`${x.name}${i}`} class="c-row">
              <span class="c-pic">
                <Ic d="doc" size={20} />
              </span>
              <span class="c-g">
                <span class="c-t">{x.name}</span>
                <span class="c-s c-num">{size(x.size)}</span>
              </span>
              <button
                type="button"
                class="c-ib"
                aria-label={fill(w.removeFile, { name: x.name })}
                onClick={() => {
                  picked.remove(i)
                  input.current?.focus()
                }}
              >
                <Ic d="x" />
              </button>
            </li>
          ))}
        </ul>
      ) : null}
      {picked.error ? (
        <p class="c-h bad" role="alert">
          {picked.error}
        </p>
      ) : null}
      <div class="c-acts end">
        <button type="button" class="c-btn primary" disabled={a.busy || !picked.files.length} onClick={() => void a.send(said(p.label, picked.files.map((x) => x.name).join(', ')), picked.files)}>
          {p.submit ?? w.send}
        </button>
      </div>
    </Card>
  )
}

export default { person: Person, org_chart: OrgChart, document_preview: DocumentPreview, checklist: Checklist, file_upload: FileUpload } satisfies Drawings
