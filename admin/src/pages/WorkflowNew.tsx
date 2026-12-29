/**
 * A new workflow: empty, or from an example. An example asks only what it cannot know (which server for each connector
 * it needs, a model when the application has none), then its agents and its workflow are created turned off.
 */
import type { ComponentChildren } from 'preact'
import { useState } from 'preact/hooks'

import type { ConsoleApplication, WorkflowExample } from '@client/core/types'
import { describe, forApp, root } from '../api'
import { modelChoices } from '../grants'
import { toast } from '../magic'
import { Back, Mark, Pane, TopInfo } from '../panes'
import { Pick } from '../pop'
import { appHref, go, useConsole, useLoad } from '../state'
import { Btn, Field, Modal } from '../ui'
import { workflowHref } from '../workflows'
import { Loads } from './common'
import { Choices, ModelSelect } from './SettingControl'
import { TRIGGER_ICON } from './WorkflowTriggers'
import { locale, t, type TextKey } from '../i18n'

const language = (): 'en' | 'it' => (locale().startsWith('it') ? 'it' : 'en')

export function NewWorkflow({ app, views, back, onCreated }: { app: ConsoleApplication; views: ComponentChildren; back: () => void; onCreated: () => void }) {
  const api = forApp(app.id)
  const load = useLoad(() => api.admin.workflows.examples(), [app.id])
  const [chosen, setChosen] = useState<WorkflowExample | null>(null)
  const can = app.role !== 'viewer'
  const lang = language()
  return (
    <Pane kind="main" label={t('wf.new')} cls="wf-main">
      <TopInfo>{views}</TopInfo>
      {chosen && load.data ? <Create app={app} example={chosen} model={load.data.model} onClose={() => setChosen(null)} onCreated={onCreated} /> : null}
      <div class="wf-top">
        <Back onClick={back} label={t('td.back')} />
        <h2>{t('wf.new')}</h2>
        <p>{t('wf.newSub')}</p>
      </div>
      <div class="sheet wf-opts">
        <a class="card pad exam" href={appHref(app.slug, 'workflows', 'new:empty')}>
          <Mark icon="add" size={36} />
          <span>
            <b>{t('wf.ex.empty')}</b>
            <small>{t('wf.ex.emptyText')}</small>
          </span>
        </a>
        <h3 class="exam-h">{t('wf.ex.title')}</h3>
        <Loads load={load} what={t('wf.ex.what')} panel={false}>
          {(d) => (
            <ul class="exams" role="list">
              {d.items.map((x) => (
                <li key={x.id}>
                  <button type="button" class="card pad exam" disabled={!can} onClick={() => setChosen(x)}>
                    <Mark icon={TRIGGER_ICON[x.triggers[0] ?? ''] ?? 'workflows'} tone="vi" size={36} />
                    <span>
                      <b>{x.title[lang]}</b>
                      <small>{x.description[lang]}</small>
                      <small class="exam-m">{x.triggers.map((k) => t(`wf.t.${k}` as TextKey)).join(', ')}</small>
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Loads>
      </div>
    </Pane>
  )
}

/** What an example needs to be created: a server for each connector, a model when the application sets none. */
function Create({ app, example, model, onClose, onCreated }: { app: ConsoleApplication; example: WorkflowExample; model: string | null; onClose: () => void; onCreated: () => void }) {
  const c = useConsole()
  const api = forApp(app.id)
  const lang = language()
  const [servers, setServers] = useState<Record<string, string>>(() =>
    Object.fromEntries(example.needs.map((n) => [n.id, (n.servers.find((s) => !s.missing.length) ?? n.servers[0])?.name ?? ''])),
  )
  const [picked, setPicked] = useState('')
  const [busy, setBusy] = useState(false)
  const models = useLoad(async () => {
    if (model) return []
    const [grants, all] = await Promise.all([api.admin.grants.get().catch(() => null), root.models().catch(() => null)])
    const ready = all?.items.filter((m) => m.ready !== false).map((m) => m.id) ?? []
    return [...new Set([...(grants ? modelChoices(grants).models : []), ...ready])]
  }, [app.id, model])
  const without = example.needs.filter((n) => !n.servers.length)
  const create = async () => {
    setBusy(true)
    try {
      const r = await api.admin.workflows.createFromExample(example.id, { language: lang, servers, ...(picked ? { model: picked } : {}) })
      toast(t('wf.ex.created'), t('wf.ex.createdText'))
      await c.reloadApps()
      onCreated()
      go(workflowHref(app.slug, r.name))
    } catch (err) {
      toast(t('wf.ex.notCreated'), describe(err), null)
      setBusy(false)
    }
  }
  return (
    <Modal label={example.title[lang]} onClose={onClose} cls="dlg">
      <h2>{example.title[lang]}</h2>
      <p class="hint">{t('wf.ex.makes', { agents: example.agents.map((a) => a.title[lang]).join(', ') })}</p>
      {example.needs.map((n) => {
        const missing = n.servers.find((s) => s.name === servers[n.id])?.missing ?? []
        return n.servers.length ? (
          <Field key={n.id} label={n.title[lang]} hint={missing.length ? <span class="warn">{t('wf.ex.missing', { tools: missing.join(', ') })}</span> : undefined}>
            <Pick label={n.title[lang]} value={servers[n.id] ?? ''} options={n.servers.map((s) => ({ value: s.name, label: s.name }))} onChange={(v) => setServers({ ...servers, [n.id]: v })} />
          </Field>
        ) : (
          <Field key={n.id} label={n.title[lang]}>
            <p class="hint">
              {t('wf.ex.noServer', { kinds: n.connectors.join(', ') })}{' '}
              <a class="lnk" href={appHref(app.slug, 'mcp')}>
                {t('wf.t.connect')}
              </a>
            </p>
          </Field>
        )
      })}
      {model ? null : (
        <Field label={t('wf.ex.model')} hint={t('wf.ex.modelHint')}>
          <Choices.Provider value={{ models: models.data ?? [], other: true }}>
            <ModelSelect value={picked} models={models.data ?? []} label={t('wf.ex.model')} empty={t('ag.choosePrimary')} onPick={setPicked} />
          </Choices.Provider>
        </Field>
      )}
      <div class="acts">
        <Btn kind="ghost" onClick={onClose}>
          {t('common.cancel')}
        </Btn>
        <Btn kind="pri" disabled={without.length > 0 || !(model || picked)} busy={busy ? t('wf.ex.creating') : false} onClick={() => void create()}>
          {t('wf.ex.create')}
        </Btn>
      </div>
    </Modal>
  )
}
