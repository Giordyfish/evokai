// Asks what to do with a message: Evokai would stop it, would hide something in it, or its tool is blocked.
// The program puts the question in window.QUESTION.
const TEXT = {
  en: {
    where: 'before it goes to {tool}',
    'input.secrets': ['This message holds a secret', 'This message holds {n} secrets'],
    'pii.model': ['This message holds personal data', 'This message holds {n} pieces of personal data'],
    'input.unread': ['This message holds an image or a file Evokai cannot read'],
    'input.size': ['This message is very long: {detail} characters'],
    scope: ['This message is about «{detail}»'],
    hiding: ['There is something to hide in your message', 'There are {n} things to hide in your message'],
    'gateway.tool': ['You blocked {tool}'],
    line: {
      stop: 'It is waiting. If you do not answer, it stays stopped.',
      hide: 'It is waiting. If you do not answer, it goes with the data hidden.',
      'gateway.tool': 'Your message is waiting. If you do not answer, it is not sent.',
    },
    more: 'and {n} more',
    always: ['Do not ask me again about this data'],
    hide: 'Hide and send',
    send: 'Send as it is',
    stop: 'Cancel',
    unblock: 'Let it work again',
    leave: 'Leave it blocked',
    types: {
      secret: 'secret', person_name: 'name', email: 'e-mail', phone: 'phone', address: 'address', birth_date: 'date of birth',
      codice_fiscale: 'tax code', partita_iva: 'VAT number', iban: 'IBAN', identity_document: 'document', health_card: 'health card',
      vehicle_plate: 'number plate', cadastral: 'land registry', bank_account: 'bank account', device: 'device', location: 'location',
      username: 'username', customer_code: 'customer code', sensitive: 'sensitive', place: 'place', organization: 'organisation',
    },
    other: 'data',
  },
  it: {
    where: 'prima che vada a {tool}',
    'input.secrets': ['Questo messaggio contiene un segreto', 'Questo messaggio contiene {n} segreti'],
    'pii.model': ['Questo messaggio contiene un dato personale', 'Questo messaggio contiene {n} dati personali'],
    'input.unread': ['Questo messaggio ha un\'immagine o un file che Evokai non sa leggere'],
    'input.size': ['Questo messaggio è molto lungo: {detail} caratteri'],
    scope: ['Questo messaggio parla di «{detail}»'],
    hiding: ['C\'è un dato da nascondere nel tuo messaggio', 'Ci sono {n} dati da nascondere nel tuo messaggio'],
    'gateway.tool': ['Hai bloccato {tool}'],
    line: {
      stop: 'È in attesa. Se non rispondi, resta fermo.',
      hide: 'È in attesa. Se non rispondi, parte con i dati nascosti.',
      'gateway.tool': 'Il tuo messaggio è in attesa. Se non rispondi, non parte.',
    },
    more: 'e altri {n}',
    always: ['Non chiedermelo più per questo dato', 'Non chiedermelo più per questi dati'],
    hide: 'Nascondi e invia',
    send: 'Invia così com\'è',
    stop: 'Annulla',
    unblock: 'Riattivalo',
    leave: 'Lascialo bloccato',
    types: {
      secret: 'segreto', person_name: 'nome', email: 'e-mail', phone: 'telefono', address: 'indirizzo', birth_date: 'data di nascita',
      codice_fiscale: 'codice fiscale', partita_iva: 'partita IVA', iban: 'IBAN', identity_document: 'documento', health_card: 'tessera sanitaria',
      vehicle_plate: 'targa', cadastral: 'catasto', bank_account: 'conto', device: 'dispositivo', location: 'posizione',
      username: 'nome utente', customer_code: 'codice cliente', sensitive: 'sensibile', place: 'luogo', organization: 'organizzazione',
    },
    other: 'dato',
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
const row = (label, value) => {
  const li = document.createElement('li')
  li.append(Object.assign(document.createElement('span'), { textContent: label }))
  if (value) li.append(Object.assign(document.createElement('code'), { textContent: value }))
  at('items').append(li)
}
for (const it of q.items) row(say.types[it.type] ?? say.other, it.text)
if (q.more) row(fill(say.more, { n: q.more }))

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
