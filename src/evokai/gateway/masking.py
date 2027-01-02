"""Masking on a gateway: placeholders towards the provider, the real values back in the answer.

When a gateway's policy says ``gateway.action: mask``, ``input.secrets`` and ``pii.model`` in
``enforce`` no longer refuse a request: every secret and personal identifier of the **whole**
request (every string of the system prompt and the messages, whatever block or item holds it:
the history, the new text, the tools' results and the model's earlier tool calls) is replaced by
a placeholder such as ``[IBAN_3f9a1c07]``, and the placeholders the model writes back are replaced
by the real values in its answer, as it streams, tool call arguments included. The person and
their tools work as if nothing was masked; the provider never sees the values.

- **Deterministic.** A placeholder is a keyed hash of the value (HMAC-SHA256 with a key derived
  from the deployment's signing key, the gateway and the person's key: ``Plan.key``). The tools
  re-send the whole history with the real values on every request; masking it again gives the
  same bytes, so the provider's prompt cache keeps hitting. A placeholder names the kind of value
  and 32 bits of the hash: without the key nobody can tell which value it stands for.
- **Nothing is stored.** The placeholder to value map of a request lives in memory for as long as
  its answer streams (on a WebSocket, as long as the connection), and is never logged.
- **Streaming.** A placeholder split across two chunks is held back until it is whole (at most
  ``MAX_TOKEN`` characters, from its ``[``), the way the guard's output filter holds a tail.
- **Thinking is left alone.** Thinking and reasoning blocks carry a signature over their text:
  they are neither masked nor restored, so the model's own placeholders stay in them.
- **The notice.** The first answer after a request whose new text held values to mask begins
  with one line (``NOTICE_MARK``) that says which kinds and how many were masked, never the
  values. It is taken out of the history again on the next request, so the model never reads it
  and the prompt cache is not disturbed.

Only the formats this module knows are masked: Anthropic Messages and OpenAI Responses (HTTP,
SSE and Codex's WebSocket events). A surface in another format refuses instead.
"""

from __future__ import annotations

import asyncio
import bisect
import hashlib
import hmac
import json
import re
import zlib
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from evokai.gateway import defined, marks, scan
from evokai.gateway.actions import ACTS, SAYS, Action, Said, Watch, mode_of
from evokai.gateway.levels import THREAD_CHARS, Level
from evokai.gateway.stages import STAGES, ResponsesStage, Stage, Whole
from evokai.guard import pii
from evokai.guard.detector import PiiDetector
from evokai.guard.words import KIND, Words
from evokai.guard.written import Span, merge

HEX = 8
"""Hex characters of the hash in a placeholder (32 bits: a collision between two values of one
kind in a request is unlikely, and is resolved with a longer placeholder)."""
LONG_HEX = 16
TOKEN = re.compile(r"\[[A-Z][A-Z0-9_]{1,39}_(?:[0-9a-f]{8}|[0-9a-f]{16})\]")
"""A gateway placeholder (only those of the request's own map are ever put back)."""
MAX_TOKEN = 1 + 40 + 1 + LONG_HEX + 1
"""The longest placeholder: an open ``[`` longer than this is not one."""
_OPEN = re.compile(r"\[[A-Za-z0-9_]*")
_SEP = b"\x00"
"""Between the texts of a request scanned at once: no detector matches across it."""
MAX_VALUES = 50_000
"""Placeholders a WebSocket connection remembers (the oldest are forgotten first)."""
MAX_JSON = 16_000_000
"""Bytes of a JSON (not streamed) answer read to restore it; a longer one passes unrestored, or not
at all when a control has to read it."""


@dataclass(frozen=True)
class Plan:
    """What a request's masking replaces, from the gateway's policy."""

    key: bytes
    """The keyed hash's key: per deployment, gateway and person (``GatewayService``)."""
    secrets: bool
    """Mask secrets (``input.secrets`` enforced)."""
    pii_types: frozenset[str]
    """Mask these personal data types (``pii.model`` enforced; empty: none)."""
    known: tuple[str, ...] = ()
    """The deployment's own secrets."""
    own: tuple[str, ...] = ()
    """The person's own e-mail and name: never masked in their own requests."""
    sent: frozenset[str] = frozenset()
    """Placeholders of the values the person chose to send as they are."""
    only: frozenset[str] | None = None
    """Mask these placeholders' values and no other (None: every value found)."""
    words: Words | None = None
    """The person's own words: masked whatever ``sent`` and ``only`` say."""


@dataclass
class Masker:
    """Masks the texts of one request and remembers each placeholder's value."""

    plan: Plan
    values: dict[str, str] = field(default_factory=dict)
    """Placeholder to value (memory only)."""
    kinds: dict[str, str] = field(default_factory=dict)
    """Placeholder to the kind of its value (rule or type)."""
    level: Level | None = None
    """The ``light`` or ``strong`` level, when the policy has one (it finds the personal data)."""
    _by_value: dict[tuple[str, str], str] = field(default_factory=dict)

    def token(self, kind: str, value: str) -> str:
        """The placeholder of a value.

        Returns:
            ``[LABEL_xxxxxxxx]`` (16 hex characters when the short one is another value's); the
            value itself when the plan leaves it.
        """
        known = self._by_value.get((kind, value))
        if known is not None:
            return known
        digest = hmac.new(
            self.plan.key, f"{kind}:{value}".encode("utf-8", "surrogatepass"), hashlib.sha256
        ).hexdigest()
        label = pii._LABELS.get(kind) or pii.EXTRA_LABELS.get(kind) or kind.upper()
        tok = f"[{label}_{digest[:HEX]}]"
        if self.values.get(tok, value) != value:
            tok = f"[{label}_{digest[:LONG_HEX]}]"
        p = self.plan
        left = tok in p.sent or (p.only is not None and tok not in p.only) or _runs(kind, value)
        if kind != KIND and left:
            self._by_value[kind, value] = value
            return value
        self.values[tok] = value
        self.kinds[tok] = kind
        self._by_value[kind, value] = tok
        return tok

    def _levelled(self, text: str, name: str, level: Level) -> str:
        """Mask one text at a level: its secrets, then the personal data outside them.

        Returns:
            The text.
        """
        spans = [(s.start, s.end, s.type) for s in level.spans(text, name)]
        if self.plan.secrets:
            data = text.encode("utf-8", "surrogatepass")
            hard = scan.spans(data, secrets=True, known=self.plan.known)
            if hard:
                at = scan._offsets(data, [x for a, b, _ in hard for x in (a, b)])
                hard = [(at[a], at[b], kind) for a, b, kind in hard]
                spans = sorted([*_outside(spans, hard), *hard])
        return self._put(text, spans)

    def _put(self, text: str, spans: list[tuple[int, int, str]]) -> str:
        """A text with what was found in it replaced, then the person's own words in the rest.

        Returns:
            The text.
        """
        found = [(a, b, self.token(kind, text[a:b])) for a, b, kind in spans]
        if self.plan.words is not None and self.plan.words.hide:
            found = self._worded(text, [x for x in found if x[2] != text[x[0] : x[1]]])
        if not found:
            return text
        parts: list[str] = []
        pos = 0
        for start, end, new in found:
            parts += [text[pos:start], new]
            pos = end
        return "".join([*parts, text[pos:]])

    def worded(self, text: str) -> str:
        """A text with the person's own words replaced, and nothing else.

        Returns:
            The text.
        """
        return self._put(text, [])

    def _worded(self, text: str, found: list[tuple[int, int, str]]) -> list[tuple[int, int, str]]:
        """What replaces the person's own words, beside what is replaced already.

        Returns:
            (start, end, what takes its place), in text order.
        """
        words, view = self.plan.words.hidden.find(text) if self.plan.words else ([], None)
        if not words:
            return found
        base = [Span(a, b, "", new) for a, b, new in found]
        # A placeholder an app's history already holds stays whole.
        kept = [Span(m.start(), m.end(), "", "") for m in TOKEN.finditer(text)]
        return [
            (s.start, s.end, self.token(KIND, text[s.start : s.end]) if s.type else s.value)
            for s in merge(text, base, kept, words, view)
        ]

    def texts(self, texts: list[str], names: list[str] | None = None) -> list[str]:
        """Mask many texts with one scan of their bytes (joined by a separator).

        A match that runs across the separator (a private key without its end line) is dropped
        and the texts it touched are scanned again alone, as if each were scanned by itself. A
        text with a backslash is scanned alone: its escapes are read as JSON's if it is JSON.

        Returns:
            The texts, masked (the same objects when unchanged).
        """
        if not texts:
            return []
        if self.level is not None:
            named = names or [""] * len(texts)
            return [self._levelled(t, n, self.level) for t, n in zip(texts, named, strict=True)]
        p = self.plan
        encoded = [t.encode("utf-8", "surrogatepass") for t in texts]
        again = {i for i, e in enumerate(encoded) if b"\\" in e}
        together = [b"" if i in again else e for i, e in enumerate(encoded)]
        starts: list[int] = []
        at = 0
        for e in together:
            starts.append(at)
            at += len(e) + len(_SEP)
        data = _SEP.join(together)
        found = scan.spans(
            data, secrets=p.secrets, known=p.known, pii_types=p.pii_types or None, allow=p.own
        )
        per: list[list[tuple[int, int, str]]] = [[] for _ in texts]
        for start, end, kind in found:
            i = bisect.bisect_right(starts, start) - 1
            limit = starts[i] + len(together[i])
            if end <= limit:
                per[i].append((start - starts[i], end - starts[i], kind))
                continue
            j = bisect.bisect_right(starts, end - 1) - 1
            again.update(range(i, j + 1))
        out: list[str] = []
        for i, text in enumerate(texts):
            spans = per[i]
            if i in again:
                spans = scan.spans(
                    encoded[i],
                    secrets=p.secrets,
                    known=p.known,
                    pii_types=p.pii_types or None,
                    allow=p.own,
                )
            out.append(self._replace(text, encoded[i], spans) if spans or p.words else text)
        return out

    def _replace(self, text: str, data: bytes, spans: list[tuple[int, int, str]]) -> str:
        if self.plan.words is not None and self.plan.words.hide:
            at = scan._offsets(data, [x for a, b, _ in spans for x in (a, b)])
            return self._put(text, [(at[a], at[b], kind) for a, b, kind in spans])
        parts: list[str] = []
        pos = 0
        for start, end, kind in spans:
            parts.append(data[pos:start].decode("utf-8", "surrogatepass"))
            parts.append(self.token(kind, data[start:end].decode("utf-8", "surrogatepass")))
            pos = end
        parts.append(data[pos:].decode("utf-8", "surrogatepass"))
        return "".join(parts)


