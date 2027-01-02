"""AI apps that publish no format: every write is read by what it is made of.

``evokai.gateway.wire`` opens the parts of a request (JSON, forms, protobuf, the envelopes of gRPC
and Connect) and finds its texts. These adapters serve the providers of ``catalogue.GENERIC``, and
stand in for another surface's adapter when an app changes the shape it knows (:func:`stand_in`).
A body that cannot be opened is a ``FormatUnknown``, a picture or a file inside one is in
``Inspection.unread``: ``input.unread`` says what happens to both.

A whole conversation often goes with each message, and nothing says which part is new: the service
looks at the texts it has not seen yet (``ProxyService``).

Nothing here was measured on a real account: the tests use what is known of each app's transport.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import uuid
from typing import Any, ClassVar
from urllib.parse import parse_qs, quote

from evokai.gateway import chat_answers, chat_formats, tools, wire
from evokai.gateway.proxy import catalogue
from evokai.gateway.proxy.adapters.base import (
    Adapter,
    Answer,
    FormatUnknown,
    Frame,
    FrameAdapter,
    Inspection,
    Request,
    Rewrite,
    Verdict,
    json_answer,
)
from evokai.gateway.proxy.adapters.claude import Mask, signs_in
from evokai.gateway.proxy.identity import Claims, Key, bearer_token, microsoft_identity
from evokai.gateway.proxy.texts import Texts

_MODEL = re.compile(
    r"(?i)(?:chat|completion|streamgenerate|generateassistant|agentservice/run|bidiappend"
    r"|streamcpp|sendmessage|/messages|/responses|conversations/new)"
)
"""Paths that ask a model something: the others (settings, telemetry, titles) are read the same
way, and are no request in the usage."""
_NO_MODEL = re.compile(r"/batchexecute$|/cspreport$")
"""Paths of Gemini's site that ask nothing: its own name has ``Chat`` in it."""
_TARGET = re.compile(
    r"(?i)(?:^|\.)(?:list|get|describe|create|update|delete|put|send(?!message)|tag|untag"
    r"|batchget|register|stop|resume|push|associate|disassociate|validate)\w*$"
)
"""Operations of Amazon's JSON protocol that ask a model nothing. The path of such a request says
nothing: any other operation counts as a question."""
_ASKS_ON_A_SOCKET = re.compile(r"(?:^|\.)cloud\.microsoft$")
"""Microsoft 365 Copilot's page: a question goes on a WebSocket, what it posts is the page's own."""
_SURFACE = {catalogue.GOOGLE: "gemini", catalogue.MISTRAL: "le_chat"}
"""Providers whose name alone is another tool's."""
_CHATGPT = re.compile(r"(?:^|\.)(?:chatgpt|oaiusercontent)\.com$")
_AUTH_HOST = re.compile(r"^(?:auth|authentication|accounts?|login|sso)\.|\.auth\.")
_OTHERS = Mask()
_STREAMS = ("application/grpc", "application/connect+")


def asks(path: str) -> bool:
    """Whether a path asks a model something.

    Returns:
        True when it looks like it.
    """
    return _NO_MODEL.search(path) is None and _MODEL.search(path) is not None


def asks_model(req: Request) -> bool:
    """Whether a write asks a model something, as its address or its operation says.

    Returns:
        True when it does.
    """
    if target := req.header("x-amz-target"):
        return _TARGET.search(target) is None
    return asks(req.path) and _ASKS_ON_A_SOCKET.search(req.host) is None


def surface_of(host: str) -> str:
    """The tool a host belongs to, as the usage and the rules name it.

    Returns:
        Its surface.
    """
    if _CHATGPT.search(host):
        return "chatgpt"  # Codex has addresses of its own there, and says so
    provider = catalogue.provider_of(host) or ""
    return _SURFACE.get(provider) or tools.tool_of(provider)


def streams(req: Request) -> bool:
    """Whether a request's body may never end before its answer begins (gRPC, Connect).

    Returns:
        True for a stream of messages without a length.
    """
    kind = req.header("content-type").lower()
    return kind.startswith(_STREAMS) and not req.header("content-length")


