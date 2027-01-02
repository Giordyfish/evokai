"""The words of the pages a gateway's person sees, in English and Italian."""

from __future__ import annotations

EN = {
    "title": "Company data",
    "signin.title": "Sign in",
    "signin.lead": "You need to sign in to use the company's data from your AI apps.",
    "signin.key": "Your Evokai key",
    "signin.key.hint": "It starts with evk_gw_. The people who manage Evokai gave it to you.",
    "signin.go": "Sign in",
    "signin.or": "or",
    "signin.out": "Sign out",
    "signin.as": "Signed in as {name}, group {group}.",
    "computer.signin": "Sign in to connect Evokai Desktop, on this computer, to your company.",
    "computer.title": "Connect this computer to {company}?",
    "computer.lead": "You join as {name}, group {group}.",
    "computer.note": (
        "Go on only if you have just pressed Sign in in Evokai Desktop on this computer. Before "
        "anything changes, the program tells you what the company decides and sees."
    ),
    "computer.yes": "Connect this computer",
    "allow.title": "{app} asks to use the company's data",
    "allow.lead": "If you allow it, {app} can use these tools as you, until you remove it.",
    "allow.back": "The sign-in goes back to {host}.",
    "allow.unknown": (
        "Evokai does not know this address, and the name is the one the app gave itself. "
        "Allow it only if you started this from an app you trust."
    ),
    "allow.local": (
        "This is a program on this computer; the name is the one it gave itself. "
        "Allow it only if you started this."
    ),
    "allow.reads": "It can read",
    "allow.changes": "It can change",
    "allow.asks.person": "each time, after you confirm",
    "allow.asks.manager": "each time, after a manager confirms",
    "allow.asks.none": "without asking anyone",
    "allow.none": "Nothing is available to you now. What the group shares later will be.",
    "allow.sure": "I started this, and I want this app to use the company's data",
    "allow.yes": "Allow",
    "allow.no": "Do not allow",
    "allow.closed.provider": "The group has not enabled {app}.",
    "allow.closed.tool": "{app} is not allowed for you in this group.",
    "allow.closed.unsure": (
        "This group does not allow every AI app, and Evokai cannot check which one this is. Use "
        "Claude or ChatGPT on the web, which it recognises, or ask who manages the group to allow "
        "the apps it blocks."
    ),
    "allow.closed.protection": (
        "The group's data protection rules do not let its data reach {app}."
    ),
    "home.lead": "What your AI apps can do with the company's data, and what waits for you.",
    "home.waiting": "Waiting for your confirmation",
    "home.waiting.none": "Nothing is waiting.",
    "home.open": "Open",
    "home.apps": "Connected apps",
    "home.apps.none": "No app is connected.",
    "home.apps.keys": "Programs that use your Evokai key are not listed here.",
    "home.app.since": "connected {at}",
    "home.app.used": "last used {at}",
    "home.remove": "Remove",
    "send.signin": "Sign in to decide what to do with your message.",
    "send.title": "Evokai stopped your message",
    "send.input.secrets": "It holds what looks like a password or an access key.",
    "send.pii.model": "It holds personal data.",
    "send.input.unread": "It holds an image or a file that Evokai cannot read.",
    "send.input.size": "It is very long: {detail} characters.",
    "send.scope": "It mentions a topic your group does not send to AI: {detail}.",
    "send.note": (
        "If you send it as it is, {tool} and its provider read it. Your group records that you "
        "chose to, and the kind of data, never the data."
    ),
    "send.always": "Do not ask me again about this data",
    "send.hide": "Hide and send",
    "send.send": "Send as it is",
    "send.stop": "Do not send",
    "send.done": "Now send it again",
    "send.done.text": "Go back to your app and send the same message: you have ten minutes.",
    "send.stopped": "It stays stopped",
    "send.stopped.text": "Nothing was sent.",
    "send.gone": "This question is over",
    "send.gone.text": "Ten minutes have passed, or you answered already. Send the message again.",
    "sent.title": "What you send as it is",
    "sent.lead": "Evokai does not ask you about these any more. Each is the name of its place.",
    "sent.none": "Nothing: Evokai asks you every time.",
    "sent.hide": "Ask me again",
    "send.t.secret": "password or key",
    "send.t.person_name": "name",
    "send.t.email": "e-mail",
    "send.t.phone": "phone number",
    "send.t.address": "address",
    "send.t.birth_date": "date of birth",
    "send.t.iban": "IBAN",
    "send.t.card": "payment card",
    "send.t.codice_fiscale": "Italian tax code",
    "send.t.partita_iva": "VAT number",
    "send.t.other": "personal data",
    "confirm.title": "Confirm this action?",
    "confirm.lead": "{app} asks to run {tool} on {server}, as you. Nothing has happened yet.",
    "confirm.about": "What it does, in the words of its server: {text}",
    "confirm.app": "An app that uses your key",
    "confirm.unsure": (
        "The app signed in from {host}. The name is the one it gave itself: Evokai cannot check it."
    ),
    "confirm.unsure.key": (
        "The app uses your Evokai key. The name is the one it gave itself: Evokai cannot check it."
    ),
    "confirm.arguments": "Exactly what will be sent",
    "value.size": "Characters: {chars}. Lines: {lines}.",
    "value.lines": "{n} empty lines",
    "value.spaces": "{n} spaces",
    "confirm.empty": "No values.",
    "confirm.until": "It expires at {at} (UTC). It runs once.",
    "confirm.sure": "I have read what it does",
    "confirm.yes": "Confirm",
    "confirm.no": "Refuse",
    "confirm.done": "Done",
    "confirm.done.text": "It ran. Your app can read the result now: go back to it.",
    "confirm.failed": "It did not work",
    "confirm.failed.text": "It ran and ended with an error. Your app can read what it said.",
    "confirm.refused": "Refused",
    "confirm.refused.text": "Nothing was done.",
    "confirm.gone": "This request is over",
    "confirm.gone.text": "It was decided already, it expired, or the tool is no longer shared.",
    "error.title": "This cannot go on",
    "error.not_found": "This page does not exist, or is not for you.",
    "error.client": "The app that sent you here is not known. Connect it again from the app.",
    "error.redirect": "The app asked to go back to an address it did not register.",
    "error.request": "The app sent a request that is not complete. Connect it again from the app.",
    "error.computer": "Start again from Evokai Desktop, on the page Your company.",
    "error.resource": "The app asked for something that is not on this server.",
    "error.sure": "Tick the box first: go back, tick it and press the button again.",
    "error.form": "The page was open for too long, or was not opened from here. Go back and retry.",
    "error.many": "Too many attempts. Try again in a few minutes.",
    "error.key": "This key is not valid.",
    "error.sso": "In your company you sign in with your work account, not with the key.",
    "error.unknown_person": "Your e-mail is not in any group. Ask the people who manage Evokai.",
    "error.several_people": (
        "Your e-mail is on more than one key. Ask the people who manage Evokai to keep one."
    ),
    "error.email_unverified": "Your work account does not vouch for your e-mail.",
    "error.not_allowed": "Your e-mail is not allowed here.",
    "error.not_in_directory": "Your account is not among the people your company shares here.",
    "error.left": "Your company deactivated your account.",
    "error.mfa_required": "Your company asks for a second step at sign-in, and it was missing.",
    "error.state": "The sign-in took too long, or was started elsewhere. Try again.",
    "error.provider": "The sign-in with your work account did not work. Try again.",
}