_FREE = frozenset(pii.EXTRA_LABELS) - {"credential", "device"}
"""Types whose values are ordinary words: whoever wrote the file chose every character of them."""
_FREE_LABELS = frozenset(pii.EXTRA_LABELS[t] for t in _FREE)
_SUBSTITUTED = re.compile(r"`|\$[({]|[<>]\(")
"""What a shell runs also between double quotes."""
_SEPARATED = re.compile(r"[;|<>\r\n]|&(?!\s+[A-Z\u00c0-\u00de][\w.,' -]*\Z)")
"""What ends a command outside them, but for the ``&`` of a company's name."""
_RUNS = re.compile(
    r"(?i)bash|shell|pwsh|terminal|console|exec|command|stdin|^run"
    r"|(?:^|[^a-z])(?:z?sh|cmd|run|repl)(?:$|[^a-z])"
)
"""In the name of a tool that runs commands."""


def _runs(kind: str, value: str) -> bool:
    """Whether a name or an address is a command in disguise.

    It is not hidden: the model, which would copy its placeholder in a command, has to see it.

    Returns:
        True for a value with a substitution of the shell in it.
    """
    if kind not in _FREE:
        return False
    value = value.strip("`")
    return _SUBSTITUTED.search(value) is not None


def runs_commands(tool: Any) -> bool:
    """Whether a tool runs commands, by its name.

    Returns:
        True for a shell, a terminal and the like.
    """
    return isinstance(tool, str) and _RUNS.search(tool) is not None


def _breaks_out(token: str, value: str) -> bool:
    """Whether a value put back in a command would be more than a word of it.

    Returns:
        True for a substitution in any value, and for the end of a command in a name, an address
        or another value of ordinary words.
    """
    free = token[1:].rpartition("_")[0] in _FREE_LABELS
    return bool(_SUBSTITUTED.search(value) or (free and _SEPARATED.search(value)))


def _outside(
    spans: list[tuple[int, int, str]], hard: list[tuple[int, int, str]]
) -> list[tuple[int, int, str]]:
    """The spans that touch none of the others, which are in order and apart from each other.

    Returns:
        Them.
    """
    starts = [a for a, _, _ in hard]
    out = []
    for s in spans:
        i = bisect.bisect_left(starts, s[1])  # the last of them that starts before its end
        if not i or hard[i - 1][1] <= s[0]:
            out.append(s)
    return out


# The request


SIGNED = frozenset({"thinking", "redacted_thinking", "reasoning"})
"""Blocks and items whose text a signature covers: never masked, restored or read."""
_SKIP_KEYS = frozenset({
    "type",
    "id",
    "role",
    "name",
    "signature",
    "media_type",
    "mime_type",
    "cache_control",
    "status",
    "model",
    "format",
    "detail",
})
"""Fields that name the shape of a request, not its content (with every ``*_id`` and
``encrypted_*`` field): left as they are."""
_UNREAD = frozenset({
    "image",
    "image_url",
    "input_image",
    "computer_screenshot",
    "input_file",
    "input_audio",
    "input_video",
    "document_url",
    "audio_url",
    "video_url",
    "file_url",
    "image_file",
    "audio",
    "video",
})
"""Blocks and items whose content the gateway cannot read (no text in them to scan), also when
they only say where it is."""
_ARGUMENTS = frozenset({"input", "action"})
"""Fields that hold a tool call's arguments as an object (``tool_use``, ``local_shell_call``)."""


def _skipped(key: str) -> bool:
    return key in _SKIP_KEYS or key.endswith("_id") or key.startswith("encrypted_")


_DATA_URL = re.compile(
    r"data:([\w.+-]+/[\w.+-]+)?((?:;[\w.+-]+=[^;,]{0,200})*+);base64,", re.IGNORECASE
)
_ENCODED = re.compile(r"[A-Za-z0-9+/_\s-]*+={0,2}\s*")
_BYTES = re.compile(r"[A-Za-z0-9+/_-]{4096,}+={0,2}")
"""A word this long is not one: a file somebody put in a field nobody described."""


def data_url(value: str) -> str | None:
    """What a data URL says it holds, when it is one from its first to its last character.

    Returns:
        Its media type (empty when it has none), or None for any other text, also one that only
        begins as a data URL does.
    """
    if value[:5].lower() != "data:" or (m := _DATA_URL.match(value)) is None:
        return None
    return (m[1] or "").lower() if _ENCODED.fullmatch(value, m.end()) else None


def _kind_of(media: str) -> str:
    return "image" if media.startswith("image/") else "file"


def _whole(value: Any) -> bool:
    """Whether a value is a number that may be somebody's: ``393331234567`` and its ``.0`` form.

    Returns:
        True for one without decimals.
    """
    if isinstance(value, float):
        return value.is_integer()
    return isinstance(value, int) and not isinstance(value, bool)


def _said(value: Any) -> str:
    return str(int(value)) if isinstance(value, float) else str(value)


class Repeated(ValueError):
    """JSON in which an object has the same key twice: a reader keeps one, and hides the other."""