def inner_encoding(req: Request) -> str:
    """The compression of the messages in a gRPC or Connect stream.

    Returns:
        Its name, or an empty text.
    """
    return req.header("connect-content-encoding") or req.header("grpc-encoding")


def signed(req: Request) -> bool:
    """Whether the request's body is signed (Amazon's SigV4): changed, it would be refused.

    Returns:
        True when it is.
    """
    payload = req.header("x-amz-content-sha256")
    return req.header("authorization").startswith("AWS4-") and payload != "UNSIGNED-PAYLOAD"


def _inspection(body: wire.Body, surface: str, *, asks_: bool) -> Inspection:
    data = {"texts": body.texts, "names": body.names}

    def write(changed: dict[str, Any]) -> bytes:
        return body.write(changed["texts"])

    # ``texts`` is changed in place: the body keeps the ones it was read with.
    body.texts = list(body.texts)
    return Inspection(
        text="\n".join(body.texts),
        check_model=False,
        count=not asks_,
        record=asks_,
        surface=surface,
        data=data,
        write=write,
        unread=body.unread,
    )


def stand_in(req: Request, surface: str) -> Inspection | None:
    """Read a request whose adapter does not know its shape.

    Returns:
        What to check, or None when it cannot be read either.
    """
    try:
        body = wire.read(req.body, req.header("content-type"), inner_encoding(req))
    except wire.Unreadable:
        return None
    found = _inspection(body, surface, asks_=True)
    _with_models(found, _loaded(req.body))
    return found


def _loaded(body: bytes) -> Any:
    try:
        return json.loads(body)
    except (ValueError, RecursionError):
        return None


_MODEL_KEYS = frozenset({"modelid", "modelname", "modelslug"})
"""Names, without their underscores, that only a model has wherever they are; ``model`` at the top
of a request is one too, further inside it may be a telephone's."""
MODEL_DEPTH = 8
MAX_MODELS = 50
"""Different models read from one request."""


def _with_models(found: Inspection, *said: Any) -> None:
    """Read the models a request names, each of which must be allowed.

    Args:
        found: What was read of the request, which is given them.
        said: Its JSON.
    """
    out: dict[str, None] = {}
    left = [(one, 0) for one in said]
    while left and len(out) < MAX_MODELS:
        value, depth = left.pop()
        if isinstance(value, dict):
            for key, v in value.items():
                named = (key == "model" and not depth) or key.replace(
                    "_", ""
                ).lower() in _MODEL_KEYS
                if named and isinstance(v, str) and v:
                    out[v] = None
        if isinstance(value, dict | list) and depth < MODEL_DEPTH:
            inside = value.values() if isinstance(value, dict) else value
            left += [(v, depth + 1) for v in inside if isinstance(v, dict | list)]
    found.models = tuple(out)
    found.model, found.check_model = next(iter(out), ""), bool(out)


def nothing_read(surface: str, *, record: bool) -> Inspection:
    """A request that goes on unread: everything but its texts is still checked.

    Returns:
        What to check.
    """
    return Inspection(
        text="", check_model=False, count=not record, record=record, surface=surface, blind=True
    )


