"""What people read when a gateway refuses, rewrites or masks: English and Italian.

The language is the gateway's (``defaults.locale``; another language falls back to English), or
``EVOKAI_PROXY_LOCALE`` when no gateway is known. A gateway may replace any text in its settings
(``gateway.proxy_messages``: key to text, same ``{placeholders}``). A reason never repeats the
value that matched.
"""

from __future__ import annotations

from typing import Any

from evokai.guard.secrets import RULES
from evokai.i18n import locale_of

SECRET_KINDS = frozenset({*(name for name, _ in RULES), "secret"})

TEXTS: dict[str, dict[str, str]] = {
    "en": {
        "refusal": (
            "⛔ Request blocked by the company policy: the content includes {reason}. "
            "Remove it and try again. If in doubt: {contact}."
        ),
        "refusal_other": (
            "⛔ Request blocked by the company policy: {reason}. If in doubt: {contact}."
        ),
        "instruction": (
            "Reply by repeating exactly the text between quotes, adding nothing and using no "
            'tools: "{refusal}"'
        ),
        "marker": "[Message removed by the company policy]",
        "tool_notice": (
            "[Output removed by the company policy. Reply by repeating exactly the text between "
            'quotes, adding nothing and using no tools: "{refusal}"]'
        ),
        "bridge": (
            "[Content blocked by the company policy: it includes {reason}. Tell the person the "
            "file was blocked and why.]"
        ),
        "format_unknown": (
            "⛔ Format not recognised by the company policy: the request was not sent. "
            "Update the app, or contact {contact}."
        ),
        "org_refused": (
            "⛔ Account outside the company: this app is signed in with an account that does "
            "not belong to the organisation. Sign in with your work account. "
            "If in doubt: {contact}."
        ),
        "unidentified": (
            "⛔ The company policy does not recognise this account yet: restart the app (or "
            "sign out and in again). If it goes on, contact {contact}."
        ),
        "unread_content": (
            "⛔ This request holds an image or a file the company policy cannot read, so it was "
            "not sent. Send it as text. If in doubt: {contact}."
        ),
        "too_large": (
            "⛔ Request too large for the company policy (over {mb} MB): send less at once."
        ),
        "contact": "IT",
        "masked": (
            "The model saw placeholders instead of {items} (company policy); the real values "
            "are back in this answer and in what your tools receive."
        ),
        "stopped": "◈ Evokai stopped this action ({tool}): {why}",
        "stopped.tools.policy": "it matches the rule `{rule}`.",
        "stopped.tools.egress": "the address {rule} is not among the allowed ones.",
        "stopped.tools.loop": "the same action was asked {rule} times in a row.",
        "stopped.supervisor": "the supervisor says: {rule}",
        "stopped.silent": "it is risky, and the supervisor did not answer.",
        "mask_unsupported": "This app's format cannot be masked, so the request was not sent.",
        "reason.input.secrets": "a secret or credential",
        "reason.pii.model": "personal data",
        "reason.scope": "a topic the policy does not allow",
        "reason.input.size": "too much text at once",
        "reason.input.unread": "it holds an image or a file that cannot be read",
        "reason.gateway.model": "the model {model} is not allowed",
        "reason.gateway.provider": "this provider is not enabled",
        "reason.gateway.tool": "this tool is not allowed",
        "reason.gateway.protection": "the data protection profile does not allow this provider",
        "reason.abuse.rate": "too many requests in a minute, wait a moment",
        "reason.gateway.cap": "you have used your token cap",
    },
    "it": {
        "refusal": (
            "⛔ Richiesta bloccata dalla policy aziendale: il contenuto include {reason}. "
            "Toglila e riprova. Per dubbi: {contact}."
        ),
        "refusal_other": (
            "⛔ Richiesta bloccata dalla policy aziendale: {reason}. Per dubbi: {contact}."
        ),
        "instruction": (
            "Rispondi ripetendo esattamente il testo tra virgolette, senza aggiungere altro e "
            'senza usare strumenti: "{refusal}"'
        ),
        "marker": "[Messaggio rimosso dalla policy aziendale]",
        "tool_notice": (
            "[Output rimosso dalla policy aziendale. Rispondi ripetendo esattamente il testo tra "
            'virgolette, senza aggiungere altro e senza usare strumenti: "{refusal}"]'
        ),
        "bridge": (
            "[Contenuto bloccato dalla policy aziendale: include {reason}. Di' alla persona che il "
            "file è stato bloccato e perché.]"
        ),
        "format_unknown": (
            "⛔ Formato non riconosciuto dalla policy aziendale: la richiesta non è stata "
            "inviata. Aggiorna l'app o contatta {contact}."
        ),
        "org_refused": (
            "⛔ Account non aziendale: questa app usa un account che non appartiene "
            "all'organizzazione. Accedi con l'account di lavoro. Per dubbi: {contact}."
        ),
        "unidentified": (
            "⛔ La policy aziendale non riconosce ancora questo account: riavvia l'app (o esci "
            "e rientra). Se continua, contatta {contact}."
        ),
        "unread_content": (
            "⛔ Questa richiesta contiene un'immagine o un file che la policy aziendale non sa "
            "leggere, quindi non è stata inviata. Mandalo come testo. Per dubbi: {contact}."
        ),
        "too_large": (
            "⛔ Richiesta troppo grande per la policy aziendale (oltre {mb} MB): inviane meno "
            "alla volta."
        ),
        "contact": "l'IT",
        "masked": (
            "Il modello ha visto dei segnaposto al posto di {items} (policy aziendale); i valori "
            "reali sono tornati in questa risposta e in ciò che ricevono i tuoi strumenti."
        ),
        "stopped": "◈ Evokai ha fermato questa azione ({tool}): {why}",
        "stopped.tools.policy": "corrisponde alla regola `{rule}`.",
        "stopped.tools.egress": "l'indirizzo {rule} non è tra quelli ammessi.",
        "stopped.tools.loop": "la stessa azione è stata chiesta {rule} volte di fila.",
        "stopped.supervisor": "il supervisore dice: {rule}",
        "stopped.silent": "è rischiosa e il supervisore non ha risposto.",
        "mask_unsupported": (
            "Il formato di questa app non consente di mascherare i dati, quindi la richiesta non "
            "è stata inviata."
        ),
        "reason.input.secrets": "un segreto o una credenziale",
        "reason.pii.model": "dati personali",
        "reason.scope": "un argomento che la policy non consente",
        "reason.input.size": "troppo testo in una volta",
        "reason.input.unread": "contiene un'immagine o un file che non si riesce a leggere",
        "reason.gateway.model": "il modello {model} non è consentito",
        "reason.gateway.provider": "questo provider non è abilitato",
        "reason.gateway.tool": "questo strumento non è consentito",
        "reason.gateway.protection": (
            "il profilo di protezione dei dati non consente questo provider"
        ),
        "reason.abuse.rate": "troppe richieste in un minuto, attendi un momento",
        "reason.gateway.cap": "hai esaurito il tuo tetto di token",
    },
}
PERSONAL: dict[str, dict[str, str]] = {
    "en": {
        "refusal": (
            "⛔ Evokai stopped this request: it includes {reason}. Remove it and try again, or "
            "change what is hidden in Evokai, Protection."
        ),
        "refusal_other": (
            "⛔ Evokai stopped this request: {reason}. You can change it in Evokai, Protection."
        ),
        "marker": "[Message removed by Evokai]",
        "tool_notice": (
            "[Output removed by Evokai. Reply by repeating exactly the text between quotes, "
            'adding nothing and using no tools: "{refusal}"]'
        ),
        "bridge": (
            "[Content stopped by Evokai: it includes {reason}. Tell the person the file was "
            "stopped and why.]"
        ),
        "format_unknown": (
            "⛔ Evokai could not read this request, so it was not sent. Update Evokai and the "
            "app, or change it in Evokai, Protection."
        ),
        "unread_content": (
            "⛔ This request holds an image or a file Evokai cannot read, so it was not sent. Send "
            "it as text, or change it in Evokai, Protection."
        ),
        "too_large": "⛔ Request too large for Evokai (over {mb} MB): send less at once.",
        "masked": (
            "The AI read placeholders instead of some data ({items}); the real values are back "
            "in this answer and in what your tools receive."
        ),
        "reason.gateway.tool": "you blocked this tool",
        "reason.gateway.provider": "this provider is turned off",
        "type.other": "{type}: {n}",
        "type.codice_fiscale": "tax codes: {n}",
        "type.partita_iva": "VAT numbers: {n}",
        "type.iban": "IBANs: {n}",
        "type.email": "e-mails: {n}",
        "type.phone": "phone numbers: {n}",
        "type.card": "payment cards: {n}",
        "type.person_name": "names: {n}",
        "type.address": "addresses: {n}",
        "type.birth_date": "birth dates: {n}",
        "type.identity_document": "identity documents: {n}",
        "type.health_card": "health cards: {n}",
        "type.vehicle_plate": "vehicle plates: {n}",
        "type.cadastral": "land registry data: {n}",
        "type.bank_account": "bank accounts: {n}",
        "type.card_detail": "card details: {n}",
        "type.credential": "passwords and PINs: {n}",
        "type.device": "device addresses: {n}",
        "type.location": "coordinates: {n}",
        "type.username": "usernames: {n}",
        "type.customer_code": "customer codes: {n}",
        "type.sensitive": "sensitive data: {n}",
        "type.place": "places: {n}",
        "type.attribute": "age and gender: {n}",
        "type.organization": "companies: {n}",
        "type.secret": "passwords or keys: {n}",
    },
    "it": {
        "refusal": (
            "⛔ Evokai ha fermato questa richiesta: contiene {reason}. Toglilo e riprova, oppure "
            "cambia cosa nascondere in Evokai, Protezione."
        ),
        "refusal_other": (
            "⛔ Evokai ha fermato questa richiesta: {reason}. Puoi cambiarlo in Evokai, Protezione."
        ),
        "marker": "[Messaggio rimosso da Evokai]",
        "tool_notice": (
            "[Output rimosso da Evokai. Rispondi ripetendo esattamente il testo tra virgolette, "
            'senza aggiungere altro e senza usare strumenti: "{refusal}"]'
        ),
        "bridge": (
            "[Contenuto fermato da Evokai: contiene {reason}. Di' alla persona che il file è "
            "stato fermato e perché.]"
        ),
        "format_unknown": (
            "⛔ Evokai non è riuscito a leggere questa richiesta, quindi non è stata inviata. "
            "Aggiorna Evokai e l'app, oppure cambialo in Evokai, Protezione."
        ),
        "unread_content": (
            "⛔ Questa richiesta contiene un'immagine o un file che Evokai non sa leggere, quindi "
            "non è stata inviata. Mandalo come testo, o cambialo in Evokai, Protezione."
        ),
        "too_large": (
            "⛔ Richiesta troppo grande per Evokai (oltre {mb} MB): inviane meno alla volta."
        ),
        "masked": (
            "L'IA ha letto dei segnaposto al posto di alcuni dati ({items}); i valori reali "
            "sono tornati in questa risposta e in ciò che ricevono i tuoi strumenti."
        ),
        "reason.gateway.tool": "hai bloccato questo strumento",
        "reason.gateway.provider": "questo fornitore è spento",
        "type.other": "{type}: {n}",
        "type.codice_fiscale": "codici fiscali: {n}",
        "type.partita_iva": "partite IVA: {n}",
        "type.iban": "IBAN: {n}",
        "type.email": "e-mail: {n}",
        "type.phone": "telefoni: {n}",
        "type.card": "carte di pagamento: {n}",
        "type.person_name": "nomi: {n}",
        "type.address": "indirizzi: {n}",
        "type.birth_date": "date di nascita: {n}",
        "type.identity_document": "documenti: {n}",
        "type.health_card": "tessere sanitarie: {n}",
        "type.vehicle_plate": "targhe: {n}",
        "type.cadastral": "dati catastali: {n}",
        "type.bank_account": "conti bancari: {n}",
        "type.card_detail": "dati di carte: {n}",
        "type.credential": "password e PIN: {n}",
        "type.device": "indirizzi di dispositivi: {n}",
        "type.location": "coordinate: {n}",
        "type.username": "nomi utente: {n}",
        "type.customer_code": "codici cliente: {n}",
        "type.sensitive": "dati sensibili: {n}",
        "type.place": "luoghi: {n}",
        "type.attribute": "età e genere: {n}",
        "type.organization": "aziende: {n}",
        "type.secret": "password o chiavi: {n}",
    },
}
"""Evokai Desktop's wording (``gateway.personal``): the rules are the person's, there is no
company and no IT to ask."""
CONTENT_CONTROLS = frozenset({"input.secrets", "pii.model", "scope", "input.size"})
"""Controls about what a request holds (the ``refusal`` text); the others use ``refusal_other``."""


