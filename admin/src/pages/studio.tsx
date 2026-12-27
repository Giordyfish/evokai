/**
 * The parts of the agent studio beside its settings: the instructions as a document, the agent to talk to while they
 * are written, and its test cases along the bottom (the last run, case by case, and a new one).
 */
import NumberFlow from '@number-flow/react'
import type { ComponentChildren } from 'preact'
import { useEffect, useMemo, useState } from 'preact/hooks'

import type { AgentDef, ConsoleApplication } from '@client/core/types'
import { describe, forApp } from '../api'
import { wordDiff } from '../diff'
import { ago } from '../format'
import { Motes, toast } from '../magic'
import { Orb } from '../orb'
import { Pane } from '../panes'
import { Tip } from '../pop'
import { appHref, useConsole, useLoad } from '../state'
import { Composer, Thread, useTalk } from '../talk'
import { Btn, Icon, Seg } from '../ui'
import { SaveCase } from './shared'
import { intlTag, t, tn } from '../i18n'

const escape = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

/** The parts of the instructions that mean something: a heading, a template tag, a tool of the agent. */
export function marked(text: string, tools: string[]): Array<{ text: string; kind: '' | 'h' | 'tag' | 'tool' }> {
  const names = tools.length ? `|(?<![\\w-])(?:${[...tools].sort((a, b) => b.length - a.length).map(escape).join('|')})(?![\\w-])` : ''
  const re = new RegExp(`(^#{1,6} .*$)|(\\{\\{[\\s\\S]*?\\}\\}|\\{%[\\s\\S]*?%\\})${names}`, 'gm')
  const out: ReturnType<typeof marked> = []
  let at = 0
  for (const m of text.matchAll(re)) {
    if (m.index > at) out.push({ text: text.slice(at, m.index), kind: '' })
    out.push({ text: m[0], kind: m[1] ? 'h' : m[2] ? 'tag' : 'tool' })
    at = m.index + m[0].length
  }
  if (at < text.length) out.push({ text: text.slice(at), kind: '' })
  return out
}

/**
 * The instructions: a page to write on, as tall as its text. The text drawn is the one behind the field, with its
 * marks: both have the same measures, so the caret stands where the letters are.
 */
export function Instructions({ value, saved, onChange, tools, disabled }: { value: string; saved: string | null; onChange: (v: string) => void; tools: string[]; disabled?: boolean }) {
  const [view, setView] = useState<'write' | 'diff'>('write')
  const changed = saved !== null && saved !== value
  const parts = useMemo(() => marked(value, tools), [value, tools.join()])
  const diff = view === 'diff' && changed
  return (
    <>
      <div class="ins-h">
        <h3>{t('ag.sec.ins')}</h3>
        {changed ? <Seg options={['write', 'diff'] as const} value={view} onChange={setView} labels={{ write: t('st.write'), diff: t('st.diff') }} /> : null}
      </div>
      {diff ? (
        <div class="prose-d">
          {wordDiff(saved, value).map((p, i) => (p.kind === 'same' ? p.text : p.kind === 'add' ? <ins key={i}>{p.text}</ins> : <del key={i}>{p.text}</del>))}
        </div>
      ) : (
        <div class="prose-w">
          <div class="prose-b" aria-hidden="true">
            {parts.map((p, i) => (p.kind ? <mark key={i} class={p.kind}>{p.text}</mark> : p.text))}
            {'\n'}
          </div>
          <textarea spellcheck={false} lang={intlTag()} aria-label={t('ag.sec.ins')} disabled={disabled} value={value} placeholder={t('st.placeholder')} onInput={(e) => onChange(e.currentTarget.value)} />
        </div>
      )}
    </>
  )
}

