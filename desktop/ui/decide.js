// Asks what to do with a message: Evokai would stop it, would hide something in it, or its tool is blocked.
// The program puts the question in window.QUESTION.
const TEXT = {
  en: {
    where: 'Your message for {tool}',
    file: {
      where: 'Your file for {tool}',
      hiding: ['Shall I hide this in «{file}»?', 'Shall I hide these {n} in «{file}»?'],
      wrote: 'In the file',
      unread: 'Evokai cannot read «{file}»',
      some: 'Evokai cannot read all of «{file}»',
      unwritable: 'Evokai cannot hide the data in «{file}»',
      sends: 'If you send it, the AI gets it as it is.',
      only: 'It holds {parts}: the AI gets them as they are.',
      parts: 'It also holds {parts} that Evokai cannot read: the AI gets them as they are.',
      stop: 'If you do not answer, the file does not go.',
      hide: 'If you do not answer, it goes hidden.',
      waits: 'The file waits for your answer.',
    },
    kinds: {
      image: ['a picture', '{n} pictures'],
      page: ['a scanned page', '{n} scanned pages'],
      media: ['a recording', '{n} recordings'],
      file: ['an attached file', '{n} attached files'],
      version: ['an earlier version of itself', '{n} earlier versions of itself'],
    },
    and: ' and ',
    'input.secrets': ['There is a secret here', 'There are {n} secrets here'],
    'pii.model': ['There is personal data here', 'There are {n} pieces of personal data here'],
    'input.unread': ['This message holds an image or a file Evokai cannot read'],
    'input.size': ['This message is very long: {detail} characters'],
    scope: ['This message is about «{detail}»'],
    hiding: ['Shall I hide this?', 'Shall I hide these {n}?'],
    some: 'Shall I hide {k} of these {n}?',
    'gateway.tool': ['You blocked {tool}. Let it work again?'],
    line: {
      stop: 'If you do not answer, it stays stopped.',
      hide: 'If you do not answer, it goes hidden.',
      'gateway.tool': 'If you do not answer, it stays blocked.',
      waits: 'The message waits for your answer.',
    },
    wrote: 'You wrote',
    added: '{tool} added',
    beside: 'Added by {tool}, from its notes or files:',
    reads: 'The AI will read',
    change: 'The AI will read (click to change)',
    hidden: '{text}: hidden. Click to send it in clear.',
    clear: '{text}: in clear. Click to hide it.',
    more: 'and {n} more',
    always: ['Remember the choice for this data'],
    hide: 'Hide and send',
    send: 'Send in clear',
    stop: 'Cancel',
    mixed: 'Send like this',
    all: 'All in clear',
    unblock: 'Unblock and send',
    leave: 'Leave it blocked',
  },
  it: {
    where: 'Il tuo messaggio per {tool}',
    file: {
      where: 'Il tuo file per {tool}',
      hiding: ['Nascondo questo dato in «{file}»?', 'Nascondo questi {n} dati in «{file}»?'],
      wrote: 'Nel file',
      unread: 'Evokai non sa leggere «{file}»',
      some: 'Evokai non sa leggere tutto «{file}»',
      unwritable: 'Evokai non riesce a nascondere i dati in «{file}»',
      sends: 'Se lo invii, l\'IA lo riceve così com\'è.',
      only: 'Contiene {parts}: l\'IA riceve tutto questo così com\'è.',
      parts: 'Contiene anche {parts} che Evokai non sa leggere: l\'IA riceve tutto questo così com\'è.',
      stop: 'Se non rispondi, il file non parte.',
      hide: 'Se non rispondi, parte nascosto.',
      waits: 'Il file aspetta la tua risposta.',
    },
    kinds: {
      image: ['un\'immagine', '{n} immagini'],
      page: ['una pagina scansionata', '{n} pagine scansionate'],
      media: ['una registrazione', '{n} registrazioni'],
      file: ['un file allegato', '{n} file allegati'],
      version: ['una sua versione precedente', '{n} sue versioni precedenti'],
    },
    and: ' e ',
    'input.secrets': ['Qui c\'è un segreto', 'Qui ci sono {n} segreti'],
    'pii.model': ['Qui c\'è un dato personale', 'Qui ci sono {n} dati personali'],
    'input.unread': ['Questo messaggio ha un\'immagine o un file che Evokai non sa leggere'],
    'input.size': ['Questo messaggio è molto lungo: {detail} caratteri'],
    scope: ['Questo messaggio parla di «{detail}»'],
    hiding: ['Nascondo questo dato?', 'Nascondo questi {n} dati?'],
    some: 'Nascondo {k} di questi {n} dati?',
    'gateway.tool': ['Hai bloccato {tool}. Lo riattivo?'],
    line: {
      stop: 'Se non rispondi, resta fermo.',
      hide: 'Se non rispondi, parte nascosto.',
      'gateway.tool': 'Se non rispondi, resta bloccato.',
      waits: 'Il messaggio aspetta la tua risposta.',
    },
    wrote: 'Hai scritto',
    added: '{tool} ha aggiunto',
    beside: 'Aggiunti da {tool}, da note o file:',
    reads: 'L\'IA leggerà',
    change: 'L\'IA leggerà (clicca per cambiare)',
    hidden: '{text}: nascosto. Clicca per inviarlo in chiaro.',
    clear: '{text}: in chiaro. Clicca per nasconderlo.',
    more: 'e altri {n}',
    always: ['Ricorda la scelta per questo dato', 'Ricorda la scelta per questi dati'],
    hide: 'Nascondi e invia',
    send: 'Invia in chiaro',
    stop: 'Annulla',
    mixed: 'Invia così',
    all: 'Tutto in chiaro',
    unblock: 'Riattiva e invia',
    leave: 'Lascia bloccato',
  },
}
const q = window.QUESTION
// The language chosen in Evokai's pages; without one, the computer's.
const lang = TEXT[q.language] ? q.language : window.LANGUAGE
const say = TEXT[lang]
const at = (id) => document.getElementById(id)
const fill = (text, values) => text.replace(/\{(\w+)\}/g, (_, k) => values[k])
const n = q.items.length + q.more
// A file: its own words, and what of it goes as it is because nobody could read it.
const unread = Object.entries(q.unread ?? {})
const parts = unread.filter(([kind]) => say.kinds[kind]).map(([kind, k]) => fill(say.kinds[kind][k > 1 ? 1 : 0], { n: k }))
const listed = parts.length > 1 ? parts.slice(0, -1).join(', ') + say.and + parts.at(-1) : parts.join('')
const asked = !q.file ? say[q.control] : q.control === 'hiding' ? say.file.hiding : [q.items.length ? say.file.unwritable : listed ? say.file.some : say.file.unread]
const [one, many] = asked
const note = !q.file ? '' : q.control === 'hiding' ? (listed ? fill(say.file.parts, { parts: listed }) : '') : listed && !q.items.length ? fill(say.file.only, { parts: listed }) : say.file.sends
// A site that sends a file without its name: only its kind is known, as in «file .docx».
const file = q.file?.startsWith('.') && !q.file.slice(1).includes('.') ? `file ${q.file}` : q.file
const [always, alwaysMany] = say.always
const detail = q.control === 'input.size' ? Number(q.detail).toLocaleString(lang) : q.detail

