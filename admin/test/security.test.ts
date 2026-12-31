import { classifierIn, defaultPiiTypes, gatewayActionIn, piiModelIn, policyFrom, settingsOf, UNSET, withClassifier, withGatewayAction, withPiiModel } from '../src/security'

test('the policy keeps only what was chosen', () => {
  expect(policyFrom('default', { 'input.injection': 'default', 'output.secrets': 'enforce' }, {})).toEqual({
    modes: { 'output.secrets': 'enforce' },
  })
  expect(policyFrom('monitor', {}, { tools: { deny: ['order_refund'] } })).toEqual({ mode: 'monitor', tools: { deny: ['order_refund'] } })
})

test('the settings are the policy without its modes', () => {
  expect(settingsOf({ mode: 'enforce', modes: { scope: 'off' }, links: { allow: ['example.org'] } })).toEqual({ links: { allow: ['example.org'] } })
})

test('the locks are kept apart from the settings', () => {
  const policy = { locked: ['scope'], links: { allow: [] } } as unknown as Parameters<typeof settingsOf>[0]
  expect(settingsOf(policy)).toEqual({ links: { allow: [] } })
  expect(policyFrom('default', {}, {}, ['scope'])).toEqual({ locked: ['scope'] })
})

test('the classifier is read from the settings, the old boolean included', () => {
  expect(classifierIn('{}')).toEqual({ choice: UNSET, maxChars: null, onError: UNSET })
  expect(classifierIn('{"injection": {"classifier": true}}')).toEqual({ choice: 'default', maxChars: null, onError: UNSET })
  expect(classifierIn('{"injection": {"classifier": false, "classifier_max_chars": 5000}}')).toEqual({ choice: 'none', maxChars: 5000, onError: UNSET })
  expect(classifierIn('{"injection": {"classifier": "prompt_guard"}}')?.choice).toBe('prompt_guard')
  expect(classifierIn('{"injection": {"threshold": 4}}')?.choice).toBe(UNSET)
  expect(classifierIn('{oops')).toBeNull()
})

test('choosing a classifier changes only its own fields', () => {
  const next = withClassifier('{"links": {"allow": ["example.org"]}, "injection": {"threshold": 4}}', { choice: 'bedrock_guardrails' })
  expect(JSON.parse(next!)).toEqual({ links: { allow: ['example.org'] }, injection: { threshold: 4, classifier: 'bedrock_guardrails' } })
  expect(JSON.parse(withClassifier(next!, { maxChars: 12000 })!).injection).toEqual({ threshold: 4, classifier: 'bedrock_guardrails', classifier_max_chars: 12000 })
  expect(JSON.parse(withClassifier('{"injection": {"classifier": "none"}}', { choice: UNSET })!)).toEqual({})
  expect(withClassifier('{oops', { choice: 'none' })).toBeNull()
})

test('what a classifier failure counts as is read and written on its own', () => {
  const closed = withClassifier('{"injection": {"classifier": "azure_prompt_shields"}}', { onError: 'closed' })
  expect(JSON.parse(closed!).injection).toEqual({ classifier: 'azure_prompt_shields', classifier_on_error: 'closed' })
  expect(classifierIn(closed!)?.onError).toBe('closed')
  expect(classifierIn('{"injection": {"classifier_on_error": "sometimes"}}')?.onError).toBe(UNSET)
  expect(JSON.parse(withClassifier(closed!, { onError: UNSET })!).injection).toEqual({ classifier: 'azure_prompt_shields' })
})

test("a gateway's action is read from the settings and changes only its own field", () => {
  expect(gatewayActionIn('{}')).toBe(UNSET)
  expect(gatewayActionIn('{"gateway": {"action": "mask"}}')).toBe('mask')
  expect(gatewayActionIn('{"gateway": {"action": "hide"}}')).toBe(UNSET)
  expect(gatewayActionIn('{oops')).toBeNull()
  const next = withGatewayAction('{"input": {"max_chars": 400000}}', 'mask')
  expect(JSON.parse(next!)).toEqual({ input: { max_chars: 400000 }, gateway: { action: 'mask' } })
  expect(JSON.parse(withGatewayAction(next!, UNSET)!)).toEqual({ input: { max_chars: 400000 } })
  expect(withGatewayAction('{oops', 'refuse')).toBeNull()
})

test('the personal data level is read from the settings', () => {
  expect(piiModelIn('{}')).toEqual({ level: null, types: null, fields: {}, keep: [], onError: null, pictures: null })
  expect(piiModelIn('{"pii": {"model": {"level": "strong", "types": ["place"], "fields": {"customer": "person_name", "x": 3}, "keep": ["Inkwell"], "on_error": "closed"}}}')).toEqual({
    level: 'strong',
    types: ['place'],
    fields: { customer: 'person_name' },
    keep: ['Inkwell'],
    onError: 'closed',
    pictures: null,
  })
  expect(piiModelIn('{"pii": {"model": {"level": "extreme"}}}')?.level).toBeNull()
  expect(piiModelIn('{"pii": []}')?.level).toBeNull()
  expect(piiModelIn('{oops')).toBeNull()
})

test('changing the personal data level leaves every other setting as it was', () => {
  const next = withPiiModel('{"pii": {"types": ["email"], "allow": ["*@example.org"]}, "links": {"allow": ["example.org"]}}', { level: 'light', fields: { customer: 'person_name' } })
  expect(JSON.parse(next!)).toEqual({
    pii: { types: ['email'], allow: ['*@example.org'], model: { level: 'light', fields: { customer: 'person_name' } } },
    links: { allow: ['example.org'] },
  })
  expect(JSON.parse(withPiiModel(next!, { level: null, fields: {} })!)).toEqual({ pii: { types: ['email'], allow: ['*@example.org'] }, links: { allow: ['example.org'] } })
  expect(JSON.parse(withPiiModel('{"pii": {"model": {"keep": ["Inkwell"]}}}', { keep: [] })!)).toEqual({})
  // No type at all is a choice, not the default list.
  expect(JSON.parse(withPiiModel('{}', { types: [] })!)).toEqual({ pii: { model: { types: [] } } })
  // Pictures not read is a choice too: it holds against a scope above that reads them.
  const off = withPiiModel('{"pii": {"model": {"level": "light"}}}', { pictures: false })!
  expect(JSON.parse(off)).toEqual({ pii: { model: { level: 'light', pictures: false } } })
  expect(piiModelIn(off)!.pictures).toBe(false)
  expect(JSON.parse(withPiiModel(off, { pictures: null })!)).toEqual({ pii: { model: { level: 'light' } } })
  expect(withPiiModel('{oops', { level: 'light' })).toBeNull()
})

test('a level looks for its default types', () => {
  const extra = [
    { id: 'person_name', optIn: false, strongOnly: false },
    { id: 'sensitive', optIn: false, strongOnly: true },
    { id: 'place', optIn: true, strongOnly: false },
  ]
  expect(defaultPiiTypes(extra, 'basic')).toEqual([])
  expect(defaultPiiTypes(extra, 'light')).toEqual(['person_name'])
  expect(defaultPiiTypes(extra, 'strong')).toEqual(['person_name', 'sensitive'])
})
