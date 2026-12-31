/**
 * The agent studio: the instructions as a document (its other settings are behind the tabs above it), the agent to
 * talk to beside them, the choices made most often at the right and the test cases along the bottom. Choices come from what the application is granted; what is not granted is shown greyed with a link to
 * Permissions, and the server refuses a definition that references it.
 */
import type { ComponentChildren } from 'preact'
import { useEffect, useRef, useState } from 'preact/hooks'
import { DiscardBtn, useUnsaved } from '../unsaved'

import type { AgentDef, AgentItem, AgentVersion, Application, ConsoleApplication, Environment, GrantView, KnowledgeBase, McpServerInfo, ModuleRef, PromptVersion, SecurityPolicy, SecurityView, SkillInfo } from '@client/core/types'
import { adminJson, describe, forApp } from '../api'
import { type Fit, fitBadge, fitReasons } from '../fit'
import { ago, day, modelName } from '../format'
import { capabilityItems, channelGranted, builtinGranted, clientGranted, codeGranted, grantedModels, modelChoices, attachmentsGranted, openaiConfirmGranted, knowledgeGranted, isSafety, modelLevel, normalizeModel, serverGranted, skillGranted, toolGranted } from '../grants'
import { done, sparkle, toast } from '../magic'
import { Orb } from '../orb'
import { Pane, Panes, Part, TopActions, TopInfo } from '../panes'
import { Menu, type MenuItem, Pick, Tip } from '../pop'
import { appHref, go, parseRoute, setTitle, useConsole, useLoad } from '../state'
import { rulesOf, toRow, type RuleRow } from '../askRules'
import { blankTool, type ClientTool, type ClientToolRow, fromRow, MAX_TOOLS, toolProblems, toRow as toolRow } from '../clientTools'
import { Btn, DevNote, Field, Icon, Panel, ReadOnly, Seg, StatusTag, Switch, Tag } from '../ui'
import { AgentSecurity, SecuritySummary } from './AgentSecurity'
import { type AgentCtx, AgentGroup, anyChanged, choose, DifferenceTags, Differences, effective, FollowSection } from './AgentSettings'
import { CapabilityRows, capabilityBlocked } from './CapabilityRows'
import { Loads } from './common'
import { Environments, TestTag, versionLabel } from './Environments'
import { Choices } from './SettingControl'
import { systemUp } from './SettingRow'
import { useNaming } from './Naming'
import { CasesBar, Instructions, Try } from './studio'
import { MAX_DESCRIPTION, descriptionProblem } from '../naming'
import { RulesEditor } from './AskRules'
import { ParamsForm } from './ModuleParams'
import { inheritedOf, parseSettings, policyText, sameJson, securityReturn, summarise } from '../agentSecurity'
import { hasLegacyLabels, isLegacy, withSyntax } from '../templates'
import { rich, t, type TextKey } from '../i18n'
import { ALL } from '../agentSettings'
import { groupHelp, groupName, type Item, type SettingsView } from '../settings'
import { appSettings } from '../settingsApi'

const BUILTIN_KINDS = ['web_search', 'web_fetch', 'code_execution', 'image_generation', 'file_search', 'mcp_server', 'memory']
const STORING_KINDS = ['file_search', 'memory']

type Sec = 'own' | 'sec' | 'ins' | 'ch' | 'mod' | 'model' | 'tools' | 'skills' | 'kb' | 'voice' | 'out' | 'ver'
const SECTION_FIELDS: Record<Sec, Array<keyof AgentDef>> = {
  ins: ['name', 'title', 'instructions'],
  ch: ['channels', 'a2a'],
  mod: ['modules'],
  model: ['models'],
  tools: ['mcp_servers', 'client_tools', 'ask_rules'],
  skills: ['skills', 'preload_skills'],
  kb: ['knowledge', 'subagents', 'builtin_tools', 'openai_confirm'],
  own: [],
  sec: ['security'],
  voice: ['voice'],
  out: ['output_schema'],
  ver: [],
}
/** The inherited settings of each section. */
const startsWith =
  (...of: string[]) =>
  (i: Item): boolean =>
    of.some((x) => i.id.startsWith(x))
const inGroup = (g: string) => (i: Item) => i.group === g
const isCode = startsWith('code.')
const isAttachment = startsWith('attachments.')
const capability = (safety: boolean) => (i: Item) => i.group === 'capabilities' && isSafety(i.id.slice('capabilities.'.length)) === safety
const SECTION_SETTINGS: Partial<Record<Sec, (i: Item) => boolean>> = {
  model: inGroup('model'),
  tools: (i) => i.group === 'answers' || isAttachment(i),
  kb: (i) => i.group === 'knowledge' || isCode(i) || capability(false)(i),
  sec: capability(true),
  voice: inGroup('voice'),
}

const blank = (): AgentDef => ({
  name: '',
  title: '',
  instructions: '',
  model: '',
  fallbacks: [],
  models: [],
  mcp_servers: [],
  skills: null,
  channels: ['browser'],
  // A new agent follows its application in everything, until someone decides otherwise.
  inherit: [ALL],
})

const same = sameJson

/** What changed between two definitions, in words. */
function changes(prev: AgentDef | undefined, next: AgentDef): string {
  if (!prev) return t('ag.firstVersion')
  const keys = Object.keys({ ...prev, ...next }) as Array<keyof AgentDef>
  const changed = keys.filter((k) => !same(prev[k], next[k])).map((k) => String(k).replace(/_/g, ' '))
  return changed.length ? t('ag.changed', { fields: changed.join(', ') }) : t('ag.same')
}

interface Data {
  versions: AgentVersion[]
  grants: GrantView
  servers: McpServerInfo[]
  skills: SkillInfo[]
  bases: KnowledgeBase[]
  keys: Map<string, string>
  prompts: PromptVersion[]
  /** The application, for what an agent inherits (its output cap). */
  application: Application
  /** The application's security policy and what it gives its agents. */
  security: SecurityView
  /** What the agent can take from its application, and what it gets. */
  settings: SettingsView
  /** The agent as listed: its stable id, description and who saved its active version (none when new). */
  item: AgentItem | undefined
  /** The names of the application's agents (a rename must pick a free one). */
  names: string[]
}