def _once(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out = dict(pairs)
    if len(out) != len(pairs):
        raise Repeated("a key is there twice")
    return out


def loads(text: str) -> Any:
    """JSON of which every value is read.

    Returns:
        The value (``Repeated``, a ``ValueError``, when an object has a key twice).
    """
    return json.loads(text, object_pairs_hook=_once)


class _Texts:
    """The strings of a request to mask: where each one is, so it can be written back.

    Every string of a request's content is found, whatever block or item holds it, except the
    signed ones (``SIGNED``), the fields that name its shape (``_skipped``) and bytes (base64 data
    and data URLs), which are recorded in ``unread`` with the content the gateway cannot read
    (images, files). A signed block is one in what the model said, with its signature: one that only
    calls itself so is read as any other. Numbers are found too (a phone number can be written as
    one), and so are the keys of a tool call's arguments (a tool can use a value as a key).
    """

    def __init__(self) -> None:
        self.refs: list[tuple[Any, Any]] = []
        self.names: list[str] = []
        """Beside each ref, the name of the tool argument it is the value of."""
        self.keys: list[tuple[dict[str, Any], str]] = []
        """Object keys: renamed when masked (after the values, before the groups are written)."""
        self.groups: list[tuple[int, int, int, int, Callable[[], None]]] = []
        """(first ref, end ref, first key, end key, write): a JSON string rewritten when one of
        its refs or keys changed."""
        self.defined: list[tuple[Any, Any]] = []
        """The texts of the tools a request declares: only the person's own words are hidden."""
        self.unread: Counter[str] = Counter()
        """Content the gateway cannot read, by kind (``image``, ``document``, ``file``)."""

    def add(self, obj: Any, key: Any, name: str = "", *, always: bool = False) -> None:
        """Take a string or a number. ``always``: also one that is a data URL."""
        value = obj[key]
        if isinstance(value, str) and (media := data_url(value)) is not None:
            self.unread[_kind_of(media)] += 1
            if not always:
                return
        if (isinstance(value, str) and value) or _whole(value):
            self.refs.append((obj, key))
            self.names.append(name)

    def walk(self, value: Any, where: str = "", *, free: bool = False, signed: bool = True) -> None:
        """Every string inside a JSON value: content blocks and items, tool call arguments.

        ``free``: a tool call's arguments, whose fields are the tool's own: none is skipped, and
        their keys are found too. ``signed``: it is, or may be, something the model said, where a
        block may have a signature.
        """
        if isinstance(value, dict):
            kind = None if free else value.get("type")
            if not isinstance(kind, str):
                kind = None
            if kind in SIGNED and signed and _has_signature(value):
                return
            if not free:
                role = value.get("role")
                own = role in (None, "assistant", "model") or not isinstance(role, str)
                signed = signed and own and not (kind or "").endswith(("_result", "_output"))
            if kind is not None and kind not in ("base64", "url", "text", "content", "file"):
                where = kind
            if kind in _UNREAD:
                self.unread[where] += 1
            elif kind == "file" and isinstance(value.get("file"), dict):  # Chat Completions
                where = "input_file"
                self.unread["file"] += 1
            elif kind == "url" and where == "document":
                self.unread[where] += 1
            for k in list(value):
                v = value[k]
                if not isinstance(k, str):
                    continue
                if not free and _skipped(k):
                    if k.endswith("file_id") and v and where not in _UNREAD:
                        self.unread[where or "file"] += 1
                    continue
                sound = where == "input_audio" and k in ("data", "input_audio")
                raw = not free and isinstance(v, str)
                packed = (kind == "base64" and k == "data") or k == "file_data" or sound
                if raw and packed:
                    if where not in _UNREAD:
                        self.unread[where or "file"] += 1
                    continue
                known = where in _UNREAD or where == "image_generation_call"
                if raw and not known and _BYTES.fullmatch(v):
                    self.unread["file"] += 1
                if raw and where in _UNREAD and data_url(v) is not None:
                    continue  # counted with its block
                if free:
                    self.keys.append((value, k))
                if k == "arguments" and isinstance(v, str) and not free:
                    self.json_string(value, k)
                elif isinstance(v, dict | list):
                    self.walk(v, where, free=free or k in _ARGUMENTS, signed=signed)
                else:
                    self.add(value, k, k if free else "")
        elif isinstance(value, list):
            for i, v in enumerate(value):
                if isinstance(v, dict | list):
                    self.walk(v, where, free=free, signed=signed)
                else:
                    self.add(value, i)

    def json_string(self, obj: dict[str, Any], key: str) -> None:
        """A string that holds JSON (OpenAI's tool call arguments): its own strings are masked."""
        raw = obj.get(key)
        if not isinstance(raw, str) or not raw:
            return
        try:
            parsed = loads(raw)
        except (ValueError, RecursionError):
            parsed = None  # read as a text: also when a key is there twice
        if not isinstance(parsed, dict | list):
            self.add(obj, key)
            return
        first, first_key = len(self.refs), len(self.keys)
        self.walk(parsed, free=True)

        def write() -> None:
            obj[key] = json.dumps(parsed, ensure_ascii=False, separators=(",", ":"))

        self.groups.append((first, len(self.refs), first_key, len(self.keys), write))

    def more(self, other: _Texts) -> None:
        """Take what was found elsewhere in the same request."""
        n, k = len(self.refs), len(self.keys)
        self.refs += other.refs
        self.names += other.names
        self.keys += other.keys
        self.groups += [(a + n, b + n, c + k, d + k, w) for a, b, c, d, w in other.groups]
        self.unread.update(other.unread)

    def texts(self) -> list[str]:
        """Every string found (values, numbers as text, then keys).

        Returns:
            The strings, in order.
        """
        return [_said(obj[key]) for obj, key in self.refs] + [k for _, k in self.keys]

    def labels(self) -> list[str]:
        """The argument name of each of :meth:`texts` (empty for the others).

        Returns:
            The names, in the same order.
        """
        return [*self.names, *("" for _ in self.keys)]

    def mask(self, masker: Masker) -> bool:
        """Mask every string found and write the changed ones back.

        Returns:
            Whether anything changed.
        """
        said = [(obj, key, masker.worded(obj[key])) for obj, key in self.defined]
        worded = [(obj, key, new) for obj, key, new in said if new != obj[key]]
        for obj, key, new in worded:
            obj[key] = new
        if not self.refs and not self.keys:
            return bool(worded)
        old = self.texts()
        new = masker.texts(old, self.labels())
        n = len(self.refs)
        changed: list[int] = []
        for i, ((obj, key), a, b) in enumerate(zip(self.refs, old[:n], new[:n], strict=True)):
            if a != b:
                obj[key] = b
                changed.append(i)
        renamed: list[int] = []
        names: dict[int, tuple[dict[str, Any], dict[str, str]]] = {}
        for j, ((obj, key), a, b) in enumerate(zip(self.keys, old[n:], new[n:], strict=True)):
            if a != b:
                names.setdefault(id(obj), (obj, {}))[1][key] = b
                renamed.append(j)
        for obj, to in names.values():
            _rename(obj, to)
        # In the order found: a JSON string inside another one is written before the outer one.
        for first, end, first_key, end_key, write in self.groups:
            if _any_in(changed, first, end) or _any_in(renamed, first_key, end_key):
                write()
        return bool(changed or renamed or worded)


def _has_signature(block: dict[str, Any]) -> bool:
    """Whether a block of the model's thoughts has what its provider checks it with.

    Returns:
        False for one without, such as Mistral's: nothing says its text may not change.
    """
    names = ("signature", "encrypted_content") + (
        ("data",) if block.get("type") == "redacted_thinking" else ()
    )
    return any(isinstance(block.get(n), str) and block[n] for n in names)


def _any_in(found: list[int], first: int, end: int) -> bool:
    """Whether a sorted list has a number of a range.

    Returns:
        True when it does.
    """
    at = bisect.bisect_left(found, first)
    return at < len(found) and found[at] < end


def _rename(obj: dict[str, Any], to: dict[str, str]) -> None:
    """Give keys of an object other names, all at once and in place: it keeps its order.

    A name that is there already gets a number: the key never stays as it was.
    """
    taken = {k for k in obj if k not in to}
    items = []
    for k, v in obj.items():
        new = k
        if k in to:
            new, n = to[k], 2
            while new in taken:
                new, n = f"{to[k]}_{n}", n + 1
            taken.add(new)
        items.append((new, v))
    obj.clear()
    obj.update(items)


def content_strings(value: Any, *, signed: bool = True) -> tuple[list[str], Counter[str]]:
    """Every string a request's content holds, the way masking finds them, for the checks.

    Args:
        value: The content.
        signed: Whether the model may have said it (a person's message has no signed block).

    Returns:
        The strings, and the content the gateway cannot read, by kind.
    """
    found = _Texts()
    found.walk(value, signed=signed)
    return found.texts(), found.unread


def strip_notice(text: str) -> str:
    """An assistant text without the notice line the gateway put at its start.

    Returns:
        The text (unchanged when it has no notice).
    """
    return marks.strip(text)


def _unlock(message: dict[str, Any]) -> bool:
    """Take the locks out of a message the model wrote, in place.

    Returns:
        Whether there was one.
    """
    content = message.get("content")
    if isinstance(content, str):
        message["content"] = new = marks.unlocked(content)
        return new != content
    found = False
    for p in content if isinstance(content, list) else []:
        if isinstance(p, dict) and isinstance(p.get("text"), str) and marks.LOCK in p["text"]:
            p["text"], found = marks.unlocked(p["text"]), True
    return found


def _strip_anthropic(message: dict[str, Any]) -> bool:
    content = message.get("content")
    if isinstance(content, str):
        new = strip_notice(content)
        if new != content and new:
            message["content"] = new
            return True
        return False
    if not isinstance(content, list):
        return False
    for i, b in enumerate(content):
        if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str):
            new = strip_notice(b["text"])
            if new == b["text"]:
                return False
            if new:
                b["text"] = new
            elif len(content) > 1:
                del content[i]
            else:
                return False
            return True
    return False


