import { describe, expect, test } from 'vitest'
import { agentInherits, appInherits, linesOf, msOf, waitValue } from '../src/waitPhrases'

describe('wait phrases settings', () => {
  test('only what a level sets is saved; nothing set saves null', () => {
    expect(waitValue(null)).toBeNull()
    expect(waitValue({ enabled: null, repeat_ms: null, phrases: { it: ['  ', ''] } })).toBeNull()
    expect(waitValue({ enabled: false, quiet_ms: 0, phrases: { it: [' Un attimo. ', 'Un attimo.'], en: [] } })).toEqual({
      enabled: false,
      quiet_ms: 0,
      phrases: { it: ['Un attimo.'] },
    })
  })

  test('seconds as typed, with a comma or a point', () => {
    expect(msOf('')).toBeNull()
    expect(msOf('2,5')).toBe(2500)
    expect(msOf('4.5')).toBe(4500)
    expect(msOf('-1')).toBe('bad')
    expect(msOf('soon')).toBe('bad')
    expect(linesOf('Uno.\n\n  Due. \n')).toEqual(['Uno.', 'Due.'])
  })

  test("an agent inherits its application's settings over the deployment's", () => {
    const waitPhrasesDefault = {
      enabled: true,
      answer_after_ms: 4500,
      tool_after_ms: 2500,
      repeat_ms: 10000,
      quiet_ms: 3000,
      phrases: { it: ['Un attimo.'], en: ['One moment.'] },
    }
    expect(appInherits({ waitPhrasesDefault })).toEqual(waitPhrasesDefault)
    const got = agentInherits({ waitPhrasesDefault, wait_phrases: { repeat_ms: 6000, phrases: { it: ['Un momento.'] } } })
    expect(got.repeat_ms).toBe(6000)
    expect(got.answer_after_ms).toBe(4500)
    expect(got.phrases).toEqual({ it: ['Un momento.'], en: ['One moment.'] })
    expect(agentInherits({ waitPhrasesDefault, wait_phrases: { enabled: false } }).enabled).toBe(false)
    // An older service without the field: the built-in defaults.
    expect(appInherits({}).repeat_ms).toBe(10000)
  })
})
