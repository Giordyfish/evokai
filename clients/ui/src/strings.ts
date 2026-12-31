/**
 * Every text the components show, in English and Italian. Pass `strings` (a partial object) to change any of them;
 * `{title}` is the assistant's name and `{app}` the application's.
 */

import type { ComponentWords } from './components/words'

export interface Strings {
  /** The launcher. */
  open: string
  close: string
  /** The panel's subtitle when idle. */
  tagline: string
  working: string
  thinking: string
  speaking: string
  listening: string
  /** Voice mode: the agent stopped because the user talked over it, and listens. */
  interrupted: string
  history: string
  noHistory: string
  untitled: string
  newChat: string
  placeholder: string
  placeholderDictating: string
  placeholderVoice: string
  placeholderVoiceSpeaking: string
  message: string
  send: string
  stop: string
  dictate: string
  stopDictation: string
  voiceMode: string
  voiceModeHint: string
  leaveVoice: string
  recognitionUnsupported: string
  recognitionDownloadable: string
  recognitionDownloading: string
  recognitionReady: string
  recognitionFailed: string
  /** Voice mode without any voice on this device to read the answers. */
  speechUnavailable: string
  unreachable: string
  /** Attachments: the paper clip, a preview's remove button, refusals (`{name}`, `{max}`, `{n}`). */
  attach: string
  removeFile: string
  fileTooLarge: string
  fileKind: string
  tooManyFiles: string
  fileUnsupported: string
  fileUnreadable: string
  filesFull: string
  fileRefused: string
  /** A file the agent made: its download button (`{name}` in the accessible name), and when it cannot be saved. */
  download: string
  downloadFile: string
  fileGone: string
  downloadFailed: string
  /** The kind of a file the agent made, under its name. */
  fileTypeSheet: string
  fileTypeDoc: string
  fileTypeSlides: string
  fileTypePdf: string
  fileTypeCsv: string
  fileTypeImage: string
  fileTypeOther: string
  helpful: string
  notHelpful: string
  toolFailed: string
  toolRunning: string
  /** A call of an agent that shows its tools' arguments: being written, waiting for a confirmation, not run. */
  toolPreparing: string
  toolWaiting: string
  toolSkipped: string
  /** After a step that was running when the person stopped the turn. */
  toolStopped: string
  /** The button over a turn's earlier steps (`steps="compact"`), one step and `{n}` steps. */
  stepOne: string
  stepsCount: string
  /** The same with how long they took: `{steps}` is one of the two above, `{time}` a duration. */
  stepsTime: string
  /** After a step that failed and then worked. */
  toolRetried: string
  /** The model's reasoning, shown collapsed (`show_reasoning`). */
  reasoning: string
  /** Knowledge: the sources under an answer, a passage's page, the search tool's label. */
  sources: string
  /** A sentence nothing read supports: why, by case; and an answer that could not be compared with its sources. */
  doubtNone: string
  doubtContradicted: string
  doubtSource: string
  doubtNumber: string
  doubtDate: string
  doubtNegation: string
  sourcesNotChecked: string
  sourcePage: string
  searching: string
  /** Evokai's own tools, when the application gives them no label of its own (`toolLabels`). */
  toolRunCode: string
  toolCodeRun: string
  toolSkillRun: string
  toolSkillLoad: string
  toolReadPage: string
  toolShowOnPage: string
  toolForm: string
  /** Any other tool the application gives no label to: never its raw name. */
  toolGeneric: string
  /** The same step repeated one after another, shown once: `{n}` is how many times. */
  toolRepeated: string
  openSource: string
  /** The questions to go on with under the last answer, as a group. */
  followUps: string
  /** Ask cards. */
  /** No longer shown: the free answer is a field of its own, labelled by `writeAnswer`. */
  other: string
  yourAnswer: string
  writeAnswer: string
  submit: string
  confirmChoice: string
  /** Confirm cards. */
  confirmTitle: string
  /** The title when nothing waiting changes data (an ask rule asked). */
  confirmAskTitle: string
  /** Opens the fields a confirmation shortens, in full. */
  confirmShowAll: string
  /** Editing the last question (it replaces the last turn). */
  edit: string
  /** Regenerate the last answer. */
  regenerate: string
  editing: string
  cancelEdit: string
  confirmed: string
  cancelled: string
  closed: string
  confirm: string
  cancel: string
  /** A call that waits for a manager, by its status; `{who}` and `{when}` are filled in. */
  approvalPending: string
  approvalApproved: string
  approvalRejected: string
  approvalExpired: string
  approvalWithdrawn: string
  approvalRunning: string
  approvalDone: string
  approvalFailed: string
  approvalUnknown: string
  approvalBy: string
  approvalUntil: string
  approvalRun: string
  approvalDrop: string
  approvalSent: string
  /** Usage (shares only). */
  usageTitle: string
  usageOut: string
  usageToday: string
  usageMonth: string
  /** A weekly cap of the person. */
  usageWeek: string
  usageApp: string
  usageRenews: string
  /** When the weekly or monthly share that limits most renews: `{when}`. */
  usageRenewsAt: string
  usageBack: string
  /** A cap other than the month is reached. */
  usageLimitOut: string
  /** `{when}`: the cap's reset, as a date and time. */
  usageBackAt: string
  usageAria: string
  usageOutAria: string
  /** Voice stage. */
  voiceDialog: string
  keyboard: string
  mute: string
  unmute: string
  micOff: string
  endVoice: string
  talkOver: string
  talkOverOn: string
  talkOverOff: string
  details: string
  /** Voice mode in the panel: minimize it into the launcher orb, and bring it back. */
  minimize: string
  minimizeHint: string
  restore: string
  restoreHint: string
  /** The minimized bubble: its chart chip's action, and the group of buttons over the orb. */
  openChart: string
  /** The small mode: writing beside the orb, without the panel (its actions, its message box). */
  small: string
  smallHint: string
  closeSmall: string
  askMore: string
  /** Buttons above the launcher while the panel is closed. */
  launcherActions: string
  /** The panel's shape: beside the page, wide, back to floating; the edge that changes its width. */
  layoutSide: string
  layoutWide: string
  layoutFloat: string
  panelWidth: string
  /** A text selected in the page, brought into the question (`ask-selection`), and its remove button. */
  askSelection: string
  removeQuote: string
  copy: string
  copied: string
  /** The dot on the launcher: an answer arrived while the panel was closed. */
  answerReady: string
  voiceActions: string
  /** Charts and diagrams. */
  chartOther: string
  current: string
  /** A chart's second series without a name, and how far a value is from the first one. */
  previous: string
  since: string
  total: string
  stepDone: string
  stepCurrent: string
  stepTodo: string
  differences: (n: number) => string
  same: string
  differs: string
  /** The header menu. */
  menu: string
  /** Memory: the menu entry and the view of what the agents remember. */
  memoryMenu: string
  memoryTitle: string
  memoryBack: string
  memoryIntro: string
  /** The groups, by kind: how the person likes answers, their work, finished conversations. */
  memoryPreference: string
  memorySemantic: string
  memoryEpisodic: string
  memoryEmpty: string
  memoryLoading: string
  memoryLoadFailed: string
  retry: string
  memoryEditedByYou: string
  memoryEdit: string
  memoryEditLabel: string
  memoryDelete: string
  memoryDeleteLabel: string
  memorySave: string
  /** The service refused an edit (instructions, secrets or personal data). */
  memoryRefused: string
  memoryFailed: string
  memoryForgetAll: string
  memoryForgetAllConfirm: string
  /** Memory is off for the person (they said no, or have not said yes). */
  memoryOff: string
  memoryTurnOn: string
  memoryTurnOff: string
  memoryTurnOffConfirm: string
  memoryTurnOffAction: string
  /** The one-time consent question. */
  memoryAsk: string
  memoryAskLabel: string
  memoryAskYes: string
  memoryAskNo: string
  memoryOnNote: string
  memoryOffNote: string
  /** Connections: the menu entry, the view of the person's connected accounts and the card a tool shows. */
  connectionsMenu: string
  connectionsTitle: string
  connectionsIntro: string
  connectionsEmpty: string
  connectionsLoading: string
  connectionsLoadFailed: string
  /** A provider's state. */
  connectionConnected: string
  connectionExpired: string
  connectionNotConnected: string
  /** «as {account}». */
  connectionAccount: string
  /** «last used {when}». */
  connectionLastUsed: string
  /** What the agent may use: «Mail, calendar, files». */
  connectionFamilies: string
  connectionFamilyMail: string
  connectionFamilyCalendar: string
  connectionFamilyFiles: string
  connect: string
  /** A connection that expired: connect it again. */
  reconnect: string
  disconnect: string
  disconnectConfirm: string
  /** While the provider's window is open. */
  connectionWaiting: string
  connectionFailed: string
  /** The card a tool shows when its provider is not connected. */
  connectCardTitle: string
  connectCardText: string
  connectCardDone: string
  /** Several cards of an answer side by side, for a screen reader. */
  cardRow: string
  /** The texts of the answer's components (`components/words.ts`), changed one by one. */
  components?: Partial<ComponentWords> | undefined
}

