/**
 * The keys of applications a console user made that still work (deployment owners). They belong to the application:
 * they do not end when that person leaves, so an owner looks at them here and revokes the ones that should.
 */
import { useState } from 'preact/hooks'

import type { ConsoleUser, KeysMade, UserKeys } from '@client/core/types'
import { consoleJson, describe } from '../api'
import { ago, dateTime } from '../format'
import { t, tn } from '../i18n'
import { toast } from '../magic'
import { useLoad } from '../state'
import { Btn, Modal } from '../ui'
import { Loads } from './common'

const base = (u: ConsoleUser) => `/v1/console/users/${encodeURIComponent(u.id)}/keys`

export const keysMade = () => consoleJson<KeysMade>('GET', '/v1/console/keys-made')

export function MadeKeys({ u, onClose, onChange }: { u: ConsoleUser; onClose: () => void; onChange: () => Promise<void> }) {
  const load = useLoad(() => consoleJson<UserKeys>('GET', base(u)), [u.id])
  const [arming, setArming] = useState('')
  const [busy, setBusy] = useState('')
  const title = t('made.title', { name: u.name || u.email })
  const revoke = async (id: string) => {
    if (arming !== id) {
      setArming(id)
      return
    }
    setBusy(id)
    try {
      await consoleJson('DELETE', `${base(u)}/${encodeURIComponent(id)}`)
      toast(t('keys.revoked'), '', null)
      await Promise.all([load.reload(), onChange()])
    } catch (err) {
      toast(t('access.notChanged'), describe(err), null)
    } finally {
      setBusy('')
      setArming('')
    }
  }
  return (
    <Modal label={title} onClose={onClose} cls="dlg gwrdlg wide">
      <h2>{title}</h2>
      <p class="hint">{t('made.sub')}</p>
      <Loads load={load} what={title}>
        {(v) => (
          <>
            {v.items.length ? (
              <div class="wx">
                <table class="tbl">
                  <thead>
                    <tr>
                      <th>{t('made.key')}</th>
                      <th>{t('made.application')}</th>
                      <th>{t('keys.created')}</th>
                      <th>{t('keys.lastUsed')}</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {v.items.map((k) => (
                      <tr key={k.id}>
                        <td>
                          {k.label || t(`made.kind.${k.kind}`)}
                          <div class="s mono">
                            evk_{k.kind}_{k.prefix}
                          </div>
                        </td>
                        <td>{k.application}</td>
                        <td class="s" title={dateTime(k.createdAt)}>
                          {ago(k.createdAt)}
                        </td>
                        <td class="s" title={k.lastUsedAt ? dateTime(k.lastUsedAt) : undefined}>
                          {k.lastUsedAt ? ago(k.lastUsedAt) : t('made.never')}
                        </td>
                        <td class="r">
                          <Btn sm kind="ghost danger" busy={busy === k.id ? t('common.saving') : false} onClick={() => void revoke(k.id)}>
                            {t(arming === k.id ? 'made.sure' : 'keys.revoke')}
                          </Btn>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p class="hint">{t('made.none')}</p>
            )}
            {v.gateway ? <p class="hint">{tn('made.gateway', v.gateway)}</p> : null}
          </>
        )}
      </Loads>
      <div class="acts">
        <Btn onClick={onClose}>{t('common.close')}</Btn>
      </div>
    </Modal>
  )
}