def _anthropic_texts(body: dict[str, Any]) -> tuple[_Texts, bool]:
    """The texts of an Anthropic Messages request, its history without the notices.

    Returns:
        The texts, and whether a notice was taken out.
    """
    found = _Texts()
    stripped = False
    system = body.get("system")
    if isinstance(system, str):
        found.add(body, "system")
    else:
        found.walk(system)
    rows = body.get("messages")
    for m in rows if isinstance(rows, list) else ():
        if not isinstance(m, dict):
            continue
        if m.get("role") == "assistant":
            stripped = any([_unlock(m), _strip_anthropic(m), stripped])
        for b in m["content"] if isinstance(m.get("content"), list) else []:
            if isinstance(b, dict) and b.get("type") == "tool_result":
                stripped = _strip_anthropic(b) or stripped  # a subagent's answer
        found.walk(m)
    found.defined = defined.texts(body)
    return found, stripped


_PARTS = ("input_text", "output_text", "text")


def _strip_responses(item: dict[str, Any]) -> bool:
    content = item.get("content")
    if isinstance(content, str):
        new = strip_notice(content)
        if new != content and new:
            item["content"] = new
            return True
        return False
    for p in content if isinstance(content, list) else []:
        if isinstance(p, dict) and p.get("type") in _PARTS and isinstance(p.get("text"), str):
            new = strip_notice(p["text"])
            if new == p["text"] or not new:
                return False
            p["text"] = new
            return True
    return False


def _responses_texts(body: dict[str, Any]) -> tuple[_Texts, bool]:
    """The texts of an OpenAI Responses request, its history without the notices.

    Returns:
        The texts, and whether a notice was taken out.
    """
    found = _Texts()
    stripped = False
    if isinstance(body.get("instructions"), str):
        found.add(body, "instructions")
    else:
        found.walk(body.get("instructions"))
    items = body.get("input")
    if isinstance(items, str):
        found.add(body, "input")
        items = []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        if it.get("type") in (None, "message") and it.get("role") == "assistant":
            stripped = any([_unlock(it), _strip_responses(it), stripped])
        if it.get("type") == "function_call_output" and isinstance(it.get("output"), str):
            new = strip_notice(it["output"])
            if new and new != it["output"]:
                it["output"], stripped = new, True
        found.walk(it)
    found.more(loose(body, "input", "instructions"))
    found.defined = defined.texts(body)
    return found, stripped


_SETTINGS = frozenset({
    "audio",
    "background",
    "client_metadata",
    "context_management",
    "conversation",
    "function_call",
    "functions",
    "generate",
    "include",
    "logit_bias",
    "modalities",
    "model",
    "moderation",
    "parallel_tool_calls",
    "prompt_cache_key",
    "prompt_cache_options",
    "prompt_cache_retention",
    "reasoning",
    "reasoning_effort",
    "response_format",
    "safe_prompt",
    "service_tier",
    "stream",
    "stream_options",
    "text",
    "tool_choice",
    "tools",
    "truncation",
    "type",
    "verbosity",
})
"""Fields of a request to OpenAI's two interfaces that say how to answer, or are read on their own.
Any other may hold a text, also one that did not exist when this was written."""
_ABOUT = frozenset({"metadata", "safety_identifier", "user"})
"""Fields that say who asks: what is personal in them is hidden, and refuses nothing."""


def loose(body: dict[str, Any], *read: str, content: bool = False) -> _Texts:
    """What a request to OpenAI's interfaces says outside its messages.

    A predicted answer, the values of a stored prompt, the code around the cursor, and any field
    nobody knows.

    Args:
        body: The request.
        read: The fields its format reads on its own.
        content: Only what the model reads, not who asks.

    Returns:
        The texts.
    """
    found = _Texts()
    for k, v in body.items():
        if k in _SETTINGS or k in read or _skipped(k) or (content and k in _ABOUT):
            continue
        if k == "prompt" and isinstance(v, dict):  # a stored one: each value under its own name
            values = v.get("variables")
            for name, value in values.items() if isinstance(values, dict) else ():
                if isinstance(value, dict | list):
                    found.walk(value, signed=False)
                else:
                    found.add(values, name)
        elif k == "prompt" and isinstance(v, list):
            for i, one in enumerate(v):
                if isinstance(one, str):
                    found.add(v, i)
            if any(not isinstance(one, str) for one in v):
                found.unread["file"] += 1  # a text as the numbers of its tokens
        elif k == "prediction":
            found.walk(v, signed=False)
        elif isinstance(v, dict | list):
            found.walk(v, free=True)
        elif isinstance(v, str):
            found.add(body, k)
    return found


@dataclass
class Masked:
    """A request after masking."""

    body: bytes | None
    """The new body, or None when nothing changed (the original bytes go)."""
    values: dict[str, str]
    kinds: dict[str, str]
    """Placeholder to the kind of its value."""
    unchecked: bool = False
    """A text could not be read and the policy holds it: the request must not go."""

    @property
    def counts(self) -> dict[str, int]:
        """How many distinct values of each kind were masked.

        Returns:
            Kind to count.
        """
        return dict(Counter(self.kinds.values()))


def mask_request(kind: str, body: dict[str, Any], plan: Plan) -> Masked:
    """Mask a parsed request of a known format (``FORMATS``).

    The body is changed in place.

    Returns:
        The new bytes (when changed) and the placeholders' values.
    """
    masker = Masker(plan)
    found, stripped = FORMATS[kind].texts(body)
    changed = found.mask(masker) or stripped
    data = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode() if changed else None
    return Masked(data, masker.values, masker.kinds)


def without_marks(kind: str, body: dict[str, Any]) -> bool:
    """Take the gateway's marks out of the history of a request that is not masked, in place.

    Returns:
        Whether there was one.
    """
    return kind in FORMATS and FORMATS[kind].texts(body)[1]


