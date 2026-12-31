// Asks what to do with a message: Evokai would stop it, would hide something in it, or its tool is blocked.
// The program puts the question in window.QUESTION.
const TEXT = {
  en: {
    where: 'Your message for {tool}',
    'input.secrets': ['There is a secret here', 'There are {n} secrets here'],
    'pii.model': ['There is personal data here', 'There are {n} pieces of personal data here'],
    'input.unread': ['This message holds an image or a file Evokai cannot read'],
    'input.size': ['This message is very long: {detail} characters'],
    scope: ['This message is about «{detail}»'],
    hiding: ['Shall I hide this?', 'Shall I hide these {n}?'],
    'gateway.tool': ['You blocked {tool}. Let it work again?'],
    line: {
      stop: 'If you do not answer, it stays stopped.',
      hide: 'If you do not answer, it goes hidden.',
      'gateway.tool': 'If you do not answer, it stays blocked.',
    },
    wrote: 'You wrote',
    reads: 'The AI will read',
    more: 'and {n} more',
    always: ['Remember the choice for this data'],
    hide: 'Hide and send',
    send: 'Send in clear',
    stop: 'Cancel',
    unblock: 'Unblock and send',
    leave: 'Leave it blocked',
  },
  it: {
    where: 'Il tuo messaggio per {tool}',
    'input.secrets': ['Qui c\'è un segreto', 'Qui ci sono {n} segreti'],
    'pii.model': ['Qui c\'è un dato personale', 'Qui ci sono {n} dati personali'],
    'input.unread': ['Questo messaggio ha un\'immagine o un file che Evokai non sa leggere'],
    'input.size': ['Questo messaggio è molto lungo: {detail} caratteri'],
    scope: ['Questo messaggio parla di «{detail}»'],
    hiding: ['Nascondo questo dato?', 'Nascondo questi {n} dati?'],
    'gateway.tool': ['Hai bloccato {tool}. Lo riattivo?'],
    line: {
      stop: 'Se non rispondi, resta fermo.',
      hide: 'Se non rispondi, parte nascosto.',
      'gateway.tool': 'Se non rispondi, resta bloccato.',
    },
    wrote: 'Hai scritto',
    reads: 'L\'IA leggerà',
    more: 'e altri {n}',
    always: ['Ricorda la scelta per questo dato', 'Ricorda la scelta per questi dati'],
    hide: 'Nascondi e invia',
    send: 'Invia in chiaro',
    stop: 'Annulla',
    unblock: 'Riattiva e invia',
    leave: 'Lascia bloccato',
  },
}
const q = window.QUESTION
// The language chosen in Evokai's pages; without one, the computer's.
const lang = TEXT[q.language] ? q.language : location.hash === '#it' ? 'it' : 'en'
const say = TEXT[lang]
const at = (id) => document.getElementById(id)
const fill = (text, values) => text.replace(/\{(\w+)\}/g, (_, k) => values[k])
const n = q.items.length + q.more
const [one, many] = say[q.control]
const [always, alwaysMany] = say.always
const detail = q.control === 'input.size' ? Number(q.detail).toLocaleString(lang) : q.detail

document.documentElement.lang = lang
at('where').textContent = fill(say.where, { tool: q.tool })
at('title').textContent = fill(n > 1 && many ? many : one, { n, detail, tool: q.tool })
at('line').textContent = say.line[q.control] ?? say.line[q.otherwise] ?? say.line.stop
at('alwaysText').textContent = n > 1 && alwaysMany ? alwaysMany : always
at('lasting').hidden = !q.lasting
at('hide').hidden = !q.canHide
at('left').style.setProperty('--for', `${q.seconds}s`)
// What the person wrote, and what stands in its place: the number after the kind is the message's own.
// Where nothing can be hidden, only what was written.
const row = (text, reads, more) => {
  const li = document.createElement('li')
  const part = (tag, textContent) => li.append(Object.assign(document.createElement(tag), { textContent }))
  if (reads) for (const [tag, said] of [['span', text], ['i', '→'], ['span', reads]]) part(tag, said)
  else if (more) Object.assign(li, { textContent: text, className: 'more' })
  else {
    part('span', text)
    li.className = 'only'
  }
  at('items').append(li)
}
for (const it of q.items) row(it.text, q.canHide && `[${it.type.toUpperCase()}_····]`)
if (q.more) row(fill(say.more, { n: q.more }), '', true)
at('swap').hidden = !q.items.length
at('wrote').textContent = say.wrote
at('reads').textContent = q.canHide ? say.reads : ''
document.documentElement.className = window.SOLID ? 'solid' : ''
at('wizard').addEventListener('mousedown', () => {
  location.href = 'evokai-do:drag'
})

const answers = ['hide', 'send', 'stop']
const words = q.control === 'gateway.tool' ? { send: say.unblock, stop: say.leave } : say
const answer = (what) => {
  for (const id of answers) at(id).disabled = true
  location.href = `evokai-do:decide?answer=${what}&always=${at('always').checked ? 1 : 0}`
}
for (const id of answers) {
  at(id).textContent = words[id] ?? ''
  at(id).disabled = true
  at(id).addEventListener('click', () => answer(id))
}
// A click or a key meant for the window underneath must not decide.
setTimeout(() => {
  for (const id of answers) at(id).disabled = false
}, 700)
addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && !at('stop').disabled) answer('stop')
})
