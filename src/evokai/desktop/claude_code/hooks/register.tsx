/**
 * What Evokai did to a message, shown where the person wrote it: each value it hid, reported or was
 * told to send is coloured in the message, with a line beneath, and the values it put back are
 * coloured in the answer, with a lock. Only the drawing changes: what Claude Code stores and sends stays the same.
 *
 * Evokai Desktop writes this folder and names it in `CLAUDE_CODE_PLUGIN_DIRS`. The values come from
 * Evokai on this computer, which gets back the very text it is asked about: nothing leaves it.
 */
import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'

/** `show` is how a secret is written: by its ends. */
type Item = { value: string; show?: string; token: string; how: 'hidden' | 'seen' | 'sent' | 'stopped' }
/**
 * `line` is what goes beneath the message. `wait`: a control stops it and the person may still decide; the rest is
 * how it looks once they did not send it.
 */
type Marks = { items: Item[]; line: string; wait?: boolean }

const NONE: Marks = { items: [], line: '' }
const ICON = { hidden: '🔒', seen: '👀', sent: '⚠️', stopped: '✋' } as const
const COLOR = {
  hidden: { color: '#ffffff', backgroundColor: '#6a3df0' },
  seen: { color: '#1c1a10', backgroundColor: '#e3b341' },
  sent: { color: '#1c1a10', backgroundColor: '#e3b341' },
  stopped: { color: '#ffffff', backgroundColor: '#b3261e' },
} as const
const VIOLET = '#a78bfa'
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

/** A paragraph with nothing for markdown to draw: it can be drawn here, word by word. */
const isPlainText = (text: string): boolean => !/[`*_#<>|~\\[\]]|^\s*(?:[-+]|\d+[.)])\s|^\s{4}|https?:/m.test(text)

/** Whether an answer reads the same cut at its blank lines: no nested code, no lists in lists, no links written apart. */
const isCuttable = (text: string): boolean => !/~~~|````|^[ \t]+\S|^\[[^\]\n]+\]:|\]\[/m.test(text)

/** An answer cut at its blank lines, its code blocks whole. */
const paragraphs = (text: string): string[] =>
  text
    .split(/(```[\s\S]*?(?:```|$))/)
    .flatMap((part, i) => (i % 2 ? [part] : part.split(/\n{2,}/)))
    .map(part => part.replace(/^\n+|\s+$/g, ''))
    .filter(part => part)

/** Code (between fences, indented, in a line), where links go, and tags. */
const KEPT_AS_IS =
  /(`{3,}|~{3,})[\s\S]*?(?:\1|$)|(?:^|\n)(?: {4}|\t)[^\n]*|(?<!`)(`+)(?!`)[^\n]*?(?<!`)\2(?!`)|\]\([^)\n]*\)|<[^>\n]*>/g

/** Evokai's own line already has a lock before each value: the one drawn takes its place. */
const unlocked = (parts: readonly Piece[]): Piece[] =>
  parts.map((p, i) => (!p.item && parts[i + 1]?.item ? { text: p.text.replace(/🔒[\u2060\s]*$/u, '') } : p))

/** Values in the rest of an answer, as markdown code: outside the code it already has, where a mark would become part of it. */
const inAnswer = (text: string, items: readonly Item[]): string => {
  const drawn = (part: string) =>
    unlocked(pieces(part, items))
      .map(p => (p.item && !p.text.includes('\n') ? `${ICON.hidden} \`${p.text}\`` : p.text))
      .join('')
  let out = ''
  let at = 0
  for (const kept of text.matchAll(KEPT_AS_IS)) {
    out += drawn(text.slice(at, kept.index)) + kept[0]
    at = kept.index + kept[0].length
  }
  return out + drawn(text.slice(at))
}

/** A message Claude Code draws by itself, a stopped secret by its ends. */
const masked = (text: string, items: readonly Item[]): string =>
  pieces(text, items)
    .map(p => (p.item?.how === 'stopped' ? (p.item.show ?? '•••') : p.text))
    .join('')

