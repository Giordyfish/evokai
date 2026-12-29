import { mailboxText, skippedText } from '../src/mailbox'

describe('a mailbox a workflow watches', () => {
  const watch = {
    status: 'ok' as const, errorCode: null, error: null, failingSince: null, checkedAt: null, lastMessageAt: null,
    nextAt: null, started: 0, skipped: {}, notice: null, noticeAt: null, since: null,
  }
  it('says what to do when it is not read', () => {
    expect(mailboxText(null).tone).toBe('')
    expect(mailboxText(watch).tone).toBe('ok')
    expect(mailboxText({ ...watch, status: 'held' }).tone).toBe('warn')
    const down = mailboxText({ ...watch, status: 'error', errorCode: 'login', error: 'login refused' })
    expect(down.tone).toBe('bad')
    expect(down.why).toBeTruthy()
    expect(mailboxText({ ...watch, status: 'error', errorCode: 'odd' }).why).toBeTruthy()
  })
  it('counts what started nothing, most frequent first', () => {
    expect(skippedText({ ...watch, skipped: { own: 1, list: 4, odd: 2 } })).toBe('newsletters 4, odd 2, its own 1')
  })
})
