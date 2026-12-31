import { shownOf } from '../src/component'

test('a component of an answer keeps what the service says it may load, and nothing else by itself', () => {
  const event = { type: 'component', id: 'cmp_1', component: 'image', props: { url: 'https://a.example/x.jpg' }, text: 'A plate', seq: 3 }
  expect(shownOf(event)).toEqual({ id: 'cmp_1', component: 'image', props: event.props, text: 'A plate' })
  expect(shownOf({ ...event, load: ['https://a.example/x.jpg'] }).load).toEqual(['https://a.example/x.jpg'])
  expect(shownOf({ id: 'cmp_2', component: 'box' })).toEqual({ id: 'cmp_2', component: 'box', props: {}, text: '' })
})
