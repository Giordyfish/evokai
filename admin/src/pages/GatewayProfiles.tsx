/**
 * The profiles of a gateway: what holds for a role or a department, given by hand or by the groups of the company's
 * directory. Their order is the rule for somebody who has two: the first one wins.
 */
import { useState } from 'preact/hooks'

import type { Gateway, GatewayPerson, GatewayProfile, GatewayProfiles as Saved, McpDecision, McpInUse } from '@client/core/types'
import { consoleJson, describe } from '../api'
import { gateways } from '../gateway'
import { t, tn } from '../i18n'
import { Empty, sparkle, toast } from '../magic'
import { Pick } from '../pop'
import { useLoad } from '../state'
import { differs, useUnsaved } from '../unsaved'
import { Btn, Field, Icon, Modal, Panel, Seg, Tag } from '../ui'
import { Checks, Loads } from './common'
import { capsText, PersonFields, withCaps } from './GatewayRules'

const NEW = (): GatewayProfile => ({ id: crypto.randomUUID(), name: '', description: '', groups: [], people: [], rules: {}, models: null, mcp: null })
const lines = (s: string): string[] => [...new Set(s.split('\n').map((x) => x.trim()).filter(Boolean))]
const words = (s: string): string[] => [...new Set(s.split(/[\s,]+/).filter(Boolean))]

/** What a profile changes, in a few words. */
function changes(p: GatewayProfile): string {
  const n = Object.keys(p.rules).length + (p.models ? 1 : 0) + (p.mcp ? 1 : 0)
  return n ? tn('gwp.changes', n) : t('gwp.changesNone')
}

export function GatewayProfiles({ g }: { g: Gateway }) {
  const load = useLoad(() => gateways.profiles.get(g.id), [g.id])
  const people = useLoad(() => gateways.people(g.id), [g.id])
  return (
    <Loads load={load} what={t('what.gatewayProfiles')}>
      {(saved) => <List key={JSON.stringify(saved.items)} g={g} saved={saved} people={(people.data?.items ?? []).filter((p) => !p.revoked)} onSaved={(v) => load.set(v)} />}
    </Loads>
  )
}

function List({ g, saved, people, onSaved }: { g: Gateway; saved: Saved; people: GatewayPerson[]; onSaved: (v: Saved) => void }) {
  const owner = g.role === 'owner'
  const [items, setItems] = useState(saved.items)
  const [editing, setEditing] = useState<{ at: number; profile: GatewayProfile } | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const changed = owner && differs(items, saved.items)
  const save = async (e?: Event): Promise<boolean> => {
    const btn = e?.currentTarget as Element | undefined
    setBusy(true)
    setError(null)
    try {
      const next = await gateways.profiles.put(g.id, items)
      sparkle(btn)
      toast(t('gwp.saved'), g.name)
      onSaved(next)
      return true
    } catch (err) {
      setError(describe(err))
      return false
    } finally {
      setBusy(false)
    }
  }
  useUnsaved(changed, { label: t('gwp.title'), save: () => save(), discard: () => setItems(saved.items) })
  const move = (at: number, by: number) => {
    const next = [...items]
    next.splice(at + by, 0, ...next.splice(at, 1))
    setItems(next)
  }
  const put = (profile: GatewayProfile) => {
    if (!editing) return
    setItems(editing.at < items.length ? items.map((p, i) => (i === editing.at ? profile : p)) : [...items, profile])
    setEditing(null)
  }
  return (
    <Panel
      title={t('gwp.title')}
      changed={changed}
      actions={
        owner && saved.readable ? (
          <>
            <Btn sm onClick={() => setEditing({ at: items.length, profile: NEW() })}>
              {t('gwp.add')}
            </Btn>
            <Btn sm kind="pri" check busy={busy ? t('common.saving') : false} disabled={!changed} onClick={(e) => void save(e)}>
              {t('common.save')}
            </Btn>
          </>
        ) : null
      }
    >
      <p class="hint">{t('gwp.sub')}</p>
      <p class="hint">{t('gwp.order')}</p>
      {saved.readable ? null : (
        <p class="callout bad" role="alert">
          <span>{t('gwp.unreadable')}</span>
        </p>
      )}
      {items.length ? (
        <ol class="mrules">
          {items.map((p, i) => (
            <li key={p.id}>
              <div>
                <b>{p.name}</b>
                {p.description ? <div class="s">{p.description}</div> : null}
                <div>{changes(p)}</div>
                <Whose p={p} given={saved.given[p.id] ?? []} />
              </div>
              {owner ? (
                <div class="mract">
                  <Btn sm kind="ghost" label={t('mr.up', { name: p.name })} disabled={i === 0} onClick={() => move(i, -1)}>
                    <Icon name="up" />
                  </Btn>
                  <Btn sm kind="ghost" label={t('mr.down', { name: p.name })} disabled={i === items.length - 1} onClick={() => move(i, 1)}>
                    <Icon name="down" />
                  </Btn>
                  <Btn sm kind="ghost" label={t('mr.editOf', { name: p.name })} onClick={() => setEditing({ at: i, profile: p })}>
                    <Icon name="pencil" />
                  </Btn>
                  <Btn sm kind="ghost danger" label={t('mr.removeOf', { name: p.name })} onClick={() => setItems(items.filter((_, j) => j !== i))}>
                    <Icon name="trash" />
                  </Btn>
                </div>
              ) : null}
            </li>
          ))}
        </ol>
      ) : saved.readable ? (
        <Empty>
          <b>{t('gwp.none')}</b>
          <br />
          {t('gwp.noneText')}
        </Empty>
      ) : null}
      {error ? (
        <p class="callout bad" role="alert">
          <span>{error}</span>
        </p>
      ) : null}
      {editing ? <Edit g={g} profile={editing.profile} others={items.filter((_, i) => i !== editing.at)} people={people} onClose={() => setEditing(null)} onDone={put} /> : null}
    </Panel>
  )
}