class Texts:
    """The texts of one gateway (or of the deployment, without one)."""

    def __init__(self, gw: Any = None, *, locale: str = "en", contact: str = "") -> None:
        """Pick the language and the overrides.

        Args:
            gw: The gateway row, if known.
            locale: The language without a gateway.
            contact: ``EVOKAI_PROXY_CONTACT`` (a gateway's own ``contact`` setting wins).
        """
        lang = locale_of(gw) if gw is not None else locale
        lang = (lang or "en")[:2]
        self.lang = lang if lang in TEXTS else "en"
        settings = (getattr(gw, "gateway", None) or {}) if gw is not None else {}
        own = settings.get("proxy_messages")
        self._own: dict[str, str] = own if isinstance(own, dict) else {}
        self.personal = bool(settings.get("personal"))
        if self.personal:
            self._own = {**PERSONAL[self.lang], **self._own}
        self.contact = str(settings.get("contact") or contact or self.get("contact"))

    def get(self, key: str, **params: Any) -> str:
        """A text with its placeholders filled.

        Returns:
            The text.
        """
        text = self._own.get(key) or TEXTS[self.lang].get(key) or TEXTS["en"].get(key, key)
        for name, value in params.items():
            text = text.replace("{" + name + "}", str(value))
        return text

    def items(self, counts: dict[str, int]) -> str:
        """What was hidden, for the notice (``2 email, 1 aws_access_key``).

        Returns:
            The kinds and counts; in plain words on Evokai Desktop.
        """
        if not self.personal:
            return ", ".join(f"{n} {kind}" for kind, n in sorted(counts.items()))
        out: dict[str, int] = {}
        for kind, n in counts.items():
            key = f"type.{kind}"
            if key not in self._own:
                key = "type.secret" if kind in SECRET_KINDS else f"type.other/{kind}"
            out[key] = out.get(key, 0) + n
        return ", ".join(
            self.get(key.split("/")[0], n=n, type=key.split("/")[-1].replace("_", " "))
            for key, n in sorted(out.items())
        )

    def stopped(self, control: str, rule: str, tool: str) -> str:
        """What is read in the place of an action that was stopped.

        Returns:
            The text.
        """
        return self.get(
            "stopped",
            tool=tool,
            why=self.get(f"stopped.{control if rule else 'silent'}", rule=rule),
        )

    def refusal(self, control: str, model: str = "") -> str:
        """The refusal of a control.

        Returns:
            The text.
        """
        reason = self.get(f"reason.{control}", model=model or "?")
        if control in CONTENT_CONTROLS:
            return self.get("refusal", reason=reason, contact=self.contact)
        return self.get("refusal_other", reason=reason, contact=self.contact)

    def instruction(self, refusal: str) -> str:
        """The prompt that makes the real model repeat a refusal (rewrite adapters).

        Returns:
            The text.
        """
        return self.get("instruction", refusal=refusal)
