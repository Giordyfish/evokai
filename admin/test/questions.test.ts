/** The questions nobody could answer: which list is open, the reasons in words, the file a draft becomes. */
import { setLocale } from '../src/i18n'
import { draftFile, groupTitle, signalsText, statusOf } from '../src/questions'

beforeEach(() => setLocale('en'))

it('opens on the open ones, whatever the address says', () => {
  expect(statusOf(new URLSearchParams(''))).toBe('open')
  expect(statusOf(new URLSearchParams('status=solved'))).toBe('solved')
  expect(statusOf(new URLSearchParams('status=x'))).toBe('open')
})

it('says the reasons, the most frequent first', () => {
  expect(signalsText({ signals: { thumbs_down: 1, no_match: 3 } })).toBe('nothing found (3), thumbs down (1)')
  expect(signalsText({ signals: {} })).toBe('')
})

it('a group left with only its draft is called by the draft', () => {
  const draft = { title: 'Deliveries', text: 'x', base: null, savedAt: '', savedBy: '' }
  expect(groupTitle({ question: 'Do you deliver?', draft })).toBe('Do you deliver?')
  expect(groupTitle({ question: '', draft })).toBe('Deliveries')
  expect(groupTitle({ question: '', draft: { ...draft, title: '' } })).not.toBe('')
})

it('two groups with the same title never write the same file, one group always does', () => {
  const a = draftFile('11111111-aaaa', 'Mountain deliveries', 'Yes.\n')
  expect(a).toEqual({ filename: 'mountain-deliveries-11111111.md', text: '# Mountain deliveries\n\nYes.\n' })
  expect(draftFile('22222222-aaaa', 'Mountain deliveries', 'No.').filename).not.toBe(a.filename)
  expect(draftFile('11111111-aaaa', '', 'Yes.')).toEqual({ filename: 'case-11111111.md', text: 'Yes.\n' })
})
