/** The agents of an application: a conversation keeps the version it started with. */
import type { ConsoleApplication } from '@client/core/types'
import { forApp } from '../api'
import { modelName } from '../format'
import { Empty } from '../magic'
import { Orb } from '../orb'
import { appHref, setTitle, useLoad } from '../state'
import { Btn, Hero, Panel } from '../ui'
import { Loads } from './common'
import { NameMenu, useNaming } from './Naming'
import { t, type TextKey } from '../i18n'
import { pl } from '../format'

export function Agents({ app }: { app: ConsoleApplication }) {
  setTitle(t('tab.agents'), app.name)
  const api = forApp(app.id)
  const load = useLoad(async () => {
    const [agents, usage] = await Promise.all([api.admin.agents.list(), api.usage({ groupBy: 'agent' })])
    return { agents, calls: new Map(usage.rows.map((r) => [r.agent ?? '', r.calls])) }
  }, [app.id])
  const naming = useNaming()
  const name = (g: { id?: string; name: string; description?: string; createdBy?: string | null }, all: string[], focus: 'name' | 'description') =>
    naming.open({
      target: { kind: 'agent', name: g.name, description: g.description ?? '', fromConfig: g.createdBy === 'config' },
      taken: all,
      focus,
      save: (patch) => api.admin.agents.patch(g.id ?? g.name, patch),
      onDone: () => void load.reload(),
    })
  const add = (
    <Btn kind="pri" href={appHref(app.slug, 'agents', 'new')} tour="agents-new">
      {t('agents.new')}
    </Btn>
  )
  return (
    <>
      <Hero title={t('tab.agents')} sub={t('agents.sub')} actions={add} />
      <Loads load={load} what={t('what.agents')}>
        {({ agents, calls }) =>
          !agents.length ? (
            <Panel tour="agents-list">
              <Empty action={add}>
                <b>{t('ov.noAgents')}</b>
                <br />
                {t('agents.emptyText', { app: app.name })}
              </Empty>
            </Panel>
          ) : (
            <div class="cards" data-tour="agents-list">
              {agents.map((g) => {
                const names = agents.map((x) => x.name)
                const channels = [...(g.channels ?? ['browser']), ...(g.a2a ? ['a2a'] : [])]
                return (
                  <article key={g.name} class="acard">
                    <div class="ac-h">
                      <Orb name={g.name} size={46} />
                      <div>
                        <a href={appHref(app.slug, 'agents', g.name)}>{g.title || g.name}</a>
                        <small>{g.name}</small>
                      </div>
                      <span class="menu-cell">
                        <NameMenu name={g.name} onRename={() => name(g, names, 'name')} onDescribe={() => name(g, names, 'description')} />
                      </span>
                    </div>
                    <p>{g.description || t('agents.noDescription')}</p>
                    <dl>
                      <div>
                        <dt>{t('agents.chain')}</dt>
                        <dd>{[g.model, ...(g.fallbacks ?? [])].map(modelName).join(t('common.then'))}</dd>
                      </div>
                      <div>
                        <dt>MCP</dt>
                        <dd>{(g.mcp_servers ?? []).join(', ') || t('common.none')}</dd>
                      </div>
                      <div>
                        <dt>Skills</dt>
                        <dd>{g.skills == null ? t('agents.allSkills') : g.skills.join(', ') || t('common.none')}</dd>
                      </div>
                      <div>
                        <dt>{t('agents.channels')}</dt>
                        <dd>{channels.map((x) => t(`ch.${x}` as TextKey)).join(', ')}</dd>
                      </div>
                      <div>
                        <dt>{t('agents.thisMonth')}</dt>
                        <dd>{pl(calls.get(g.name) ?? 0, 'n.call')}</dd>
                      </div>
                    </dl>
                  </article>
                )
              })}
            </div>
          )
        }
      </Loads>
      {naming.dialog}
    </>
  )
}
