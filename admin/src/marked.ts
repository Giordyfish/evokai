/** What stands out in an agent's instructions while they are written. */

const escape = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

/** The parts of the instructions that mean something: a heading, a template tag, a tool of the agent. */
export function marked(text: string, tools: string[]): Array<{ text: string; kind: '' | 'h' | 'tag' | 'tool' }> {
  const names = tools.length ? `|(?<![\\w-])(?:${[...tools].sort((a, b) => b.length - a.length).map(escape).join('|')})(?![\\w-])` : ''
  const re = new RegExp(`(^#{1,6} .*$)|(\\{\\{[\\s\\S]*?\\}\\}|\\{%[\\s\\S]*?%\\})${names}`, 'gm')
  const out: ReturnType<typeof marked> = []
  let at = 0
  for (const m of text.matchAll(re)) {
    if (m.index > at) out.push({ text: text.slice(at, m.index), kind: '' })
    out.push({ text: m[0], kind: m[1] ? 'h' : m[2] ? 'tag' : 'tool' })
    at = m.index + m[0].length
  }
  if (at < text.length) out.push({ text: text.slice(at), kind: '' })
  return out
}
