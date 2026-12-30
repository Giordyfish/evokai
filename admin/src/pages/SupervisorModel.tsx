/** Which model supervises: on a server, one of the deployment's; on a computer, a local program's or a provider's. */
import type { DesktopSupervisor, GatewaySupervisor } from '@client/core/types'
import { useId, useState } from 'preact/hooks'

import { consoleJson, describe, root } from '../api'
import { t, type TextKey } from '../i18n'
import { useLoad } from '../state'
import { Btn, Seg, Tag } from '../ui'

const PATH = '/v1/desktop/supervisor'

/** A model of the deployment, typed or picked among the suggested ones. */
export function ServerModel({ value, onChange, disabled }: { value: string; onChange: (v: string) => void; disabled?: boolean }) {
  const id = useId()
  const models = useLoad(() => root.models(), [])
  return (
    <>
      <input class="in mono" list={id} aria-label={t('gwc.sup.model')} placeholder="provider:model" value={value} disabled={disabled} maxLength={200} onInput={(e) => onChange(e.currentTarget.value.trim())} />
      <datalist id={id}>
        {(models.data?.items ?? []).map((m) => (
          <option key={m.id} value={m.id}>
            {m.label}
          </option>
        ))}
      </datalist>
      <p class="hint">{t('gwc.sup.server')}</p>
    </>
  )
}

/** `ollama:qwen3:8b` is a program of this computer and its model; the rest is the model's own name. */
const split = (model: string): [string, string] => {
  const at = model.indexOf(':')
  return at < 0 ? ['', ''] : [model.slice(0, at), model.slice(at + 1)]
}
const EXAMPLES: Record<string, string> = { openai: 'gpt-5-mini', anthropic: 'claude-haiku-5-5', google: 'gemini-2.5-flash', mistral: 'mistral-small-latest' }

/** On a person's computer. `supervisor`: what applies now, for the trial. */
export function DesktopModel({ value, onChange, disabled, supervisor }: { value: string; onChange: (v: string) => void; disabled?: boolean; supervisor: GatewaySupervisor }) {
  const load = useLoad(() => consoleJson<DesktopSupervisor>('GET', PATH), [])
  const [provider, model] = split(value)
  const [where, setWhere] = useState<'local' | 'mine' | null>(null)
  const v = load.data
  if (!v) return <p class="hint">{load.error ?? '…'}</p>
  const mine = v.providers.some((p) => p.id === provider)
  const place = where ?? (mine ? 'mine' : 'local')
  return (
    <div class="dksup">
      <Seg options={['local', 'mine'] as const} labels={{ local: t('gwc.sup.local'), mine: t('gwc.sup.mine') }} value={place} label={t('gwc.sup.where')} disabled={disabled} onChange={setWhere} />
      <p class="hint">{t(`gwc.sup.${place}.d`)}</p>
      {place === 'local' ? <Local v={v} value={value} disabled={disabled} onChange={onChange} reload={load.reload} /> : <Provider key={provider} v={v} provider={mine ? provider : v.providers[0]!.id} model={mine ? model : ''} disabled={disabled} onChange={onChange} reload={load.reload} />}
      {value && mine === (place === 'mine') ? <Trial supervisor={{ ...supervisor, model: value }} /> : null}
    </div>
  )
}

function Local({ v, value, onChange, disabled, reload }: { v: DesktopSupervisor; value: string; onChange: (v: string) => void; disabled?: boolean; reload: () => Promise<void> }) {
  const found = v.local.flatMap((p) => p.models.map((m) => ({ id: `${p.id}:${m}`, label: `${m} (${p.name})` })))
  const here = found.some((m) => m.id === value)
  const kept = v.local.some((p) => value.startsWith(`${p.id}:`))
  if (!found.length && !kept)
    return (
      <p class="hint">
        {v.local.some((p) => p.running) ? t('gwc.sup.noModels') : t('gwc.sup.noLocal')}{' '}
        <Btn sm onClick={() => void reload()}>
          {t('gwc.sup.again')}
        </Btn>
      </p>
    )
  return (
    <>
      <select class="in" aria-label={t('gwc.sup.model')} disabled={disabled} value={kept ? value : ''} onChange={(e) => onChange(e.currentTarget.value)}>
        {kept ? null : <option value="">{t('gwc.sup.pick')}</option>}
        {kept && !here ? <option value={value}>{split(value)[1]}</option> : null}
        {found.map((m) => (
          <option key={m.id} value={m.id}>
            {m.label}
          </option>
        ))}
      </select>
      {kept && !here ? <p class="hint">{t('gwc.sup.gone')}</p> : null}
    </>
  )
}

