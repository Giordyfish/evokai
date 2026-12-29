/** Inline markup as a form: the cues the agents may write for the page, and the speech tags for expressive voices. */
import { t } from '../i18n'
import type { MarkupForm } from '../markup'
import { Field, Switch } from '../ui'

export function MarkupFields({ form, onChange }: { form: MarkupForm; onChange: (f: MarkupForm) => void }) {
  const set = (patch: Partial<MarkupForm>) => onChange({ ...form, ...patch })
  return (
    <div class="grid g2" style="gap:0 14px">
      <div>
        <Field label={t('limits.markupCues')} hint={t('limits.markupCuesHint')}>
          <Switch on={form.cueOn} onChange={(on) => set({ cueOn: on })} label={form.cueOn ? t('limits.markupOn') : t('limits.markupOff')} />
        </Field>
        {form.cueOn ? (
          <>
            <div class="grid g2" style="gap:0 10px">
              <Field label={t('limits.markupOpen')} id="mk-cue-open">
                <input id="mk-cue-open" class="in mono" value={form.cueOpen} onInput={(e) => set({ cueOpen: e.currentTarget.value })} />
              </Field>
              <Field label={t('limits.markupClose')} id="mk-cue-close">
                <input id="mk-cue-close" class="in mono" value={form.cueClose} onInput={(e) => set({ cueClose: e.currentTarget.value })} />
              </Field>
            </div>
            <Field label={t('limits.markupNames')} id="mk-cue-names" hint={t('limits.markupNamesHint')}>
              <input id="mk-cue-names" class="in mono" value={form.cueNames} onInput={(e) => set({ cueNames: e.currentTarget.value })} />
            </Field>
            <Field label={t('limits.markupFromModule')} hint={t('limits.markupFromModuleHint')}>
              <div class="grid g2" style="gap:0 10px">
                <input class="in mono" value={form.cueModule} placeholder={t('limits.markupModulePh')} aria-label={t('limits.markupModulePh')} onInput={(e) => set({ cueModule: e.currentTarget.value })} />
                <input class="in mono" value={form.cueParam} placeholder={t('limits.markupParamPh')} aria-label={t('limits.markupParamPh')} onInput={(e) => set({ cueParam: e.currentTarget.value })} />
              </div>
            </Field>
          </>
        ) : null}
      </div>
      <div>
        <Field label={t('limits.markupSpeech')} hint={t('limits.markupSpeechHint')}>
          <Switch on={form.speechOn} onChange={(on) => set({ speechOn: on })} label={form.speechOn ? t('limits.markupOn') : t('limits.markupOff')} />
        </Field>
        {form.speechOn ? (
          <>
            <div class="grid g2" style="gap:0 10px">
              <Field label={t('limits.markupOpen')} id="mk-sp-open">
                <input id="mk-sp-open" class="in mono" value={form.speechOpen} onInput={(e) => set({ speechOpen: e.currentTarget.value })} />
              </Field>
              <Field label={t('limits.markupClose')} id="mk-sp-close">
                <input id="mk-sp-close" class="in mono" value={form.speechClose} onInput={(e) => set({ speechClose: e.currentTarget.value })} />
              </Field>
            </div>
            <Field label={t('limits.markupNames')} id="mk-sp-names" hint={t('limits.markupNamesHint')}>
              <input id="mk-sp-names" class="in mono" value={form.speechNames} onInput={(e) => set({ speechNames: e.currentTarget.value })} />
            </Field>
          </>
        ) : null}
      </div>
    </div>
  )
}
