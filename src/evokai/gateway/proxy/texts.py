"""What people read when a gateway refuses, rewrites or masks: English and Italian.

The language is the gateway's (``defaults.locale``; another language falls back to English), or
``EVOKAI_PROXY_LOCALE`` when no gateway is known. A gateway may replace any text in its settings
(``gateway.proxy_messages``: key to text, same ``{placeholders}``). A reason never repeats the
value that matched.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

from evokai.i18n import locale_of

TEXTS: dict[str, dict[str, str]] = {
    "en": {
        "refusal": (
            "🪄 Evokai · ✋ "
            "Request blocked by the company policy: the content includes {reason}. "
            "Remove it and try again. If in doubt: {contact}."
        ),
        "refusal_other": (
            "🪄 Evokai · ✋ "
            "Request blocked by the company policy: {reason}. If in doubt: {contact}."
        ),
        "instruction": (
            "Reply by repeating exactly the text between quotes, adding nothing and using no "
            'tools{ref}: "{refusal}"'
        ),
        "unsent": "✋ Message not sent",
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
            "🪄 Evokai · ✋ "
            "Format not recognised by the company policy: the request was not sent. "
            "Update the app, or contact {contact}."
        ),
        "org_refused": (
            "🪄 Evokai · ✋ "
            "Account outside the company: this app is signed in with an account that does "
            "not belong to the organisation. Sign in with your work account. "
            "If in doubt: {contact}."
        ),
        "unidentified": (
            "🪄 Evokai · ✋ "
            "The company policy does not recognise this account yet: restart the app (or "
            "sign out and in again). If it goes on, contact {contact}."
        ),
        "unread_content": (
            "🪄 Evokai · ✋ "
            "This request holds an image or a file the company policy cannot read, so it was "
            "not sent. Send it as text. If in doubt: {contact}."
        ),
        "too_large": (
            "🪄 Evokai · ✋ "
            "Request too large for the company policy (over {mb} MB): send less at once."
        ),
        "busy": (
            "🪄 Evokai · ✋ "
            "Too many large requests are being checked now: this one was not sent. Try again in "
            "a moment."
        ),
        "too_slow": (
            "🪄 Evokai · ✋ "
            "This text takes too long to check, so it was not sent: send less at once. If in "
            "doubt: {contact}."
        ),
        "contact": "IT",
        "mark.hidden": "{n} value hidden",
        "mark.hidden.n": "{n} values hidden",
        "mark.added": "{n} value hidden in the tool's notes, files or commands",
        "mark.added.n": "{n} values hidden in the tool's notes, files or commands",
        "mark.seen": "{n} value reported",
        "mark.seen.n": "{n} values reported",
        "mark.read": "the AI read {names}",
        "mark.went": "{n} value reported, the AI read it",
        "mark.went.n": "{n} values reported, the AI read them",
        "mark.stopped": "message not sent: it holds {reason}",
        "mark.sent": "{n} value sent as it is, by your choice",
        "mark.sent.n": "{n} values sent as they are, by your choice",
        "cancelled": "🪄 Evokai · ✋ Not sent: you cancelled this message.",
        "fell": "🪄 Evokai · ✋ Not sent: Evokai could not read this message, and it sends nothing "
        "it has not read. It is a defect of Evokai's: its log says where.",
        "refused.history": "It is in an earlier message of this conversation: start a new one, or "
        "go back to before that message.",
        "force.link": "To send it anyway, open {link} and then send it again.",
        "stopped": ("🪄 Evokai · ✋ Action stopped ({tool}): {why}"),
        "stopped.tools.policy": "it matches the rule `{rule}`.",
        "stopped.action_not_read": "what it does cannot be read.",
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
        "reason.gateway.route": "a rule of the company does not allow this request here",
        "reason.gateway.protection": "the data protection profile does not allow this provider",
        "reason.abuse.rate": "too many requests in a minute, wait a moment",
        "reason.gateway.cap": "you have used your token cap",
    },
    "it": {
        "refusal": (
            "🪄 Evokai · ✋ "
            "Richiesta bloccata dalla policy aziendale: il contenuto include {reason}. "
            "Toglila e riprova. Per dubbi: {contact}."
        ),
        "refusal_other": (
            "🪄 Evokai · ✋ "
            "Richiesta bloccata dalla policy aziendale: {reason}. Per dubbi: {contact}."
        ),
        "instruction": (
            "Rispondi ripetendo esattamente il testo tra virgolette, senza aggiungere altro e "
            'senza usare strumenti{ref}: "{refusal}"'
        ),
        "unsent": "✋ Messaggio non inviato",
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
            "🪄 Evokai · ✋ "
            "Formato non riconosciuto dalla policy aziendale: la richiesta non è stata "
            "inviata. Aggiorna l'app o contatta {contact}."
        ),
        "org_refused": (
            "🪄 Evokai · ✋ "
            "Account non aziendale: questa app usa un account che non appartiene "
            "all'organizzazione. Accedi con l'account di lavoro. Per dubbi: {contact}."
        ),
        "unidentified": (
            "🪄 Evokai · ✋ "
            "La policy aziendale non riconosce ancora questo account: riavvia l'app (o esci "
            "e rientra). Se continua, contatta {contact}."
        ),
        "unread_content": (
            "🪄 Evokai · ✋ "
            "Questa richiesta contiene un'immagine o un file che la policy aziendale non sa "
            "leggere, quindi non è stata inviata. Mandalo come testo. Per dubbi: {contact}."
        ),
        "too_large": (
            "🪄 Evokai · ✋ "
            "Richiesta troppo grande per la policy aziendale (oltre {mb} MB): inviane meno "
            "alla volta."
        ),
        "busy": (
            "🪄 Evokai · ✋ "
            "Troppe richieste grandi in controllo in questo momento: questa non è stata inviata. "
            "Riprova tra poco."
        ),
        "too_slow": (
            "🪄 Evokai · ✋ "
            "Il controllo di questo testo richiede troppo tempo, quindi non è stato inviato: "
            "inviane meno alla volta. Per dubbi: {contact}."
        ),
        "contact": "l'IT",
        "mark.hidden": "{n} dato nascosto",
        "mark.hidden.n": "{n} dati nascosti",
        "mark.added": "{n} dato nascosto in note, file o comandi dello strumento",
        "mark.added.n": "{n} dati nascosti in note, file o comandi dello strumento",
        "mark.seen": "{n} dato segnalato",
        "mark.seen.n": "{n} dati segnalati",
        "mark.read": "l'IA ha letto {names}",
        "mark.went": "{n} dato segnalato, l'IA lo ha letto",
        "mark.went.n": "{n} dati segnalati, l'IA li ha letti",
        "mark.stopped": "messaggio non inviato: contiene {reason}",
        "mark.sent": "{n} dato inviato in chiaro, per tua scelta",
        "mark.sent.n": "{n} dati inviati in chiaro, per tua scelta",
        "cancelled": "🪄 Evokai · ✋ Non inviato: hai annullato questo messaggio.",
        "fell": "🪄 Evokai · ✋ Non inviato: Evokai non è riuscito a leggere questo messaggio, e "
        "non invia niente che non abbia letto. È un difetto di Evokai: il suo registro dice dove.",
        "refused.history": "È in un messaggio precedente di questa conversazione: iniziane una "
        "nuova, o torna a prima di quel messaggio.",
        "force.link": "Per inviarla lo stesso, apri {link} e poi mandala di nuovo.",
        "stopped": ("🪄 Evokai · ✋ Azione fermata ({tool}): {why}"),
        "stopped.tools.policy": "corrisponde alla regola `{rule}`.",
        "stopped.action_not_read": "non si riesce a leggere che cosa fa.",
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
        "reason.gateway.route": "una regola dell'azienda non consente questa richiesta qui",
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
            "🪄 Evokai · ✋ "
            "Request stopped: it includes {reason}. Remove it and try again, or "
            "change what is hidden in Evokai, Protection."
        ),
        "refusal_other": (
            "🪄 Evokai · ✋ Request stopped: {reason}. You can change it in Evokai, Protection."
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
            "🪄 Evokai · ✋ "
            "This request could not be read, so it was not sent. Update Evokai and the "
            "app, or change it in Evokai, Protection."
        ),
        "unread_content": (
            "🪄 Evokai · ✋ "
            "This request holds an image or a file Evokai cannot read, so it was not sent. Send "
            "it as text, or change it in Evokai, Protection."
        ),
        "file_changed": (
            "🪄 Evokai · ✋ "
            "With its data hidden, this file no longer fits in what the site was told, so it was "
            "not sent. Give it to the chat again in smaller parts, or as text."
        ),
        "file_piece": (
            "🪄 Evokai · ✋ "
            "A part of this file is missing, so it was not sent. Give it to the chat again."
        ),
        "too_large": (
            "🪄 Evokai · ✋ Request too large for Evokai (over {mb} MB): send less at once."
        ),
        "reason.gateway.tool": "you blocked this tool",
        "reason.gateway.provider": "this provider is turned off",
    },
    "it": {
        "refusal": (
            "🪄 Evokai · ✋ "
            "Richiesta fermata: contiene {reason}. Toglilo e riprova, oppure "
            "cambia cosa nascondere in Evokai, Protezione."
        ),
        "refusal_other": (
            "🪄 Evokai · ✋ Richiesta fermata: {reason}. Puoi cambiarlo in Evokai, Protezione."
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
            "🪄 Evokai · ✋ "
            "Questa richiesta non è leggibile, quindi non è stata inviata. "
            "Aggiorna Evokai e l'app, oppure cambialo in Evokai, Protezione."
        ),
        "unread_content": (
            "🪄 Evokai · ✋ "
            "Questa richiesta contiene un'immagine o un file che Evokai non sa leggere, quindi "
            "non è stata inviata. Mandalo come testo, o cambialo in Evokai, Protezione."
        ),
        "file_changed": (
            "🪄 Evokai · ✋ "
            "Con i dati nascosti, questo file non corrisponde più a quello annunciato al sito, "
            "quindi non è stato inviato. Ridallo alla chat in parti più piccole, o come testo."
        ),
        "file_piece": (
            "🪄 Evokai · ✋ "
            "Manca una parte di questo file, quindi non è stato inviato. Ridallo alla chat."
        ),
        "too_large": (
            "🪄 Evokai · ✋ "
            "Richiesta troppo grande per Evokai (oltre {mb} MB): inviane meno alla volta."
        ),
        "reason.gateway.tool": "hai bloccato questo strumento",
        "reason.gateway.provider": "questo fornitore è spento",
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
        self.ref = ""
        """The number of a message that does not go, in the ``instruction`` that goes instead."""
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

    def stopped(self, control: str, rule: str, tool: str) -> str:
        """What is read in the place of an action that was stopped.

        Returns:
            The text.
        """
        why = "silent" if not rule else rule if rule == "action_not_read" else control
        return self.get("stopped", tool=tool, why=self.get(f"stopped.{why}", rule=rule))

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
            The text, with ``ref`` when there is one.
        """
        ref = f" (ref {self.ref})" if self.ref else ""
        return self.get("instruction", refusal=refusal, ref=ref)


_ASKS = {t["instruction"].partition("{ref}")[0]: t["unsent"] for t in TEXTS.values()}
_ASKED = re.compile(
    rf"({'|'.join(map(re.escape, _ASKS))})(?: \(ref ([0-9a-f]{{8}})\))?"
    r': (\\*)"(?:🪄|\\+ud83e).{1,2000}?\3"(?=\\*"|\Z)',
    re.DOTALL,
)


def unasked(text: str, wrote: Callable[[str], str | None], *, escape: bool = False) -> str:
    """A text with what the person wrote in place of each ``instruction`` that went instead.

    Args:
        text: The text, or JSON that has it in its strings.
        wrote: The number of a message to its words, or None when nobody knows them any more: then
            the text only says that it did not go.
        escape: The text is JSON.

    Returns:
        The text (unchanged when it has none).
    """
    if not any(ask in text for ask in _ASKS):
        return text

    def sub(found: re.Match[str]) -> str:
        said = wrote(found[2]) if found[2] else None
        said = _ASKS[found[1]] if said is None else said
        return json.dumps(said, ensure_ascii=False)[1:-1] if escape else said

    return _ASKED.sub(sub, text)
