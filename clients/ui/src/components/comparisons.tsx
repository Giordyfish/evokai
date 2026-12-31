/** Side by side, before and after, reasons for and against, a ranking, stars. */
import { useId, useMemo, useState } from 'preact/hooks'

import type { Drawings } from './index'
import { Actions, Card, fill, Ic, pct, Photo, said, Sent, Sideways, useAnswer, useKit, useMay, useMore, type Action } from './kit'

function Comparison({ p }: { p: { title?: string; subtitle?: string; columns: string[]; rows: Array<{ label: string; values: string[]; best?: string | null }> } }) {
  const { w } = useKit()
  const { shown, more } = useMore(p.rows, 8)
  const name = p.title ?? p.columns.join(', ')
  return (
    <Card title={p.title} sub={p.subtitle} label={name}>
      <Sideways label={name}>
        <table class={`c-table c-cmp n${p.columns.length}`}>
          <caption class="c-sr">{name}</caption>
          <thead>
            <tr>
              <th scope="col">
                <span class="c-sr">{w.item}</span>
              </th>
              {p.columns.map((c) => (
                <th key={c} scope="col">
                  {c}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {shown.map((r, i) => (
              <tr key={i}>
                <th scope="row">{r.label}</th>
                {r.values.map((v, j) => {
                  const win = !!r.best && r.best === p.columns[j]
                  return (
                    <td key={j} class={win ? 'win' : ''}>
                      {win ? (
                        <>
                          <Ic d="check" size={14} />
                          <span class="c-sr">{w.best}: </span>
                        </>
                      ) : null}
                      {v}
                    </td>
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </Sideways>
      {more}
    </Card>
  )
}

function BeforeAfter({ p }: { p: { title?: string; changes?: Array<{ label: string; before: string; after: string }>; before_image?: string; after_image?: string; alt?: string; actions?: Action[] } }) {
  const { w } = useKit()
  const may = useMay()
  const [x, setX] = useState(50)
  return (
    <Card title={p.title}>
      {p.changes?.length ? (
        <ul class="c-lines">
          {p.changes.map((c, i) => (
            <li key={i} class="c-change">
              <span class="c-s">{c.label}</span>
              <span class="c-old c-num">
                <span class="c-sr">{w.before}: </span>
                {c.before}
              </span>
              <Ic d="right" size={13} />
              <b class="c-num">
                <span class="c-sr">{w.after}: </span>
                {c.after}
              </b>
            </li>
          ))}
        </ul>
      ) : null}
      {p.before_image && p.after_image && !(may(p.before_image) && may(p.after_image)) ? (
        <div class="c-pair">
          {[
            [p.before_image, w.before],
            [p.after_image, w.after],
          ].map(([src, name]) => (
            <figure key={name}>
              <div class="c-shot">
                <Photo src={src as string} alt={`${name}${p.alt ? `: ${p.alt}` : ''}`} />
              </div>
              <figcaption class="c-s">{name}</figcaption>
            </figure>
          ))}
        </div>
      ) : p.before_image && p.after_image ? (
        <div>
          <div class="c-ba" style={{ '--x': `${x}%` }}>
            <div>
              <Photo src={p.before_image} alt={`${w.before}${p.alt ? `: ${p.alt}` : ''}`} />
            </div>
            <div>
              <Photo src={p.after_image} alt={`${w.after}${p.alt ? `: ${p.alt}` : ''}`} />
            </div>
            <span class="l" aria-hidden="true">
              {w.before}
            </span>
            <span class="rr" aria-hidden="true">
              {w.after}
            </span>
          </div>
          <input type="range" class="c-range" min={0} max={100} value={x} style={{ '--p': `${x}%` }} aria-label={w.slideToCompare} aria-valuetext={`${x}%`} onInput={(e) => setX(Number(e.currentTarget.value))} />
        </div>
      ) : null}
      <Actions items={p.actions} end />
    </Card>
  )
}

function ProsCons({ p }: { p: { title?: string; pros: string[]; cons: string[] } }) {
  const { w } = useKit()
  return (
    <Card title={p.title}>
      <div class="c-pc">
        {(['pros', 'cons'] as const).map((k) => (
          <div key={k} class={k}>
            <p class="c-pch">
              <Ic d={k === 'pros' ? 'plus' : 'minus'} size={15} />
              {w[k]}
            </p>
            <ul aria-label={w[k]}>
              {p[k].map((x, i) => (
                <li key={i}>{x}</li>
              ))}
            </ul>
          </div>
        ))}
      </div>
    </Card>
  )
}

function Ranking({ p }: { p: { title?: string; measures: Array<{ label: string; unit?: string }>; items: Array<{ label: string; values: number[] }> } }) {
  const { w, f } = useKit()
  const [k, setK] = useState(0)
  const order = useMemo(() => [...p.items].sort((a, b) => (b.values[k] ?? 0) - (a.values[k] ?? 0)), [p.items, k])
  const { shown, more } = useMore(order, 8)
  const top = Math.max(1e-9, ...p.items.map((x) => Math.abs(x.values[k] ?? 0)))
  const unit = p.measures[k]?.unit
  return (
    <Card title={p.title} label={p.measures[k]?.label}>
      {p.measures.length > 1 ? (
        <div class="c-seg" role="group" aria-label={w.sortBy}>
          {p.measures.map((m, i) => (
            <button key={i} type="button" aria-pressed={i === k} onClick={() => setK(i)}>
              {m.label}
            </button>
          ))}
        </div>
      ) : (
        <p class="c-s">{p.measures[0]?.label}</p>
      )}
      <ol class="c-rank">
        {shown.map((x, i) => (
          <li key={x.label}>
            <b class="c-num">{i + 1}</b>
            <span>{x.label}</span>
            <span class="c-num">{f.num(x.values[k] ?? 0, unit)}</span>
            <div class="c-track">
              <span style={{ width: pct((Math.abs(x.values[k] ?? 0) / top) * 100) }} />
            </div>
          </li>
        ))}
      </ol>
      {more}
    </Card>
  )
}

function Rating({ p }: { p: { title?: string; average?: number; count?: number; distribution?: Array<{ stars: number; count: number }>; ask?: string } }) {
  const { w, f } = useKit()
  const a = useAnswer()
  const id = useId()
  const [v, setV] = useState(0)
  const dist = [...(p.distribution ?? [])].sort((x, y) => y.stars - x.stars)
  const all = dist.reduce((t, x) => t + x.count, 0)
  const stars = (n: number) => fill(n === 1 ? w.star : w.stars, { n: String(n) })
  return (
    <Card title={p.title} label={p.ask}>
      {p.average !== undefined ? (
        <p class="c-row">
          <span class="c-big c-num">{f.num(p.average)}</span>
          <span class="c-s c-g">
            {w.outOf}
            {p.count !== undefined ? `, ${fill(w.votes, { n: f.num(p.count) })}` : ''}
          </span>
        </p>
      ) : null}
      {dist.length ? (
        <div class="c-dist c-num" role="img" aria-label={dist.map((x) => `${stars(x.stars)}: ${x.count}`).join(', ')}>
          {dist.map((x) => [
            <span key={`a${x.stars}`} class="c-n">
              {x.stars}
              <Ic d="star" size={12} />
            </span>,
            <div key={`b${x.stars}`} class="c-track">
              <span style={{ width: pct(all ? (x.count / all) * 100 : 0) }} />
            </div>,
            <span key={`c${x.stars}`}>{f.num(x.count)}</span>,
          ])}
        </div>
      ) : null}
      {p.ask && !a.done ? (
        <form
          class="c-vote"
          onSubmit={(e) => {
            e.preventDefault()
            if (v) void a.send(said(p.ask as string, fill(w.vote, { n: String(v) })))
          }}
        >
          {p.average !== undefined || dist.length ? <hr /> : null}
          <fieldset>
            <legend>{p.ask}</legend>
            <div class="c-stars">
              {[1, 2, 3, 4, 5].map((n) => (
                <label key={n} class={n <= v ? 'on' : ''}>
                  <input type="radio" name={id} value={n} checked={n === v} aria-label={`${stars(n)}, ${w.voteWords[n - 1]}`} onChange={() => setV(n)} />
                  <Ic d="star" size={24} />
                </label>
              ))}
            </div>
          </fieldset>
          <div class="c-row">
            <p class="c-h c-g" aria-live="polite">
              {v ? w.voteWords[v - 1] : ''}
            </p>
            <button type="submit" class="c-btn primary" disabled={!v || a.busy}>
              {w.send}
            </button>
          </div>
        </form>
      ) : p.ask ? (
        a.sent ? (
          <Sent of={p.ask} />
        ) : (
          <p class="c-s" role="status">
            {p.ask} {w.closed}
          </p>
        )
      ) : null}
    </Card>
  )
}

export default { comparison: Comparison, before_after: BeforeAfter, pros_cons: ProsCons, ranking: Ranking, rating: Rating } satisfies Drawings
