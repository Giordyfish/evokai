/**
 * A page that keeps its list beside the thing being read: the resources of an application (knowledge, MCP servers,
 * skills, prompts) and the evals of its agents. Without an item in the address it opens the first one.
 */
import type { ComponentChildren } from 'preact'

import type { ConsoleApplication } from '@client/core/types'
import { Empty } from '../magic'
import { Back, Mark, Pane, Panes, Row, useKeys } from '../panes'
import { appHref, go, type Loaded, type Tab } from '../state'
import { Btn, Icon, type IconName } from '../ui'
import { Loads } from './common'
import { t } from '../i18n'

export interface ShelfItem {
  name: string
  /** Its stable id, which an address may carry in place of the name. */
  id?: string
  title?: string
  lead: ComponentChildren
  /** The small line above the title, and what stands at its right. */
  top?: ComponentChildren
  meta?: ComponentChildren
  metaTone?: 'warn' | 'bad'
}

export function Shelf<T>(p: {
  app: ConsoleApplication
  tab: Tab
  /** The item in the address: its name or its id, `new`, or none. */
  id: string | null
  load: Loaded<T>
  label: string
  what: string
  items: (data: T) => ShelfItem[]
  /** The words of the button that adds one, and its mark; none when the page adds nothing. */
  add?: string
  icon: IconName
  empty: { title: string; text: string }
  missing: (name: string) => string
  children: (data: T, name: string) => ComponentChildren
}) {
  const items = p.load.data === undefined ? [] : p.items(p.load.data)
  const now = p.id === 'new' ? 'new' : p.id ? (items.find((x) => x.name === p.id || x.id === p.id)?.name ?? null) : (items[0]?.name ?? null)
  const move = (n: number) => {
    const to = items[items.findIndex((x) => x.name === now) + n]
    if (to) go(appHref(p.app.slug, p.tab, to.name))
  }
  useKeys({ j: () => move(1), k: () => move(-1) })
  const home = appHref(p.app.slug, p.tab)
  const newHref = appHref(p.app.slug, p.tab, 'new')
  const add = p.add ? (
    <Btn kind="pri" href={newHref}>
      {p.add}
    </Btn>
  ) : null
  if (p.load.data === undefined || (!items.length && !p.id))
    return (
      <Panes cls="solo">
        <Pane kind="main" label={p.label}>
          <Loads load={p.load} what={p.what} panel={false}>
            {() => (
              <Empty action={add}>
                <b>{p.empty.title}</b>
                <br />
                {p.empty.text}
              </Empty>
            )}
          </Loads>
        </Pane>
      </Panes>
    )
  return (
    <Panes open={p.id !== null}>
      <Pane
        kind="list"
        label={p.label}
        cls="slim"
        foot={
          p.add ? (
            <a class="lnk" href={newHref}>
              <Icon name="add" />
              {p.add}
            </a>
          ) : undefined
        }
      >
        {now === 'new' ? (
          <Row on href={newHref} lead={<Mark icon={p.icon} tone="vi" size={30} />} top={t('common.new')}>
            {p.add}
          </Row>
        ) : null}
        {items.map((x) => (
          <Row key={x.name} on={x.name === now} href={appHref(p.app.slug, p.tab, x.name)} lead={x.lead} top={x.top} meta={x.meta} metaTone={x.metaTone}>
            {x.title || x.name}
          </Row>
        ))}
      </Pane>
      <Pane kind="main" label={now && now !== 'new' ? now : p.label}>
        <div class="sheet page">
          <Back onClick={() => go(home)} label={t('td.back')} />
          {now ? (
            p.children(p.load.data, now)
          ) : (
            <Empty>
              <b>{p.missing(p.id!)}</b>
            </Empty>
          )}
        </div>
      </Pane>
    </Panes>
  )
}
