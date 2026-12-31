/** The files of a company skill as somebody reads them before a yes: what it can run first, then every text. */
import { useState } from 'preact/hooks'

import type { CompanySkillFile, CompanySkillRuns } from '@client/core/types'
import { t, tn } from '../i18n'
import { Pick } from '../pop'

export const runsSomething = (r: CompanySkillRuns): boolean => r.scripts.length + r.commands.length + r.grants.length > 0

export function SkillReader({ files, runs }: { files: CompanySkillFile[]; runs: CompanySkillRuns }) {
  const [path, setPath] = useState(files[0]?.path ?? '')
  const file = files.find((f) => f.path === path) ?? files[0]
  return (
    <>
      {runsSomething(runs) ? (
        <div class="callout warn" role="note">
          <div>
            <b>{t('csk.runs')}</b>
            <ul class="dkbul">
              {runs.scripts.length ? (
                <li>
                  {tn('csk.scripts', runs.scripts.length)} {runs.scripts.join(', ')}
                </li>
              ) : null}
              {runs.commands.length ? (
                <li>
                  {t('csk.commands')}
                  {runs.commands.map((c, i) => (
                    <pre key={i} class="mono skrun">
                      {c}
                    </pre>
                  ))}
                </li>
              ) : null}
              {runs.grants.length ? (
                <li>
                  {t('csk.grants')}
                  {runs.grants.map((c) => (
                    <pre key={c} class="mono skrun">
                      {c}
                    </pre>
                  ))}
                </li>
              ) : null}
            </ul>
          </div>
        </div>
      ) : (
        <p class="hint">{t('csk.runsNothing')}</p>
      )}
      {files.length > 1 ? <Pick label={t('csk.files')} value={file?.path ?? ''} options={files.map((f) => ({ value: f.path, label: f.path }))} onChange={setPath} /> : null}
      {file ? (
        <pre class="mono sktext" tabIndex={0} aria-label={file.path}>
          {file.content}
        </pre>
      ) : null}
    </>
  )
}
