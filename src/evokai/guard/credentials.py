"""Credentials told by the name of the field that carries them.

:mod:`evokai.guard.secrets` finds keys with a recognisable shape; a password has none, and only its
field's name tells what it is. A confirmation card shows a call's arguments to a person (and to
Slack, Teams or a loudspeaker), so the values of these fields never get there.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from typing import Any

from evokai.guard import pii
from evokai.guard.written import Span, escaped, gather

MARK = "[SECRET]"
"""What stands in place of a credential, as in :func:`evokai.guard.secrets.redact`."""

_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_STRONG = re.compile(
    r"passw(?:or)?d|passcode|passphrase|^pwd$|passwort|kennwort|contraseñ|contrasen|lösenord|losenord"
)
"""Words that mean a credential wherever they are in a name."""
_ABOUT = frozenset(
    "policy reset expires expiry expiration expired length strength changed updated modified "
    "created at date required enabled disabled rotation count id age days url link field type "
    "rules protected set needed attempts status min max".split()
)
"""A name that ends so says something about the credential: it is not one."""
_ENDS = frozenset(
    "token secret authorization authorisation cookie credential credentials pin cvv cvc otp totp "
    "jwt segreto".split()
)
_PLURAL = frozenset({"tokens", "secrets", "cookies"})
_PAIRS = frozenset({
    *((a, "key") for a in "api private secret access encryption signing auth master ssh".split()),
    *((a, "code") for a in "security verification mfa 2fa auth authorization login otp".split()),
    *((a, b) for a in ("recovery", "backup") for b in ("code", "codes")),
    *(("chiave", b) for b in ("api", "privata", "segreta", "accesso")),
    *((a, "pass") for a in ("db", "user", "smtp")),
    ("token", "accesso"),
    ("api", "keys"),
    ("pin", "code"),
})
_GLUED = ("token", "secret", "apikey", "privatekey", "secretkey", "accesskey")
"""Endings of a name written without separators (``authtoken``)."""
_VALUE = frozenset(
    "value text string plain raw new old current confirm confirmation again repeat hash hashed "
    "encrypted base header 1 2".split()
)
"""Words after a credential's name that leave it one (``password_confirmation``)."""
_PAGING = frozenset({"page", "next", "prev", "previous", "cursor", "continuation", "sync"})
_PLACE = frozenset(
    "shipping billing delivery postal post address city area zip region home office location map "
    "district".split()
)
"""Around ``pin``: a postal code."""

_HEADER = re.compile(
    r"(?im)^([^\S\n]*(?:(?:proxy-)?authorization|(?:set-)?cookie|x-[\w-]*(?:key|token|secret))\s*:\s*)"
    r"(\S.*)$"
)
_QUOTED_HEADER = re.compile(_HEADER.pattern.replace(r"(\S.*)$", r"([^\s\"][^\"\r\n]*)"))
"""The same in a string: its value ends where the string does."""
_QUERY = re.compile(r"([?&;]([\w.-]+)=)[^&#\s\"'$`();|<>{}]+")
"""A value ends where a shell would begin something else: that part is for the person to read."""
_PAIR = r"[^\s=;,|<>()$`]+(?:=(?:\"[^\"\r\n$`]*\"|(?!\")[^\s;,|<>()$`]*))?"
_PLAIN = re.compile(
    rf"(?:[A-Za-z][\w-]{{0,30}}[ \t]+)?{_PAIR}(?:[ \t]*[;,][ \t]*{_PAIR})*[ \t]*;?\s*"
)
"""What a header holds: a scheme and a token, or pairs (a cookie's, a digest's)."""
_TOKENLIKE = re.compile(r"(?<![\w/.:-])(?=[\w.~+=%-]*\d)(?=[\w.~+=%-]*[A-Za-z])[\w.~+=%-]{16,}")


def _header(value: str, mark: str) -> str:
    """The value of a header on a card.

    Anything can be written after ``Cookie:``, a command too: what does not read as a header's value
    is shown, without the words that look like a key, or whoever approves would not see it.

    Returns:
        The mark, or the text with its keys taken out.
    """
    return mark if _PLAIN.fullmatch(value) else _TOKENLIKE.sub(mark, value)


def _words(name: str) -> list[str]:
    parts = re.sub(r"[\W_]+", " ", _CAMEL.sub(" ", name)).casefold().split()
    return [w.rstrip("0123456789") or w for w in parts]