IT = {
    "title": "Dati aziendali",
    "signin.title": "Accedi",
    "signin.lead": "Per usare i dati aziendali dalle tue app di IA devi accedere.",
    "signin.key": "La tua chiave Evokai",
    "signin.key.hint": "Comincia con evk_gw_. Te l'ha data chi gestisce Evokai.",
    "signin.go": "Accedi",
    "signin.or": "oppure",
    "signin.out": "Esci",
    "signin.as": "Accesso come {name}, gruppo {group}.",
    "computer.signin": "Accedi per collegare Evokai Desktop di questo computer alla tua azienda.",
    "computer.title": "Collegare questo computer a {company}?",
    "computer.lead": "Entri come {name}, gruppo {group}.",
    "computer.note": (
        "Continua solo se hai appena premuto Accedi in Evokai Desktop su questo computer. Prima "
        "che cambi qualcosa, il programma ti dice cosa decide e cosa vede l'azienda."
    ),
    "computer.yes": "Collega questo computer",
    "allow.title": "{app} chiede di usare i dati aziendali",
    "allow.lead": "Se lo permetti, {app} usa questi strumenti a tuo nome, finché non la rimuovi.",
    "allow.back": "L'accesso torna a {host}.",
    "allow.unknown": (
        "Evokai non conosce questo indirizzo, e il nome è quello che l'app si è data. "
        "Permettilo solo se hai cominciato tu da un'app di cui ti fidi."
    ),
    "allow.local": (
        "È un programma su questo computer; il nome è quello che si è dato. "
        "Permettilo solo se hai cominciato tu."
    ),
    "allow.reads": "Può leggere",
    "allow.changes": "Può modificare",
    "allow.asks.person": "ogni volta, dopo la tua conferma",
    "allow.asks.manager": "ogni volta, dopo la conferma di un responsabile",
    "allow.asks.none": "senza chiedere a nessuno",
    "allow.none": "Ora non hai niente a disposizione. Avrai ciò che il gruppo condividerà.",
    "allow.sure": "L'ho chiesto io, e voglio che questa app usi i dati aziendali",
    "allow.yes": "Permetti",
    "allow.no": "Non permettere",
    "allow.closed.provider": "Il gruppo non ha abilitato {app}.",
    "allow.closed.tool": "In questo gruppo {app} non è permessa a te.",
    "allow.closed.unsure": (
        "Questo gruppo non permette tutte le app di IA, ed Evokai non può controllare quale sia "
        "questa. Usa Claude o ChatGPT sul web, che riconosce, o chiedi a chi gestisce il gruppo di "
        "permettere le app che blocca."
    ),
    "allow.closed.protection": (
        "Le regole di protezione dei dati del gruppo non fanno arrivare i suoi dati a {app}."
    ),
    "home.lead": "Cosa possono fare le tue app di IA con i dati aziendali, e cosa aspetta te.",
    "home.waiting": "In attesa della tua conferma",
    "home.waiting.none": "Non c'è niente in attesa.",
    "home.open": "Apri",
    "home.apps": "App collegate",
    "home.apps.none": "Nessuna app è collegata.",
    "home.apps.keys": "I programmi che usano la tua chiave Evokai non sono in questo elenco.",
    "home.app.since": "collegata il {at}",
    "home.app.used": "usata l'ultima volta il {at}",
    "home.remove": "Rimuovi",
    "send.signin": "Accedi per decidere cosa fare del tuo messaggio.",
    "send.title": "Evokai ha fermato il tuo messaggio",
    "send.input.secrets": "Contiene quella che sembra una password o una chiave di accesso.",
    "send.pii.model": "Contiene dati personali.",
    "send.input.unread": "Contiene un'immagine o un file che Evokai non sa leggere.",
    "send.input.size": "È molto lungo: {detail} caratteri.",
    "send.scope": "Parla di un argomento che il tuo gruppo non manda all'IA: {detail}.",
    "send.note": (
        "Se lo invii così com'è, {tool} e il suo fornitore lo leggono. Il tuo gruppo registra che "
        "l'hai scelto tu e il tipo di dato, mai il dato."
    ),
    "send.always": "Non chiedermelo più per questo dato",
    "send.hide": "Nascondi e invia",
    "send.send": "Invia così com'è",
    "send.stop": "Non inviare",
    "send.done": "Ora mandalo di nuovo",
    "send.done.text": "Torna alla tua app e manda lo stesso messaggio: hai dieci minuti.",
    "send.stopped": "Resta fermo",
    "send.stopped.text": "Non è stato inviato niente.",
    "send.gone": "Questa domanda è chiusa",
    "send.gone.text": "Sono passati dieci minuti, o hai già risposto. Manda di nuovo il messaggio.",
    "sent.title": "Cosa invii in chiaro",
    "sent.lead": "Evokai non ti chiede più di questi dati. Vedi il nome che li sostituisce.",
    "sent.none": "Niente: Evokai te lo chiede ogni volta.",
    "sent.hide": "Chiedimelo di nuovo",
    "send.t.secret": "password o chiave",
    "send.t.person_name": "nome",
    "send.t.email": "e-mail",
    "send.t.phone": "telefono",
    "send.t.address": "indirizzo",
    "send.t.birth_date": "data di nascita",
    "send.t.iban": "IBAN",
    "send.t.card": "carta di pagamento",
    "send.t.codice_fiscale": "codice fiscale",
    "send.t.partita_iva": "partita IVA",
    "send.t.other": "dato personale",
    "confirm.title": "Confermi questa azione?",
    "confirm.lead": "{app} chiede di eseguire {tool} su {server}, a tuo nome. Non è ancora "
    "successo niente.",
    "confirm.about": "Cosa fa, con le parole del suo server: {text}",
    "confirm.app": "Un'app che usa la tua chiave",
    "confirm.unsure": (
        "L'app ha fatto l'accesso da {host}. Il nome è quello che si è data: Evokai non può "
        "controllarlo."
    ),
    "confirm.unsure.key": (
        "L'app usa la tua chiave Evokai. Il nome è quello che si è data: Evokai non può "
        "controllarlo."
    ),
    "confirm.arguments": "Esattamente cosa verrà inviato",
    "value.size": "Caratteri: {chars}. Righe: {lines}.",
    "value.lines": "{n} righe vuote",
    "value.spaces": "{n} spazi",
    "confirm.empty": "Nessun valore.",
    "confirm.until": "Scade alle {at} (UTC). Viene eseguita una volta sola.",
    "confirm.sure": "Ho letto che cosa fa",
    "confirm.yes": "Conferma",
    "confirm.no": "Rifiuta",
    "confirm.done": "Fatto",
    "confirm.done.text": "Eseguita. La tua app ora può leggere il risultato: torna lì.",
    "confirm.failed": "Non è riuscita",
    "confirm.failed.text": "Eseguita, ma è finita con un errore. La tua app può leggere quale.",
    "confirm.refused": "Rifiutata",
    "confirm.refused.text": "Non è stato fatto niente.",
    "confirm.gone": "Questa richiesta è chiusa",
    "confirm.gone.text": "È già stata decisa, è scaduta, o lo strumento non è più condiviso.",
    "error.title": "Non si può continuare",
    "error.not_found": "Questa pagina non esiste, o non è per te.",
    "error.client": "L'app da cui arrivi non è conosciuta. Collegala di nuovo dall'app.",
    "error.redirect": "L'app ha chiesto di tornare a un indirizzo che non ha registrato.",
    "error.request": "L'app ha mandato una richiesta incompleta. Collegala di nuovo dall'app.",
    "error.computer": "Ricomincia da Evokai Desktop, alla voce La tua azienda.",
    "error.resource": "L'app ha chiesto qualcosa che non è su questo server.",
    "error.sure": "Prima spunta la casella: torna indietro, spuntala e premi di nuovo.",
    "error.form": "La pagina è rimasta aperta troppo, o non è stata aperta da qui. Torna indietro "
    "e riprova.",
    "error.many": "Troppi tentativi. Riprova tra qualche minuto.",
    "error.key": "Questa chiave non è valida.",
    "error.sso": "Nella tua azienda si accede con l'account di lavoro, non con la chiave.",
    "error.unknown_person": "La tua e-mail non è in nessun gruppo. Chiedi a chi gestisce Evokai.",
    "error.several_people": (
        "La tua e-mail è su più di una chiave. Chiedi a chi gestisce Evokai di tenerne una."
    ),
    "error.email_unverified": "Il tuo account di lavoro non garantisce la tua e-mail.",
    "error.not_allowed": "La tua e-mail non è ammessa qui.",
    "error.not_in_directory": "Il tuo account non è tra quelli che la tua azienda condivide qui.",
    "error.left": "La tua azienda ha disattivato il tuo account.",
    "error.mfa_required": "La tua azienda chiede un secondo passaggio all'accesso, e mancava.",
    "error.state": "L'accesso ha richiesto troppo tempo o è cominciato altrove. Riprova.",
    "error.provider": "L'accesso con l'account di lavoro non è riuscito. Riprova.",
}


def language(accept: str) -> str:
    """The language of a page, from the browser's ``Accept-Language``.

    Returns:
        ``it`` or ``en``: the first of the two the browser names.
    """
    for part in accept.lower().split(","):
        code = part.split(";")[0].strip()[:2]
        if code in ("en", "it"):
            return code
    return "en"


def say(lang: str, key: str, **values: str) -> str:
    """A sentence.

    Returns:
        It, with the values in place.
    """
    return (IT if lang == "it" else EN)[key].format(**values)
