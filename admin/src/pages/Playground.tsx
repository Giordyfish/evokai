/**
 * The playground: talk to an agent as a test subject and inspect every event of the turn. It mints a real session
 * token with the console login and runs real turns (they are priced and recorded under the test subject). The console
 * assistant can drive it (`assistant/drive.ts`): it opens it on an agent, types its message here and reads the answer.
 */
import { useEffect, useRef, useState } from 'preact/hooks'

import type { AgentDef, ConsoleApplication, Environment, ModuleChoice, PromptVersion } from '@client/core/types'
import { forApp } from '../api'
import { modelName } from '../format'
import { Empty, toast } from '../magic'
import { Orb } from '../orb'
import { Pane, Panes, Part, TopActions, TopInfo } from '../panes'
import { Pick } from '../pop'
import { appHref, setTitle, useConsole, useLoad } from '../state'
import { Composer, Events, Thread, useTalk } from '../talk'
import { Btn, Field, Icon, Seg, Switch, Tag } from '../ui'
import { ParamsForm } from './ModuleParams'
import { registerPlayground } from '../assistant/drive'
import { SaveCase } from './shared'
import { t } from '../i18n'

const LOCALES = ['', 'en', 'it', 'es', 'fr', 'de', 'ro', 'sv'] as const
const localeName = (l: (typeof LOCALES)[number]) =>
  t(({ '': 'pg.localeApp', en: 'pg.localeEn', it: 'pg.localeIt', es: 'pg.localeEs', fr: 'pg.localeFr', de: 'pg.localeDe', ro: 'pg.localeRo', sv: 'pg.localeSv' } as const)[l])

/** How long the assistant waits for an agent's answer before it reads what came so far (its tool waits up to 120 s). */
const DRIVE_MS = 100_000

const pause = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms))

export function Playground({ q }: { q: URLSearchParams }) {
  setTitle(t('page.playground'))
  const c = useConsole()
  const [appSlug, setAppSlug] = useState(q.get('app') ?? c.apps[0]?.slug ?? '')
  // The address can change while the page is open (the assistant opens another application here).
  const wanted = q.get('app')
  useEffect(() => {
    if (wanted) setAppSlug(wanted)
  }, [wanted])
  const app = c.apps.find((a) => a.slug === appSlug) ?? c.apps[0]
  if (!app)
    return (
      <Panes cls="solo">
        <Pane kind="main" label={t('page.playground')}>
          <Empty>
            <b>{t('apps.empty')}</b>
          </Empty>
        </Pane>
      </Panes>
    )
  return <Pg key={app.id} app={app} agentName={q.get('agent')} say={q.get('say')} env={q.get('env') === 'test' ? 'test' : 'production'} onApp={setAppSlug} />
}

