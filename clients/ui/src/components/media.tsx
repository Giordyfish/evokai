/**
 * Image, gallery, video, audio. Their addresses passed the application's rules on the service; one of a site that is not
 * the application's loads when the person says so (`Held`).
 */
import { useRef, useState } from 'preact/hooks'

import type { Drawings } from './index'
import { Card, fill, Held, Ic, Photo, Prose, useKit, useMay, Window } from './kit'

interface Picture {
  url: string
  alt: string
}

/** Pictures large, one at a time: the arrows (and the arrow keys) move between them. */
function Viewer({ items, at, onAt }: { items: Picture[]; at: number | null; onAt: (i: number | null) => void }) {
  const { w } = useKit()
  const n = items.length
  const x = items[at ?? 0] as Picture
  const by = (d: number) => onAt(((at ?? 0) + d + n) % n)
  return (
    <Window title={x.alt} open={at !== null} onClose={() => onAt(null)} wide>
      <div
        class="c-viewer"
        onKeyDown={(e) => {
          if (n > 1 && (e.key === 'ArrowLeft' || e.key === 'ArrowRight')) by(e.key === 'ArrowLeft' ? -1 : 1)
        }}
      >
        <Photo key={x.url} src={x.url} alt={x.alt} />
        {n > 1 ? (
          <div class="c-row">
            <button type="button" class="c-ib" aria-label={w.previous} onClick={() => by(-1)}>
              <Ic d="left" />
            </button>
            <span class="c-g c-s c-num mid" aria-live="polite">
              {fill(w.of, { n: String((at ?? 0) + 1), total: String(n) })}
            </span>
            <button type="button" class="c-ib" aria-label={w.next} onClick={() => by(1)}>
              <Ic d="right" />
            </button>
          </div>
        ) : null}
      </div>
    </Window>
  )
}

function Image({ p }: { p: Picture & { caption?: string } }) {
  const { w } = useKit()
  const may = useMay()
  const [at, setAt] = useState<number | null>(null)
  return (
    <Card label={p.alt}>
      <figure>
        {may(p.url) ? (
          <button type="button" class="c-zoom" aria-label={fill(w.enlarge, { name: p.alt })} onClick={() => setAt(0)}>
            <Photo src={p.url} alt={p.alt} />
          </button>
        ) : (
          <div class="c-shot">
            <Held url={p.url} name={p.alt} />
          </div>
        )}
        {p.caption ? <figcaption class="c-s">{p.caption}</figcaption> : null}
      </figure>
      <Viewer items={[p]} at={at} onAt={setAt} />
    </Card>
  )
}

function Gallery({ p }: { p: { title?: string; images: Picture[] } }) {
  const { w } = useKit()
  const may = useMay()
  const [at, setAt] = useState<number | null>(null)
  // The last thumb says how many more there are: the window has them all.
  const few = p.images.length > 9 ? p.images.slice(0, 9) : p.images
  const rest = p.images.length - few.length
  return (
    <Card title={p.title} label={p.images[0]?.alt}>
      <div class="c-thumbs">
        {few.map((x, i) => {
          const more = rest && i === few.length - 1 ? <span class="c-rest c-num">+{rest}</span> : null
          if (!may(x.url)) return <Held key={i} url={x.url} name={x.alt} />
          return (
            <button key={i} type="button" aria-label={fill(w.enlarge, { name: x.alt })} onClick={() => setAt(i)}>
              <Photo src={x.url} alt={x.alt} />
              {more}
            </button>
          )
        })}
      </div>
      <Viewer items={p.images} at={at} onAt={setAt} />
    </Card>
  )
}

function Video({ p }: { p: { url: string; title: string; caption?: string; poster?: string } }) {
  const { w } = useKit()
  const may = useMay()
  const [gone, setGone] = useState(false)
  if (!may(p.url)) {
    return (
      <Card title={p.title} sub={p.caption}>
        <div class="c-shot wide">
          <Held url={p.url} name={p.title} />
        </div>
      </Card>
    )
  }
  return (
    <Card title={p.title} sub={p.caption}>
      {gone ? <p class="c-gone">{w.noVideo}</p> : <video src={p.url} {...(p.poster && may(p.poster) ? { poster: p.poster } : {})} controls playsInline preload="metadata" aria-label={p.title} onError={() => setGone(true)} />}
    </Card>
  )
}

const clock = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`

function Audio({ p }: { p: { url: string; title: string; transcript?: string } }) {
  const { w } = useKit()
  const may = useMay()
  const el = useRef<HTMLAudioElement>(null)
  const [st, setSt] = useState({ on: false, at: 0, all: 0, gone: false })
  const read = () => {
    const a = el.current
    if (a) setSt((x) => ({ ...x, on: !a.paused, at: a.currentTime, all: Number.isFinite(a.duration) ? a.duration : 0 }))
  }
  const fail = () => setSt((x) => ({ ...x, on: false, gone: true }))
  const at = st.all ? (st.at / st.all) * 100 : 0
  return (
    <Card title={p.title}>
      {st.gone ? (
        <p class="c-gone">{w.noAudio}</p>
      ) : !may(p.url) ? (
        <div class="c-line1">
          <Held url={p.url} name={p.title} />
        </div>
      ) : (
        <div class="c-row">
          <audio ref={el} src={p.url} preload="metadata" onTimeUpdate={read} onLoadedMetadata={read} onPlay={read} onPause={read} onEnded={read} onError={fail} />
          <button type="button" class="c-play" aria-label={st.on ? w.pause : w.play} onClick={() => (el.current?.paused ? void Promise.resolve(el.current.play()).catch(fail) : el.current?.pause())}>
            <Ic d={st.on ? 'pause' : 'play'} size={18} />
          </button>
          <input
            type="range"
            class="c-range c-g"
            min={0}
            max={st.all || 1}
            step="any"
            value={st.at}
            disabled={!st.all}
            aria-label={w.position}
            aria-valuetext={`${clock(st.at)} / ${clock(st.all)}`}
            style={{ '--p': `${at}%` }}
            onInput={(e) => {
              if (el.current) el.current.currentTime = Number(e.currentTarget.value)
              read()
            }}
          />
          <span class="c-s c-num">{clock(st.at || st.all)}</span>
        </div>
      )}
      {p.transcript ? (
        <details>
          <summary class="c-more">
            {w.transcript}
            <Ic d="down" size={14} />
          </summary>
          <Prose text={p.transcript} />
        </details>
      ) : null}
    </Card>
  )
}

export default { image: Image, gallery: Gallery, video: Video, audio: Audio } satisfies Drawings
