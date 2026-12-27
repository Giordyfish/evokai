/** The application itself: its name and description, what it may use, the addresses other tools connect to, its export. */
import { useState } from 'preact/hooks'

import type { AgentDef, ConsoleApplication } from '@client/core/types'
import { describe, forApp } from '../api'
import { apiBase } from '../api-base'
import { copy, download, pl } from '../format'
import { toast } from '../magic'
import { appHref, setTitle, useConsole, useLoad } from '../state'
import { AppAvatar, Btn, Hero, KV, Panel } from '../ui'
import { t } from '../i18n'
import { Loads } from './common'
import { RenameButton, useNaming } from './Naming'
import { Summary } from './summary'

/** The service's public URL with its base path, as this console reaches it. */
function serviceUrl(): string {
  return `${location.origin}${apiBase(location.pathname)}`
}

function Endpoint({ name, url, help }: { name: string; url: string; help: string }) {
  return (
    <li>
      <div style="display:flex;align-items:center;gap:8px;justify-content:space-between">
        <b>{name}</b>
        <Btn sm kind="ghost" onClick={async () => toast((await copy(url)) ? t('ov.std.copied') : t('common.copyByHand'), url, null)}>
          {t('ov.std.copy')}
        </Btn>
      </div>
      <code class="s" style="word-break:break-all">{url}</code>
      <small>{help}</small>
    </li>
  )
}

/** The open standards this application's agents speak: AG-UI, the OpenAI-compatible API and A2A agent cards. */
function Standards({ app, agents }: { app: ConsoleApplication; agents: AgentDef[] }) {
  const base = serviceUrl()
  const a2aOn = app.grants.a2a === true
  const published = agents.filter((g) => g.a2a)
  return (
    <Panel title={t('ov.std.title')}>
      <p class="hint">{t('ov.std.sub')}</p>
      <ul class="vlist">
        <Endpoint name={t('ov.std.agui')} url={`${base}/v1/session/agui`} help={t('ov.std.aguiHelp')} />
        <Endpoint name={t('ov.std.openai')} url={`${base}/v1/openai`} help={t('ov.std.openaiHelp')} />
        {a2aOn
          ? published.map((g) => (
              <Endpoint
                key={g.name}
                name={t('ov.std.a2aCard', { agent: g.name })}
                url={`${base}/v1/a2a/${encodeURIComponent(app.id)}/${encodeURIComponent(g.name)}/.well-known/agent-card.json`}
                help={t('ov.std.a2aHelp')}
              />
            ))
          : null}
      </ul>
      {!a2aOn ? (
        <p class="hint">
          {t('ov.std.a2aOff')} <a href={appHref(app.slug, 'perms')}>{t('ov.editPerms')}</a>
        </p>
      ) : !published.length ? (
        <p class="hint">{t('ov.std.a2aNone')}</p>
      ) : null}
    </Panel>
  )
}

export function General({ app }: { app: ConsoleApplication }) {
  setTitle(t('tab.general'), app.name)
  const api = forApp(app.id)
  const load = useLoad(() => api.admin.agents.list(), [app.id])
  const c = useConsole()
  const naming = useNaming()
  const rename = () =>
    naming.open({
      target: { kind: 'application', name: app.name, description: app.description ?? '' },
      taken: c.allApps.filter((a) => a.id !== app.id).map((a) => a.name),
      save: (patch) => api.admin.application.patch(patch),
      onDone: () => void c.reloadApps(),
    })
  const [exporting, setExporting] = useState(false)
  const exportYaml = async () => {
    setExporting(true)
    try {
      const r = await api.admin.export()
      const copied = await copy(r.yaml)
      download(r.filename, r.yaml, 'application/yaml')
      toast(t(copied ? 'ov.yamlCopied' : 'ov.yamlDownloaded'), r.filename)
    } catch (e) {
      toast(t('ov.exportFailed'), describe(e), null)
    } finally {
      setExporting(false)
    }
  }
  return (
    <>
      {naming.dialog}
      <Hero
        title={app.name}
        sub={t('gen.sub')}
        avatar={<AppAvatar slug={app.slug} name={app.name} big />}
        actions={
          <>
            <RenameButton onClick={rename} />
            <Btn busy={exporting ? t('ov.exporting') : false} onClick={() => void exportYaml()}>
              {t('ov.export')}
            </Btn>
          </>
        }
      />
      <div class="grid">
        <Panel title={t('gen.facts')}>
          <KV
            rows={[
              [t('gen.description'), app.description || t('gen.noDescription')],
              [t('gen.id'), <code key="id">{app.slug}</code>],
              [t('gen.locale'), `${app.locale}, ${app.timezone}`],
              [t('gen.storage'), t(app.storageMode === 'evokai' ? 'ov.inEvokai' : 'ov.byApp')],
              [t('gen.ttl'), app.conversationTtlDays ? pl(app.conversationTtlDays, 'n.day') : t('ov.kept')],
            ]}
          />
        </Panel>
        <Panel title={t('ov.canUse')} actions={<Btn sm href={appHref(app.slug, 'perms')}>{t('ov.editPerms')}</Btn>}>
          <Summary s={app.grants} overrides={app.counts.overrides} />
        </Panel>
        <Loads load={load} what={t('what.agents')} panel={false}>
          {(agents) => <Standards app={app} agents={agents} />}
        </Loads>
      </div>
    </>
  )
}