/** Who has a profile, as it was last saved. */
function Whose({ p, given }: { p: GatewayProfile; given: Saved['given'][string] }) {
  return (
    <div class="s">
      {p.groups.length ? (
        <div>
          {t('gwp.groups')}:{' '}
          {p.groups.map((x) => (
            <Tag key={x}>{x}</Tag>
          ))}
        </div>
      ) : null}
      {given.length ? (
        <details class="more">
          <summary>{tn('gwp.people', given.length)}</summary>
          <ul class="checks">
            {given.map((x) => (
              <li key={x.id}>
                {x.label} <span class="s">{x.group ? t('gwp.byGroup', { group: x.group }) : t('gwp.byHand')}</span>
              </li>
            ))}
          </ul>
        </details>
      ) : (
        t('gwp.nobody')
      )}
    </div>
  )
}

function Edit({ g, profile, others, people, onClose, onDone }: { g: Gateway; profile: GatewayProfile; others: GatewayProfile[]; people: GatewayPerson[]; onClose: () => void; onDone: (p: GatewayProfile) => void }) {
  const [p, setP] = useState(profile)
  const [groups, setGroups] = useState(profile.groups.join('\n'))
  const [models, setModels] = useState((profile.models ?? []).join(', '))
  const [caps, setCaps] = useState(() => capsText(profile.rules))
  const [error, setError] = useState<string | null>(null)
  const name = p.name.trim()
  const twice = others.some((x) => x.name.trim().toLowerCase() === name.toLowerCase())
  const done = () => {
    const rules = withCaps(p.rules, caps)
    if (!rules) return setError(t('gw.capInvalid'))
    const mcp = p.mcp && (p.mcp.new || Object.keys(p.mcp.rules).length) ? p.mcp : null
    onDone({ ...p, name, description: p.description.trim(), groups: lines(groups), models: p.models ? words(models) : null, rules, mcp })
  }
  return (
    <Modal label={t('gwp.profile')} onClose={onClose} cls="dlg gwrdlg">
      <h2>{t('gwp.profile')}</h2>
      <Field label={t('common.name')} id="gwp-name" error={name && twice ? t('gwp.twice') : null}>
        <input id="gwp-name" class="in" maxLength={80} value={p.name} onInput={(e) => setP({ ...p, name: e.currentTarget.value })} />
      </Field>
      <Field label={t('gwp.description')} id="gwp-desc">
        <input id="gwp-desc" class="in" maxLength={500} value={p.description} onInput={(e) => setP({ ...p, description: e.currentTarget.value })} />
      </Field>
      <h3>{t('gwp.who')}</h3>
      <Field label={t('gwp.groups')} id="gwp-groups" hint={t('gwp.groupsHint')}>
        <textarea id="gwp-groups" class="in mono" rows={3} value={groups} onInput={(e) => setGroups(e.currentTarget.value)} />
      </Field>
      {people.length ? <Checks legend={t('gwp.handed')} options={people.map((x) => ({ id: x.id, name: x.label }))} value={p.people} onChange={(v) => setP({ ...p, people: v })} /> : null}
      <h3>{t('gwp.what')}</h3>
      <p class="hint">{t('gwp.whatSub')}</p>
      <Field label={t('gwp.models')} hint={t('gwp.modelsHint')}>
        <Seg options={['same', 'these'] as const} value={p.models ? 'these' : 'same'} label={t('gwp.models')} labels={{ same: t('gwr.asGateway'), these: t('gwp.these') }} onChange={(v) => setP({ ...p, models: v === 'same' ? null : words(models) })} />
        {p.models ? <input class="in mono" style="margin-top:8px" aria-label={t('gwp.models')} placeholder="claude-sonnet-*" value={models} onInput={(e) => setModels(e.currentTarget.value)} /> : null}
      </Field>
      <PersonFields g={g} r={p.rules} setR={(rules) => setP({ ...p, rules })} text={caps} setText={setCaps} />
      {g.mcpServers ? <Servers g={g} value={p.mcp} onChange={(mcp) => setP({ ...p, mcp })} /> : null}
      {error ? (
        <p class="callout bad" role="alert">
          <span>{error}</span>
        </p>
      ) : null}
      <div class="acts">
        <Btn kind="ghost" onClick={onClose}>
          {t('common.cancel')}
        </Btn>
        <Btn kind="pri" disabled={!name || twice} onClick={done}>
          {t('mr.done')}
        </Btn>
      </div>
    </Modal>
  )
}