/** The agent as it answers now, to talk to while it is changed. */
export function Try({ app, agent, unsaved }: { app: ConsoleApplication; agent: AgentDef; unsaved: boolean }) {
  const c = useConsole()
  const [text, setText] = useState('')
  const talk = useTalk({ app, agent, subject: 'playground:console', tags: 'playground', mode: 'text', choices: {}, locale: '', onEnd: () => void c.reloadApps() })
  const name = agent.title || agent.name
  const cases = useLoad(() => forApp(app.id).admin.evals.cases(agent.name), [app.id, agent.name])
  const asks = (cases.data ?? []).filter((x) => x.enabled && x.input && x.input.length < 120).slice(0, 3)
  return (
    <Pane
      kind="main"
      label={t('st.try')}
      cls="try talkpane"
      head={
        <div class="try-h">
          <h3>{t('st.try')}</h3>
          <span>{t(unsaved ? 'st.trySaved' : 'st.tryNow')}</span>
          <span class="x">
            <Tip label={t('pg.newConvo')}>
              <button type="button" class="btn sq sm ghost" aria-label={t('pg.newConvo')} onClick={talk.reset} disabled={!talk.items.length}>
                <Icon name="redo" />
              </button>
            </Tip>
            <Tip label={t('st.openPlayground')}>
              <a class="btn sq sm ghost" aria-label={t('st.openPlayground')} href={`#/playground?app=${encodeURIComponent(app.slug)}&agent=${encodeURIComponent(agent.name)}`}>
                <Icon name="out" />
              </a>
            </Tip>
          </span>
        </div>
      }
      foot={<Composer text={text} setText={setText} talk={talk} placeholder={t('pg.askTo', { name })} />}
    >
      {talk.items.length ? (
        <Thread talk={talk} name={agent.name} after={(turn) => <SaveCase app={app} agent={agent.name} turn={turn} />} />
      ) : (
        <div class="hello">
          <Orb name={agent.name} size={72} />
          <p>{t('st.tryHint')}</p>
          {asks.length ? (
            <div class="asks">
              {asks.map((x) => (
                <button key={x.name} type="button" onClick={() => void talk.say(x.input)}>
                  {x.input}
                </button>
              ))}
            </div>
          ) : null}
        </div>
      )}
    </Pane>
  )
}

/** The agent's test cases: the last run case by case, and a new run. */
export function CasesBar({ app, agent, version }: { app: ConsoleApplication; agent: string; version: string }) {
  const api = forApp(app.id)
  const [starting, setStarting] = useState(false)
  const load = useLoad(async () => {
    const [cases, runs] = await Promise.all([api.admin.evals.cases(agent), api.admin.evals.runs(agent, { limit: 1 })])
    const last = runs.items[0]
    return { cases: cases.filter((x) => x.enabled), run: last ? await api.admin.evals.run(last.id) : null }
  }, [app.id, agent, version])
  const run = load.data?.run ?? null
  const running = run?.status === 'running'
  useEffect(() => {
    if (!running) return
    const h = setInterval(() => void load.reload(), 1200)
    return () => clearInterval(h)
  }, [running])
  if (!load.data) return null
  const { cases } = load.data
  const href = appHref(app.slug, 'evals', agent)
  const start = async () => {
    setStarting(true)
    try {
      await api.admin.evals.start(agent)
      await load.reload()
    } catch (err) {
      toast(t('evals.notStarted'), describe(err), null)
    } finally {
      setStarting(false)
    }
  }
  const of = (name: string) => run?.cases.find((x) => x.name === name)?.results[run.version]
  const passed = cases.filter((x) => of(x.name)?.passed).length
  let info: ComponentChildren
  if (!cases.length) info = t('st.noCases')
  else if (running) info = t('st.running')
  else if (!run) info = t('st.neverRun')
  else info = run.version === version ? t('st.ranNow', { when: ago(run.startedAt) }) : t('st.ranOld', { when: ago(run.startedAt) })
  return (
    <div class="casebar" role="group" aria-label={t('evals.cases')}>
      <div>
        <b>
          {run && cases.length ? (
            <>
              <NumberFlow value={passed} locales={intlTag()} /> {t('st.ofCases', { n: cases.length })}
            </>
          ) : (
            tn('st.nCases', cases.length)
          )}
        </b>
        <small>{info}</small>
      </div>
      <div class="cb-s">
        {cases.map((x) => {
          const r = of(x.name)
          const state = r ? (r.passed ? 'ok' : 'bad') : running ? 'now' : ''
          return (
            <Tip key={x.name} side="top" label={`${x.name}: ${t(r ? (r.passed ? 'st.passed' : 'st.failed') : 'st.notRun')}`}>
              <a class={state} href={run ? `${href}?run=${run.id}` : href} aria-label={x.name} />
            </Tip>
          )
        })}
      </div>
      {running ? (
        <span class="cb-r">
          <Motes />
          {t('evals.running')}
        </span>
      ) : cases.length ? (
        <Btn sm busy={starting ? t('evals.starting') : false} disabled={app.role === 'viewer'} onClick={() => void start()}>
          <Icon name="run" />
          {t('st.run')}
        </Btn>
      ) : (
        <Btn sm href={href}>
          {t('evals.newCase')}
        </Btn>
      )}
    </div>
  )
}