async def mask(
    kind: str, body: dict[str, Any], plan: Plan, level: Level | None, detector: PiiDetector
) -> Masked:
    """:func:`mask_request` at a level: the whole request is read first, then masked.

    A name the last message introduces is hidden in the history too, so the provider's cached
    prefix is lost once, on the request that introduces it.

    Args:
        kind: The request's format (``FORMATS``).
        body: The parsed request, changed in place.
        plan: What the policy masks.
        level: The level of the request (None: identifiers with a checkable format only).
        detector: The deployment's local model.

    Returns:
        The new bytes (when changed) and the placeholders' values.
    """
    if level is None:
        return await asyncio.to_thread(mask_request, kind, body, plan)
    found, stripped = FORMATS[kind].texts(body)
    return await _masked(found, body, plan, level, detector, stripped=stripped)


async def mask_text(
    text: str, plan: Plan, level: Level | None, detector: PiiDetector
) -> tuple[str, Masked]:
    """Mask one text, all of it: nothing it says of itself (``data:``) leaves it as it is.

    Args:
        text: The text (a tool's result).
        plan: What the policy masks.
        level: The level of the request (None: identifiers with a checkable format only).
        detector: The deployment's local model.

    Returns:
        The text to send, and what was hidden.
    """
    body = {"text": text}
    found = _Texts()
    found.add(body, "text", always=True)
    if level is None:
        masker = Masker(plan)
        found.mask(masker)
        return body["text"], Masked(None, masker.values, masker.kinds)
    done = await _masked(found, body, plan, level, detector)
    return body["text"], done


async def _masked(
    found: _Texts,
    body: dict[str, Any],
    plan: Plan,
    level: Level,
    detector: PiiDetector,
    *,
    stripped: bool = False,
) -> Masked:
    texts = found.texts()
    await level.learn(texts, detector, found.labels())
    if level.unchecked:
        return Masked(None, {}, {}, unchecked=True)
    masker = Masker(plan, level=level)

    def write() -> bytes | None:
        if not (found.mask(masker) or stripped):
            return None
        return json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()

    long = sum(len(t) for t in texts) > THREAD_CHARS
    data = await asyncio.to_thread(write) if long else write()
    return Masked(data, masker.values, masker.kinds)


# Putting the values back


def restore(text: str, values: dict[str, str], *, escape: bool = False, runs: bool = False) -> str:
    """Put the real values back in place of known placeholders.

    Args:
        text: The text.
        values: Placeholder to value.
        escape: The text is inside a JSON string (tool call arguments being streamed): each
            value is escaped as JSON.
        runs: The text is for a tool that runs commands: a value that would be a command itself
            is not put back there.

    Returns:
        The text (unknown placeholders stay as they are).
    """
    own = getattr(values, "own", None)
    if own is not None:
        text = own(text, escape=escape)
    if "[" not in text or not values:
        return text

    def sub(m: re.Match[str]) -> str:
        value = values.get(m.group(0))
        if value is None or (runs and _breaks_out(m.group(0), value)):
            return m.group(0)
        return json.dumps(value, ensure_ascii=False)[1:-1] if escape else value

    return TOKEN.sub(sub, text)


def covered(text: str) -> str:
    """A message of the person as the site has it (``marks.covered``).

    Returns:
        The message (unchanged when nothing is hidden in it).
    """
    text = marks.without_note(text)
    return marks.covered(text, dict.fromkeys(TOKEN.findall(text)))


def restore_said(
    text: str,
    values: dict[str, str],
    locks: marks.Locks,
    *,
    lock: bool = True,
    again: bool = False,
) -> str:
    """:func:`restore` for what a person reads.

    A placeholder in the address of another site stays (``marks.Locks.sends``).

    Args:
        text: The next piece of the text.
        values: Placeholder to value.
        locks: What came before it.
        lock: Whether a lock goes before each value, where it can be.
        again: The text is read once more after this: what stays is written so that it stays then.

    Returns:
        The text.
    """
    own = getattr(values, "own", None)
    if own is not None and not lock:
        text = own(text, escape=False)
    out, at = [], 0
    for m in TOKEN.finditer(text):
        value = values.get(m.group(0))
        if value is None:
            continue
        locks.see(text[at : m.start()])
        out.append(text[at : m.start()])
        at = m.end()
        if locks.sends():
            out.append(f"[{marks.JOIN}{m[0][1:]}" if again else m[0])
            locks.see(m[0])
            continue
        out += [locks.before() if lock else "", value]
        locks.see(marks.JOIN)  # a value was here: the text did not begin with a bracket
    locks.see(text[at:])
    return "".join([*out, text[at:]])


def restore_any(
    value: Any, values: dict[str, str], key: str = "", *, runs: bool = False, said: bool = False
) -> Any:
    """Put the values back in every string of a JSON value (``arguments`` strings hold JSON).

    Reasoning items and ``encrypted_content`` are left as they are (they are signed).

    Args:
        value: The value.
        values: Placeholder to value.
        key: The name of the field it is in.
        runs: As in :func:`restore`.
        said: A person reads it: as in :func:`restore_said`, without locks.

    Returns:
        The value.
    """
    if isinstance(value, str):
        if said:
            return restore_said(value, values, marks.Locks(), lock=False)
        return restore(value, values, escape=key == "arguments", runs=runs)
    if isinstance(value, list):
        return [restore_any(v, values, key, runs=runs, said=said) for v in value]
    if isinstance(value, dict):
        if value.get("type") in ("reasoning", "thinking", "redacted_thinking"):
            return value
        return {
            k: v
            if k in ("encrypted_content", "signature")
            else restore_any(v, values, k, runs=runs, said=said)
            for k, v in value.items()
        }
    return value


def restore_call(call: dict[str, Any], values: dict[str, str]) -> dict[str, Any]:
    """:func:`restore_any` for an action.

    Returns:
        The action.
    """
    kind = str(call.get("type") or "")
    runs = kind in ("local_shell_call", "shell_call") or runs_commands(call.get("name"))
    return restore_any(call, values, runs=runs)


def held(buffer: str) -> int:
    """Where a placeholder that is still streaming starts (an open ``[`` that could become one).

    Returns:
        The index to hold back from (the length when nothing needs holding).
    """
    i = buffer.rfind("[")
    if i < 0:
        return len(buffer)
    rest = buffer[i:]
    if len(rest) > MAX_TOKEN or not _OPEN.fullmatch(rest):
        return len(buffer)
    return i


class Channels:
    """Streamed texts (one per content block, tool call...), each holding an open placeholder."""

    def __init__(self, values: dict[str, str], said: Any = None, *, lock: bool = False) -> None:
        """Start with a request's placeholders.

        Args:
            values: Placeholder to value.
            said: What the policy takes out of the answer's text (``actions.Said``), if anything.
            lock: Whether the values a person reads get a lock (``marks.Locks``).
        """
        self.values = values
        self.said = said
        self.lock = lock
        self._read: dict[Any, tuple[marks.Locks, bool]] = {}
        """What came before in each text a person reads, and whether its values get a lock."""
        self._held: dict[Any, str] = {}

    def push(
        self,
        key: Any,
        text: str,
        *,
        escape: bool = False,
        said: bool = False,
        lock: bool = True,
        runs: bool = False,
    ) -> str:
        """Take a delta of one text (``said``: the person reads it, it is not an action's).

        ``lock`` is False for one that may be an action's all the same; ``runs`` is for the
        arguments of a tool that runs commands (:func:`restore`).

        Returns:
            What can go out now, with the values back.
        """
        if said and self.said is not None:
            text = self.said.push(key, text)
        buf = self._held.pop(key, "") + text
        cut = held(buf)
        if cut < len(buf):
            self._held[key] = buf[cut:]
        if said:
            locks, lock = self._read.setdefault(key, (marks.Locks(), lock and self.lock))
            return restore_said(buf[:cut], self.values, locks, lock=lock)
        return restore(buf[:cut], self.values, escape=escape, runs=runs)

    def whole(self, key: Any, text: str, *, lock: bool = True) -> str:
        """A text given from its start; what is pushed after it goes on from there.

        Returns:
            It, with the values back.
        """
        self._read[key] = locks, lock = marks.Locks(), lock and self.lock
        return restore_said(text, self.values, locks, lock=lock)

    def flush(self, key: Any, *, escape: bool = False, runs: bool = False) -> str:
        """The end of one text: what was held back.

        Returns:
            The rest, with the values back.
        """
        rest = self.said.flush(key) if self.said is not None else ""
        rest = self._held.pop(key, "") + rest
        if (read := self._read.pop(key, None)) is not None:
            return restore_said(rest, self.values, read[0], lock=read[1])
        return restore(rest, self.values, escape=escape, runs=runs)