class Anything(Adapter):
    """Every write of an app whose format nobody published."""

    name: ClassVar[str] = "anything"
    hides: ClassVar[str] = wire.ANY
    by_address: ClassVar[bool] = True
    streams: ClassVar[bool] = True

    def hides_as(self, req: Request) -> str:
        """The generic format, unless the body is signed.

        Returns:
            The format, or an empty text (what is found refuses the request).
        """
        return "" if signed(req) else wire.ANY

    def matches(self, method: str, host: str, path: str) -> bool:
        """Whether this adapter handles a request.

        Returns:
            True for a write outside the sign-in paths.
        """
        return (
            method in ("POST", "PUT", "PATCH")
            and catalogue.provider_of(host) in catalogue.GENERIC
            and not signs_in(path)
            and not _AUTH_HOST.search(host)
            and ((only := catalogue.ONLY.get(host)) is None or only.search(path) is not None)
        )

    def key(self, req: Request) -> Key | None:
        """A Microsoft login's token; the other apps name nobody.

        Returns:
            The key, or None.
        """
        found = _microsoft(req)
        return found[0] if found else None

    def claims(self, req: Request) -> Claims | None:
        """The account a Microsoft login states.

        Returns:
            The claims, or None.
        """
        found = _microsoft(req)
        return found[1] if found else None

    def inspect(self, req: Request) -> Inspection | None:
        """Every text of the body, and the models it names, if it does.

        Returns:
            What to check, or None for an empty body.

        Raises:
            FormatUnknown: It cannot be opened.
        """
        if not req.body:
            return None
        try:
            body = wire.read(req.body, req.header("content-type"), inner_encoding(req))
        except wire.Unreadable as e:
            raise FormatUnknown(str(e)) from e
        asked = asks_model(req)
        found = _inspection(body, surface_of(req.host), asks_=asked)
        if asked:
            _with_models(found, _loaded(req.body))
        return found

    def refuse(self, req: Request, found: Inspection, texts: Texts, refusal: str) -> Verdict:  # ruff: ignore[unused-method-parameter]
        """An error with the refusal, in the transport's own shape.

        Returns:
            The answer.
        """
        return self.failed(req, refusal)

    def failed(self, req: Request, message: str) -> Answer:
        """An error the app can show.

        Returns:
            The answer.
        """
        kind = req.header("content-type").lower()
        if kind.startswith("application/grpc"):
            return Answer(
                200,
                {"content-type": kind, "grpc-status": "7", "grpc-message": quote(message)},
                b"",
            )
        if "proto" in kind or req.header("connect-protocol-version"):
            return json_answer(403, {"code": "permission_denied", "message": message})
        if "amz" in kind or req.host.endswith((".amazonaws.com", ".kiro.dev")):
            return json_answer(
                403,
                {"__type": "AccessDeniedException", "message": message},
                **{"x-amzn-errortype": "AccessDeniedException"},
            )
        return json_answer(
            403, {"message": message, "error": {"type": "permission_error", "message": message}}
        )


class Gemini(Anything):
    """Gemini's page since December 2026: the answer comes on another request."""

    name: ClassVar[str] = "gemini.session"
    streams: ClassVar[bool] = False
    hides: ClassVar[str] = chat_formats.ELSEWHERE

    def hides_as(self, req: Request) -> str:
        """The format of a message whose answer comes elsewhere.

        Returns:
            The format.
        """
        del req
        return chat_formats.ELSEWHERE

    def matches(self, method: str, host: str, path: str) -> bool:
        """Whether this adapter handles a request.

        Returns:
            True when it does.
        """
        found = chat_answers.GEMINI_PATH.search(path) is not None
        return method == "POST" and host == chat_answers.GEMINI_HOST and found

    def inspect(self, req: Request) -> Inspection | None:
        """The message, and every other text beside it.

        Returns:
            What to check, or None when the form holds none.

        Raises:
            FormatUnknown: Something is in a field nobody knows: every text is then looked for.
        """
        form = _gemini(req)
        known = form.messages.keys()
        for i, (name, value) in enumerate(form.fields):
            if i not in known and value and name not in _GEMINI_OWN and not value.isdigit():
                raise FormatUnknown("a form with another field")
        if not form.messages:
            return None
        asked = form.prompt is not None
        return Inspection(
            text="\n".join([*([form.prompt] if form.prompt else []), *form.rest]),
            check_model=False,
            count=not asked,
            record=asked,
            surface="gemini",
            data={
                "prompt": form.prompt,
                "rest": form.rest,
                # The same words again are another message, a request sent twice is not.
                "turn": f"{session_of(req.query)}|{dict(form.fields).get('ofs', '')}",
            },
            write=lambda new: form.write(new["prompt"], new["rest"]),
            unread=form.unread,
        )

    def answers(self, req: Request) -> tuple[str, str]:
        """Where the mark of the answer waits: the site gives it a number only later.

        Returns:
            No number, and the page's session.
        """
        return "", session_of(req.query)

    def refuse(self, req: Request, found: Inspection, texts: Texts, refusal: str) -> Verdict:  # ruff: ignore[unused-method-parameter]
        """The message becomes the instruction to repeat the refusal.

        Returns:
            The rewritten request (an error for anything but a message, or with something attached).
        """
        form = _gemini(req)
        if form.prompt is None or form.unread:
            return self.failed(req, refusal)
        return Rewrite(form.write(texts.instruction(refusal), [""] * len(form.rest)))


