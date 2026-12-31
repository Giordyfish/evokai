/** The steps of a process, one under the other: `steps` and the longer shipments. */
import type { VNode } from 'preact'

import { Ic, useKit } from './kit'

export interface Step {
  label: string
  note?: string
  state?: 'done' | 'current' | 'todo'
}

export function StepList({ steps }: { steps: Step[] }): VNode {
  const { w } = useKit()
  return (
    <ol class="c-steps">
      {steps.map((x, i) => {
        const state = x.state ?? 'todo'
        return (
          <li key={i} data-s={state} {...(state === 'current' ? { 'aria-current': 'step' } : {})}>
            <span class="c-dot" aria-hidden="true">
              {state === 'done' ? <Ic d="check" size={12} /> : state === 'current' ? <i /> : null}
            </span>
            <div>
              <p class="c-t">
                {x.label}
                <span class="c-sr"> ({w.stepStates[state]})</span>
              </p>
              {x.note ? <p class="c-s">{x.note}</p> : null}
            </div>
          </li>
        )
      })}
    </ol>
  )
}
