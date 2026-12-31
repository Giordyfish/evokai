/** The texts of the components. Change any with `strings={{ components: { send: 'Go' } }}` on the element. */
export interface ComponentWords {
  /** Buttons. */
  send: string
  close: string
  copied: string
  copyFailed: string
  previous: string
  next: string
  cancel: string
  showAll: string
  showLess: string
  /** What asked the person something: they answered it, or the conversation went on. */
  sent: string
  closed: string
  /** «2 of 5». */
  of: string
  /** Table. */
  scroll: string
  yes: string
  no: string
  /** Fields and their errors. */
  optional: string
  choose: string
  required: string
  /** In the message: what was there and the person took away. */
  emptied: string
  badEmail: string
  badUrl: string
  badNumber: string
  badDate: string
  badTime: string
  atLeast: string
  atMost: string
  atLeastOne: string
  characters: string
  openCalendar: string
  /** The letters of day, month and year in a date to write. */
  dmy: [string, string, string]
  previousMonth: string
  nextMonth: string
  taken: string
  time: string
  /** Pictures. */
  enlarge: string
  noPicture: string
  play: string
  pause: string
  position: string
  transcript: string
  noVideo: string
  noAudio: string
  /** One of another site, before the person asks for it. */
  load: string
  loadFrom: string
  /** Figures. */
  better: string
  worse: string
  reached: string
  target: string
  minimum: string
  toGo: string
  fromTo: string
  states: { good: string; attention: string; problem: string; progress: string }
  /** Comparisons. */
  item: string
  best: string
  before: string
  after: string
  slideToCompare: string
  pros: string
  cons: string
  outOf: string
  votes: string
  star: string
  stars: string
  vote: string
  voteWords: [string, string, string, string, string]
  sortBy: string
  /** Time. */
  step: string
  stepStates: { done: string; current: string; todo: string }
  nothing: string
  important: string
  columnOf: string
  move: string
  moves: string
  moved: string
  save: string
  moveLines: string
  /** Business. */
  article: string
  amount: string
  subtotal: string
  discount: string
  shipping: string
  tax: string
  total: string
  lastOrder: string
  quantity: string
  fewer: string
  more: string
  inStock: string
  due: { overdue: string; week: string; later: string }
  /** People and files. */
  page: string
  open: string
  done: string
  todo: string
  dropFiles: string
  filesUpTo: string
  noFiles: string
  removeFile: string
  map: string
}

const en: ComponentWords = {
  send: 'Send',
  close: 'Close',
  copied: 'Copied',
  copyFailed: 'The browser does not allow copying',
  previous: 'Previous',
  next: 'Next',
  cancel: 'Cancel',
  showAll: 'Show all {n}',
  showLess: 'Show fewer',
  sent: 'Sent',
  closed: 'No longer open: the conversation went on',
  of: '{n} of {total}',
  scroll: '{title}, scroll sideways',
  yes: 'yes',
  no: 'no',
  optional: 'optional',
  choose: 'Choose',
  required: 'This is needed.',
  emptied: 'left empty',
  badEmail: 'Write a whole e-mail address.',
  badUrl: 'Write a whole web address, starting with https://.',
  badNumber: 'Write a number.',
  badDate: 'Write a date like {example}.',
  badTime: 'Write a time like {example}.',
  atLeast: 'Not before or below {min}.',
  atMost: 'Not after or above {max}.',
  atLeastOne: 'Choose at least one.',
  characters: '{n} of {max} characters',
  openCalendar: 'Open the calendar',
  dmy: ['dd', 'mm', 'yyyy'],
  previousMonth: 'Previous month',
  nextMonth: 'Next month',
  taken: 'taken',
  time: 'Time',
  enlarge: 'Enlarge: {name}',
  noPicture: 'Picture not available: {name}',
  play: 'Play',
  pause: 'Pause',
  position: 'Position in the recording',
  transcript: 'Transcript',
  noVideo: 'The video cannot be played.',
  noAudio: 'The recording cannot be played.',
  load: 'Load',
  loadFrom: 'Load from {site}',
  better: 'better',
  worse: 'worse',
  reached: 'Reached',
  target: 'Target',
  minimum: 'minimum {value}',
  toGo: '{value} to go',
  fromTo: 'from {from} to {to}',
  states: { good: 'Good', attention: 'Attention', problem: 'Problem', progress: 'In progress' },
  item: 'Item',
  best: 'best',
  before: 'Before',
  after: 'After',
  slideToCompare: 'How much of the picture before to show',
  pros: 'For',
  cons: 'Against',
  outOf: 'out of 5',
  votes: '{n} ratings',
  star: '{n} star',
  stars: '{n} stars',
  vote: '{n} out of 5 stars',
  voteWords: ['Very poor', 'Poor', 'Fair', 'Good', 'Excellent'],
  sortBy: 'Order by',
  step: 'Step {n} of {total}',
  stepStates: { done: 'done', current: 'in progress', todo: 'to do' },
  nothing: 'Nothing on this day',
  important: 'important',
  columnOf: 'Column of {title}',
  move: '1 move to save',
  moves: '{n} moves to save',
  moved: '{title}: from «{from}» to «{to}»',
  save: 'Save',
  moveLines: 'Move:',
  article: 'Item',
  amount: 'Amount',
  subtotal: 'Subtotal',
  discount: 'Discount {percent}',
  shipping: 'Shipping',
  tax: 'Tax',
  total: 'Total',
  lastOrder: 'Last order',
  quantity: 'Quantity',
  fewer: 'One fewer',
  more: 'One more',
  inStock: 'At most {n}',
  due: { overdue: 'Overdue', week: 'Within 7 days', later: 'Later' },
  page: 'Page {n} of {total}',
  open: 'Open',
  done: 'Done',
  todo: 'To do',
  dropFiles: 'Drop the files here or choose them',
  filesUpTo: 'Up to {n} files, {size} each',
  noFiles: 'This assistant does not take files.',
  removeFile: 'Remove {name}',
  map: 'Positions only, not a street map',
}

