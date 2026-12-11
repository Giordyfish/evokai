// Regexes over text a model or a person writes stay linear on hostile input (CodeQL ReDoS).
import { joinUrl } from '../src/core/http'
import { speakable } from '../src/browser/speech'

const N = 50_000

function fast(run: () => unknown): void {
  const started = performance.now()
  run()
  // Quadratic, these inputs took seconds; linear, a few milliseconds.
  expect(performance.now() - started).toBeLessThan(1000)
}

describe('linear on hostile input', () => {
  test.each([['![', '!['.repeat(N)], ['[\\', '[\\'.repeat(N)], ['long word', '*' + 'a'.repeat(N)]])(
    'speakable: %s',
    (_name, text) => fast(() => speakable(text, 'en')),
  )

  test('speakable keeps link text, drops images and still redacts e-mails', () => {
    const said = speakable('See ![chart](https://x.test/c.png) the [price list](https://x.test/p), mail a.b@shop.it', 'en')
    expect(said).toContain('the price list')
    expect(said).not.toContain('chart')
    expect(said).not.toContain('a.b@shop.it')
  })

  test('joinUrl on a long run of slashes', () => {
    fast(() => joinUrl('https://x.test' + '/'.repeat(4 * N) + 'x', '/v1'))
    expect(joinUrl('https://x.test/agent//', '//v1/session')).toBe('https://x.test/agent/v1/session')
  })
})