// Each value can be hidden or sent on its own, when there is more than one.
const each = q.canHide && q.items.length > 1
const clear = new Set()
const root = document.documentElement
root.lang = lang
at('where').textContent = fill(q.file ? say.file.where : say.where, { tool: q.tool })
at('title').textContent = fill(n > 1 && many ? many : one, { n, detail, tool: q.tool, file })
const line = q.file ? say.file : say.line
at('note').textContent = note
at('note').hidden = !note
at('line').textContent = q.seconds ? (say.line[q.control] ?? line[q.otherwise] ?? line.stop) : line.waits
at('alwaysText').textContent = n > 1 && alwaysMany ? alwaysMany : always
at('lasting').hidden = !q.lasting
at('hide').hidden = !q.canHide

const words = q.control === 'gateway.tool' ? { send: say.unblock, stop: say.leave } : say
const answers = ['hide', 'send', 'stop']
for (const id of answers) at(id).textContent = words[id] ?? ''

// What the person wrote, and what stands in its place: the number after the kind is the message's own.
// Where nothing can be hidden, only what was written.
const make = (tag, props) => Object.assign(document.createElement(tag), props)
const change = (it, i, cell, said) => {
  const draw = () => {
    const shown = clear.has(i)
    said.textContent = shown ? it.text : name(it)
    cell.title = fill(shown ? say.clear : say.hidden, { text: it.text })
    cell.setAttribute('aria-label', cell.title)
    cell.setAttribute('aria-pressed', String(!shown))
  }
  cell.addEventListener('click', () => {
    if (!clear.delete(i)) clear.add(i)
    draw()
    at('hide').textContent = clear.size ? say.mixed : say.hide
    at('send').textContent = clear.size ? say.all : say.send
    at('title').textContent = clear.size ? fill(say.some, { k: n - clear.size, n }) : fill(many, { n, detail, tool: q.tool, file })
  })
  draw()
}
const name = (it) => `[${it.type.toUpperCase()}_····]`
// What the tool put beside the message comes last, and is told from what the person wrote.
const added = q.items.findIndex((it) => it.added)
q.items.forEach((it, i) => {
  if (i && i === added) at('items').append(make('li', { textContent: fill(say.beside, { tool: q.tool }), className: 'more' }))
  const li = make('li', q.canHide ? {} : { className: 'only' })
  li.append(make('span', { textContent: it.text, title: it.text }))
  if (q.canHide) {
    li.append(make('i', { textContent: '→' }))
    if (each) {
      const cell = make('button', { type: 'button', className: 'reads' })
      const said = make('b', {})
      cell.append(said)
      change(it, i, cell, said)
      li.append(cell)
    } else li.append(make('span', { textContent: name(it) }))
  }
  at('items').append(li)
})
if (q.more) at('items').append(make('li', { textContent: fill(say.more, { n: q.more }), className: 'more' }))
at('swap').hidden = !q.items.length
at('wrote').textContent = added === 0 ? fill(say.added, { tool: q.tool }) : q.file ? say.file.wrote : say.wrote
at('reads').textContent = q.canHide ? (each ? say.change : say.reads) : ''