export const en: Strings = {
  open: 'Open {title}',
  close: 'Close',
  tagline: 'Your assistant',
  working: 'Working…',
  thinking: 'Thinking…',
  speaking: 'Speaking…',
  listening: 'Listening…',
  interrupted: 'Interrupted, listening…',
  history: 'Conversations',
  noHistory: 'No conversations yet.',
  untitled: 'Conversation',
  newChat: 'New conversation',
  placeholder: 'Ask {title}…',
  placeholderDictating: 'Speak, I am writing…',
  placeholderVoice: 'Listening…',
  placeholderVoiceSpeaking: 'Speak to interrupt…',
  message: 'Message for {title}',
  send: 'Send',
  stop: 'Stop',
  dictate: 'Dictate',
  stopDictation: 'Stop dictation',
  voiceMode: 'Voice mode',
  voiceModeHint: 'Voice mode: you speak and {title} answers aloud too',
  leaveVoice: 'Leave voice mode',
  recognitionUnsupported: 'On-device speech recognition is not available in this browser',
  recognitionDownloadable: 'The first time, the speech recognition for your language downloads to this device',
  recognitionDownloading: 'Downloading speech recognition to this device. Only the first time; it can take a minute…',
  recognitionReady: 'Speech recognition is ready: you can talk.',
  recognitionFailed: 'Speech recognition did not download. Try again or type.',
  speechUnavailable: 'This device has no voice in your language: answers stay written. Install one in the system settings.',
  unreachable: 'The assistant cannot be reached.',
  attach: 'Attach files',
  removeFile: 'Remove {name}',
  fileTooLarge: '{name} is too large (at most {max}).',
  fileKind: '{name}: this kind of file is not accepted.',
  tooManyFiles: 'At most {n} files per message.',
  fileUnsupported: 'The assistant cannot read images.',
  fileUnreadable: 'A file cannot be read: it has no text.',
  filesFull: 'This conversation cannot take more files.',
  fileRefused: 'A file was not accepted.',
  download: 'Download',
  downloadFile: 'Download {name}',
  fileGone: 'File no longer available',
  downloadFailed: 'The download did not start. Try again.',
  fileTypeSheet: 'Excel spreadsheet',
  fileTypeDoc: 'Word document',
  fileTypeSlides: 'PowerPoint presentation',
  fileTypePdf: 'PDF',
  fileTypeCsv: 'CSV',
  fileTypeImage: 'Image',
  fileTypeOther: 'File',
  helpful: 'Helpful answer',
  notHelpful: 'Not helpful',
  toolFailed: 'failed',
  toolRunning: '…',
  toolPreparing: 'being prepared',
  toolWaiting: 'waiting for your confirmation',
  toolSkipped: 'not run',
  toolStopped: 'stopped',
  stepOne: '1 step',
  stepsCount: '{n} steps',
  stepsTime: '{steps} in {time}',
  toolRetried: 'tried again',
  reasoning: 'Reasoning',
  sources: 'Sources',
  doubtNone: 'None of the sources read says this.',
  doubtContradicted: 'A source says otherwise.',
  doubtSource: 'Source {n} says otherwise.',
  doubtNumber: 'This figure is not in the sources read.',
  doubtDate: 'This date is not in the sources read.',
  doubtNegation: 'A source says the opposite.',
  sourcesNotChecked: 'Not checked against the sources.',
  sourcePage: 'p. {page}',
  searching: 'Searching the documents',
  toolRunCode: 'Working through the data',
  toolCodeRun: 'Running code',
  toolSkillRun: 'Preparing the file',
  toolSkillLoad: 'Reading the instructions',
  toolReadPage: 'Looking at the page',
  toolShowOnPage: 'Showing the place on the page',
  toolForm: 'Filling in the form',
  toolGeneric: 'Using a tool',
  toolRepeated: '{n} times',
  openSource: 'Open the source: {title}',
  followUps: 'You could ask',
  other: 'Other…',
  yourAnswer: 'Your answer',
  writeAnswer: 'Or write your own answer',
  submit: 'Send',
  confirmChoice: 'Confirm',
  confirmTitle: 'Confirm this change?',
  confirmAskTitle: 'Go ahead?',
  confirmShowAll: 'Show everything',
  edit: 'Edit',
  regenerate: 'Regenerate the answer',
  editing: 'Editing your last message',
  cancelEdit: 'Cancel',
  confirmed: 'Change confirmed',
  cancelled: 'Change cancelled',
  closed: 'Request closed',
  confirm: 'Confirm',
  cancel: 'Cancel',
  approvalPending: 'Waiting for someone to approve it',
  approvalApproved: 'Approved: you can run it',
  approvalRejected: 'Not approved',
  approvalExpired: 'The request has expired',
  approvalWithdrawn: 'Request withdrawn',
  approvalRunning: 'Running',
  approvalDone: 'Approved and done',
  approvalFailed: 'Approved, but it ended with an error',
  approvalUnknown: 'Interrupted: check whether it was done',
  approvalBy: 'Decided by {who}',
  approvalUntil: 'Until {when}',
  approvalRun: 'Run now',
  approvalDrop: 'Give up',
  approvalSent: 'Sent for approval',
  usageTitle: 'Use of the assistant',
  usageOut: 'Monthly limit reached',
  usageToday: 'Today, you',
  usageMonth: 'This month, you',
  usageWeek: 'This week, you',
  usageApp: 'This month, {app}',
  usageRenews: 'Today’s share renews every night.',
  usageRenewsAt: 'Renews {when}.',
  usageBack: 'Available again on the first day of the month.',
  usageLimitOut: 'Limit reached',
  usageBackAt: 'Available again {when}.',
  usageAria: 'Use today: {pct}',
  usageOutAria: 'Monthly limit reached',
  voiceDialog: '{title}, voice mode',
  keyboard: 'Back to the keyboard',
  mute: 'Mute the microphone',
  unmute: 'Unmute the microphone',
  micOff: 'Microphone off',
  endVoice: 'End voice mode',
  talkOver: 'Interrupt by speaking',
  talkOverOn: 'If you speak while {title} speaks, it stops and listens',
  talkOverOff: 'Turns: the microphone opens when {title} has finished speaking',
  details: 'Details',
  minimize: 'Minimize',
  minimizeHint: 'Minimize: the voice conversation goes on in the orb',
  restore: 'Open again',
  restoreHint: 'Open the panel again',
  openChart: 'Open',
  small: 'Write here, without opening',
  smallHint: 'Shrink to the icon',
  closeSmall: 'Close the small view',
  askMore: 'Ask something else…',
  launcherActions: 'Actions for {title}',
  layoutSide: 'Place beside the page',
  layoutWide: 'Make it wide',
  layoutFloat: 'Shrink to a window',
  panelWidth: 'Panel width',
  askSelection: 'Ask {title}',
  removeQuote: 'Remove the quote',
  copy: 'Copy the answer',
  copied: 'Copied',
  answerReady: 'The answer is ready',
  voiceActions: 'Voice mode',
  chartOther: 'Other',
  current: 'Current',
  previous: 'Previous',
  since: '{delta} since {label}',
  total: 'total',
  stepDone: 'done',
  stepCurrent: 'in progress',
  stepTodo: 'to do',
  differences: (n) => `${n} ${n === 1 ? 'difference' : 'differences'}`,
  same: 'They match',
  differs: 'different',
  menu: 'More',
  memoryMenu: 'What {title} remembers',
  memoryTitle: 'What {title} remembers',
  memoryBack: 'Back to the conversation',
  memoryIntro: 'What {title} remembers about you helps it answer better. You can change or delete it at any time.',
  memoryPreference: 'How you like answers',
  memorySemantic: 'About your work',
  memoryEpisodic: 'Past conversations',
  memoryEmpty: 'Nothing yet. As you talk, {title} keeps here what helps it help you.',
  memoryLoading: 'Loading…',
  memoryLoadFailed: 'What {title} remembers cannot be loaded right now.',
  retry: 'Try again',
  memoryEditedByYou: 'edited by you',
  memoryEdit: 'Edit',
  memoryEditLabel: 'Edit this memory',
  memoryDelete: 'Delete',
  memoryDeleteLabel: 'Delete this memory',
  memorySave: 'Save',
  memoryRefused: 'This cannot be kept: a memory may not contain instructions, passwords or personal data.',
  memoryFailed: 'That did not work. Try again.',
  memoryForgetAll: 'Forget everything',
  memoryForgetAllConfirm: 'Forget everything that is remembered about you? This cannot be undone.',
  memoryOff: 'Memory is off for you: {title} does not remember anything from one conversation to the next.',
  memoryTurnOn: 'Turn on memory',
  memoryTurnOff: 'Turn off memory',
  memoryTurnOffConfirm: 'Turn off memory? Everything remembered about you is deleted, and nothing new is kept.',
  memoryTurnOffAction: 'Turn off and delete',
  memoryAsk: 'May I remember things about your work to help you better? You can see, change or delete them at any time.',
  memoryAskLabel: 'Memory',
  memoryAskYes: 'Yes',
  memoryAskNo: 'No thanks',
  memoryOnNote: 'Thank you. You can see what is remembered from the menu.',
  memoryOffNote: 'All right: nothing will be remembered.',
  connectionsMenu: 'Connections',
  connectionsTitle: 'Connections',
  connectionsIntro: 'Accounts {title} can use on your behalf, with your permissions. It always asks before it writes or creates anything.',
  connectionsEmpty: 'There is nothing to connect here.',
  connectionsLoading: 'Loading…',
  connectionsLoadFailed: 'Your connections cannot be loaded right now.',
  connectionConnected: 'Connected',
  connectionExpired: 'Expired: connect again',
  connectionNotConnected: 'Not connected',
  connectionAccount: 'as {account}',
  connectionLastUsed: 'last used {when}',
  connectionFamilies: 'Can use: {families}',
  connectionFamilyMail: 'mail',
  connectionFamilyCalendar: 'calendar',
  connectionFamilyFiles: 'files',
  connect: 'Connect',
  reconnect: 'Connect again',
  disconnect: 'Disconnect',
  disconnectConfirm: 'Disconnect {provider}? {title} will no longer reach your account, until you connect it again.',
  connectionWaiting: 'Finish in the window that opened, then come back here.',
  connectionFailed: 'That did not work. Try again.',
  connectCardTitle: 'Connect {provider}',
  connectCardText: 'To do this, {title} needs access to your {provider} account.',
  cardRow: '{n} cards, scroll sideways',
  connectCardDone: '{provider} is connected: ask again.',
}

