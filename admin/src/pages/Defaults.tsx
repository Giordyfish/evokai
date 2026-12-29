/**
 * What an application gives its agents, setting by setting, and what the application itself takes from the system. A
 * setting that has a page of its own shows its value here and is changed there.
 */
import { forApp } from '../api'
import { modelChoices } from '../grants'
import { PAGE_OF } from '../settings'
import { appSettings } from '../settingsApi'
import { t } from '../i18n'
import { tabLabel } from '../nav'
import { appHref, setTitle, useConsole, useLoad } from '../state'
import type { ConsoleApplication } from '@client/core/types'
import { Hero, Tabs } from '../ui'
import { Loads } from './common'
import { Choices } from './SettingControl'
import { Board } from './SettingsBoard'
import { systemUp } from './SettingRow'

export function Defaults({ app, q }: { app: ConsoleApplication; q: URLSearchParams }) {
  const own = q.get('s') === 'own'
  setTitle(t('tab.defaults'), app.name)
  const c = useConsole()
  const load = useLoad(() => appSettings(app.id).get(), [app.id])
  const grants = useLoad(() => forApp(app.id).admin.grants.get(), [app.id])
  const href = appHref(app.slug, 'defaults')
  return (
    <>
      <Hero title={t('tab.defaults')} sub={t('def.sub', { app: app.name })} />
      <Tabs
        label={t('tab.defaults')}
        current={own ? 'own' : 'agents'}
        items={[
          { key: 'agents', label: t('def.agents'), href },
          { key: 'own', label: t('def.own'), href: `${href}?s=own` },
        ]}
      />
      <Loads load={load} what={t('tab.defaults')}>
        {(view) => (
          <Choices.Provider value={grants.data ? modelChoices(grants.data) : { models: [] }}>
          <Board
            key={`${own}${q.get('find') ?? ''}`}
            level="application"
            api={appSettings(app.id)}
            view={view}
            onView={load.set}
            scope={own ? 'application' : 'agent'}
            up={{ system: systemUp(c.me, own ? 'apps' : 'agents') }}
            readOnly={app.role !== 'owner'}
            label={t(own ? 'def.own' : 'def.agents')}
            find={q.get('find') ?? undefined}
            elsewhere={(id) => (PAGE_OF[id] ? { href: appHref(app.slug, PAGE_OF[id]), label: tabLabel(PAGE_OF[id]) } : undefined)}
            intro={
              <p class="hint">
                {own ? (
                  t('def.ownIntro')
                ) : (
                  <>
                    {t('def.security')} <a href={appHref(app.slug, 'security')}>{tabLabel('security')}</a>
                  </>
                )}
              </p>
            }
            onSaved={() => void c.reloadApps()}
          />
          </Choices.Provider>
        )}
      </Loads>
    </>
  )
}
