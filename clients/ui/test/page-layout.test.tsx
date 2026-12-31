import { defineElements, type EvokaiChatElement } from '../src/elements'
import { fakeEvokai, tick } from './fake'

defineElements()

test('the chat as a page is open at once, and nothing closes it', async () => {
  const f = fakeEvokai([])
  localStorage.setItem('evokai.layout', JSON.stringify({ layout: 'side' }))
  document.body.innerHTML = '<evokai-chat layout="page"></evokai-chat>'
  const el = document.querySelector('evokai-chat') as EvokaiChatElement
  el.fetcher = f.fetch
  el.getToken = async () => 't'
  el.setAttribute('base-url', 'https://a.test/agent')
  await tick(300)
  const $ = (part: string) => el.shadowRoot!.querySelector(`[part~="${part}"]`)
  expect(el.getAttribute('data-layout')).toBe('page')
  expect($('panel')!.getAttribute('role')).toBe('region')
  for (const part of ['close-button', 'layout-menu-item', 'small-menu-item']) expect($(part)).toBeNull()
  dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
  dispatchEvent(new KeyboardEvent('keydown', { key: 'j', ctrlKey: true }))
  el.close()
  el.minimize()
  await tick(50)
  expect([el.isOpen, el.isSmall]).toEqual([true, false])
  expect($('input')).not.toBeNull()
  localStorage.clear()
})