export function AgentEditor({ app, name }: { app: ConsoleApplication; name: string }) {
  const isNew = name === 'new'
  setTitle(isNew ? t('ag.new') : name, t('tab.agents'), app.name)
  const api = forApp(app.id)
  const load = useLoad<Data>(async () => {
    const [versions, grants, servers, skills, keys, bases, prompts, application, agents, security, settings] = await Promise.all([
      isNew ? Promise.resolve([] as AgentVersion[]) : api.admin.agents.versions(name),
      api.admin.grants.get(),
      api.admin.mcpServers.list(),
      api.admin.skills.list(),
      api.admin.keys.list(),
      api.admin.knowledge.list().then((l) => l.items),
      api.admin.prompts.list(),
      api.admin.application.get(),
      api.admin.agents.list(),
      api.admin.security.get(),
      appSettings(app.id).get(),
    ])
    const item = isNew ? undefined : agents.find((a) => a.name === name || a.id === name)
    const names = agents.map((a) => a.name)
    return { versions, grants, servers, skills, bases, prompts, application, security, settings, item, names, keys: new Map(keys.map((k) => [k.id, k.prefix])) }
  }, [app.id, name])
  /** The version being edited: what people get, or the one in test. */
  const [side, setSide] = useState<Environment>('production')
  /** The section that is open, kept when what is in use changes. */
  const place = useRef<Sec | null>(null)
  return (
    <Loads load={load} what={isNew ? t('what.newAgent') : name}>
      {(d) => {
        const at = d.versions.some((v) => v.test && !v.active) ? side : 'production'
        return <Editor key={[name, at, d.versions[0]?.version, d.versions.find((v) => v.active)?.version].join()} app={app} data={d} isNew={isNew} side={at} setSide={setSide} place={place} reload={load.reload} />
      }}
    </Loads>
  )
}

interface Suitability {
  complexity: { tier: 'low' | 'medium' | 'high'; factors: Record<string, number> }
  estimate: Fit
}

/** The primary model's suitability for this agent (as saved): an estimate, or the measurement, with its reasons. */
function ModelFit({ app, agent, model, brief }: { app: ConsoleApplication; agent: string; model: string; brief?: boolean }) {
  const [fit, setFit] = useState<Suitability | null>(null)
  useEffect(() => {
    let live = true
    setFit(null)
    const path = `/v1/admin/agents/${encodeURIComponent(agent)}/suitability?model=${encodeURIComponent(model)}`
    adminJson<Suitability>(app.id, 'GET', path)
      .then((r) => live && setFit(r))
      .catch(() => undefined)
    return () => {
      live = false
    }
  }, [app.id, agent, model])
  if (!fit) return null
  const b = fitBadge(fit.estimate)
  const tier = { low: t('fit.tier.low'), medium: t('fit.tier.medium'), high: t('fit.tier.high') }[fit.complexity.tier]
  if (brief)
    return (
      <Tip side="left" label={fitReasons(fit.estimate).join(', ')}>
        <span class="tag" tabIndex={0}>
          {b.text}
        </span>
      </Tip>
    )
  return (
    <div class="s fit" style="margin-top:4px">
      <Tag tone={b.tone} dot>
        {b.text}
      </Tag>{' '}
      {fitReasons(fit.estimate).join(' · ')}
      {fit.estimate.basis === 'estimate' ? <div class="s">{t('fit.forTier', { tier })}</div> : null}
    </div>
  )
}