export const register: Register = on => {
  const known = new Map<string, Marks>()
  const hidden = new Map<string, Item>()
  let isInteractive = false
  let settledAt = 0

  const remember = (text: string, marks: Marks) => {
    known.delete(text)
    known.set(text, marks)
    for (const item of marks.items) {
      if (item.how === 'hidden') hidden.set(item.value, item)
      else hidden.delete(item.value) // sent as it is: no lock in the answer
    }
    for (const map of [known, hidden]) while (map.size > KEPT) map.delete(map.keys().next().value!)
    return marks
  }

  on('session.start', ($, e, next) => {
    isInteractive = e.isInteractive
    return next(e)
  })

  on('prompt.submit', async ($, e, next) => {
    // Before the message goes: the answer then does not say again what the message already shows.
    if (isInteractive && !e.isMeta && !e.command) {
      remember(e.text, { ...NONE, wait: true }) // it is drawn at once: nothing is known yet
      const marks = remember(e.text, await ask($, e.text, true))
      if (marks.line && !marks.wait) await update($, turns, n => n + 1)
    }
    return next(e)
  })

  on('turn.complete', async ($, e, next) => {
    if (await settle($, known, remember)) await update($, turns, n => n + 1)
    return next(e)
  })

  on('ui.render', { component: 'UserMessage' }, async ($, e, next) => {
    const { text, origin } = e.props
    if (origin.kind === 'task-notification' || !text.trim()) return next(e)
    await read($, turns)
    // A message of a conversation opened again: nobody knows any more whether it was stopped.
    let marks = known.get(text)
    if (!marks) {
      const again = await askAgain($, text)
      marks = known.get(text) ?? remember(text, again)
    }
    if (!marks.line || marks.wait) return next(e)
    const { Box, Text } = $.ui.resolve(e)
    const isPlain = e.surface === 'terminal' && text.length <= LONGEST
    return (
      <Box flexDirection="column">
        {isPlain ? (
          <Box backgroundColor="userMessageBackground">
            <Text>
              {'❯ '}
              {pieces(text, marks.items).map(p => (p.item ? <Text {...COLOR[p.item.how]}>{`${ICON[p.item.how]} ${p.item.how === 'stopped' ? (p.item.show ?? '•••') : p.text}`}</Text> : p.text))}
            </Text>
          </Box>
        ) : (
          await next({ ...e, props: { ...e.props, text: masked(text, marks.items) } })
        )}
        <Text>
          {'  '}
          <Text color={VIOLET} bold>
            🪄 Evokai
          </Text>
          <Text dimColor>{` · ${marks.line}`}</Text>
        </Text>
      </Box>
    )
  })

  on('ui.render', { component: 'AssistantMessage' }, async ($, e, next) => {
    // Its message was decided, or there would be no answer. One in the queue still waits: it is not asked at every word.
    if (Date.now() - settledAt > 1500 && [...known.values()].some(marks => marks.wait)) {
      settledAt = Date.now()
      await settle($, known, remember)
    }
    const items = [...hidden.values()].filter(item => e.props.text.includes(item.value))
    if (!items.length) return next(e)
    const parts = paragraphs(e.props.text)
    const isDrawn = (part: string) => isPlainText(part) && items.some(item => part.includes(item.value))
    if (e.surface !== 'terminal' || e.props.isSummary || !isCuttable(e.props.text) || !parts.some(isDrawn))
      return next({ ...e, props: { ...e.props, text: inAnswer(e.props.text, items) } })
    const { Box, Text, Markdown } = $.ui.resolve(e)
    return (
      <Box flexDirection="row" marginTop={1}>
        <Text>{e.props.isFirstOfReply ? '● ' : '  '}</Text>
        <Box flexDirection="column" flexGrow={1} flexShrink={1} gap={1}>
          {parts.map(part =>
            isDrawn(part) ? (
              <Text>
                {unlocked(pieces(part, items)).map(p =>
                  p.item ? (
                    <Text color={VIOLET}>
                      {`${ICON.hidden} `}
                      <Text underline>{p.text}</Text>
                    </Text>
                  ) : (
                    p.text
                  ),
                )}
              </Text>
            ) : (
              <Markdown text={inAnswer(part, items)} />
            ),
          )}
        </Box>
      </Box>
    )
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

/** Evokai says how each message ended; one it has not decided yet (in the queue) keeps waiting. */
async function settle($: EngineInterface, known: Map<string, Marks>, remember: (text: string, marks: Marks) => Marks): Promise<number> {
  const waiting = [...known].filter(([, marks]) => marks.wait)
  for (const [text] of waiting) remember(text, await ask($, text, false))
  return waiting.length
}

async function askAgain($: EngineInterface, text: string): Promise<Marks> {
  const marks = await ask($, text, false)
  return marks.wait ? NONE : marks
}
