import { initialState, reduce } from '../src/browser/store'
import type { SessionConversation } from '../src/core/types'

const conversation = (events: object[], turnId = 't1'): SessionConversation =>
  ({
    messages: [
      { id: 'm1', turnId, role: 'user', text: 'Hi', events: [], feedback: null },
      { id: 'm2', turnId, role: 'assistant', text: 'Hello', events: [{ type: 'text', delta: 'Hello' }, ...events], feedback: null },
    ],
    pending: null,
    lastSeq: 0,
    runningTurnId: null,
  }) as unknown as SessionConversation

describe('follow-ups in the state', () => {
  const part = { type: 'follow_ups', items: ['And then?', 3] }

  test('come back with a reloaded conversation, and add nothing to the answer', () => {
    const s = reduce(initialState('c'), { type: 'loaded', conversation: conversation([part]) })
    expect(s.followUps).toEqual({ turnId: 't1', items: ['And then?'] })
    expect(s.messages[1]!.parts).toEqual([{ kind: 'text', text: 'Hello' }])
  })

  test('survive a reload that does not have them yet, for the same answer only', () => {
    let s = reduce(initialState('c'), { type: 'loaded', conversation: conversation([]) })
    expect(s.followUps).toBeNull()
    s = reduce(s, { type: 'followUps', turnId: 't1', items: ['Next?'] })
    s = reduce(s, { type: 'loaded', conversation: conversation([]) })
    expect(s.followUps?.items).toEqual(['Next?'])
    expect(reduce(s, { type: 'loaded', conversation: conversation([], 't2') }).followUps).toBeNull()
  })

  test('are dropped when the conversation goes on, and never belong to an older answer', () => {
    let s = reduce(initialState('c'), { type: 'loaded', conversation: conversation([part]) })
    s = reduce(s, { type: 'user', local: 'l1', text: 'More' })
    expect(s.followUps).toBeNull()
    expect(reduce(s, { type: 'followUps', turnId: 't1', items: ['Late'] }).followUps).toBeNull()
  })
})
