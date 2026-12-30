/**
 * What Evokai did to a message, shown where the person wrote it: each value it hid, reported or was
 * told to send is coloured in the message, with a line beneath, and the values it put back are
 * coloured in the answer. Only the drawing changes: what Claude Code stores and sends stays the same.
 *
 * Evokai Desktop writes this folder and names it in `CLAUDE_CODE_PLUGIN_DIRS`. The values come from
 * Evokai on this computer, which gets back the very text it is asked about: nothing leaves it.
 */
import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'

type Item = { value: string; token: string; how: 'hidden' | 'seen' | 'sent' }
/** `line` is what goes beneath the message; `wait`: a control stops it, and the person may still decide. */
type Marks = { items: Item[]; line: string; wait?: boolean }

const NONE: Marks = { items: [], line: '' }
const ICON = { hidden: '🔒', seen: '👀', sent: '⚠️' } as const
const COLOR = {
  hidden: { color: '#ffffff', backgroundColor: '#6a3df0' },
  seen: { color: '#1c1a10', backgroundColor: '#e3b341' },
  sent: { color: '#1c1a10', backgroundColor: '#e3b341' },
} as const
/** A longer message keeps Claude Code's own drawing, with the line beneath. */
const LONGEST = 4000
const KEPT = 400
const turns = atom({ plugin: 'evokai', key: 'turns' } as const, 0)

type Piece = { text: string; item?: Item }

const pieces = (text: string, items: readonly Item[]): Piece[] => {
  const out: Piece[] = []
  let rest = text
  while (rest) {
    let first: { at: number; item: Item } | undefined
    for (const item of items) {
      const at = item.value ? rest.indexOf(item.value) : -1
      if (at >= 0 && (!first || at < first.at || (at === first.at && item.value.length > first.item.value.length))) first = { at, item }
    }
    if (!first) return [...out, { text: rest }]
    if (first.at) out.push({ text: rest.slice(0, first.at) })
    out.push({ text: first.item.value, item: first.item })
    rest = rest.slice(first.at + first.item.value.length)
  }
  return out
}

/** Values in an answer, as markdown code: outside the code it already has, where a mark would become part of it. */
const inAnswer = (text: string, items: readonly Item[]): string =>
  text
    .split(/(```[\s\S]*?(?:```|$)|`[^`\n]*`|\]\([^)\n]*\)|<[^>\n]*>)/)
    .map((part, i) =>
      i % 2
        ? part
        : pieces(part, items)
            .map(p => (p.item && !p.text.includes('\n') ? '`' + p.text + '`' : p.text))
            .join(''),
    )
    .join('')

export const register: Register = on => {
  const known = new Map<string, Marks>()
  const hidden = new Map<string, Item>()
  let isInteractive = false

  const remember = (text: string, marks: Marks) => {
    known.delete(text)
    known.set(text, marks)
    for (const item of marks.items) if (item.how === 'hidden') hidden.set(item.value, item)
    for (const map of [known, hidden]) while (map.size > KEPT) map.delete(map.keys().next().value!)
    return marks
  }

  on('session.start', ($, e, next) => {
    isInteractive = e.isInteractive
    return next(e)
  })

  on('prompt.submit', async ($, e, next) => {
    // Before the message goes: the answer then does not say again what the message already shows.
    if (isInteractive && !e.isMeta && !e.command) remember(e.text, await ask($, e.text, true))
    return next(e)
  })

  on('turn.complete', async ($, e, next) => {
    let waited = false
    for (const [text, marks] of known) if (marks.wait) waited = known.delete(text) || waited
    if (waited) await update($, turns, n => n + 1)
    return next(e)
  })

  on('ui.render', { component: 'UserMessage' }, async ($, e, next) => {
    const { text, origin } = e.props
    if (origin.kind === 'task-notification' || !text.trim()) return next(e)
    await read($, turns)
    const marks = known.get(text) ?? remember(text, await ask($, text, false))
    if (!marks.line) return next(e)
    const { Box, Text } = $.ui.resolve(e)
    const isPlain = e.surface === 'terminal' && text.length <= LONGEST
    return (
      <Box flexDirection="column">
        {isPlain ? (
          <Box backgroundColor="userMessageBackground">
            <Text>
              {'❯ '}
              {pieces(text, marks.items).map(p => (p.item ? <Text {...COLOR[p.item.how]}>{` ${ICON[p.item.how]} ${p.text} `}</Text> : p.text))}
            </Text>
          </Box>
        ) : (
          await next(e)
        )}
        <Text>
          {'  '}
          <Text color="#a78bfa" bold>
            🪄 Evokai
          </Text>
          <Text dimColor>{` · ${marks.line}`}</Text>
        </Text>
      </Box>
    )
  })

  on('ui.render', { component: 'AssistantMessage' }, ($, e, next) => {
    if (!hidden.size) return next(e)
    const text = inAnswer(e.props.text, [...hidden.values()])
    return next(text === e.props.text ? e : { ...e, props: { ...e.props, text } })
  })
}

/** What Evokai does to a text. When it does not answer the message is drawn as always, and the answer says it. */
async function ask($: EngineInterface, text: string, shown: boolean): Promise<Marks> {
  try {
    const base = await $.env.get('ANTHROPIC_BASE_URL')
    const lines = ((await $.env.get('ANTHROPIC_CUSTOM_HEADERS')) ?? '').split('\n')
    const key = lines.find(x => x.toLowerCase().startsWith('x-evokai-key:'))?.slice(13).trim()
    if (!key || !base || !/^http:\/\/127\.0\.0\.1:\d+\/.*gw\/anthropic$/.test(base)) return NONE
    const answer = await $.http.fetch(base.replace(/anthropic$/, 'marks'), {
      method: 'POST',
      headers: { 'content-type': 'application/json', 'x-evokai-key': key },
      body: JSON.stringify({ text, shown }),
      timeoutMs: 4000,
    })
    return answer.ok ? (JSON.parse(answer.text) as Marks) : NONE
  } catch {
    return NONE
  }
}