const it: ComponentWords = {
  send: 'Invia',
  close: 'Chiudi',
  copied: 'Copiato',
  copyFailed: 'Il browser non permette di copiare',
  previous: 'Precedente',
  next: 'Successivo',
  cancel: 'Annulla',
  showAll: 'Mostra tutti ({n})',
  showLess: 'Mostra meno',
  sent: 'Inviato',
  closed: 'Non più attivo: la conversazione è andata avanti',
  of: '{n} di {total}',
  scroll: '{title}, scorri di lato',
  yes: 'sì',
  no: 'no',
  optional: 'facoltativo',
  choose: 'Scegli',
  required: 'Questo dato serve.',
  emptied: 'lasciato vuoto',
  badEmail: 'Scrivi un indirizzo e-mail completo.',
  badUrl: 'Scrivi un indirizzo web completo, che inizia con https://.',
  badNumber: 'Scrivi un numero.',
  badDate: 'Scrivi una data come {example}.',
  badTime: 'Scrivi un orario come {example}.',
  atLeast: 'Non prima o sotto {min}.',
  atMost: 'Non dopo o sopra {max}.',
  atLeastOne: 'Scegli almeno una voce.',
  characters: '{n} di {max} caratteri',
  openCalendar: 'Apri il calendario',
  dmy: ['gg', 'mm', 'aaaa'],
  previousMonth: 'Mese precedente',
  nextMonth: 'Mese successivo',
  taken: 'occupato',
  time: 'Orario',
  enlarge: 'Ingrandisci: {name}',
  noPicture: 'Immagine non disponibile: {name}',
  play: 'Ascolta',
  pause: 'Pausa',
  position: 'Posizione nella registrazione',
  transcript: 'Trascrizione',
  noVideo: 'Il video non si può riprodurre.',
  noAudio: 'La registrazione non si può riprodurre.',
  load: 'Carica',
  loadFrom: 'Carica da {site}',
  better: 'meglio',
  worse: 'peggio',
  reached: 'Raggiunto',
  target: 'Obiettivo',
  minimum: 'minimo {value}',
  toGo: 'mancano {value}',
  fromTo: 'da {from} a {to}',
  states: { good: 'A posto', attention: 'Attenzione', problem: 'Problema', progress: 'In corso' },
  item: 'Voce',
  best: 'migliore',
  before: 'Prima',
  after: 'Dopo',
  slideToCompare: 'Quanto mostrare della foto di prima',
  pros: 'A favore',
  cons: 'Contro',
  outOf: 'su 5',
  votes: '{n} voti',
  star: '{n} stella',
  stars: '{n} stelle',
  vote: '{n} stelle su 5',
  voteWords: ['Pessimo', 'Scarso', 'Discreto', 'Buono', 'Ottimo'],
  sortBy: 'Ordina per',
  step: 'Passo {n} di {total}',
  stepStates: { done: 'fatto', current: 'in corso', todo: 'da fare' },
  nothing: 'Nessun appuntamento',
  important: 'importante',
  columnOf: 'Colonna di {title}',
  move: '1 spostamento da salvare',
  moves: '{n} spostamenti da salvare',
  moved: '{title}: da «{from}» a «{to}»',
  save: 'Salva',
  moveLines: 'Sposta:',
  article: 'Articolo',
  amount: 'Importo',
  subtotal: 'Subtotale',
  discount: 'Sconto {percent}',
  shipping: 'Spedizione',
  tax: 'Imposta',
  total: 'Totale',
  lastOrder: 'Ultimo ordine',
  quantity: 'Quantità',
  fewer: 'Uno in meno',
  more: 'Uno in più',
  inStock: 'Al massimo {n}',
  due: { overdue: 'Scadute', week: 'Entro 7 giorni', later: 'Più avanti' },
  page: 'Pagina {n} di {total}',
  open: 'Apri',
  done: 'Fatto',
  todo: 'Da fare',
  dropFiles: 'Trascina qui i file o sceglili',
  filesUpTo: 'Fino a {n} file, {size} ciascuno',
  noFiles: 'Questo assistente non riceve file.',
  removeFile: 'Togli {name}',
  map: 'Solo le posizioni, non è una carta stradale',
}

export const componentWords: Record<'en' | 'it', ComponentWords> = { en, it }

export function wordsFor(lang: string, overrides?: Partial<ComponentWords> | null): ComponentWords {
  return { ...(componentWords[lang.slice(0, 2) as 'en' | 'it'] ?? en), ...(overrides ?? {}) }
}