export const it: Strings = {
  open: 'Apri {title}',
  close: 'Chiudi',
  tagline: 'Il tuo assistente',
  working: 'Sto lavorando…',
  thinking: 'Sto pensando…',
  speaking: 'Sto parlando…',
  listening: 'Ti ascolto…',
  interrupted: 'Interrotta, ti ascolto…',
  history: 'Conversazioni',
  noHistory: 'Nessuna conversazione.',
  untitled: 'Conversazione',
  newChat: 'Nuova conversazione',
  placeholder: 'Chiedi a {title}…',
  placeholderDictating: 'Parla, scrivo io…',
  placeholderVoice: 'Ti ascolto…',
  placeholderVoiceSpeaking: 'Parla per interrompere…',
  message: 'Messaggio per {title}',
  send: 'Invia',
  stop: 'Ferma',
  dictate: 'Detta',
  stopDictation: 'Ferma la dettatura',
  voiceMode: 'Modalità vocale',
  voiceModeHint: 'Modalità vocale: parli e {title} ti risponde anche a voce',
  leaveVoice: 'Esci dalla modalità vocale',
  recognitionUnsupported: 'Il riconoscimento vocale sul dispositivo non è disponibile in questo browser',
  recognitionDownloadable: 'Al primo uso scarica sul dispositivo il riconoscimento vocale della tua lingua',
  recognitionDownloading: 'Scarico il riconoscimento vocale sul dispositivo. Solo la prima volta, può volerci un minuto…',
  recognitionReady: 'Riconoscimento vocale pronto: puoi parlare.',
  recognitionFailed: 'Il riconoscimento vocale non si è scaricato. Riprova o scrivi.',
  speechUnavailable: 'Su questo dispositivo non c’è una voce in italiano: le risposte restano scritte. Puoi installarla nelle impostazioni di sistema.',
  unreachable: 'L’assistente non è raggiungibile.',
  attach: 'Allega file',
  removeFile: 'Rimuovi {name}',
  fileTooLarge: '{name} è troppo grande (al massimo {max}).',
  fileKind: '{name}: questo tipo di file non è accettato.',
  tooManyFiles: 'Al massimo {n} file per messaggio.',
  fileUnsupported: 'L’assistente non legge le immagini.',
  fileUnreadable: 'Un file non si può leggere: non contiene testo.',
  filesFull: 'Questa conversazione non accetta altri file.',
  fileRefused: 'Un file non è stato accettato.',
  download: 'Scarica',
  downloadFile: 'Scarica {name}',
  fileGone: 'File non più disponibile',
  downloadFailed: 'Il download non è partito. Riprova.',
  fileTypeSheet: 'Foglio Excel',
  fileTypeDoc: 'Documento Word',
  fileTypeSlides: 'Presentazione PowerPoint',
  fileTypePdf: 'PDF',
  fileTypeCsv: 'CSV',
  fileTypeImage: 'Immagine',
  fileTypeOther: 'File',
  helpful: 'Risposta utile',
  notHelpful: 'Risposta non utile',
  toolFailed: 'non riuscito',
  toolRunning: '…',
  toolPreparing: 'in preparazione',
  toolWaiting: 'in attesa della tua conferma',
  toolSkipped: 'non eseguito',
  toolStopped: 'interrotto',
  stepOne: '1 passaggio',
  stepsCount: '{n} passaggi',
  stepsTime: '{steps} in {time}',
  toolRetried: 'riprovato',
  reasoning: 'Ragionamento',
  sources: 'Fonti',
  doubtNone: 'Nessuna delle fonti lette lo dice.',
  doubtContradicted: 'Una fonte dice altro.',
  doubtSource: 'La fonte {n} dice altro.',
  doubtNumber: 'Questa cifra non è nelle fonti lette.',
  doubtDate: 'Questa data non è nelle fonti lette.',
  doubtNegation: 'Una fonte dice il contrario.',
  sourcesNotChecked: 'Non confrontata con le fonti.',
  sourcePage: 'p. {page}',
  searching: 'Ricerca nei documenti',
  toolRunCode: 'Elaboro i dati',
  toolCodeRun: 'Eseguo il codice',
  toolSkillRun: 'Preparo il file',
  toolSkillLoad: 'Leggo le istruzioni',
  toolReadPage: 'Guardo la pagina',
  toolShowOnPage: 'Mostro il punto sulla pagina',
  toolForm: 'Compilo il modulo',
  toolGeneric: 'Uso uno strumento',
  toolRepeated: '{n} volte',
  openSource: 'Apri la fonte: {title}',
  followUps: 'Potresti chiedere',
  other: 'Altro…',
  yourAnswer: 'La tua risposta',
  writeAnswer: 'Oppure scrivi la tua risposta',
  submit: 'Invia',
  confirmChoice: 'Conferma',
  confirmTitle: 'Confermi questa modifica?',
  confirmAskTitle: 'Procedo?',
  confirmShowAll: 'Mostra tutto',
  edit: 'Modifica',
  regenerate: 'Rigenera la risposta',
  editing: 'Modifichi il tuo ultimo messaggio',
  cancelEdit: 'Annulla',
  confirmed: 'Modifica confermata',
  cancelled: 'Modifica annullata',
  closed: 'Richiesta chiusa',
  confirm: 'Conferma',
  cancel: 'Annulla',
  approvalPending: 'In attesa di approvazione',
  approvalApproved: 'Approvata: puoi eseguirla',
  approvalRejected: 'Non approvata',
  approvalExpired: 'La richiesta è scaduta',
  approvalWithdrawn: 'Richiesta ritirata',
  approvalRunning: 'In esecuzione',
  approvalDone: 'Approvata ed eseguita',
  approvalFailed: 'Approvata, ma è terminata con un errore',
  approvalUnknown: 'Interrotta: verifica se è stata eseguita',
  approvalBy: 'Decisione di {who}',
  approvalUntil: 'Fino al {when}',
  approvalRun: 'Esegui ora',
  approvalDrop: 'Rinuncia',
  approvalSent: 'Inviata per l’approvazione',
  usageTitle: 'Uso dell’assistente',
  usageOut: 'Limite del mese raggiunto',
  usageToday: 'Oggi, tu',
  usageMonth: 'Questo mese, tu',
  usageWeek: 'Questa settimana, tu',
  usageApp: 'Questo mese, {app}',
  usageRenews: 'La quota di oggi si rinnova ogni notte.',
  usageRenewsAt: 'Si rinnova {when}.',
  usageBack: 'Torna disponibile il primo giorno del mese.',
  usageLimitOut: 'Limite raggiunto',
  usageBackAt: 'Torna disponibile {when}.',
  usageAria: 'Uso di oggi: {pct}',
  usageOutAria: 'Limite del mese raggiunto',
  voiceDialog: '{title}, modalità vocale',
  keyboard: 'Torna alla tastiera',
  mute: 'Silenzia il microfono',
  unmute: 'Riattiva il microfono',
  micOff: 'Microfono spento',
  endVoice: 'Termina la modalità vocale',
  talkOver: 'Interrompi parlando',
  talkOverOn: 'Se parli mentre {title} parla, si ferma e ti ascolta',
  talkOverOff: 'A turni: il microfono si apre quando {title} ha finito di parlare',
  details: 'Dettagli',
  minimize: 'Riduci',
  minimizeHint: 'Riduci: la conversazione a voce continua nella sfera',
  restore: 'Riapri',
  restoreHint: 'Riapri il pannello',
  openChart: 'Apri',
  small: 'Scrivi qui, senza aprire',
  smallHint: 'Riduci a icona',
  closeSmall: 'Chiudi la versione piccola',
  askMore: 'Chiedi altro…',
  launcherActions: 'Azioni di {title}',
  layoutSide: 'Affianca alla pagina',
  layoutWide: 'Allarga',
  layoutFloat: 'Riduci a finestra',
  panelWidth: 'Larghezza del pannello',
  askSelection: 'Chiedi a {title}',
  removeQuote: 'Togli la citazione',
  copy: 'Copia la risposta',
  copied: 'Copiata',
  answerReady: 'La risposta è pronta',
  voiceActions: 'Modalità vocale',
  chartOther: 'Altro',
  current: 'Attuale',
  previous: 'Precedente',
  since: '{delta} da {label}',
  total: 'totale',
  stepDone: 'fatto',
  stepCurrent: 'in corso',
  stepTodo: 'da fare',
  differences: (n) => `${n} ${n === 1 ? 'differenza' : 'differenze'}`,
  same: 'Coincidono',
  differs: 'diverso',
  menu: 'Altro',
  memoryMenu: 'Cosa ricordo di te',
  memoryTitle: 'Cosa ricordo di te',
  memoryBack: 'Torna alla conversazione',
  memoryIntro: 'Quello che ricordo di te mi aiuta a risponderti meglio. Puoi modificarlo o cancellarlo quando vuoi.',
  memoryPreference: 'Come preferisci le risposte',
  memorySemantic: 'Sul tuo lavoro',
  memoryEpisodic: 'Conversazioni passate',
  memoryEmpty: 'Ancora niente. Mentre parliamo, qui terrò quello che mi aiuta ad aiutarti.',
  memoryLoading: 'Caricamento…',
  memoryLoadFailed: 'Al momento non riesco a caricare quello che ricordo.',
  retry: 'Riprova',
  memoryEditedByYou: 'modificato da te',
  memoryEdit: 'Modifica',
  memoryEditLabel: 'Modifica questo ricordo',
  memoryDelete: 'Elimina',
  memoryDeleteLabel: 'Elimina questo ricordo',
  memorySave: 'Salva',
  memoryRefused: 'Non posso ricordarlo: un ricordo non può contenere istruzioni, password o dati personali.',
  memoryFailed: 'Non è riuscito. Riprova.',
  memoryForgetAll: 'Dimentica tutto',
  memoryForgetAllConfirm: 'Dimentico tutto quello che ricordo di te? Non si può annullare.',
  memoryOff: 'La memoria è disattivata per te: non ricordo nulla da una conversazione all’altra.',
  memoryTurnOn: 'Attiva la memoria',
  memoryTurnOff: 'Disattiva la memoria',
  memoryTurnOffConfirm: 'Disattivo la memoria? Cancello tutto quello che ricordo di te e smetto di ricordare.',
  memoryTurnOffAction: 'Disattiva e cancella',
  memoryAsk: 'Posso ricordare alcune cose sul tuo lavoro per aiutarti meglio? Puoi vederle, modificarle o cancellarle quando vuoi.',
  memoryAskLabel: 'Memoria',
  memoryAskYes: 'Sì',
  memoryAskNo: 'No, grazie',
  memoryOnNote: 'Grazie. Trovi quello che ricordo nel menu.',
  memoryOffNote: 'D’accordo: non ricorderò nulla.',
  connectionsMenu: 'Collegamenti',
  connectionsTitle: 'Collegamenti',
  connectionsIntro: 'Gli account che {title} può usare per tuo conto, con i tuoi permessi. Prima di scrivere o creare qualcosa ti chiede sempre conferma.',
  connectionsEmpty: 'Non c’è nulla da collegare qui.',
  connectionsLoading: 'Caricamento…',
  connectionsLoadFailed: 'Al momento non riesco a caricare i tuoi collegamenti.',
  connectionConnected: 'Collegato',
  connectionExpired: 'Scaduto: collegalo di nuovo',
  connectionNotConnected: 'Non collegato',
  connectionAccount: 'come {account}',
  connectionLastUsed: 'ultimo uso {when}',
  connectionFamilies: 'Può usare: {families}',
  connectionFamilyMail: 'posta',
  connectionFamilyCalendar: 'calendario',
  connectionFamilyFiles: 'file',
  connect: 'Collega',
  reconnect: 'Collega di nuovo',
  disconnect: 'Scollega',
  disconnectConfirm: 'Scollegare {provider}? {title} non potrà più accedere al tuo account finché non lo colleghi di nuovo.',
  connectionWaiting: 'Completa nella finestra che si è aperta, poi torna qui.',
  connectionFailed: 'Non ha funzionato. Riprova.',
  connectCardTitle: 'Collega {provider}',
  connectCardText: 'Per farlo, {title} ha bisogno di accedere al tuo account {provider}.',
  cardRow: '{n} schede, scorri di lato',
  connectCardDone: '{provider} è collegato: chiedimelo di nuovo.',
}

export const strings: Record<'en' | 'it', Strings> = { en, it }

/** The strings of a locale (unknown codes fall back to English) with the overrides applied. */
export function stringsFor(locale: string | null | undefined, overrides?: Partial<Strings> | null): Strings {
  const base = strings[(locale ?? 'en').slice(0, 2) as 'en' | 'it'] ?? en
  return { ...base, ...(overrides ?? {}) }
}

/** Replace `{name}` placeholders. */
export function fill(text: string, values: Record<string, string>): string {
  return text.replace(/\{(\w+)\}/g, (m, k: string) => values[k] ?? m)
}
