/**
 * What a shared page says beside the chat, in the visitor's language: English and Italian, English for any other. Kept
 * apart from the console's dictionaries, which a visitor would download for nothing.
 */
export interface Words {
  opening: string
  closedTitle: string
  closedText: string
  failedTitle: string
  failedText: string
  again: string
  signInText: string
  signIn: string
  signOut: string
  refused: string
  ai: string
  notice: string
}

const en: Words = {
  opening: 'Opening the page',
  closedTitle: 'This page is not available',
  closedText: 'The link may have expired or been withdrawn. Ask whoever sent it to you for a new one.',
  failedTitle: 'The page did not open',
  failedText: 'The service did not answer. Try again in a moment.',
  again: 'Try again',
  signInText: 'Sign in with your work account to use this page.',
  signIn: 'Sign in',
  signOut: 'Sign out',
  refused: 'The sign-in was refused. Use the account of the organisation this page belongs to.',
  ai: 'You are writing to an AI assistant, which can make mistakes.',
  notice: 'Privacy notice',
}

const it: Words = {
  opening: 'Apertura della pagina',
  closedTitle: 'Questa pagina non è disponibile',
  closedText: 'Il link può essere scaduto o essere stato ritirato. Chiedine uno nuovo a chi te lo ha mandato.',
  failedTitle: 'La pagina non si è aperta',
  failedText: 'Il servizio non ha risposto. Riprova tra poco.',
  again: 'Riprova',
  signInText: 'Accedi con il tuo account di lavoro per usare questa pagina.',
  signIn: 'Accedi',
  signOut: 'Esci',
  refused: 'Accesso rifiutato. Usa l’account dell’organizzazione a cui appartiene questa pagina.',
  ai: 'Stai scrivendo a un assistente AI, che può commettere errori.',
  notice: 'Informativa sulla privacy',
}

export const words = { en, it }

/** The words of a browser language (`it-CH` reads Italian). */
export const wordsFor = (language: string): Words => (/^it\b/i.test(language) ? it : en)
