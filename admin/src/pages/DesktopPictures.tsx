/** The reading of pictures on Evokai Desktop's Protection page: the switch, and the download of what reads them. */
import type { DesktopProtection } from '@client/core/types'
import { bytes } from '../format'
import { t } from '../i18n'
import { Bar, Btn, Panel, Switch } from '../ui'

export function PicturesPanel({ p, by, busy, put }: { p: DesktopProtection['pictures']; by: string | null; busy: boolean; put: (on: boolean) => Promise<void> }) {
  return (
    <Panel title={t('dk.pictures')}>
      <div class="dkswitch">
        <Switch on={p.on} disabled={busy || by !== null} aria={t('dk.pictures.on')} onChange={(on) => void put(on)} />
        <div>
          <b>{t('dk.pictures.on')}</b>
          <p class="hint">{t('dk.pictures.hint')}</p>
          <p class="hint">{t('dk.pictures.chats')}</p>
          {!p.on && !p.ready && !by ? <p class="hint">{t('dk.pictures.get', { size: bytes(p.size) })}</p> : null}
        </div>
      </div>
      {p.on && !p.ready ? (
        <div class="dkmodel" role="status">
          {p.downloading ? (
            <>
              <Bar value={(p.done / p.size) * 100} />
              <p class="hint">{t('dk.pictures.getting', { done: bytes(p.done), size: bytes(p.size) })}</p>
            </>
          ) : (
            <p class="callout warn">
              <span>{t('dk.pictures.failed', { why: p.error || '?' })}</span>
              {by ? null : (
                <span class="x">
                  <Btn sm disabled={busy} onClick={() => void put(true)}>
                    {t('dk.model.retry')}
                  </Btn>
                </span>
              )}
            </p>
          )}
        </div>
      ) : null}
    </Panel>
  )
}