// The wizard: it moves, it stands still, or it is not there. It moves only where the computer lets things move.
const mascot = q.mascot ?? 'on'
const plays = mascot === 'on' && !matchMedia('(prefers-reduced-motion: reduce)').matches
at('wizard').hidden = mascot === 'hidden'
if (mascot !== 'hidden') at('mage').src = plays ? 'wizard.webp' : 'wizard-still.png'
const CAST = { hide: ['hide', 1700], send: ['send', 1650], mix: ['mix', 1400], stop: ['stop', 1600] }
root.className = [window.SOLID && 'solid', mascot === 'hidden' && 'bare', q.items.length > 5 && 'long'].filter(Boolean).join(' ')
for (const id of ['wizard', 'where'])
  at(id).addEventListener('mousedown', () => {
    hold()
    location.href = 'evokai-do:drag'
  })

// The time left. It stops when the person touches the window, and goes on once they have done nothing for a while: the
// service counts the same way (evokai.desktop.ask).
let run = null
let over = 0
let idle = 0
let told = 0
const start = (seconds) => {
  over = Date.now() + seconds * 1000
  at('left').className = ''
  run?.cancel()
  run = at('time').animate([{ transform: `scaleX(${Math.min(1, seconds / q.seconds)})` }, { transform: 'scaleX(0)' }], { duration: seconds * 1000, fill: 'forwards' })
}
let left = q.seconds
const hold = () => {
  if (!q.seconds) return
  if (!idle) left = Math.max((over - Date.now()) / 1000, q.least)
  clearTimeout(idle)
  at('left').className = 'held'
  idle = setTimeout(() => {
    idle = 0
    start(left)
  }, q.idle * 1000)
}
const touched = () => {
  if (!q.seconds || answered) return
  hold()
  if (Date.now() - told < 1000) return
  told = Date.now()
  location.href = 'evokai-do:touched'
}
at('left').hidden = !q.seconds
if (q.seconds) start(q.seconds)

let answered = false
const answer = (what) => {
  if (answered) return
  answered = true
  clearTimeout(idle)
  at('left').className = 'held'
  for (const id of answers) at(id).disabled = true
  const [clip, ms] = CAST[what === 'hide' && clear.size ? 'mix' : what]
  if (plays) {
    at('mage').src = `cast-${clip}.webp`
    // Where the window cannot show what is behind it, an empty one would be a hole.
    if (!window.SOLID) root.className += ' gone'
    setTimeout(() => {
      root.className += ' over'
    }, ms - 220)
    setTimeout(() => {
      location.href = 'evokai-do:bye'
    }, ms)
  }
  const rows = what === 'hide' ? [...clear].join(',') : ''
  location.href = `evokai-do:decide?answer=${what}&always=${at('always').checked ? 1 : 0}&clear=${rows}&plays=${plays ? 1 : 0}`
}
for (const id of answers) {
  at(id).disabled = true
  at(id).addEventListener('click', () => answer(id))
}
// A click or a key meant for the window underneath must not decide.
setTimeout(() => {
  for (const id of answers) at(id).disabled = false
}, 700)
addEventListener('pointerdown', (e) => {
  if (!answers.includes(e.target.id)) touched()
})
// The list says it scrolled, and nobody above it hears that.
addEventListener('scroll', touched, { capture: true, passive: true })
addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && !at('stop').disabled) answer('stop')
  else touched()
})