function Editor({ app, data, isNew, side, setSide, place, reload }: { app: ConsoleApplication; data: Data; isNew: boolean; side: Environment; setSide: (e: Environment) => void; place: { current: Sec | null }; reload: () => Promise<void> }) {
  const c = useConsole()
  const api = forApp(app.id)
  const live = data.versions.find((v) => v.active) ?? data.versions[0]
  const tested = data.versions.find((v) => v.test && !v.active)
  const from = side === 'test' && tested ? tested : live
  const base: AgentDef = from ? { ...blank(), inherit: [], ...from.definition, name: live!.definition.name } : blank()
  const [draft, setDraft] = useState<AgentDef>(base)
  const savedDescription = data.item?.description ?? ''
  const [description, setDescription] = useState(savedDescription)
  const naming = useNaming()
  const [sec, setSec] = useState<Sec>(() => place.current ?? (parseRoute().q.get('sec') as Sec | null) ?? 'ins')
  place.current = sec
  // A link to a section of the agent that is already open.
  useEffect(() => {
    const open = () => {
      const s = parseRoute().q.get('sec') as Sec | null
      if (s) setSec(s)
    }
    addEventListener('hashchange', open)
    return () => removeEventListener('hashchange', open)
  }, [])
  const [saving, setSaving] = useState(false)
  const [problems, setProblems] = useState<string | null>(null)
  const [schemaText, setSchemaText] = useState(draft.output_schema ? JSON.stringify(draft.output_schema, null, 2) : '')
  const [securityText, setSecurityText] = useState(() => policyText(draft.security))
  const [askRows, setAskRows] = useState<RuleRow[]>((draft.ask_rules ?? []).map(toRow))
  const [toolRows, setToolRows] = useState<ClientToolRow[]>(((draft.client_tools?.custom ?? []) as ClientTool[]).map(toolRow))
  /** The text editors as they opened, to tell an unsaved change from what is saved. */
  const [opened] = useState(() => ({ schemaText, securityText, askRows: JSON.stringify(askRows), toolRows: JSON.stringify(toolRows) }))
  const toolIssues = toolProblems(toolRows)
  /** The tools rules can name (as last listed), and whether each changes data. */
  const ruleTools = data.servers.flatMap((s) =>
    (s.tools ?? []).map((x) => ({ name: `${s.tool_prefix ?? ''}${x.name}`, mutating: !!x.destructive || x.readOnly === false })),
  )
  const g = data.grants
  const perm = appHref(app.slug, 'perms')
  const locked = (
    <a class="tag" href={perm}>
      {t('ag.notGranted')}
    </a>
  )
  const can = app.role !== 'viewer'
  const set = (patch: Partial<AgentDef>) => setDraft({ ...draft, ...patch })
  /** Whether the application may use what a setting turns on. */
  const allowed = (id: string): boolean => {
    if (id.startsWith('client_tools.')) {
      const tool = id.split('.')[1]!
      return clientGranted(g, tool === 'chart_from_tools' ? 'chart' : tool) || tool === 'end_turn_after_ui'
    }
    if (id.startsWith('attachments.')) return attachmentsGranted(g)
    if (id.startsWith('code.')) return codeGranted(g).granted && codeGranted(g).enabled
    if (id.startsWith('capabilities.')) {
      const name = id.slice('capabilities.'.length)
      return !capabilityBlocked(capabilityItems(g).find((x) => x.name === name), draft.capabilities?.[name]?.enabled === true)
    }
    return true
  }
  const ctx: AgentCtx = {
    items: data.settings.items,
    name: base.name || t('agi.thisAgent'),
    app: app.slug,
    draft,
    saved: base,
    put: (next) => {
      if (draft.security && !next.security) setSecurityText(policyText(null))
      setDraft(next)
    },
    up: { system: systemUp(c.me, 'agents'), application: appHref(app.slug, 'defaults') },
    readOnly: !can,
    held: (id) => data.settings.agents?.find((a) => a.name === base.name)?.items[id]?.held,
    blocked: (id) => (allowed(id) ? null : rich('agi.notGranted', { perms: <a href={perm}>{t('ag.permissions')}</a> })),
  }
  const server = (draft.channels ?? ['browser']).includes('server')
  const browser = (draft.channels ?? ['browser']).includes('browser')
  type ChannelName = NonNullable<typeof draft.channels>[number]
  const MESSAGING: ChannelName[] = ['email', 'teams', 'slack']
  /** Turn one channel on or off, keeping the others (an agent keeps at least one channel: the browser). */
  const toggleChannel = (name: ChannelName, v: boolean) => {
    const now = new Set<ChannelName>(draft.channels ?? ['browser'])
    if (v) now.add(name)
    else now.delete(name)
    const order: ChannelName[] = ['browser', 'server', ...MESSAGING]
    const next = order.filter((x) => now.has(x))
    set({ channels: next.length ? next : ['browser'] })
  }
  const vnum = data.versions.length
  const liveIndex = live ? data.versions.length - data.versions.indexOf(live) : 0
  const dirty = (s: Sec) => {
    const belongs = SECTION_SETTINGS[s]
    return SECTION_FIELDS[s].some((k) => !same(draft[k], base[k])) || (!!belongs && anyChanged(ctx, belongs)) || (s === 'ins' && description.trim() !== savedDescription.trim())
  }
  const secs: Array<[Sec, string]> = (
    ['ins', 'own', 'model', 'tools', 'kb', 'skills', 'mod', 'ch', 'sec', ...(browser ? ['voice'] : []), ...(server ? ['out'] : []), ...(isNew ? [] : ['ver'])] as Sec[]
  ).map((k) => [k, t(`ag.sec.${k}`)])
  const unsaved = secs.filter(([k]) => dirty(k)).length
  const textsChanged =
    schemaText !== opened.schemaText ||
    securityText !== opened.securityText ||
    JSON.stringify(askRows) !== opened.askRows ||
    JSON.stringify(toolRows) !== opened.toolRows
  const discard = () => {
    setDraft(base)
    setSchemaText(opened.schemaText)
    setSecurityText(opened.securityText)
    setAskRows(JSON.parse(opened.askRows) as RuleRow[])
    setToolRows(JSON.parse(opened.toolRows) as ClientToolRow[])
    setProblems(null)
  }

  /** An agent that keeps the older single phrase of a slow tool, and sets no wait phrases. */
  const legacyFiller =
    Object.values(draft.voice?.fillers ?? {}).some((x) => String(x ?? '').trim()) && !draft.voice?.wait_phrases
  const model = String(effective(ctx, 'model') ?? '')
  const chain = [model, ...((effective(ctx, 'fallbacks') as string[] | null) ?? [])].filter(Boolean)
  const granted = grantedModels(g)
  const toolsGranted = (draft.mcp_servers ?? []).reduce((n, s) => {
    const info = data.servers.find((x) => x.name === s)
    return n + (info?.tools ?? []).filter((x) => toolGranted(g, s, x.name) && (!server || browser || !x.mutating)).length
  }, 0)
  const skillCount =
    draft.skills == null ? data.skills.filter((s) => skillGranted(g, s.name)).length : draft.skills.filter((s) => skillGranted(g, s)).length

  const save = async (e?: Event, to: Environment = side): Promise<boolean> => {
    const btn = e?.currentTarget as Element | undefined
    setProblems(null)
    let body: AgentDef = draft
    try {
      body = withSyntax(
        {
          ...body,
          output_schema: server && schemaText.trim() ? JSON.parse(schemaText) : null,
        },
        base,
        isNew,
      )
    } catch {
      setProblems(t('ag.badJson'))
      return false
    }
    if (toolIssues.some((x) => x !== null) || toolRows.length > MAX_TOOLS) {
      setProblems(t('ag.customFix'))
      setSec('tools')
      return false
    }
    body = { ...body, client_tools: { ...(body.client_tools ?? {}), custom: toolRows.map(fromRow) } }
    if (!body.name || !/^[A-Za-z0-9_-]+$/.test(body.name)) {
      setProblems(t('ag.badName'))
      setSec('ins')
      return false
    }
    const described = descriptionProblem(description)
    if (described) {
      setProblems(described)
      setSec('ins')
      return false
    }
    if (parseSettings(securityText) === null) {
      setProblems(t('sec.settingsInvalid'))
      setSec('sec')
      return false
    }
    setSaving(true)
    try {
      if (to === 'test') {
        const kept = await api.admin.agents.putInTest(body)
        // The description is not part of a version: it changes at once.
        if (description.trim() !== savedDescription.trim()) await api.admin.agents.patch(base.name, { description: description.trim() })
        done(btn)
        toast(t(kept.created ? 'env.savedToTest' : 'ag.nothingNew'), t('env.peopleKeep'))
        setSide('test')
        await reload()
        return true
      }
      const r = await api.admin.agents.put({ ...body, description: description.trim() })
      sparkle(btn)
      done(btn)
      toast(r.created ? t('ag.savedAs', { n: vnum + 1 }) : t('ag.nothingNew'), t(r.created ? 'ag.newConvos' : 'ag.liveSame'))
      await c.reloadApps()
      if (isNew) go(appHref(app.slug, 'agents', body.name))
      else await reload()
      return true
    } catch (err) {
      setProblems(describe(err))
      return false
    } finally {
      setSaving(false)
    }
  }
  useUnsaved(unsaved > 0 || textsChanged, { label: isNew ? draft.name || t('ag.newAgent') : base.name, save: () => save(), discard, own: true })

  const putInTest = async (v: AgentVersion) => {
    try {
      await api.admin.environments.setTest(base.name, v.version)
      toast(t('env.savedToTest'), t('env.peopleKeep'))
      await reload()
    } catch (err) {
      toast(t('env.notDone'), describe(err), null)
    }
  }

  const restore = async (v: AgentVersion) => {
    try {
      await api.admin.agents.put(v.definition)
      toast(t('ag.restored', { version: v.version.slice(0, 7) }), t('ag.newConvos'))
      await reload()
    } catch (err) {
      toast(t('ag.notRestored'), describe(err), null)
    }
  }

  const rename = () =>
    naming.open({
      target: { kind: 'agent', name: base.name, description: savedDescription, fromConfig: data.item?.createdBy === 'config' },
      taken: data.names,
      save: (patch) => api.admin.agents.patch(data.item?.id ?? base.name, patch),
      onDone: (out) => {
        void c.reloadApps()
        if (out && out.name !== base.name) go(appHref(app.slug, 'agents', out.name))
        else void reload()
      },
    })

  const retire = async () => {
    if (!confirm(t('ag.confirmRetire', { name: base.name }))) return
    try {
      await api.admin.agents.delete(base.name)
      toast(t('ag.retired'), base.name, null)
      await c.reloadApps()
      go(appHref(app.slug, 'agents'))
    } catch (err) {
      toast(t('ag.notRetired'), describe(err), null)
    }
  }

  const row = (title: ComponentChildren, sub: ComponentChildren, control: ComponentChildren, blocked = false) => (
    <div class={`opt ${blocked ? 'blocked' : ''}`}>
      <div class="t">
        <b>{title}</b>
        <small>{sub}</small>
      </div>
      {control}
    </div>
  )

  // Prompt modules: the latest version of each prompt (or the version a module pins) and its parameters.
  const promptAt = (name: string, version?: number | null): PromptVersion | undefined => {
    const all = data.prompts.filter((x) => x.name === name)
    return version ? all.find((x) => x.version === version) : all.reduce<PromptVersion | undefined>((m, x) => (!m || x.version > m.version ? x : m), undefined)
  }
  const modules: ModuleRef[] = draft.modules ?? []
  const promptNames = [...new Set(data.prompts.map((x) => x.name))].filter((n) => !modules.some((m) => m.name === n)).sort()
  const [adding, setAdding] = useState('')
  const setModule = (i: number, patch: Partial<ModuleRef>) => set({ modules: modules.map((m, k) => (k === i ? { ...m, ...patch } : m)) })
  const moveModule = (i: number, d: number) => {
    const j = i + d
    if (j < 0 || j >= modules.length) return
    const next = [...modules]
    ;[next[i], next[j]] = [next[j]!, next[i]!]
    set({ modules: next })
  }

  const go2 = (k: Sec, label: string) => (
    <button type="button" class="lnk" onClick={() => setSec(k)}>
      {label}
    </button>
  )
  const { models: primaries, fallbacks: others } = modelChoices(g)
  const panes: Record<Sec, ComponentChildren> = {
    mod: (
      <Panel title={t('ag.sec.mod')}>
        <p class="hint">{t('ag.modHint')}</p>
        {modules.length ? null : <p class="hint">{t('ag.modNone')}</p>}
        {modules.map((m, i) => {
          const prompt = promptAt(m.name, m.version)
          return (
            <div key={m.name} class="opt" style="display:block">
              <div class="flags" style="justify-content:space-between">
                <span>
                  <b>
                    <code>{m.name}</code>
                  </b>{' '}
                  {prompt ? <small class="hint">v{prompt.version}{prompt.description ? `, ${prompt.description}` : ''}</small> : <Tag tone="bad">{t('ag.modMissing')}</Tag>}
                </span>
                <span class="flags">
                  <Switch label={t('ag.modOn')} on={m.on !== false} onChange={(v) => setModule(i, { on: v })} />
                  <Switch label={t('ag.modSession')} on={m.session === true} onChange={(v) => setModule(i, { session: v })} />
                  <select
                    class="in"
                    style="width:auto"
                    value={m.version ? String(m.version) : ''}
                    aria-label={t('ag.modVersion')}
                    onChange={(e) => setModule(i, { version: e.currentTarget.value ? Number(e.currentTarget.value) : null })}
                  >
                    <option value="">{t('ag.modLatest')}</option>
                    {data.prompts
                      .filter((x) => x.name === m.name)
                      .map((x) => (
                        <option key={x.version} value={x.version}>
                          v{x.version}
                        </option>
                      ))}
                  </select>
                  <Btn sm kind="ghost" label={t('prm.up')} onClick={() => moveModule(i, -1)}>
                    ↑
                  </Btn>
                  <Btn sm kind="ghost" label={t('prm.down')} onClick={() => moveModule(i, 1)}>
                    ↓
                  </Btn>
                  <Btn sm kind="ghost danger" onClick={() => set({ modules: modules.filter((_, k) => k !== i) })}>
                    {t('ag.modRemove')}
                  </Btn>
                </span>
              </div>
              {prompt?.parameters ? (
                <ParamsForm schema={prompt.parameters} values={(m.params ?? {}) as Record<string, unknown>} onChange={(v) => setModule(i, { params: v })} idPrefix={`ag-mod-${i}`} />
              ) : null}
            </div>
          )
        })}
        <div class="flags" style="margin-top:12px">
          <select class="in" style="width:auto" value={adding} onChange={(e) => setAdding(e.currentTarget.value)} aria-label={t('ag.modPick')}>
            <option value="">{t('ag.modPick')}</option>
            {promptNames.map((n) => (
              <option key={n} value={n}>
                {n}
              </option>
            ))}
          </select>
          <Btn
            sm
            disabled={!adding}
            onClick={() => {
              set({ modules: [...modules, { name: adding, on: true, session: false, params: {} }] })
              setAdding('')
            }}
          >
            {t('ag.modAdd')}
          </Btn>
          <a class="hint" href={appHref(app.slug, 'prompts')}>
            {t('ag.modManage')}
          </a>
        </div>
      </Panel>
    ),
    ins: (
      <div class="doc">
        {isNew ? (
          <Field label={t('common.name')} id="ag-name" hint={t('ag.nameHint')}>
            <input id="ag-name" class="in mono" value={draft.name} onInput={(e) => set({ name: e.currentTarget.value.trim() })} />
          </Field>
        ) : null}
        <input
          id="ag-title"
          class="doc-t"
          aria-label={t('ag.title')}
          title={t('ag.titleHint')}
          placeholder={t('ag.title')}
          value={draft.title ?? ''}
          onInput={(e) => set({ title: e.currentTarget.value })}
        />
        <textarea
          id="ag-desc"
          class="doc-d"
          rows={1}
          aria-label={t('name.description')}
          aria-invalid={descriptionProblem(description) ? 'true' : undefined}
          placeholder={t('st.describe')}
          value={description}
          onInput={(e) => setDescription(e.currentTarget.value)}
        />
        {descriptionProblem(description) ? (
          <p class="hint bad" role="alert">
            {descriptionProblem(description)}. {t('ag.descriptionHint', { n: description.trim().length, max: MAX_DESCRIPTION })}
          </p>
        ) : null}
        {draft.prompt ? (
          <p class="hint">
            {t('ag.usesPrompt')}
            <code>{draft.prompt.name}</code>
            {draft.prompt.version ? ` v${draft.prompt.version}` : ''}
            {t('ag.usesPromptRest')}
          </p>
        ) : null}
        <Instructions value={draft.instructions ?? ''} saved={isNew ? null : (base.instructions ?? '')} tools={ruleTools.map((x) => x.name)} onChange={(v) => set({ instructions: v })} />
        <div class="hint">{t('ag.insHint')}</div>
        <DevNote>{t('ag.insDev')}</DevNote>
        {!isNew && isLegacy(base) ? (
          <p class="hint">
            <Tag tone="warn">{t('tpl.legacy')}</Tag> {t('tpl.legacyHint')}
            {hasLegacyLabels(base) ? <> {t('tpl.legacyLabels')}</> : null}
          </p>
        ) : null}
      </div>
    ),
    ch: (
      <Panel title={t('ag.sec.ch')}>
        <Field label={t('ag.channels')}>
          <div class="flags">
            <Switch
              label={t('ag.browserSessions')}
              on={browser}
              disabled={!channelGranted(g, 'browser') && !browser}
              onChange={(v) => toggleChannel('browser', v)}
            />
            <Switch
              label={t('ag.serverRuns')}
              on={server}
              disabled={!channelGranted(g, 'server') && !server}
              onChange={(v) => toggleChannel('server', v)}
            />
            {!channelGranted(g, 'server') ? locked : null}
            {MESSAGING.map((ch) => (
              <Switch
                key={ch}
                label={t(`ag.channel.${ch}` as TextKey)}
                on={(draft.channels ?? []).includes(ch)}
                disabled={!channelGranted(g, ch) && !(draft.channels ?? []).includes(ch)}
                onChange={(v) => toggleChannel(ch, v)}
              />
            ))}
          </div>
        </Field>
        <Field label={t('ag.a2a')} hint={t('ag.a2aHint')}>
          <div class="flags">
            <Switch
              label={t('ag.a2aPublish')}
              on={draft.a2a === true}
              disabled={!channelGranted(g, 'a2a') && draft.a2a !== true}
              onChange={(v) => set({ a2a: v })}
            />
            {!channelGranted(g, 'a2a') ? locked : null}
          </div>
        </Field>
      </Panel>
    ),
    model: (
      <Panel title={t('ag.modelTitle')} actions={<FollowSection ctx={ctx} belongs={inGroup('model')} />}>
        {chain.map((m, i) => {
          const level = modelLevel(g, m)
          return level === 'off' || (i === 0 && level === 'fallback') ? (
            <p key={m} class="hint bad">
              {t(level === 'off' ? 'agi.modelOff' : 'agi.modelFallbackOnly', { model: modelName(m) })} <a href={perm}>{t('ag.openPerms')}</a>
            </p>
          ) : null
        })}
        {!isNew && model ? <ModelFit app={app} agent={base.name} model={model} /> : null}
        <AgentGroup ctx={ctx} belongs={inGroup('model')} />
        <Field label={t('ag.sessionModels')} hint={t('ag.sessionModelsHint')}>
          <div class="flags two">
            {granted
              .filter((x) => x.level === 'any')
              .map((x) => {
                const id = x.name.startsWith('bedrock:') ? x.name.slice(8) : x.name
                const on = (draft.models ?? []).some((m) => normalizeModel(m) === x.name)
                return (
                  <Switch
                    key={x.name}
                    label={modelName(x.name)}
                    on={on}
                    onChange={(v) => set({ models: v ? [...(draft.models ?? []), id] : (draft.models ?? []).filter((m) => normalizeModel(m) !== x.name) })}
                  />
                )
              })}
          </div>
        </Field>
      </Panel>
    ),
    tools: (
      <>
        <Panel title={t('ag.mcpServers')}>
          {data.servers.length ? (
            data.servers.map((s) => {
              const ok = serverGranted(g, s.name)
              const tools = s.tools ?? []
              const on = tools.filter((x) => toolGranted(g, s.name, x.name)).length
              return row(
                <>
                  {s.name} <StatusTag status={s.status} />
                </>,
                `${s.auth}, ${s.tools ? t('ag.toolsOf', { on, total: tools.length, app: app.name }) : t('ag.toolsNotYet')}`,
                ok ? (
                  <Switch
                    on={(draft.mcp_servers ?? []).includes(s.name)}
                    aria={s.name}
                    onChange={(v) =>
                      set({ mcp_servers: v ? [...(draft.mcp_servers ?? []), s.name] : (draft.mcp_servers ?? []).filter((x) => x !== s.name) })
                    }
                  />
                ) : (
                  locked
                ),
                !ok,
              )
            })
          ) : (
            <p class="hint">
              {t('ag.noMcp')}
              <a href={appHref(app.slug, 'mcp')}>{t('ag.addOne')}</a>.
            </p>
          )}
        </Panel>
        <div style="height:16px" />
        <Panel title={t('ask.title')}>
          <p class="hint">{t('ask.agentNote')}</p>
          <RulesEditor
            rows={askRows}
            tools={ruleTools}
            idPrefix="ag-ask"
            onChange={(rows) => {
              setAskRows(rows)
              const rules = rulesOf(rows)
              set({ ask_rules: rules.length || base.ask_rules?.length ? rules : base.ask_rules })
            }}
          />
        </Panel>
        <div style="height:16px" />
        <Panel title={groupName('answers')} actions={<FollowSection ctx={ctx} belongs={inGroup('answers')} />}>
          <p class="hint">{groupHelp('answers')}</p>
          <AgentGroup ctx={ctx} belongs={inGroup('answers')} />
        </Panel>
        <div style="height:16px" />
        {browser ? (
          <Panel title={t('ag.clientTools')}>
            {row(
              'confirm',
              t('ag.confirmCard'),
              clientGranted(g, 'confirm') ? <Tag tone="ok">{t('ag.grantedTag')}</Tag> : locked,
              !clientGranted(g, 'confirm'),
            )}
            <p class="hint">{t('ag.confirmCardHint')}</p>
            <DevNote>{t('ag.confirmCardDev')}</DevNote>
            <h4>{t('ag.customTools')}</h4>
            <p class="hint">{t('ag.customToolsHint')}</p>
            <DevNote>{t('ag.customToolsDev')}</DevNote>
            {toolRows.map((r, i) => {
              const edit = (patch: Partial<ClientToolRow>) => setToolRows(toolRows.map((x, j) => (j === i ? { ...x, ...patch } : x)))
              const issue = toolIssues[i]
              return (
                <div key={i} class="opt" style="display:block">
                  <Field label={t('ag.customNameLabel')}>
                    <input class="in mono" value={r.name} onInput={(e) => edit({ name: e.currentTarget.value })} />
                  </Field>
                  <Field label={t('ag.customDescriptionLabel')}>
                    <textarea class="in" value={r.description} onInput={(e) => edit({ description: e.currentTarget.value })} />
                  </Field>
                  <Field label={t('ag.customParameters')}>
                    <textarea class="in mono" spellcheck={false} style="min-height:120px" value={r.parameters} onInput={(e) => edit({ parameters: e.currentTarget.value })} />
                  </Field>
                  {row(t('ag.customWait'), t('ag.customWaitHint'), <Switch on={r.wait} aria={t('ag.customWait')} onChange={(v) => edit({ wait: v })} />)}
                  {issue ? <p class="hint bad">{t(issue)}</p> : null}
                  <Btn onClick={() => setToolRows(toolRows.filter((_, j) => j !== i))}>{t('ag.customRemove')}</Btn>
                </div>
              )
            })}
            {toolRows.length >= MAX_TOOLS ? (
              <p class="hint">{t('ag.customTooMany')}</p>
            ) : (
              <Btn onClick={() => setToolRows([...toolRows, blankTool()])}>{t('ag.customAdd')}</Btn>
            )}
          </Panel>
        ) : (
          <Panel title={t('ag.clientTools')}>
            <p class="hint" style="margin:0">
              {t('ag.noClient')}
            </p>
          </Panel>
        )}
        {browser ? (
          <>
            <div style="height:16px" />
            <Panel title={t('ag.attachments')} actions={<FollowSection ctx={ctx} belongs={isAttachment} />}>
              <AgentGroup ctx={ctx} belongs={isAttachment} perms={perm} />
            </Panel>
          </>
        ) : null}
      </>
    ),
    skills: (
      <Panel title={t('ag.sec.skills')}>
        {row(
          t('ag.everySkill'),
          t('ag.everySkillSub'),
          <Switch on={draft.skills == null} onChange={(v) => set({ skills: v ? null : data.skills.filter((s) => skillGranted(g, s.name)).map((s) => s.name) })} />,
        )}
        {data.skills.map((s) => {
          const ok = skillGranted(g, s.name)
          const on = draft.skills == null || draft.skills.includes(s.name)
          return (
            <div key={s.name}>
              {row(
                s.name,
                s.description,
                ok ? (
                  <Switch
                    on={on}
                    aria={s.name}
                    disabled={draft.skills == null}
                    onChange={(v) =>
                      set(
                        v
                          ? { skills: [...(draft.skills ?? []), s.name] }
                          : {
                              skills: (draft.skills ?? []).filter((x) => x !== s.name),
                              preload_skills: (draft.preload_skills ?? []).filter((x) => x !== s.name),
                            },
                      )
                    }
                  />
                ) : (
                  locked
                ),
                !ok,
              )}
            </div>
          )
        })}
        <Field
          label={t('ag.preloaded')}
          hint={t('ag.preloadedHint')}
        >
          <div class="flags">
            {data.skills
              .filter((s) => skillGranted(g, s.name) && (draft.skills == null || draft.skills.includes(s.name)))
              .map((s) => {
                const pre = draft.preload_skills ?? []
                return (
                  <Switch
                    key={s.name}
                    label={s.name}
                    on={pre.includes(s.name)}
                    onChange={(v) => set({ preload_skills: v ? [...pre, s.name] : pre.filter((x) => x !== s.name) })}
                  />
                )
              })}
          </div>
        </Field>
        <div class="hint">{t('ag.skillsNote')}</div>
      </Panel>
    ),
    kb: (
      <>
      <Panel title={t('ag.sec.kb')} actions={<FollowSection ctx={ctx} belongs={(i) => i.group === 'knowledge' || isCode(i)} />}>
        <p class="hint" style="margin:0 0 14px">
          {t('ag.kbNote')}
        </p>
        {data.bases.length ? (
          data.bases.map((b) => {
            const ok = knowledgeGranted(g, b.name)
            const on = (draft.knowledge?.bases ?? []).includes(b.name)
            const bases = draft.knowledge?.bases ?? []
            return (
              <div key={b.name}>
                {row(
                  b.title || b.name,
                  b.description || b.name,
                  ok ? (
                    <Switch
                      on={on}
                      aria={b.name}
                      onChange={(v) =>
                        set({ knowledge: { ...(draft.knowledge ?? {}), bases: v ? [...bases, b.name] : bases.filter((x) => x !== b.name) } })
                      }
                    />
                  ) : (
                    locked
                  ),
                  !ok,
                )}
              </div>
            )
          })
        ) : (
          <p class="hint">
            {t('ag.kbNone')} <a href={appHref(app.slug, 'knowledge', 'new')}>{t('ag.kbCreate')}</a>
          </p>
        )}
        <AgentGroup ctx={ctx} belongs={inGroup('knowledge')} />
        <h4>{t('ag.code')}</h4>
        <AgentGroup ctx={ctx} belongs={isCode} perms={perm} />
        <h4>{t('ag.builtinTools')}</h4>
        <p class="hint">{t('ag.builtinToolsHint')}</p>
        {BUILTIN_KINDS.map((kind) => {
          const ok = builtinGranted(g, kind)
          const list = (draft.builtin_tools ?? []) as Array<{ kind: string; config?: Record<string, unknown> }>
          const cur = list.find((x) => x.kind === kind)
          const others = list.filter((x) => x.kind !== kind)
          return (
            <div key={kind}>
              {row(
                t(`ag.builtin.${kind}` as TextKey),
                ok ? (STORING_KINDS.includes(kind) ? t('ag.builtinKeeps') : kind) : t('ag.builtinNotGranted'),
                ok ? (
                  <Switch
                    on={!!cur}
                    aria={kind}
                    onChange={(v) => set({ builtin_tools: (v ? [...others, { kind, config: {} }] : others) as AgentDef['builtin_tools'] })}
                  />
                ) : (
                  locked
                ),
                !ok,
              )}
              {cur && ok ? (
                <Field label={t('ag.builtinConfig')} hint={t('ag.builtinConfigHint')}>
                  <textarea
                    class="in mono"
                    spellcheck={false}
                    value={JSON.stringify(cur.config ?? {}, null, 2)}
                    onChange={(e) => {
                      try {
                        const config = JSON.parse(e.currentTarget.value) as Record<string, unknown>
                        set({ builtin_tools: [...others, { kind, config }] as AgentDef['builtin_tools'] })
                      } catch {
                        toast(t('ag.builtinBadJson'), '')
                      }
                    }}
                  />
                </Field>
              ) : null}
            </div>
          )
        })}
        {(() => {
          const ok = openaiConfirmGranted(g)
          return row(
            t('ag.openaiConfirm'),
            ok ? t('ag.openaiConfirmSub') : t('ag.openaiConfirmNotGranted'),
            ok ? <Switch on={!!draft.openai_confirm} aria={t('ag.openaiConfirm')} onChange={(v) => set({ openai_confirm: v })} /> : locked,
            !ok,
          )
        })()}
      </Panel>
      <Panel title={t('ag.caps')} actions={<FollowSection ctx={ctx} belongs={capability(false)} />}>
        <p class="hint" style="margin:0 0 14px">
          {t('ag.capsNote')}
        </p>
        <CapabilityRows view={g} ctx={ctx} safety={false} none={t('ag.capsNone')} />
      </Panel>
      </>
    ),
    own: (
      <Differences
        ctx={ctx}
        name={app.name}
        href={appHref(app.slug, 'defaults')}
        back={draft.security ? securityReturn(data.security.controls, inheritedOf(data.security), draft.security as SecurityPolicy, data.security.effective.settings) : null}
        security={
          <p class="asum">
            <SecuritySummary sum={summarise(data.security.controls, inheritedOf(data.security), draft.security as SecurityPolicy | null)} /> {go2('sec', t('st.more'))}
          </p>
        }
      />
    ),
    sec: (
      <AgentSecurity
        slug={app.slug}
        view={data.security}
        grants={g}
        draft={draft}
        set={set}
        text={securityText}
        setText={setSecurityText}
        canEdit={can}
        ctx={ctx}
      />
    ),
    voice: (
      <Panel title={t('ag.sec.voice')} actions={<FollowSection ctx={ctx} belongs={inGroup('voice')} />}>
        <p class="hint" style="margin:0 0 14px">
          {t('ag.voiceNote')}
        </p>
        {legacyFiller ? (
          <Field
            label={t('ag.filler')}
            hint={
              <>
                {t('ag.fillerHint')}
                <DevNote>{t('ag.fillerDev')}</DevNote>
              </>
            }
          >
            <input
              class="in"
              value={draft.voice?.fillers?.['*'] ?? ''}
              onInput={(e) => {
                const text = e.currentTarget.value
                const rest = Object.fromEntries(Object.entries(draft.voice?.fillers ?? {}).filter(([k]) => k !== '*'))
                set({ voice: { ...draft.voice, fillers: text.trim() ? { ...rest, '*': text } : rest } })
              }}
            />
          </Field>
        ) : null}
        <AgentGroup ctx={ctx} belongs={(i) => i.group === 'voice' && !(legacyFiller && i.id === 'voice.wait_phrases')} />
      </Panel>
    ),
    out: (
      <Panel title={t('ag.outTitle')}>
        <p class="hint" style="margin:0 0 10px">
          {t('ag.outNote')}
        </p>
        <DevNote>{t('ag.outDev')}</DevNote>
        <textarea class="in" spellcheck={false} style="min-height:340px" value={schemaText} onInput={(e) => setSchemaText(e.currentTarget.value)} />
      </Panel>
    ),
    ver: (
      <>
        {isNew ? null : <Environments app={app} agent={base.name} label={(v) => versionLabel(data.versions, v)} onChanged={reload} />}
        <Panel title={t('ag.versions')}>
          <ul class="vlist">
            {data.versions.map((v, i) => {
              const n = data.versions.length - i
              const by =
                v.createdBy === 'config'
                  ? t('ov.byConfig')
                  : v.createdBy === 'operator'
                    ? t('ov.byOperator')
                    : data.keys.get(v.createdBy ?? '')
                      ? t('ov.byAdminKey', { prefix: data.keys.get(v.createdBy ?? '') })
                      : t('ov.byAdminKeyBare')
              return (
                <li key={v.version} class={v.active ? 'live' : ''}>
                  <div style="display:flex;align-items:center;gap:10px">
                    <b>v{n}</b>
                    <code style="color:var(--mu)">{v.version.slice(0, 7)}</code>
                    {v.active ? (
                      <Tag tone="ok" dot>
                        {t('ag.live')}
                      </Tag>
                    ) : null}
                    <TestTag of={v.test ? 'test' : undefined} />
                    {v.publishState === 'draft' ? <Tag title={t('rt.st.draftHint')}>{t('rt.st.draft')}</Tag> : null}
                    {isLegacy(v.definition) ? <Tag tone="warn">{t('tpl.legacy')}</Tag> : null}
                    <span style="margin-left:auto">
                      {v.test || v.active ? null : (
                        <Btn sm kind="ghost" disabled={!can} onClick={() => void putInTest(v)}>
                          {t('env.putInTest')}
                        </Btn>
                      )}
                      {v.active ? null : (
                        <Btn sm kind="ghost" onClick={() => void restore(v)}>
                          {t('ag.restore')}
                        </Btn>
                      )}
                    </span>
                  </div>
                  <small>
                    {changes(data.versions[i + 1]?.definition, v.definition)}. {day(v.createdAt)}, {by}
                  </small>
                </li>
              )
            })}
          </ul>
        </Panel>
      </>
    ),
  }
  if (!secs.find((s) => s[0] === sec)) setSec('ins')

  const quick = (key: string, label: ComponentChildren, sub: ComponentChildren, on: boolean, ok: boolean, onChange: (v: boolean) => void) => (
    <div key={key} class="qrow">
      <span>
        {label}
        {sub ? <small>{sub}</small> : null}
      </span>
      {ok || on ? <Switch on={on} disabled={!can} aria={key} onChange={onChange} /> : locked}
    </div>
  )
  const models = model && !primaries.some((x) => normalizeModel(x) === normalizeModel(model)) ? [model, ...primaries] : primaries
  const primary = models.find((x) => normalizeModel(x) === normalizeModel(model)) ?? ''
  const pick = (v: string) => {
    if (v && normalizeModel(v) !== normalizeModel(model)) setDraft(choose(ctx, 'model', v))
  }
  const toggle = (list: string[] | undefined, name: string, v: boolean): string[] => (v ? [...(list ?? []), name] : (list ?? []).filter((x) => x !== name))
  const changedSomething = unsaved > 0 || textsChanged
  const more: MenuItem[] = [
    { label: t('name.rename'), icon: 'pencil', onClick: rename, disabled: !can },
    { label: t('st.openPlayground'), icon: 'play', href: `#/playground?app=${encodeURIComponent(app.slug)}&agent=${encodeURIComponent(base.name)}` },
    { label: t('tab.evals'), icon: 'evals', href: appHref(app.slug, 'evals', base.name) },
    { label: t('tab.conversations'), icon: 'conversations', href: `${appHref(app.slug, 'conversations')}?agent=${encodeURIComponent(base.name)}` },
    '-',
    { label: t('ag.retire'), icon: 'trash', danger: true, onClick: () => void retire(), disabled: !can },
  ]
  return (
    <>
      {naming.dialog}
      <TopInfo>
        {isNew ? null : <Orb name={base.name} size={26} />}
        <Tag tone={isNew || changedSomething ? 'vi' : 'ok'}>
          {isNew ? t('ag.draft') : `${side === 'test' && tested ? `${t('env.test')} ${versionLabel(data.versions, tested.version)}` : t('ag.liveV', { n: liveIndex })}${changedSomething ? t('ag.draftV', { n: vnum + 1 }) : ''}`}
        </Tag>
        {tested ? (
          <Seg
            options={['production', 'test'] as const}
            labels={{ production: t('env.production'), test: t('env.test') }}
            value={side}
            onChange={(v) => {
              if (!changedSomething || confirm(t('env.leaveChanges'))) setSide(v)
            }}
          />
        ) : null}
      </TopInfo>
      <TopActions>
        {changedSomething && !isNew ? <DiscardBtn onDiscard={discard} /> : null}
        {changedSomething && !isNew && side !== 'test' ? (
          <Btn sm disabled={!can || saving} onClick={(e) => void save(e, 'test')}>
            {t('env.saveToTest')}
          </Btn>
        ) : null}
        {isNew || changedSomething ? (
          <Btn sm kind="pri" check disabled={!can} busy={saving ? t('common.saving') : false} onClick={(e) => void save(e)}>
            {isNew ? t('ag.create') : side === 'test' ? t('env.saveToTest') : t('ag.saveAs', { n: vnum + 1 })}
          </Btn>
        ) : null}
        {isNew ? null : (
          <Menu
            trigger={
              <button type="button" class="btn sq sm" aria-label={t('shell.more')}>
                <Icon name="dots" />
              </button>
            }
            items={more}
          />
        )}
      </TopActions>
      <Panes cls="studio" open>
        <Pane
          kind="main"
          label={isNew ? t('ag.new') : base.name}
          cls="docpane"
          head={
            <div class="secpick" data-tour="agent-sections">
            <Pick
              label={t('ag.sections')}
              value={sec}
              options={secs.map(([k, l]) => ({ value: k, label: l, note: dirty(k) ? t('ag.unsavedTitle') : undefined }))}
              onChange={setSec}
            />
            <nav class="sectabs" aria-label={t('ag.sections')}>
              {secs.map(([k, l]) => (
                <button key={k} type="button" aria-current={k === sec ? 'true' : undefined} onClick={() => setSec(k)}>
                  {l}
                  {dirty(k) ? <i title={t('ag.unsavedTitle')} /> : null}
                </button>
              ))}
            </nav>
            </div>
          }
        >
          {problems ? (
            <p class="runerr" role="alert">
              <b>{t('ag.notSaved')}</b> {problems} {problems.includes('not granted') ? <a href={perm}>{t('ag.openPerms')}</a> : null}
            </p>
          ) : null}
          <div class="sec" key={sec}>
            <Choices.Provider value={{ models: primaries, fallbacks: others.filter((x) => normalizeModel(x) !== normalizeModel(model)) }}>{sec === 'ver' ? panes[sec] : <ReadOnly when={!can}>{panes[sec]}</ReadOnly>}</Choices.Provider>
          </div>
        </Pane>
        {!isNew && live && (base.channels ?? ['browser']).includes('browser') ? <Try app={app} agent={base} environment={side} unsaved={changedSomething} /> : null}
        <Pane kind="side" label={t('st.settings')} cls="insp" tour="agent-preview">
          <Part title={t('ag.sec.own')} aside={go2('own', t('st.more'))}>
            <DifferenceTags ctx={ctx} />
          </Part>
          <Part title={t('ag.sec.model')} aside={go2('model', t('st.more'))}>
            <Pick
              label={t('ag.primaryRow')}
              value={primary}
              disabled={!can}
              options={[...(primary ? [] : [{ value: '', label: t('ag.choosePrimary') }]), ...models.map((m) => ({ value: m, label: modelName(m), note: m }))]}
              onChange={pick}
            />
            <p class="hint">
              {chain.length > 1 ? t('st.fallbacks', { models: chain.slice(1).map(modelName).join(', ') }) : t('st.noFallback')}
            </p>
            {!isNew && model ? <ModelFit app={app} agent={base.name} model={model} brief /> : null}
          </Part>
          <Part title={t('ag.sec.tools')} aside={go2('tools', t('st.more'))}>
            {data.servers.map((s) => {
              const tools = s.tools ?? []
              return quick(
                s.name,
                s.name,
                s.tools ? t('st.toolsOf', { on: tools.filter((x) => toolGranted(g, s.name, x.name)).length, total: tools.length }) : t('ag.toolsNotYet'),
                (draft.mcp_servers ?? []).includes(s.name),
                serverGranted(g, s.name),
                (v) => set({ mcp_servers: toggle(draft.mcp_servers, s.name, v) }),
              )
            })}
            {data.servers.length ? null : (
              <p class="hint">
                {t('ag.noMcp')}
                <a href={appHref(app.slug, 'mcp')}>{t('ag.addOne')}</a>.
              </p>
            )}
          </Part>
          <Part title={t('ag.sec.kb')} aside={go2('kb', t('st.more'))}>
            {data.bases.map((b) =>
              quick(b.name, b.title || b.name, null, (draft.knowledge?.bases ?? []).includes(b.name), knowledgeGranted(g, b.name), (v) =>
                set({ knowledge: { ...(draft.knowledge ?? {}), bases: toggle(draft.knowledge?.bases, b.name, v) } }),
              ),
            )}
            {data.bases.length ? null : <p class="hint">{t('ag.kbNone')}</p>}
            <div class="qrow">
              <span>Skills</span>
              {go2('skills', draft.skills == null ? t('agents.allSkills') : String(skillCount))}
            </div>
          </Part>
          <Part title={t('ag.sec.ch')} aside={go2('ch', t('st.more'))}>
            {quick('browser', t('ag.browserSessions'), null, browser, channelGranted(g, 'browser'), (v) => toggleChannel('browser', v))}
            {quick('server', t('ag.serverRuns'), null, server, channelGranted(g, 'server'), (v) => toggleChannel('server', v))}
            {MESSAGING.filter((x) => channelGranted(g, x) || (draft.channels ?? []).includes(x)).map((x) =>
              quick(x, t(`ag.channel.${x}` as TextKey), null, (draft.channels ?? []).includes(x), channelGranted(g, x), (v) => toggleChannel(x, v)),
            )}
          </Part>
          <Part title={t('ag.sec.sec')} aside={go2('sec', t('st.more'))}>
            <SecuritySummary sum={summarise(data.security.controls, inheritedOf(data.security), draft.security as SecurityPolicy | null)} />
          </Part>
          {live ? (
            <Part title={t('ag.versions')} aside={go2('ver', t('st.more'))}>
              <p class="hint">
                {t('ag.liveSince', { when: ago(live.createdAt) })} {t('st.nTools', { n: toolsGranted })}
              </p>
            </Part>
          ) : null}
          <p class="hint" style="margin-top:22px">
            {t('ag.choicesFrom', { app: app.name })}
            <a href={perm}>{t('ag.permissions')}</a>
          </p>
        </Pane>
      </Panes>
      {!isNew && live ? <CasesBar app={app} agent={base.name} version={from!.version} live={live.version} /> : null}
    </>
  )
}
