/** A form, single fields, choices, a slider, a day and a time, buttons: what the person fills in and sends. */
import type { ComponentChildren } from 'preact'
import { useId, useRef, useState } from 'preact/hooks'

import type { Drawings } from './index'
import { Chips, DayInput, Field, focusField, initial, Options, problem, spoken, TimeInput, type Choice, type FieldSpec, type Value } from './fields'
import { Actions, Card, Closed, said, useAnswer, useKit, type Action } from './kit'

/** The button that sends an answer: Enter in a field sends it too. */
function Sending({ onSend, busy, submit, children, title, sub, label }: { onSend: () => void; busy: boolean; submit: string | null; children: ComponentChildren; title?: string | undefined; sub?: string | undefined; label?: string | undefined }) {
  return (
    <form
      noValidate
      onSubmit={(e) => {
        e.preventDefault()
        if (!busy && submit !== null) onSend()
      }}
    >
      <Card title={title} sub={sub} label={label}>
        {children}
        {submit === null ? null : (
          <div class="c-acts end">
            <button type="submit" class="c-btn primary" part="component-button component-submit" disabled={busy}>
              {submit}
            </button>
          </div>
        )}
      </Card>
    </form>
  )
}

const SHORT = new Set(['number', 'date', 'time', 'choice', 'tel'])

function Form({ p }: { p: { title?: string; subtitle?: string; fields: FieldSpec[]; submit?: string } }) {
  const kit = useKit()
  const { w, f } = kit
  const a = useAnswer()
  const box = useRef<HTMLDivElement>(null)
  const [values, setValues] = useState<Record<string, Value>>(() => Object.fromEntries(p.fields.map((s) => [s.name, initial(s, f)])))
  const [errors, setErrors] = useState<Record<string, string>>({})
  const name = p.title ?? p.fields.map((s) => s.label).join(', ')
  if (a.done) return <Closed title={name} sent={a.sent} />
  const check = (s: FieldSpec, v: Value) => setErrors((e) => ({ ...e, [s.name]: problem(s, v, kit) }))
  const send = () => {
    const all = Object.fromEntries(p.fields.map((s) => [s.name, problem(s, values[s.name] ?? '', kit)]))
    setErrors(all)
    const bad = p.fields.find((s) => all[s.name])
    if (bad) return focusField(box.current, bad.name)
    const lines = p.fields.flatMap((s) => {
      const v = spoken(s, values[s.name] ?? '', kit)
      return v ? [said(s.label, v)] : []
    })
    void a.send([...(p.title ? [p.title] : []), ...lines].join('\n') || name)
  }
  return (
    <Sending title={p.title} sub={p.subtitle} label={name} submit={p.submit ?? w.send} busy={a.busy} onSend={send}>
      <div ref={box} class="c-fields">
        {p.fields.map((s) => (
          <div key={s.name} class={SHORT.has(s.type) ? 'half' : ''}>
            <Field
              spec={s}
              value={values[s.name] ?? ''}
              error={errors[s.name]}
              onBlur={() => {
                // What was written is checked when the person leaves it; an empty field only when they send.
                const v = values[s.name]
                if (typeof v === 'string' && v.trim()) check(s, v)
              }}
              onValue={(v) => {
                setValues((x) => ({ ...x, [s.name]: v }))
                if (errors[s.name]) check(s, v)
              }}
            />
          </div>
        ))}
      </div>
    </Sending>
  )
}

interface Single {
  label: string
  type?: FieldSpec['type']
  value?: string
  hint?: string
  max_length?: number
  submit?: string
}

function One({ p, type }: { p: Single; type: FieldSpec['type'] }) {
  const kit = useKit()
  const a = useAnswer()
  const box = useRef<HTMLDivElement>(null)
  const spec: FieldSpec = { ...p, name: 'value', type, required: true }
  const [v, setV] = useState<Value>(p.value ?? '')
  const [error, setError] = useState('')
  if (a.done) return <Closed title={p.label} sent={a.sent} />
  const send = () => {
    const bad = problem(spec, v, kit)
    setError(bad)
    if (bad) return focusField(box.current, 'value')
    void a.send(said(p.label, spoken(spec, v, kit)))
  }
  return (
    <Sending label={p.label} submit={p.submit ?? kit.w.send} busy={a.busy} onSend={send}>
      <div ref={box}>
        <Field
          spec={spec}
          value={v}
          error={error}
          onValue={(x) => {
            setV(x)
            if (error) setError(problem(spec, x, kit))
          }}
        />
      </div>
    </Sending>
  )
}

const TextField = ({ p }: { p: Single }) => <One p={p} type={p.type ?? 'text'} />
const LongText = ({ p }: { p: Single }) => <One p={p} type="long_text" />

function Picking({ p, type, start }: { p: { label: string; options: Choice[]; submit?: string }; type: 'radio' | 'checkbox'; start: string[] }) {
  const { w } = useKit()
  const a = useAnswer()
  const id = useId()
  const [first] = useState(() => start.filter((x) => p.options.some((o) => o.label === x)))
  const [v, setV] = useState(first)
  if (a.done) return <Closed title={p.label} sent={a.sent} />
  // In the order of the options, not of the presses.
  const answer = p.options.filter((o) => v.includes(o.label)).map((o) => o.label)
  return (
    <Sending label={p.label} submit={p.submit ?? w.send} busy={a.busy || !(v.length || first.length)} onSend={() => void a.send(said(p.label, answer.join(', ') || w.emptied))}>
      <fieldset>
        <legend>{p.label}</legend>
        <Options items={p.options} value={v} onValue={setV} type={type} name={id} />
      </fieldset>
    </Sending>
  )
}

