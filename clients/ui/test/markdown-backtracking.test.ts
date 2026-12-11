// The chat renders a model's answer: hostile Markdown must not freeze the page (CodeQL ReDoS).
import { inline } from '../src/markdown'

const N = 20_000

function fast(run: () => unknown): void {
  const started = performance.now()
  run()
  // Before the fix 8,000 backticks took 36 s; linear, a few milliseconds.
  expect(performance.now() - started).toBeLessThan(1000)
}

describe('inline Markdown on hostile input', () => {
  test.each([['backticks', '`'.repeat(N)], ['brackets', '['.repeat(5 * N)]])(
    '%s',
    (_name, text) => fast(() => inline(text)),
  )

  test('code spans and links still render', () => {
    const out = inline('run `npm i` or ``a ` b`` and see [docs](https://x.test/d)')
    const kinds = out.filter((x) => typeof x !== 'string').map((x) => (x as { type: string }).type)
    expect(kinds).toEqual(['code', 'code', 'a'])
  })
})
