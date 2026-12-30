// The page before the service answers, and when it does not. Two languages: the program puts its own in the address.
const TEXT = {
  en: {
    starting: 'Getting ready. The first time takes a little longer.',
    failed: 'Evokai Desktop did not start',
    sub: 'Your AI tools are back to how they were and work as usual, without protection.',
    running: 'Evokai Desktop is already running, started from a terminal.',
    again: 'Try again',
    logs: 'Open the logs',
  },
  it: {
    starting: 'Mi preparo. La prima volta ci vuole un po\' di più.',
    failed: 'Evokai Desktop non è partito',
    sub: 'I tuoi strumenti di IA sono tornati com\'erano e funzionano come sempre, senza protezione.',
    running: 'Evokai Desktop è già in funzione, avviato da un terminale.',
    again: 'Riprova',
    logs: 'Apri i registri',
  },
}
const lang = location.hash === '#it' ? 'it' : 'en'
const say = TEXT[lang]
const at = (id) => document.getElementById(id)
const why = new URLSearchParams(location.search).get('failed')
document.documentElement.lang = lang
at('again').textContent = say.again
at('logs').textContent = say.logs
at('line').textContent = why === null ? say.starting : why === 'running' ? say.running : say.sub
if (why !== null) {
  at('title').textContent = say.failed
  at('actions').hidden = false
  at('why').hidden = why === 'running'
  at('why').textContent = why
}
at('again').addEventListener('click', () => {
  at('actions').hidden = true
  at('why').hidden = true
  at('title').textContent = 'Evokai Desktop'
  at('line').textContent = say.starting
})