def is_credential(name: str, inside: Iterable[str] = ()) -> bool:
    """Whether a field's name says that its value is a credential.

    Snake, kebab and camel case are one. ``tokens_used``, ``pinned`` or ``next_page_token`` are
    not credentials, and neither is a ``pin_code`` that belongs to an address.

    Args:
        name: The field.
        inside: The names of the objects it is in.

    Returns:
        True for a credential.
    """
    words = _words(name)
    if not words:
        return False
    if any(_STRONG.search(w) for w in words) or ("mot", "de", "passe") == tuple(words[:3]):
        return words[-1] not in _ABOUT
    while len(words) > 1 and words[-1] in _VALUE:
        words.pop()
    last = words[-1]
    if last in ("number", "digits") and len(words) > 1:
        words, last = words[:-1], words[-2]
        if last not in ("pin", "otp", "cvv", "cvc"):
            return False
    if last == "pincode" or last == "pin" or tuple(words[-2:]) == ("pin", "code"):
        around = {w for n in inside for w in _words(n)} | set(words)
        return not around & _PLACE
    if last in ("token", "tokens"):
        return not set(words) & _PAGING
    return (
        last in _ENDS
        or last in _PLURAL
        or tuple(words[-2:]) in _PAIRS
        or (last.endswith(_GLUED) and last not in _PAGING)
    )


def _is_plural(name: str) -> bool:
    return bool(words := _words(name)) and words[-1] in _PLURAL


def hide(
    value: Any,
    text: Callable[[str], str] | None = None,
    *,
    mark: str = MARK,
    inside: tuple[str, ...] = (),
) -> Any:
    """A call's arguments without credentials, at any depth.

    Taken out: the values of the fields :func:`is_credential` names (in objects, lists,
    ``{name, value}`` pairs, JSON written in a text, headers and addresses' queries). An empty value
    and a yes or no stay: they hide nothing and say what changes.

    Args:
        value: The arguments.
        text: What else is taken out of every text (keys with a recognisable shape).
        mark: What stands in place of a credential.
        inside: The names of the objects ``value`` is in.

    Returns:
        A copy.
    """
    if isinstance(value, dict):
        named = [
            value[k] for k in ("name", "key", "header", "field") if isinstance(value.get(k), str)
        ]
        again: dict[str, int] = {}
        out: dict[str, Any] = {}
        for key, v in value.items():
            name = str(key)
            shown = text(name) if text else name
            if shown in out:
                first = shown
                while shown in out:
                    again[first] = again.get(first, 1) + 1
                    shown = f"{first} ({again[first]})"
            secret = is_credential(name, inside) or (
                name in ("value", "values", "content")
                and any(is_credential(n, inside) for n in named)
                # A file may be called «access token»: its text is shown, a single word is not.
                and not (name == "content" and isinstance(v, str) and len(v.split()) > 1)
            )
            if secret and not (_is_plural(name) and _is_number(v)):
                out[shown] = _blank(v, mark)
            else:
                out[shown] = hide(v, text, mark=mark, inside=(*inside, name))
        return out
    if isinstance(value, list):
        return [hide(v, text, mark=mark, inside=inside) for v in value]
    if isinstance(value, str):
        return _hide_text(value, text, mark, inside)
    return value


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) or (isinstance(value, str) and value.strip().isdigit())


def _blank(value: Any, mark: str) -> Any:
    if isinstance(value, dict):
        return {k: _blank(v, mark) for k, v in value.items()}
    if isinstance(value, list):
        return [_blank(v, mark) for v in value]
    return value if value is None or value == "" or isinstance(value, bool) else mark


def _headers(text: str) -> tuple[list[Span], list[Span]]:
    found = _QUOTED_HEADER.finditer(text)
    return [Span(m.end(1), m.end(), "header", "") for m in found if _PLAIN.fullmatch(m[2])], []


def _hide_text(
    value: str, text: Callable[[str], str] | None, mark: str, inside: tuple[str, ...]
) -> str:
    if value.lstrip()[:1] in ("{", "["):
        try:
            read = json.loads(value)
        except (ValueError, RecursionError):
            read = None
        if isinstance(read, (dict, list)):
            clean = hide(read, mark=mark, inside=inside)
            if clean != read:
                value = json.dumps(clean, ensure_ascii=False)
    if ways := escaped(value):
        value = pii.replace(value, gather(value, ways, _headers)[0], lambda _span: mark)
    value = _HEADER.sub(lambda m: m[1] + _header(m[2], mark), value)
    value = _QUERY.sub(lambda m: m[1] + mark if is_credential(m[2]) else m[0], value)
    return text(value).replace(MARK, mark) if text else value