const SingleChoice = ({ p }: { p: { label: string; options: Choice[]; value?: string; submit?: string } }) => <Picking p={p} type="radio" start={p.value ? [p.value] : []} />
const MultipleChoice = ({ p }: { p: { label: string; options: Choice[]; values?: string[]; submit?: string } }) => <Picking p={p} type="checkbox" start={p.values ?? []} />

interface Result {
  label: string
  amount: number
  apply: 'discount' | 'increase' | 'multiply'
  unit?: string
}

/** What a result becomes at a point of the slider: the browser computes it, nobody wrote it. */
export const applied = (r: Result, v: number): number => (r.apply === 'multiply' ? r.amount * v : r.amount * (1 + ((r.apply === 'discount' ? -1 : 1) * v) / 100))

function Slider({ p }: { p: { label: string; min: number; max: number; step?: number; value?: number; unit?: string; results?: Result[]; submit?: string } }) {
  const { f } = useKit()
  const a = useAnswer()
  const id = useId()
  const [v, setV] = useState(p.value ?? p.min)
  if (p.submit && a.done) return <Closed title={p.label} sent={a.sent} />
  const at = ((v - p.min) / (p.max - p.min)) * 100
  return (
    <Sending label={p.label} submit={p.submit ?? null} busy={a.busy} onSend={() => void a.send(said(p.label, f.num(v, p.unit)))}>
      <div class="c-sl">
        <div class="c-row">
          <label class="c-lab c-g" for={id}>
            {p.label}
          </label>
          <output class="c-t c-num" for={id}>
            {f.num(v, p.unit)}
          </output>
        </div>
        <input id={id} type="range" class="c-range" min={p.min} max={p.max} step={p.step ?? 1} value={v} aria-valuetext={f.num(v, p.unit)} style={{ '--p': `${at}%` }} onInput={(e) => setV(Number(e.currentTarget.value))} />
        <div class="c-row c-s c-num" aria-hidden="true">
          <span class="c-g">{f.num(p.min, p.unit)}</span>
          <span>{f.num(p.max, p.unit)}</span>
        </div>
      </div>
      {p.results?.length ? (
        <dl class="c-kvs c-num c-res" aria-live="polite">
          {p.results.map((r, i) => [<dt key={`t${i}`}>{r.label}</dt>, <dd key={`d${i}`}>{f.num(Math.round(applied(r, v) * 100) / 100, r.unit, true)}</dd>])}
        </dl>
      ) : null}
    </Sending>
  )
}

function DateTime({ p }: { p: { label: string; type?: 'date' | 'time' | 'datetime'; value?: string; min?: string; max?: string; slots?: Array<{ time: string; taken?: boolean }>; submit?: string } }) {
  const kit = useKit()
  const { w, f } = kit
  const a = useAnswer()
  const id = useId()
  const box = useRef<HTMLDivElement>(null)
  const type = p.type ?? 'date'
  const slots = p.slots ?? []
  // A day with times to pick is a day and a time, whatever it was called.
  const timed = type !== 'date' || slots.length > 0
  const dated = type !== 'time'
  const [d, setD] = useState(dated ? (p.value ?? '').slice(0, 10) : '')
  const [t, setT] = useState(type === 'time' ? (p.value ?? '') : (p.value ?? '').slice(11, 16))
  const [error, setError] = useState('')
  if (a.done) return <Closed title={p.label} sent={a.sent} />
  const send = () => {
    const dayBad = dated ? problem({ name: 'd', label: p.label, type: 'date', required: true, min: p.min ?? null, max: p.max ?? null }, d, kit) : ''
    const timeBad = timed ? problem({ name: 't', label: w.time, type: 'time', required: true }, t, kit) : ''
    setError(dayBad || timeBad)
    if (dayBad) return focusField(box.current, 'day')
    if (timeBad) return focusField(box.current, 'time')
    void a.send(said(p.label, [dated ? f.long(d) : '', timed ? f.time(t) : ''].filter(Boolean).join(', ')))
  }
  return (
    <Sending label={p.label} title={dated && timed ? p.label : undefined} submit={p.submit ?? w.send} busy={a.busy} onSend={send}>
      <div ref={box} class="c-stackf">
        {dated ? (
          <div class="c-f" data-field="day">
            <label for={`${id}d`} class={timed ? 'c-sr' : ''}>
              {p.label}
            </label>
            <DayInput id={`${id}d`} value={d} onValue={setD} min={p.min} max={p.max} bad={!!error} about={`${id}h`} />
          </div>
        ) : null}
        {timed && slots.length ? (
          <div data-field="time">
            <Chips label={w.time} name={`${id}s`} value={t} onValue={setT} items={slots.map((x) => ({ label: f.time(x.time), value: x.time, ...(x.taken ? { taken: true } : {}) }))} />
          </div>
        ) : timed ? (
          <div class="c-f" data-field="time">
            <label for={`${id}t`}>{dated ? w.time : p.label}</label>
            <TimeInput id={`${id}t`} value={t} onValue={setT} bad={!!error} about={`${id}h`} />
          </div>
        ) : null}
        <p class={error ? 'c-h bad' : 'c-h'} id={`${id}h`} aria-live="polite">
          {error || (/^\d{4}-/.test(d) ? f.long(d) : '')}
        </p>
      </div>
    </Sending>
  )
}

const Buttons = ({ p }: { p: { title?: string; subtitle?: string; actions: Action[] } }) =>
  p.title || p.subtitle ? (
    <Card title={p.title} sub={p.subtitle}>
      <Actions items={p.actions} />
    </Card>
  ) : (
    <Actions items={p.actions} />
  )

export default {
  form: Form,
  text_field: TextField,
  long_text: LongText,
  single_choice: SingleChoice,
  multiple_choice: MultipleChoice,
  slider: Slider,
  date_time: DateTime,
  button: Buttons,
} satisfies Drawings