function Pg({ app, agentName, say, env, onApp }: { app: ConsoleApplication; agentName: string | null; say: string | null; env: Environment; onApp: (s: string) => void }) {
  const c = useConsole()
  const api = forApp(app.id)
  const agents = useLoad(() => api.admin.agents.list(), [app.id])
  const prompts = useLoad(() => api.admin.prompts.list().catch(() => [] as PromptVersion[]), [app.id])
  const browserAgents = (agents.data ?? []).filter((a: AgentDef) => (a.channels ?? ['browser']).includes('browser'))
  const [agent, setAgent] = useState(agentName ?? '')
  useEffect(() => {
    if (agentName) setAgent(agentName)
  }, [agentName])
  const current = browserAgents.find((a) => a.name === agent) ?? browserAgents[0]
  const [subject, setSubject] = useState('playground:console')
  const [tags, setTags] = useState('playground')
  const [mode, setMode] = useState<'text' | 'voice'>('text')
  const [environment, setEnvironment] = useState(env)
  useEffect(() => setEnvironment(env), [env])
  const [text, setText] = useState(say ?? '')
  useEffect(() => {
    if (say) setText(say)
  }, [say])
  /** The test session's prompt modules and locale; a change applies from the next message (a new token). */
  const [choices, setChoices] = useState<Record<string, ModuleChoice>>({})
  const [locale, setLocale] = useState<(typeof LOCALES)[number]>('')
  /** The assistant is typing here (its `playground` tool). */
  const [driven, setDriven] = useState(false)
  const talk = useTalk({ app, agent: current, subject, tags, mode, choices, locale, environment, onEnd: () => void c.reloadApps() })
  useEffect(() => setChoices({}), [current?.name])
  const places = useLoad(() => (current ? api.admin.environments.get(current.name).catch(() => null) : Promise.resolve(null)), [app.id, current?.name])
  const inTest = places.data?.test?.version
  const sessionModules = (current?.modules ?? []).filter((m) => m.session)
  const promptOf = (name: string, version?: number | null): PromptVersion | undefined => {
    const all = (prompts.data ?? []).filter((x) => x.name === name)
    return version ? all.find((x) => x.version === version) : all.reduce<PromptVersion | undefined>((m, x) => (!m || x.version > m.version ? x : m), undefined)
  }

  // The assistant drives the playground while it shows this agent: it types its message in the composer, sends it,
  // and gets the agent's answer back (or what came so far, when its time runs out: the turn goes on here).
  const latest = useRef(talk)
  latest.current = talk
  const offered = browserAgents.map((a) => a.name).join(',')
  useEffect(() => {
    if (!current) return
    return registerPlayground({
      application: app.slug,
      agent: current.name,
      agents: offered ? offered.split(',') : [],
      send: async (message, fresh) => {
        if (latest.current.busy) throw new Error('The playground is still answering the last message: wait for it, then send again.')
        if (fresh) {
          latest.current.reset()
          await pause(80)
        }
        setDriven(true)
        const steps = Math.min(message.length, 40)
        for (let i = 1; i <= steps; i++) {
          setText(message.slice(0, Math.ceil((message.length * i) / steps)))
          await pause(18)
        }
        await pause(150)
        setText('')
        const done = latest.current.say(message)
        const late = pause(DRIVE_MS).then(() => (latest.current.live.current ? { ...latest.current.live.current, stillAnswering: true } : null))
        const out = await Promise.race([done, late])
        if (!out) throw new Error('The playground could not send the message.')
        return out
      },
    })
  }, [app.slug, current?.name, offered])

  const title = current ? current.title || current.name : ''
  return (
    <Panes open>
      <TopInfo>
        <div class="fbar" data-tour="pg-pick">
          <Pick label={t('pg.application')} value={app.slug} options={c.apps.map((a) => ({ value: a.slug, label: a.name }))} onChange={onApp} />
          <Pick
            label={t('pg.agent')}
            value={current?.name ?? ''}
            options={browserAgents.map((a) => ({ value: a.name, label: a.title || a.name, note: modelName(a.model), lead: <Orb name={a.name} size={20} /> }))}
            onChange={setAgent}
          />
        </div>
        {driven ? <Tag tone="vi">{t('pg.byAssistant')}</Tag> : null}
      </TopInfo>
      <TopActions>
        <Btn
          sm
          onClick={() => {
            talk.reset()
            toast(t('pg.newConvo'), current ? t('pg.with', { name: title }) : t('common.justNow'), null)
          }}
        >
          <Icon name="redo" />
          {t('pg.newConvo')}
        </Btn>
      </TopActions>
      <Pane
        kind="main"
        label={t('page.playground')}
        cls="talkpane"
        foot={
          <div class="saybox">
            <Composer tour="pg-composer" text={text} setText={setText} talk={talk} placeholder={current ? t('pg.askTo', { name: title }) : t('pg.ask')} disabled={!current} />
            <p class="hint">
              {t('pg.real')}
              {talk.usage ? ` ${talk.usage}` : ''}
            </p>
          </div>
        }
      >
        {agents.loading && !agents.data ? null : !current ? (
          <Empty>
            <b>{t('pg.noBrowserAgent')}</b>
            <br />
            {t('pg.serverOnly')}
          </Empty>
        ) : !talk.items.length ? (
          <div class="hello">
            <Orb name={current.name} size={84} />
            <h2>{title}</h2>
            <p>{current.description || t('pg.sub')}</p>
          </div>
        ) : (
          <div class="sheet">
            <Thread
              talk={talk}
              name={current.name}
              after={(turn) => <SaveCase app={app} agent={current.name} turn={turn} />}
            />
          </div>
        )}
      </Pane>
      <Pane kind="side" label={t('pg.events')} cls="wide" tour="pg-events">
        <Events events={talk.events} />
        <Part title={t('pg.session')}>
          <dl class="facts">
            <div>
              <dt>{t('pg.agentVersion')}</dt>
              <dd>
                {current ? (
                  <a class="lnk" href={appHref(app.slug, 'agents', current.name)}>
                    <code>{(environment === 'test' && inTest ? inTest : current.version).slice(0, 7)}</code>
                  </a>
                ) : (
                  t('common.none')
                )}
              </dd>
            </div>
          </dl>
          <div class="setform">
            {inTest || environment === 'test' ? (
              <Field label={t('env.title')} hint={environment === 'test' && !inTest ? t('env.testEmpty') : undefined}>
                <Seg options={['production', 'test'] as const} labels={{ production: t('env.production'), test: t('env.test') }} value={environment} onChange={setEnvironment} />
              </Field>
            ) : null}
            <Field label={t('pg.answers')} hint={mode === 'voice' ? t('pg.voiceNote').trim() : undefined}>
              <Seg options={['text', 'voice'] as const} labels={{ text: t('pg.text'), voice: t('pg.voice') }} value={mode} onChange={setMode} />
            </Field>
            <Field label={t('pg.locale')}>
              <Pick label={t('pg.locale')} value={locale} options={LOCALES.map((l) => ({ value: l, label: localeName(l) }))} onChange={setLocale} />
            </Field>
            <Field label={t('pg.subject')} id="pg-subject">
              <input id="pg-subject" class="in mono" value={subject} onChange={(e) => setSubject(e.currentTarget.value)} />
            </Field>
            <Field label={t('pg.tags')} id="pg-tags">
              <input id="pg-tags" class="in mono" value={tags} onInput={(e) => setTags(e.currentTarget.value)} />
            </Field>
          </div>
        </Part>
        {sessionModules.length ? (
          <Part title={t('pg.modules')}>
            <p class="hint">{t('pg.modulesHint')}</p>
          {sessionModules.map((m) => {
            const choice = choices[m.name] ?? {}
            const on = choice.on ?? m.on !== false
            const prompt = promptOf(m.name, m.version)
            const update = (patch: ModuleChoice) => setChoices({ ...choices, [m.name]: { ...choice, ...patch } })
            return (
              <div key={m.name} class="opt" style="display:block">
                <div class="flags">
                  <Switch label={m.name} on={on} onChange={(v) => update({ on: v })} />
                  {prompt?.description ? <small class="hint">{prompt.description}</small> : null}
                </div>
                {on && prompt?.parameters ? (
                  <ParamsForm
                    schema={prompt.parameters}
                    values={(choice.params ?? m.params ?? {}) as Record<string, unknown>}
                    onChange={(v) => update({ params: v })}
                    idPrefix={`pg-${m.name}`}
                  />
                ) : null}
              </div>
            )
          })}
          </Part>
        ) : null}
      </Pane>
    </Panes>
  )
}