_GEMINI_OWN = frozenset({"count", "ofs"})
"""The fields of Gemini's form that only number its messages."""


def _gemini(req: Request) -> chat_answers.GeminiForm:
    try:
        return chat_answers.GeminiForm(req.body)
    except wire.Unreadable as e:
        raise FormatUnknown(str(e)) from e


def session_of(query: str) -> str:
    """The session of Gemini's page, the same for its messages and for their answers.

    Returns:
        It, or an empty text.
    """
    return (parse_qs(query).get("SID") or [""])[0]


class PartOfStream(Anything):
    """One message of a request that is a stream: the request itself was counted when it began."""

    def inspect(self, req: Request) -> Inspection | None:
        """Every text of the message.

        Returns:
            What to check, or None for an empty one.
        """
        found = super().inspect(req)
        if found is not None:
            found.count, found.record = True, False
        return found


def _microsoft(req: Request) -> tuple[Key, Claims | None] | None:
    if catalogue.provider_of(req.host) != catalogue.MICROSOFT:
        return None
    # A browser cannot set a header on a WebSocket: the token is then in its address.
    # Where both are, the service takes the one in the address: a header that says another is
    # not its sender's.
    in_address = {v.strip() for v in parse_qs(req.query).get("access_token") or [] if v.strip()}
    if not in_address:
        return microsoft_identity(req.header("authorization"))
    said = {bearer_token(v) for v in req.all("authorization")} | in_address
    return microsoft_identity(f"Bearer {in_address.pop()}") if len(said) == 1 else None


_PING = 20
"""Bytes: a longer message is no ping."""
_ENDS = "\x1e"
"""What ends each message of Microsoft's (SignalR): more of them may come together."""


def _messages(content: bytes) -> list[dict[str, Any]]:
    try:
        said = [json.loads(p) for p in content.decode().split(_ENDS) if p.strip()]
    except ValueError:
        return []
    return [m for m in said if isinstance(m, dict)]


def _ended(message: dict[str, Any], notice: str) -> list[bytes]:
    """An answer of Microsoft 365 Copilot that only says something.

    Returns:
        Its messages; none when the one that was sent is not a question.
    """
    told = {"invocationId": message.get("invocationId")}
    sent = message.get("arguments")
    if message.get("target") != "chat" or not isinstance(sent, list) or not told["invocationId"]:
        return []
    first = sent[0] if sent and isinstance(sent[0], dict) else {}
    said = first.get("message")
    asked = first.get("requestId") or (said.get("requestId") if isinstance(said, dict) else "")
    now = dt.datetime.now(dt.UTC).isoformat()
    block = {"type": "TextBlock", "text": notice, "wrap": True}
    answer = {
        "text": notice,
        "author": "bot",
        "turnState": "Completed",
        "responseIdentifier": "Default",
        "createdAt": now,
        "timestamp": now,
        "messageId": str(uuid.uuid4()),
        "requestId": asked,
        "offense": "None",
        "adaptiveCards": [{"type": "AdaptiveCard", "version": "1.0", "body": [block]}],
        "sourceAttributions": [],
        "contentOrigin": "DeepLeo",
    }
    item = {
        "messages": [answer],
        "firstNewMessageIndex": 0,
        "turnState": "Completed",
        "requestId": asked,
        "result": {"value": "Success", "message": notice},
    }
    both = (told | {"type": 2, "item": item}, told | {"type": 3})
    return [json.dumps(m).encode() + _ENDS.encode() for m in both]