def _event_end(buf: bytes) -> tuple[int, int] | None:
    at = [(i, n) for i, n in ((buf.find(b"\n\n"), 2), (buf.find(b"\r\n\r\n"), 4)) if i >= 0]
    if not at:
        return None
    i, n = min(at)
    return i, i + n


def _sse_data(raw: bytes) -> tuple[str | None, Any]:
    """An SSE event's name and its data parsed as JSON.

    Returns:
        (name or None, payload or None when it is not JSON).
    """
    name = None
    data: list[bytes] = []
    for line in raw.splitlines():
        if line.startswith(b"event:"):
            name = line[6:].strip().decode("utf-8", "replace")
        elif line.startswith(b"data:"):
            data.append(line[5:].lstrip())
    if not data:
        return name, None
    try:
        return name, json.loads(b"\n".join(data))
    except ValueError:
        return name, None


def _sse(name: str | None, payload: dict[str, Any]) -> bytes:
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    head = f"event: {name}\n" if name else ""
    return f"{head}data: {data}\n\n".encode()


class Restore:
    """What an answer needs to get its values back: the map, the notice, and who to tell."""

    def __init__(
        self,
        values: dict[str, str],
        notice: str | None = None,
        owe: Callable[[str], None] | None = None,
        watch: Watch | None = None,
    ) -> None:
        """Hold a request's placeholders.

        Args:
            values: Placeholder to value.
            notice: The notice line to put before the answer's text, if any.
            owe: Called with the notice when the answer had no text to carry it.
            watch: The agents' controls on the answer, if any is on.
        """
        self.values = values
        self.notice = notice
        self.owe = owe
        self.notice_used = False
        self.lock = False
        """Whether a lock goes before each value a person reads (``marks.Locks``)."""
        self.watch = watch
        if watch is not None:
            watch.values = values
        self.said = Said(watch) if watch is not None and watch.says else None

    @property
    def active(self) -> bool:
        """Whether the answer must be read at all.

        Returns:
            True when there is a value to put back, a notice to carry or a control to apply.
        """
        return bool(self.values or self.notice or self.watch is not None)

    def text(self, text: str, *, record: bool = False) -> str:
        """A finished text of the answer: what the policy takes out, then the values back.

        Returns:
            The text.
        """
        if self.said is not None:
            text = self.said.whole(text, record=record)
        return self.back(text)

    def back(self, text: str) -> str:
        """A whole text of the answer a person reads, with the values back.

        Returns:
            The text.
        """
        return restore_said(text, self.values, marks.Locks(), lock=self.lock)

    def take_notice(self) -> str:
        """The notice, once (an empty text after that).

        Returns:
            The notice text.
        """
        if self.notice and not self.notice_used:
            self.notice_used = True
            return self.notice
        return ""

    def ended(self) -> None:
        """The answer ended: a notice it could not carry is owed to the next one."""
        if self.notice and not self.notice_used and self.owe is not None:
            self.owe(self.notice)
            self.notice_used = True


# Anthropic Messages answers


class AnthropicEvents:
    """Puts the values back in Anthropic Messages stream events."""

    def __init__(self, restore: Restore) -> None:
        """Start an answer."""
        self.r = restore
        self.ch = Channels(restore.values, restore.said, lock=restore.lock)
        self.kinds: dict[int, str] = {}
        self._runs: set[Any] = set()
        """The actions whose tool runs commands."""

    def event(self, name: str | None, payload: Any, raw: bytes) -> bytes:
        """One event.

        Returns:
            What goes out for it (the raw event when unchanged, nothing when it carries no text
            yet, or a held tail before a block's end).
        """
        if not isinstance(payload, dict):
            return raw
        kind = payload.get("type")
        idx = payload.get("index")
        if kind == "content_block_start" and isinstance(payload.get("content_block"), dict):
            block = payload["content_block"]
            self.kinds[idx] = str(block.get("type") or "")
            self._runs.discard(idx)
            if runs_commands(block.get("name")):
                self._runs.add(idx)
            if block.get("type") == "text" and block.get("text"):
                block["text"] = self.r.take_notice() + self.ch.whole(idx, block["text"])
                return _sse(name, payload)
            return raw
        if kind == "content_block_delta" and isinstance(payload.get("delta"), dict):
            delta = payload["delta"]
            if delta.get("type") == "text_delta" and isinstance(delta.get("text"), str):
                text = self.ch.push(idx, delta["text"], said=True)
                if text:
                    text = self.r.take_notice() + text
                if text == delta["text"]:
                    return raw
                if not text:
                    return b""
                delta["text"] = text
                return _sse(name, payload)
            if delta.get("type") == "input_json_delta" and isinstance(
                delta.get("partial_json"), str
            ):
                runs = idx in self._runs
                part = self.ch.push(idx, delta["partial_json"], escape=True, runs=runs)
                if part == delta["partial_json"]:
                    return raw
                if not part:
                    return b""
                delta["partial_json"] = part
                return _sse(name, payload)
            return raw
        if kind == "content_block_stop":
            block = self.kinds.get(idx, "")
            if block == "text":
                tail = self.ch.flush(idx)
                delta = {"type": "text_delta", "text": tail}
            elif block == "tool_use":
                tail = self.ch.flush(idx, escape=True, runs=idx in self._runs)
                delta = {"type": "input_json_delta", "partial_json": tail}
            else:
                return raw
            if not tail:
                return raw
            more = {"type": "content_block_delta", "index": idx, "delta": delta}
            return _sse("content_block_delta", more) + raw
        return raw


def restore_message(data: Any, restore_: Restore) -> Any:
    """Put the values back in an Anthropic Messages answer (not streamed).

    Returns:
        The answer.
    """
    if not isinstance(data, dict) or not isinstance(data.get("content"), list):
        return data
    for b in data["content"]:
        if not isinstance(b, dict):
            continue
        if b.get("type") == "text" and isinstance(b.get("text"), str):
            b["text"] = restore_.take_notice() + restore_.text(b["text"], record=True)
        elif b.get("type") == "tool_use":
            runs = runs_commands(b.get("name"))
            b["input"] = restore_any(b.get("input"), restore_.values, runs=runs)
    return data


# OpenAI Responses answers


_TEXT_DELTA = "response.output_text.delta"
_TEXT_DONE = "response.output_text.done"
_ARGS_DELTA = "response.function_call_arguments.delta"
_ARGS_DONE = "response.function_call_arguments.done"
_CUSTOM_DELTA = "response.custom_tool_call_input.delta"
_CUSTOM_DONE = "response.custom_tool_call_input.done"
_DELTAS = {
    _TEXT_DELTA: ("text", "delta", False),
    _ARGS_DELTA: ("arguments", "delta", True),
    _CUSTOM_DELTA: ("input", "delta", False),
}
_DONES = {
    _TEXT_DONE: ("text", "text", False),
    _ARGS_DONE: ("arguments", "arguments", True),
    _CUSTOM_DONE: ("input", "input", False),
}