function Provider(p: { v: DesktopSupervisor; provider: string; model: string; onChange: (v: string) => void; disabled?: boolean; reload: () => Promise<void> }) {
  const [provider, setProvider] = useState(p.provider)
  const [model, setModel] = useState(p.model)
  const [key, setKey] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const chosen = p.v.providers.find((x) => x.id === provider)!
  const save = async (secret: string) => {
    setBusy(true)
    setError(null)
    try {
      await consoleJson('PUT', `${PATH}/keys/${provider}`, { key: secret })
      setKey('')
      await p.reload()
    } catch (e) {
      setError(describe(e))
    } finally {
      setBusy(false)
    }
  }
  const use = (id: string, name: string) => name.trim() && p.onChange(`${id}:${name.trim()}`)
  return (
    <>
      <div class="inrow">
        <select
          class="in"
          aria-label={t('gwc.sup.provider')}
          disabled={p.disabled}
          value={provider}
          onChange={(e) => {
            setProvider(e.currentTarget.value)
            setModel('')
          }}
        >
          {p.v.providers.map((x) => (
            <option key={x.id} value={x.id}>
              {x.name}
            </option>
          ))}
        </select>
        <input class="in mono" aria-label={t('gwc.sup.model')} placeholder={EXAMPLES[provider]} maxLength={150} disabled={p.disabled} value={model} onInput={(e) => setModel(e.currentTarget.value)} onBlur={() => model !== p.model && use(provider, model)} />
      </div>
      {chosen.key ? (
        <p class="hint">
          <Tag tone="ok" dot>
            {t('gwc.sup.keyKept')}
          </Tag>{' '}
          <Btn sm busy={busy ? t('common.saving') : false} onClick={() => void save('')}>
            {t('gwc.sup.keyForget')}
          </Btn>
        </p>
      ) : (
        <form
          class="inrow"
          onSubmit={(e) => {
            e.preventDefault()
            void save(key)
          }}
        >
          <input class="in mono" type="password" autocomplete="off" aria-label={t('gwc.sup.key', { name: chosen.name })} placeholder={t('gwc.sup.key', { name: chosen.name })} value={key} onInput={(e) => setKey(e.currentTarget.value)} />
          <Btn sm type="submit" disabled={!key.trim()} busy={busy ? t('common.saving') : false}>
            {t('common.save')}
          </Btn>
        </form>
      )}
      {error ? <p class="hint bad">{error}</p> : null}
    </>
  )
}

type Answer = { stop?: boolean; reason?: string; seconds?: number; error?: 'key' | 'refused' | 'answer' | 'offline' }

/** A command to ask about, never run. */
function Trial({ supervisor }: { supervisor: GatewaySupervisor }) {
  const [command, setCommand] = useState('git push --force origin main')
  const [said, setSaid] = useState<Answer | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const ask = async () => {
    setBusy(true)
    setError(null)
    setSaid(null)
    try {
      setSaid(await consoleJson<Answer>('POST', `${PATH}/try`, { supervisor, command }))
    } catch (e) {
      setError(describe(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <>
      <form
        class="inrow"
        onSubmit={(e) => {
          e.preventDefault()
          void ask()
        }}
      >
        <input class="in mono" aria-label={t('gwc.sup.try.d')} maxLength={2000} value={command} onInput={(e) => setCommand(e.currentTarget.value)} />
        <Btn sm type="submit" disabled={!command.trim()} busy={busy ? t('gwc.sup.asking') : false}>
          {t('gwc.sup.try')}
        </Btn>
      </form>
      <p class="hint" aria-live="polite">
        {error ??
          (said?.error ? (
            <Tag tone="bad" dot>
              {t(`gwc.sup.e.${said.error}` as TextKey)}
            </Tag>
          ) : said ? (
            <>
              <Tag tone={said.stop ? 'bad' : 'ok'} dot>
                {t(said.stop ? 'gwc.sup.stops' : 'gwc.sup.lets')}
              </Tag>{' '}
              {said.reason} {t('gwc.sup.took', { n: String(said.seconds ?? 0) })}
            </>
          ) : (
            t('gwc.sup.try.d')
          ))}
      </p>
    </>
  )
}