def typed_on(content: bytes) -> str:
    """What the person typed, in a message of a WebSocket that says which part it is.

    Microsoft 365 Copilot invokes ``chat`` with a message of the author ``user``; Copilot sends an
    event ``send`` with its texts.

    Args:
        content: The message.

    Returns:
        It; empty when nothing says so.
    """
    said: list[Any] = []
    for m in _messages(content):
        if m.get("target") == "chat" and isinstance(m.get("arguments"), list):
            sent = [a.get("message") for a in m["arguments"] if isinstance(a, dict)]
            said += [
                x.get("text") for x in sent if isinstance(x, dict) and x.get("author") == "user"
            ]
        elif m.get("event") == "send" and isinstance(m.get("content"), list):
            said += [c.get("text") for c in m["content"] if isinstance(c, dict)]
    return "\n".join(t for t in said if isinstance(t, str) and t.strip())


class AnySocket(FrameAdapter):
    """A WebSocket of an intercepted host no other adapter reads."""

    name: ClassVar[str] = "anything"
    by_address: ClassVar[bool] = True
    hides: ClassVar[str] = wire.ANY

    def matches(self, host: str, path: str) -> bool:
        """Whether this adapter reads a WebSocket.

        Returns:
            True on every host that is read, but for the paths other apps share.
        """
        only = catalogue.ONLY.get(host)
        return catalogue.provider_of(host) is not None and (only is None or bool(only.search(path)))

    def provider_on(self, host: str) -> str:
        """The provider of a host.

        Returns:
            Its id.
        """
        return catalogue.provider_of(host) or ""

    def key(self, upgrade: Request) -> Key | None:
        """A Microsoft login's token, or the session of the site the WebSocket is on.

        Returns:
            The key, or None.
        """
        found = _microsoft(upgrade)
        return found[0] if found else _OTHERS.key(upgrade)

    def claims(self, upgrade: Request) -> Claims | None:
        """The account the login states.

        Returns:
            The claims, or None.
        """
        found = _microsoft(upgrade)
        return found[1] if found else _OTHERS.claims(upgrade)

    def proves(self, upgrade: Request, content: bytes) -> bool:
        """Microsoft 365 Copilot answers a question.

        Returns:
            True for a piece of an answer on the host that serves signed-in people only.
        """
        return upgrade.host == "substrate.office.com" and any(
            m.get("type") in (1, 2) for m in _messages(content)
        )

    def alive(self, content: bytes) -> bool:
        """Microsoft's ping.

        Returns:
            True for a message that is nothing else.
        """
        return len(content) < _PING and _messages(content) == [{"type": 6}]

    def typed(self, content: bytes) -> bool:
        """Whether a message of Copilot holds what the person wrote.

        Returns:
            True for a question.
        """
        return bool(typed_on(content))

    def read(self, upgrade: Request, content: bytes, *, asks_: bool = False) -> Inspection | None:
        """Every text of a message, and the models it names when it asks one something.

        Args:
            upgrade: The request that opened the WebSocket.
            content: The message.
            asks_: Whether it surely does (``FrameAdapter.asks``).

        Returns:
            What to check, or None when it holds no text.

        Raises:
            FormatUnknown: It cannot be opened.
        """
        try:
            body = wire.read(content)
        except wire.Unreadable as e:
            raise FormatUnknown(str(e)) from e
        if not body.texts and not body.unread:
            return None
        # A message with something written in it is a request; a ping or a receipt is not.
        typed = self.typed(content)
        asked = asks_ or typed or any(" " in t.strip() for t in body.texts)
        found = _inspection(body, surface_of(upgrade.host), asks_=asked)
        found.quiet = not typed
        if asked:
            _with_models(found, *(_messages(content) or [_loaded(content)]))
        return found

    def inspect(self, content: bytes) -> Inspection | None:
        """Never called: ``read`` knows the host."""
        raise NotImplementedError

    def refused(self, content: bytes, found: Inspection, texts: Texts, notice: str) -> Frame:  # ruff: ignore[unused-method-parameter]
        """The message is not sent: nobody knows how this app would show a refusal.

        Microsoft 365 Copilot's page waits for the end of the answer: it gets the notice as one.

        Returns:
            What to do with it.
        """
        return Frame(drop=True, reply=[r for m in _messages(content) for r in _ended(m, notice)])