class ResponsesEvents:
    """Puts the values back in OpenAI Responses stream events (SSE data or WebSocket messages).

    One instance serves one answer over HTTP, or every answer of a WebSocket connection.
    """

    def __init__(self, restore: Restore, *, extra_events: bool = True) -> None:
        """Start.

        Args:
            restore: The placeholders and the notice.
            extra_events: Whether an event may become two (a held tail sent as one more delta
                before a ``done``); a WebSocket message cannot, so the tail is then in the
                ``done`` only.
        """
        self.r = restore
        self.ch = Channels(restore.values, restore.said, lock=restore.lock)
        self.extra = extra_events
        self.carrier: tuple[Any, Any] | None = None
        """The (item id, content index) whose text begins with the notice."""
        self._last: dict[Any, dict[str, Any]] = {}
        self._runs: set[Any] = set()
        """The actions whose tool runs commands, by their item's id."""

    def event(self, payload: Any) -> list[dict[str, Any]] | None:
        """One event.

        Returns:
            The events that go out for it (None: unchanged; an empty list: nothing yet).
        """
        if not isinstance(payload, dict):
            return None
        kind = payload.get("type")
        if kind in _DELTAS:
            channel, field_, escape = _DELTAS[kind]
            value = payload.get(field_)
            if not isinstance(value, str):
                return None
            key = (channel, payload.get("item_id"), payload.get("content_index"))
            runs = payload.get("item_id") in self._runs
            text = self.ch.push(key, value, escape=escape, said=channel == "text", runs=runs)
            if channel == "text" and text and (notice := self.r.take_notice()):
                text = notice + text
                self.carrier = (payload.get("item_id"), payload.get("content_index"))
            self._last[key] = payload
            if text == value:
                return None
            if not text:
                return []
            return [{**payload, field_: text}]
        if kind in _DONES:
            channel, field_, escape = _DONES[kind]
            key = (channel, payload.get("item_id"), payload.get("content_index"))
            runs = payload.get("item_id") in self._runs
            tail = self.ch.flush(key, escape=escape, runs=runs)
            last = self._last.pop(key, None)
            out: list[dict[str, Any]] = []
            if tail and last is not None and self.extra:
                out.append({**last, "delta": tail})
            value = payload.get(field_)
            if isinstance(value, str):
                new = (
                    self.r.text(value)
                    if channel == "text"
                    else restore(value, self.r.values, escape=escape, runs=runs)
                )
                if channel == "text" and self._carries(payload):
                    new = (self.r.notice or "") + new
                payload = {**payload, field_: new}
            out.append(payload)
            return out
        if kind in ("response.content_part.done", "response.content_part.added"):
            part = payload.get("part")
            if isinstance(part, dict) and isinstance(part.get("text"), str) and part["text"]:
                text = self.r.text(part["text"])
                if self._carries(payload):
                    text = (self.r.notice or "") + text
                return [{**payload, "part": {**part, "text": text}}]
            return None
        if kind in ("response.output_item.done", "response.output_item.added"):
            item = payload.get("item")
            if isinstance(item, dict):
                if runs_commands(item.get("name")) and len(self._runs) < MAX_VALUES:
                    self._runs.add(item.get("id"))
                return [{**payload, "item": self._item(item)}]
            return None
        if isinstance(payload.get("response"), dict):
            response = payload["response"]
            output = response.get("output")
            if isinstance(output, list) and output:
                new = [self._item(i) if isinstance(i, dict) else i for i in output]
                return [{**payload, "response": {**response, "output": new}}]
        return None

    def _carries(self, payload: dict[str, Any]) -> bool:
        return self.carrier is not None and self.carrier == (
            payload.get("item_id"),
            payload.get("content_index"),
        )

    def _item(self, item: dict[str, Any]) -> dict[str, Any]:
        new = _item_back(item, self.r)
        if self.carrier is not None and item.get("id") == self.carrier[0]:
            content = new.get("content")
            ci = self.carrier[1] or 0
            if isinstance(content, list) and ci < len(content) and isinstance(content[ci], dict):
                part = content[ci]
                if isinstance(part.get("text"), str) and not marks.starts(part["text"]):
                    content[ci] = {**part, "text": (self.r.notice or "") + part["text"]}
        return new


def _item_back(item: dict[str, Any], r: Restore, *, record: bool = False) -> dict[str, Any]:
    """An item of an answer with its values back: what a person reads, or an action.

    Args:
        item: The item.
        r: What the answer needs.
        record: Whether what the policy takes out is recorded (no event of it was seen before).

    Returns:
        The item.
    """
    content = item.get("content")
    if item.get("type") not in (None, "message") or not isinstance(content, str | list):
        return restore_call(item, r.values)

    def part(p: Any) -> Any:
        if isinstance(p, str):
            return r.text(p, record=record)
        if not isinstance(p, dict) or not isinstance(p.get("text"), str):
            return restore_any(p, r.values, said=True)
        rest = restore_any({**p, "text": ""}, r.values, said=True)
        return {**rest, "text": r.text(p["text"], record=record)}

    shown = part(content) if isinstance(content, str) else [part(p) for p in content]
    return {**restore_any({**item, "content": None}, r.values, said=True), "content": shown}


class _ResponsesStream:
    """:class:`ResponsesEvents` on an SSE stream."""

    def __init__(self, restore: Restore) -> None:
        self.events = ResponsesEvents(restore)

    def event(self, name: str | None, payload: Any, raw: bytes) -> bytes:
        events = self.events.event(payload)
        if events is None:
            return raw
        return b"".join(_sse(e.get("type") if name else None, e) for e in events)


def restore_response(data: Any, restore_: Restore) -> Any:
    """Put the values back in an OpenAI Responses answer (not streamed).

    Returns:
        The answer.
    """
    if not isinstance(data, dict) or not isinstance(data.get("output"), list):
        return data
    output = [
        _item_back(i, restore_, record=True) if isinstance(i, dict) else i for i in data["output"]
    ]
    data = {**data, "output": output}
    for item in data["output"]:
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        for part in item.get("content") or []:
            if isinstance(part, dict) and part.get("type") == "output_text":
                part["text"] = restore_.take_notice() + str(part.get("text") or "")
                return data
    return data


class Events(Protocol):
    """A stream's events with the values back."""

    def event(self, name: str | None, payload: Any, raw: bytes) -> bytes:
        """What goes out for one event (``payload`` is None when its data is not JSON)."""
        ...


@dataclass(frozen=True)
class Format:
    """A request format masking knows: where its texts are, and its answers."""

    texts: Callable[[dict[str, Any]], tuple[_Texts, bool]]
    """The texts of a request, and whether a notice was taken out of its history."""
    events: Callable[[Restore], Events]
    whole: Callable[[Any, Restore], Any]
    """An answer that is not streamed, with the values back."""


FORMATS: dict[str, Format] = {
    "anthropic": Format(_anthropic_texts, AnthropicEvents, restore_message),
    "responses": Format(_responses_texts, _ResponsesStream, restore_response),
}
"""The chat apps' formats are added by ``evokai.gateway.chat_formats``."""


# Answers as bytes