/** What a profile decides about the MCP servers found on people's computers. */
function Servers({ g, value, onChange }: { g: Gateway; value: GatewayProfile['mcp']; onChange: (v: GatewayProfile['mcp']) => void }) {
  const load = useLoad(() => consoleJson<McpInUse>('GET', '/v1/admin/ai-use/mcp-servers'), [])
  const now = value ?? { new: null, rules: {} }
  const seen = (load.data?.servers ?? []).filter((s) => s.gateway === g.id)
  const keys = [...new Set([...Object.keys(now.rules), ...seen.map((s) => s.key)])].sort()
  const options = [
    { value: 'same', label: t('gwr.asGateway') },
    { value: 'allow', label: t('aiu.mcp.allow') },
    { value: 'review', label: t('aiu.mcp.review') },
    { value: 'block', label: t('aiu.mcp.block') },
  ]
  const decide = (key: string, v: string) => {
    const rules = { ...now.rules }
    if (v === 'same') delete rules[key]
    else rules[key] = v as McpDecision
    onChange({ ...now, rules })
  }
  const nameOf = (key: string) => {
    const s = seen.find((x) => x.key === key)
    return s ? `${s.names[0] ?? s.target} (${s.target})` : key.replace(/^(local|remote):/, '')
  }
  return (
    <details class="more">
      <summary>{t('aiu.mcp')}</summary>
      <ul class="gwrtools">
        <li>
          <span>{t('aiu.mcp.new')}</span>
          <Pick label={t('aiu.mcp.new')} value={now.new ?? 'same'} options={options} onChange={(v) => onChange({ ...now, new: v === 'same' ? null : (v as McpDecision) })} />
        </li>
        {keys.map((key) => (
          <li key={key}>
            <span>{nameOf(key)}</span>
            <Pick label={nameOf(key)} value={now.rules[key] ?? 'same'} options={options} onChange={(v) => decide(key, v)} />
          </li>
        ))}
      </ul>
    </details>
  )
}