class Transform:
    """An answer's bytes with the values back: streamed (SSE) or whole (JSON)."""

    def __init__(self, kind: str, restore: Restore, *, sse: bool, encoding: str = "") -> None:
        """Start.

        Args:
            kind: The answer's format (``FORMATS``).
            restore: The placeholders and the notice.
            sse: A stream of events, else a JSON body.
            encoding: ``gzip`` or ``deflate``: the provider's bytes are decompressed first (the
                answer then goes without its ``content-encoding``).
        """
        self.kind = kind
        self.r = restore
        self.sse = sse
        self._inflate: Any = None
        if encoding in ("gzip", "x-gzip"):
            self._inflate = zlib.decompressobj(16 + zlib.MAX_WBITS)
        elif encoding == "deflate":
            self._inflate = zlib.decompressobj()
        self._buf = b""
        self._too_long = False
        self._refused = False
        self.events = FORMATS[kind].events(restore)
        self.stage: Stage | None = None
        if restore.watch is not None and restore.watch.acts and kind in STAGES:
            self.stage = STAGES[kind](restore.watch)
        self.whole: Whole | None = None
        """An answer that is not streamed, while its actions wait."""

    @property
    def decompresses(self) -> bool:
        """Whether the answer goes out decompressed (without its ``content-encoding``).

        Returns:
            True for a gzip or deflate answer.
        """
        return self._inflate is not None

    def feed(self, chunk: bytes) -> bytes:
        """Take a chunk of the provider's answer.

        Returns:
            What goes to the tool now.
        """
        if self._inflate is not None and chunk:
            chunk = self._inflate.decompress(chunk)
        if not self.sse:
            if self._too_long:
                return b"" if self._refused else chunk
            self._buf += chunk
            if len(self._buf) > MAX_JSON:
                self._too_long = True
                out, self._buf = self._buf, b""
                return self._as_it_came(out, "too_long")
            return b""
        self._buf += chunk
        out: list[bytes] = []
        while (cut := _event_end(self._buf)) is not None:
            raw, self._buf = self._buf[: cut[1]], self._buf[cut[1] :]
            out.append(self._event(raw))
        return b"".join(out)

    def finish(self) -> bytes:
        """The answer ended.

        Returns:
            What is left to send.
        """
        tail = b""
        if self._inflate is not None:
            tail = self._inflate.flush()
        if not self.sse:
            body, self._buf = self._buf + tail, b""
            if self._too_long or not body:
                self.r.ended()
                return b"" if self._refused else body
            try:
                data = json.loads(body)
            except (ValueError, RecursionError):
                self.r.ended()
                return self._as_it_came(body, "not_json")
            fixed = FORMATS[self.kind].whole(data, self.r)
            self.r.ended()
            if self.stage is not None and self.r.watch is not None:
                self.whole = Whole(self.kind, fixed, self.r.watch)
                return self._answered()
            return _json(fixed)
        self._buf += tail
        rest, self._buf = self._buf, b""
        out = self._event(rest) if rest.strip() else rest
        if self.stage is not None:
            if rest.strip() and _sse_data(rest)[1] is None and b"[DONE]" not in rest:
                out = b""  # an event cut half way: it may hold an action nobody has judged
            out += self.stage.finish()
        self.r.ended()
        return out

    def _as_it_came(self, body: bytes, why: str) -> bytes:
        """An answer nobody could read: it goes on, unless a control had to read it.

        Returns:
            It, or an error in its place.
        """
        self._refused = _stops_unread(self.r.watch, why)
        return _json(_not_read(self.kind)) if self._refused else body

    def _answered(self) -> bytes:
        if self.whole is None or self.whole.waiting is not None:
            return b""
        done, self.whole = self.whole, None
        return _json(done.answer())

    @property
    def may_wait(self) -> bool:
        """Whether an action of this answer may wait for the supervisor.

        Returns:
            True when one is asked.
        """
        return self.stage is not None and self.stage.asks is not None

    def _waiting(self) -> Action | None:
        if self.whole is not None:
            return self.whole.waiting
        held = self.stage.waiting if self.stage is not None else None
        return held.action if held is not None else None

    async def judged(self) -> bytes:
        """Ask the supervisor about the actions that wait: after each ``feed`` and ``finish``.

        Returns:
            What goes out once it has answered.
        """
        out = b""
        watch = self.r.watch
        while watch is not None and (action := self._waiting()) is not None:
            stop = await watch.opinion(action) if watch.opinion is not None else None
            if self.whole is not None:
                self.whole.settle(stop)
                out += self._answered()
            elif self.stage is not None:
                out += self.stage.settle(stop)
        return out

    def _event(self, raw: bytes) -> bytes:
        name, payload = _sse_data(raw)
        out = self.events.event(name, payload, raw)
        if self.stage is None:
            return out
        if out is raw:
            return self.stage.feed(name, payload, raw)
        done = b""
        while (cut := _event_end(out)) is not None:
            one, out = out[: cut[1]], out[cut[1] :]
            done += self.stage.feed(*_sse_data(one), one)
        return done + out


def _stops_unread(watch: Watch | None, why: str) -> bool:
    """Record an answer that could not be read, if a control had to read it.

    Returns:
        Whether it may not go on.
    """
    if watch is None:
        return False
    on = [c for c in (*ACTS, *SAYS) if mode_of(watch.policy, c) != "off"]
    stops = [c for c in on if mode_of(watch.policy, c) == "enforce"]
    refused = bool(stops or watch.asks is not None or watch.servers)
    watch.record(
        (stops or on or ["tools.policy"])[0],
        "answer_not_read",
        "blocked" if refused else "logged",
        {"why": why},
    )
    return refused


def _not_read(kind: str) -> dict[str, Any]:
    """The error that takes the place of an answer the gateway's controls could not read.

    Returns:
        It, in the shape of the answer's provider.
    """
    said = "Evokai gateway: the answer could not be read, and the controls on it are enforced."
    if kind == "anthropic":
        return {"type": "error", "error": {"type": "api_error", "message": said}}
    if kind == "gemini":
        return {"error": {"code": 502, "message": said, "status": "UNAVAILABLE"}}
    return {
        "error": {"message": said, "type": "api_error", "code": "answer_not_read", "param": None}
    }


def _json(data: Any) -> bytes:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()


def transform(kind: str, restore_: Restore, content_type: str, encoding: str) -> Transform | None:
    """The transform of an answer, when its format can carry the values back.

    Returns:
        The transform, or None (the answer passes as it came: an error, another format, or an
        encoding that cannot be read).
    """
    ct = content_type.lower()
    enc = encoding.strip().lower()
    if enc not in ("", "identity", "gzip", "x-gzip", "deflate"):
        return None
    if ct.startswith("text/event-stream"):
        return Transform(kind, restore_, sse=True, encoding=enc)
    if ct.startswith("application/json"):
        return Transform(kind, restore_, sse=False, encoding=enc)
    if not ct.strip():
        # ChatGPT's Codex backend streams without a content type.
        return Transform(kind, restore_, sse=True, encoding=enc)
    return None


class SocketRestore:
    """The values of a WebSocket connection's requests, put back in the server's messages."""

    def __init__(self) -> None:
        """Start with no placeholders."""
        self.restore = Restore({})
        self.events = ResponsesEvents(self.restore, extra_events=False)
        self.stage: ResponsesStage | None = None

    def add(
        self,
        values: dict[str, str],
        notice: str | None,
        watch: Watch | None = None,
        lock: bool | None = None,
    ) -> None:
        """A request of the connection was masked: its placeholders, its notice and its locks."""
        if lock is not None:
            self.restore.lock = self.events.ch.lock = lock
        before = self.restore.watch
        if watch is not None and before is not None and watch.goes_on:
            watch.before = before.before
        self.restore.watch = watch
        if watch is not None:
            watch.values = self.restore.values
        self.restore.said = Said(watch) if watch is not None and watch.says else None
        self.events.ch.said = self.restore.said
        self.stage = ResponsesStage(watch) if watch is not None and watch.acts else None
        v = self.restore.values
        v.update(values)
        while len(v) > MAX_VALUES:
            v.pop(next(iter(v)))
        if notice:
            self.restore.notice = notice
            self.restore.notice_used = False
            self.events.carrier = None

    async def judged(self, content: bytes) -> bytes | None:
        """A message from the server, once the supervisor has answered about its action.

        Returns:
            As :meth:`message`.
        """
        new = self.message(content)
        stage, watch = self.stage, self.restore.watch
        if new is None or stage is None or watch is None or stage.waiting is None:
            return new
        action, stage.waiting = stage.waiting.action, None
        stop = await watch.opinion(action) if watch.opinion is not None else None
        return new if stop is None else _json(stage.without(json.loads(new), stop, action))

    def message(self, content: bytes) -> bytes | None:
        """A message from the server.

        Returns:
            The new message, the same bytes when unchanged, or None to drop it (it carried only
            the start of a placeholder; the rest follows).
        """
        if not self.restore.active:
            return content
        try:
            payload = json.loads(content)
        except (ValueError, RecursionError):
            return None if _stops_unread(self.restore.watch, "not_json") else content
        events = self.events.event(payload)
        if events is not None and not events:
            return None
        new = payload if events is None else events[-1]
        if self.stage is not None:
            new = self.stage.message(new)
        if new is payload:
            return content
        return json.dumps(new, ensure_ascii=False, separators=(",", ":")).encode()
