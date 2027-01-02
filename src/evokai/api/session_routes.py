"""Browser API, with a session token: one subject, one agent, one conversation.

Event names and payloads are the clients' contract.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import json
from collections.abc import AsyncIterator
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field, model_validator

from evokai import attachments as files_
from evokai.agents.prompts import PageContext
from evokai.api.deps import services, session
from evokai.audio.choice import speech_view
from evokai.audio.speech.markup import markup_of
from evokai.core.errors import AppError, BadRequest, Conflict, Forbidden, NotFound
from evokai.core.security import SessionClaims, code_matches
from evokai.core.util import utcnow
from evokai.grants import grants_of
from evokai.guard.ask import REASON_WRITES
from evokai.identity.auth import bearer
from evokai.identity.models import SessionPrincipal
from evokai.inheritance import defaults_of
from evokai.memory.store import memory_view as view
from evokai.quality.questions import enabled as collects_questions
from evokai.services import Services
from evokai.sessions import follow_ups
from evokai.sessions.approvals import view as approval_view
from evokai.sessions.follow import events_after, follow, whole_turn
from evokai.sessions.limits import cap_state
from evokai.sessions.rewrite import regenerable_index, rewritable_index
from evokai.sessions.threads import MAX_HISTORY_MESSAGES, HistoryMessage
from evokai.sessions.turns import TurnInput
from evokai.shared_pages import policy as shared_pages
from evokai.tools.custom import MAX_RESULT_CHARS
from evokai.tools.labels import waiting_details
from evokai.tools.page_form import PageForm

router = APIRouter(prefix="/v1/session", tags=["session"])
Svc = Annotated[Services, Depends(services)]
Sess = Annotated[SessionPrincipal, Depends(session)]


@router.get("")
async def info(svc: Svc, s: Sess) -> dict[str, Any]:
    """The session: conversation, agent, the subject's memories and usage shares.

    Returns:
        Session info.
    """
    c = s.claims
    app = s.app or await svc.store.applications.get(c.application_id)
    # After a handoff the conversation goes on with another agent than the token's.
    conv = await svc.store.sessions.get(s.who, c.conversation_id)
    agent = conv.agent_name if conv is not None else c.agent
    return {
        "conversationId": c.conversation_id,
        "agent": agent,
        "expiresAt": c.expires_at,
        "usage": (await cap_state(svc.store, app, s.who, utcnow(), c.limits)).view()
        if app
        else None,
        "memories": await svc.store.memories.facts(s.who),
        "memory": (await svc.memory.state(app, s.who)).view() if app and not c.guest else None,
        "suggestions": await _suggestions(svc, c.application_id, agent, _language(app, conv)),
        "markup": await _markup(svc, app, agent, conv),
        "speech": speech_view(c.speech_tts, c.speech_stt),
        "attachments": await _attachments_offer(svc, app, agent, c),
        "developer": c.developer,
    }


async def _markup(svc: Services, app: Any, agent: str, conv: Any) -> dict[str, Any] | None:
    """The delimiters of the answers' inline markup, so a client can hide it in what it shows.

    Returns:
        ``{cue?: {open, close}, speech?: {open, close}}``, or None without markup.
    """
    if app is None:
        return None
    try:
        own = (await svc.agents.active(app.id, agent)).markup
    except AppError:
        own = None
    m = markup_of(defaults_of(app).get("markup"), own, conv)
    return m.view if m else None


async def _attachments_offer(
    svc: Services, app: Any, agent: str, claims: SessionClaims
) -> dict[str, Any] | None:
    """What the person may attach to a message (``evokai.attachments.offer``), or None.

    Returns:
        ``kinds``, ``mediaTypes``, ``maxFileBytes`` and ``maxFiles``.
    """
    if app is None:
        return None
    try:
        definition = await svc.agents.active(app.id, agent)
    except AppError:
        return None
    grants = shared_pages.limited(await grants_of(svc.store, app), claims)
    if not grants.attachments():
        return None
    restricted = grants.restrict(definition)
    return files_.offer(
        restricted.attachments, svc.engine.models_for(definition, app, claims.model, grants)
    )


async def takes_attachments(svc: Services, authorization: str | None) -> bool:
    """Whether a chat request may carry attachments, read before its body (``api.hardening``).

    Only then does ``POST /v1/session/chat`` get the larger body limit
    (``EVOKAI_ATTACHMENTS_REQUEST_MB``): the session token is valid, its application is granted
    ``attachments`` and the conversation's agent has them on. The route still authenticates the
    request in full (origin, rate) and the turn checks the files themselves.

    Returns:
        True when all three hold; False otherwise, never raising for a bad token.
    """
    token = bearer(authorization)
    if not token:
        return False
    try:
        s = await svc.auth.session(token)
        app = s.app or await svc.store.applications.get(s.claims.application_id)
        if app is None:
            return False
        grants = shared_pages.limited(await grants_of(svc.store, app), s.claims)
        if not grants.attachments():
            return False
        # After a handoff the conversation goes on with another agent than the token's.
        conv = await svc.store.sessions.get(s.who, s.claims.conversation_id)
        if conv is None:
            definition = await svc.agents.active(app.id, s.claims.agent)
        else:
            try:
                definition = await svc.agents.active(app.id, conv.agent_name)
            except NotFound:
                definition = await svc.agents.pinned(app.id, conv.agent_name, conv.agent_version)
    except AppError:
        return False
    config = grants.restrict(definition).attachments
    return config is not None and config.enabled


def _language(app: Any, conv: Any) -> str:
    """The session's language: its locale, else the application's (``it`` of ``it-IT``).

    Returns:
        A language code, or an empty string.
    """
    tag = ((conv.prompt_options if conv is not None else None) or {}).get("locale") or (
        defaults_of(app).get("locale")
    )
    return str(tag or "").split("-")[0].lower()


async def _suggestions(
    svc: Services, application_id: str, agent: str, language: str = ""
) -> list[str]:
    """The agent's starter questions in the session's language, or none when the agent is gone.

    Returns:
        The suggestions.
    """
    try:
        a = await svc.agents.active(application_id, agent)
    except AppError:
        return []
    return a.suggestions_by_locale.get(language) or a.suggestions


@router.get("/conversation")
async def conversation(svc: Svc, s: Sess) -> dict[str, Any]:
    """The session's conversation (empty until the first message).

    Returns:
        Messages, the open confirmation, the last event number and the running turn.
    """
    sess = await svc.store.sessions.get(s.who, s.claims.conversation_id)
    if not sess:
        return {
            "messages": [],
            "pending": None,
            "approvals": [],
            "lastSeq": 0,
            "runningTurnId": None,
        }
    thread = await svc.store.sessions.thread(sess.id)
    msgs = await svc.store.messages.recent(s.who, thread.id, 400)
    pending = await svc.store.pending.open(s.who, sess.id)
    # A turn that already sent done is over for readers: its messages are stored (it may still be
    # persisting its last events for a moment).
    running = await svc.turns.answering_id(sess.id)
    last_seq = sess.last_seq
    if running and await whole_turn(svc, sess.id, running):
        # Its events are there from the first one: the client builds the answer from them, so what
        # the turn already stored of it is left out, not shown twice.
        before = await svc.store.events.before_turn(sess.id, running)
        last_seq = last_seq if before is None else before
        msgs = [x for x in msgs if x.role == "user" or x.turn_id != running]
    # The last question can be rewritten while nothing after it changed data and no turn runs.
    editable = None if running else rewritable_index(msgs)
    # The last answer can be regenerated under the same rule, unless a client tool acted.
    again = None if running else regenerable_index(msgs)
    last_answer = max((i for i, x in enumerate(msgs) if x.role == "assistant"), default=None)
    return {
        "messages": [
            {
                "id": x.id,
                "turnId": x.turn_id,
                "role": x.role,
                "text": x.text,
                "events": x.events or [],
                "feedback": x.feedback,
                "interrupted": x.interrupted,
                **({"rewritable": i == editable} if x.role == "user" else {}),
                **({"attachments": _shown_files(x.content)} if x.role == "user" else {}),
                **(
                    {"regenerable": True}
                    if again is not None and i == last_answer and i > again
                    else {}
                ),
            }
            for i, x in enumerate(msgs)
            if x.text or x.events
        ],
        "pending": {
            "actionId": pending.id,
            "items": [c["label"] for c in pending.state["calls"]],
            "why": [c.get("why") or {"key": REASON_WRITES} for c in pending.state["calls"]],
            **waiting_details(pending.state["calls"]),
        }
        if pending
        else None,
        "approvals": await _approvals(svc, s, sess.id),
        "lastSeq": last_seq,
        "runningTurnId": running,
    }


async def _approvals(svc: Services, s: SessionPrincipal, session_id: str) -> list[dict[str, Any]]:
    rows = await svc.approvals.of_session(s.who, session_id)
    now = svc.approvals.now()
    return [approval_view(x, now, svc.approvals.card(x)) for x in rows]


@router.get("/approvals")
async def session_approvals(svc: Svc, s: Sess) -> dict[str, Any]:
    """The calls of this conversation that wait for a manager, and what was decided, oldest first.

    An approved one is run by the person with a turn that confirms it
    (``confirm: {actionId: <approvalId>, approve: true}``); ``approve: false`` gives a request up.

    Returns:
        ``items``: approvalId, status (``pending``, ``approved``, ``rejected``, ``expired``,
        ``withdrawn``, ``running``, ``done``, ``failed`` or ``unknown``), item, details, createdAt,
        expiresAt, decidedBy, decidedAt and comment.
    """
    return {"items": await _approvals(svc, s, s.claims.conversation_id)}


def _shown_files(content: Any) -> list[dict[str, Any]]:
    """The attachments of a question as the person sees them (never their text).

    Returns:
        id, name, mediaType, size of each.
    """
    return [
        {k: b["file"].get(k) for k in ("id", "name", "mediaType", "size")}
        for b in content or []
        if isinstance(b, dict) and isinstance(b.get("file"), dict)
    ]


@router.get(
    "/attachments/{attachment_id}",
    response_class=Response,
    responses={
        200: {"content": {"image/*": {}}, "description": "The image"},
        404: {"description": "Not Found"},
    },
)
async def attachment(attachment_id: str, svc: Svc, s: Sess) -> Response:
    """An image the person attached to this conversation, to show it in the history.

    Only images, only of the session's own conversation, as they are kept (without their
    metadata). Documents are never served back.

    Returns:
        The image.

    Raises:
        NotFound: Not an image of this conversation (another conversation's id included).
    """
    # An expired conversation is gone for readers before the purge deletes it.
    alive = await svc.store.sessions.get(s.who, s.claims.conversation_id)
    row = await svc.store.attachments.get(s.who, s.claims.conversation_id, attachment_id)
    if alive is None or row is None or not row.media_type.startswith("image/"):
        raise NotFound("Unknown attachment.", code="unknown_attachment")
    return Response(
        content=row.data,
        media_type=row.media_type,
        headers={
            "Cache-Control": "private, max-age=3600",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )


@router.post("/files/{file_id}/link")
async def file_link(file_id: str, svc: Svc, s: Sess) -> dict[str, Any]:
    """A fresh download link for a file the agent made in this conversation.

    The link in its ``file`` event lasts ``EVOKAI_FILE_LINK_TTL`` seconds.

    Returns:
        id, name, mediaType, size, path (under the API's base), url (absolute when the service
        knows its address), expiresAt (epoch seconds).

    Raises:
        NotFound: Not a file of this conversation (another conversation's id included).
    """
    from evokai.sandbox import files as made

    alive = await svc.store.sessions.get(s.who, s.claims.conversation_id)
    row = await svc.store.attachments.made_in(s.who, s.claims.conversation_id, file_id[:64])
    if alive is None or row is None:
        raise NotFound("Unknown file.", code="unknown_file")
    path, expires = made.sign(svc.keyring, row, svc.settings.file_link_ttl)
    return made.view(row, path, expires, svc.settings.public_url)


class EventList(BaseModel):
    """Events of a conversation, in order."""

    events: list[dict[str, Any]]


@router.get(
    "/events",
    response_model=EventList,
    responses={200: {"content": {"text/event-stream": {}, "application/json": {}}}},
)
async def events(
    svc: Svc, s: Sess, request: Request, after: Annotated[int, Query(ge=0)] = 0
) -> StreamingResponse | EventList:
    """Replay after a reconnect: every event with seq > after, in order.

    With ``Accept: text/event-stream`` the stream goes on with the events of the running turn as
    they come, and ends with it: the way back to an answer whose connection broke (``resumable``).

    Returns:
        Events.
    """
    streaming = "text/event-stream" in request.headers.get("accept", "")
    sess = await svc.store.sessions.get(s.who, s.claims.conversation_id)
    if not sess:
        return EventList(events=[])
    app = s.app or await svc.store.applications.get(s.claims.application_id)
    storage = sess.storage_mode or (app.storage_mode if app else "evokai")
    persist = storage == "evokai"
    if not streaming:
        return EventList(events=await events_after(svc, sess.id, after, persist=persist))

    async def stream() -> AsyncIterator[str]:
        async for e in follow(svc, sess.id, after, persist=persist):
            yield ": ping\n\n" if e is None else sse(e)

    return StreamingResponse(stream(), media_type=SSE, headers=SSE_HEADERS)


@router.post("/turns/{turn_id}/cancel")
async def cancel_turn(turn_id: str, svc: Svc, s: Sess) -> dict[str, bool]:
    """Barge-in or "stop": cancels that turn only. Idempotent.

    Returns:
        Whether a running turn was cancelled.
    """
    # A session token is bound to one conversation: it cancels that conversation's turns only.
    cancelled = await svc.turns.cancel_anywhere(turn_id, s.claims.subject, s.claims.conversation_id)
    return {"ok": True, "cancelled": cancelled}


@router.get(
    "/turns/{turn_id}/source-check",
    # Explicit description: the default is the status phrase, which changed in Python 3.13.
    responses={404: {"description": "Not Found"}},
)
async def source_check(turn_id: str, svc: Svc, s: Sess) -> dict[str, Any]:
    """Whether what was read supports a turn's answer, when ``done`` said ``sourceCheck: pending``.

    Waits a while for the outcome; ``pending`` means «ask again». Kept ten minutes.

    Returns:
        status (``pending``, ``checked``, ``not_checked``), and the ``sentences`` no source
        supports: ``text`` as in the answer, ``why`` (none, contradicted, number, date,
        negation), ``source`` (the citation that says otherwise).

    Raises:
        NotFound: Not a turn of this conversation, or its agent shows no outcome.
    """
    out = await svc.engine.source_checks.outcome(turn_id, s.claims.conversation_id)
    if out is None:
        raise NotFound()
    return out


class ToolResultBody(BaseModel):
    """The client's answer to a ``client_tool`` call that waits."""

    callId: str = Field(min_length=1, max_length=200)
    result: Any = None
    """Any JSON value (at most 32 KB as JSON). It is data the browser controls: scanned like a
    tool's output and marked as data for the model, never an instruction."""
    error: str | None = Field(default=None, max_length=2_000)
    """Instead of a result: why the client could not do it (the model reads it)."""


@router.post(
    "/tool-results",
    # Explicit description: the default is the status phrase, which changed in Python 3.13.
    responses={404: {}, 413: {"description": "Content Too Large"}},
)
async def tool_result(body: ToolResultBody, svc: Svc, s: Sess) -> dict[str, bool]:
    """Answer a custom client tool call the running turn waits for (once).

    Returns:
        ok.

    Raises:
        NotFound: No call of this session waits under that id (answered, or timed out)
            (``unknown_call``).
        AppError: The result is larger than 32 KB (413 ``too_large``).
    """
    if body.error is None and len(json.dumps(body.result, default=str)) > MAX_RESULT_CHARS:
        raise AppError("The result is larger than 32 KB.", code="too_large", status=413)
    answered = await svc.engine.client_result(
        s.claims.conversation_id, body.callId, body.result, body.error
    )
    if not answered:
        raise NotFound("No client call waits under this id.", code="unknown_call")
    return {"ok": True}


class Feedback(BaseModel):
    """Thumbs on a message."""

    value: int | None = None


@router.post("/messages/{message_id}/feedback")
async def feedback(message_id: str, body: Feedback, svc: Svc, s: Sess) -> dict[str, bool]:
    """Thumbs up (1), down (-1) or none.

    Returns:
        ok.

    Raises:
        NotFound: Not a message of this subject.
    """
    value = body.value if body.value in {1, -1} else None
    if not await svc.store.messages.set_feedback(s.who, message_id, value):
        raise NotFound()
    await svc.store.traces.feedback(s.who, message_id, value)
    app = await svc.store.applications.get(s.who.application_id)
    if app is not None and collects_questions(app):
        await svc.engine.questions.feedback(app, s.who, message_id, value == -1)
    return {"ok": True}


class Confirm(BaseModel):
    """The user's decision on a confirmation."""

    actionId: str
    approve: bool


class Rewrite(BaseModel):
    """Rewrite the last question: ``text`` replaces it and everything after it."""

    messageId: str | None = None
    """The message being edited (Evokai storage): refused when it is no longer the last question.
    Left out: the last question. External storage has no ids: the last question of ``history``."""


class ChatAttachment(BaseModel):
    """A file attached to a message: the attachment of a server run, with its bytes."""

    name: str = Field(min_length=1, max_length=200)
    mediaType: str | None = Field(default=None, max_length=100)
    """What the browser says it is: never trusted, the kind is read from the bytes."""
    data: str = Field(min_length=1)
    """The bytes, base64 (a ``data:`` URL is accepted too)."""

    def decoded(self) -> files_.Upload:
        """The upload.

        Returns:
            Its name and bytes.

        Raises:
            BadRequest: Not base64 (``attachment_invalid``).
        """
        raw = self.data.split(",", 1)[1] if self.data.startswith("data:") else self.data
        try:
            return files_.Upload(self.name, base64.b64decode(raw, validate=True))
        except (binascii.Error, ValueError) as e:
            raise BadRequest("An attachment is not base64.", code="attachment_invalid") from e


class ChatBody(BaseModel):
    """A user input."""

    text: str | None = Field(default=None, max_length=8_000)
    confirm: Confirm | None = None
    rewrite: Rewrite | None = None
    """With ``text``: replace the last question (409 ``rewrite_after_write`` when its turn changed
    data, ``rewrite_not_last``, ``rewrite_nothing``, ``rewrite_running``)."""
    page: PageContext | None = None
    form: PageForm | None = None
    """The form open on the page, which the agent may fill in (its ``client_tools.forms``)."""
    mode: Literal["text", "voice"] = "text"
    pressed: bool = False
    """The person pressed or filled in something that sends this text (a component of the answer, a
    suggestion): the agent, not the person, chose its words. It never answers a confirmation, in
    ``mode: voice`` either, where a spoken «yes» does."""
    history: list[HistoryMessage] | None = Field(default=None, max_length=MAX_HISTORY_MESSAGES)
    """External storage only: the conversation so far (oldest first)."""
    endOfSpeechAt: float | None = None
    resumable: bool = False
    """The client can come back for this answer: if the connection breaks the turn goes on, and
    ``GET /v1/session/events`` with ``Accept: text/event-stream`` follows it. It stops when nobody
    reads it for ``EVOKAI_RESUMABLE_SECONDS``, or with ``POST /v1/session/turns/{id}/cancel``.
    Without it, closing the stream cancels the turn. No effect with external storage."""
    attachments: list[ChatAttachment] = Field(default_factory=list, max_length=10)
    """Files for the model (``docs/attachments.md``): the ``attachments`` grant and the agent's
    ``attachments`` say which and how many; the text is still required."""

    @model_validator(mode="after")
    def _said(self) -> ChatBody:
        if self.pressed and self.confirm is not None:
            raise ValueError("a decision is made on the confirmation, never by a pressed message")
        return self


class ChatResult(BaseModel):
    """A whole turn, for clients that ask for JSON instead of a stream."""

    conversationId: str
    turnId: str
    reason: str
    """end_turn, confirm, ask, limit, max_steps, max_tokens, cancelled, empty, expired, model,
    internal."""
    text: str
    """The assistant's text of this turn."""
    events: list[dict[str, Any]]
    """Every event of the turn, in order (same payloads as the stream)."""
    messages: list[HistoryMessage] | None = None
    """External storage: the new messages, to append to the application's copy."""
    replacedFrom: int | None = None
    """External storage, a rewrite: drop the sent history from this index before appending
    ``messages``."""
    rewritable: bool | None = None
    """Whether the conversation's last question can still be rewritten."""
    regenerable: bool | None = None
    """Whether the conversation's last answer can still be regenerated."""
    followUps: bool | None = None
    """Suggestions for this answer can be asked for (``POST /v1/session/follow-ups``)."""


def sse(event: dict[str, Any]) -> str:
    """Format an event for server-sent events.

    Returns:
        The SSE frame.
    """
    return f"event: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"


@router.post(
    "/chat",
    response_model=ChatResult,
    responses={200: {"content": {"text/event-stream": {}, "application/json": {}}}},
)
async def chat(
    body: ChatBody, svc: Svc, s: Sess, request: Request
) -> StreamingResponse | ChatResult:
    """Run a turn.

    Streams its events (text/event-stream, the default; closing the stream cancels the turn
    unless it is ``resumable``), or,
    with ``Accept: application/json``, waits for the end and returns the whole turn.

    Returns:
        The event stream, or the turn as JSON.
    """
    inp = TurnInput(
        principal=s,
        text=body.text,
        confirm=body.confirm.model_dump() if body.confirm else None,
        page=body.page,
        form=body.form,
        mode=body.mode,
        pressed=body.pressed,
        history=body.history,
        end_of_speech_at=body.endOfSpeechAt,
        rewrite=body.rewrite.model_dump() if body.rewrite else None,
        files=[a.decoded() for a in body.attachments],
        resumable=body.resumable,
    )
    return await _run_turn(svc, inp, request)


SSE = "text/event-stream; charset=utf-8"
SSE_HEADERS = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
AFTER_DONE_SECONDS = 10.0
"""How long a turn's stream stays open after ``done`` while the turn stores what is left."""


async def _run_turn(
    svc: Services, inp: TurnInput, request: Request
) -> StreamingResponse | ChatResult:
    """Open and run a turn: its event stream, or the whole turn as JSON.

    Returns:
        The response.
    """
    accept = request.headers.get("accept", "")
    as_json = "application/json" in accept and "text/event-stream" not in accept
    if as_json:
        # The client sees the events only at the end: it cannot answer a client tool that waits.
        inp.client_wait = False
    run = await svc.engine.open(inp)
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

    def on_event(e: dict[str, Any]) -> None:
        if e.get("turnId") == run.turn_id:
            queue.put_nowait(e)

    stop_listening = run.channel.listen(on_event)
    run.handle.readers += 1
    task = asyncio.create_task(svc.engine.execute(run, inp))

    if as_json:
        try:
            await task
        finally:
            stop_listening()
            svc.hub.drop_if_idle(run.session.id)
        events: list[dict[str, Any]] = []
        while not queue.empty():
            events.append(queue.get_nowait())
        done = next((e for e in reversed(events) if e["type"] == "done"), {})
        return ChatResult(
            conversationId=run.session.id,
            turnId=run.turn_id,
            reason=str(done.get("reason", "")),
            text="".join(e.get("delta", "") for e in events if e["type"] == "text"),
            events=events,
            messages=done.get("messages"),
            replacedFrom=done.get("replacedFrom"),
            rewritable=done.get("rewritable"),
            regenerable=done.get("regenerable"),
            followUps=done.get("followUps"),
        )

    async def stream() -> AsyncIterator[str]:
        sent = False
        try:
            while True:
                try:
                    e = await asyncio.wait_for(queue.get(), timeout=10)
                except TimeoutError:
                    yield ": ping\n\n"
                    continue
                yield sse(e)
                sent = True
                if e["type"] == "done":
                    # ``done`` is on its way: the turn stores what is left (its trace, security
                    # events, usage, last events and row) and the response ends once it has, so
                    # whoever reads them after the response finds them.
                    with contextlib.suppress(Exception):
                        await asyncio.wait_for(asyncio.shield(task), timeout=AFTER_DONE_SECONDS)
                    return
        finally:
            stop_listening()
            run.handle.readers -= 1
            if not task.done():
                # The client went away: this turn stops, now or (it can come back for the answer)
                # once nobody has read it for a while. One that got no event does not know its turn.
                if inp.resumable and sent:
                    svc.turns.keep(run.handle, svc.settings.resumable_seconds)
                else:
                    run.handle.cancel("disconnected")
                svc.turns.hold(task, lambda: svc.hub.drop_if_idle(run.session.id))
            svc.hub.drop_if_idle(run.session.id)

    return StreamingResponse(
        stream(),
        media_type=SSE,
        headers={**SSE_HEADERS, "X-Turn-Id": run.turn_id},
    )


class RegenerateBody(BaseModel):
    """Regenerate the last answer (the question is the conversation's own)."""

    page: PageContext | None = None
    form: PageForm | None = None
    """The form open on the page, which the agent may fill in (its ``client_tools.forms``)."""
    mode: Literal["text", "voice"] = "text"
    history: list[HistoryMessage] | None = Field(default=None, max_length=MAX_HISTORY_MESSAGES)
    """External storage only: the conversation so far (oldest first), with the last question and
    the answer to replace."""
    endOfSpeechAt: float | None = None
    resumable: bool = False
    """As in ``POST /v1/session/chat``."""


@router.post(
    "/regenerate",
    response_model=ChatResult,
    responses={200: {"content": {"text/event-stream": {}, "application/json": {}}}, 409: {}},
)
async def regenerate(
    body: RegenerateBody, svc: Svc, s: Sess, request: Request
) -> StreamingResponse | ChatResult:
    """Regenerate the last answer: the last question runs again and replaces the last turn.

    Like a rewrite with the same question (a ``rewritten`` event, then the new answer), with the
    same caps, guard and traces; the replaced answer stays in its turn's trace. Refused with 409
    ``not_regenerable`` when there is nothing to regenerate, the last turn changed data or ran a
    custom client tool, or a turn is running.

    Returns:
        The event stream, or the turn as JSON (``Accept: application/json``).
    """
    inp = TurnInput(
        principal=s,
        page=body.page,
        form=body.form,
        mode=body.mode,
        history=body.history,
        end_of_speech_at=body.endOfSpeechAt,
        regenerate=True,
        resumable=body.resumable,
    )
    return await _run_turn(svc, inp, request)


class FollowUpsBody(BaseModel):
    """Which answer the suggestions are for."""

    turnId: str = Field(min_length=1, max_length=64)
    history: list[HistoryMessage] | None = Field(default=None, max_length=MAX_HISTORY_MESSAGES)
    """External storage only: the conversation with its last answer (oldest first); without it
    there are no suggestions."""


@router.post("/follow-ups")
async def follow_up_questions(body: FollowUpsBody, svc: Svc, s: Sess) -> dict[str, list[str]]:
    """Up to three short questions to go on with, after an answer whose ``done`` has ``followUps``.

    Made once per answer with one small model call, within the caps, and kept with it. An empty
    list when there is nothing to suggest: the agent has them off, the conversation went on, a cap
    is reached, or the model proposed nothing the agent can do.

    Returns:
        ``items``.
    """
    app = await _memory_app(svc, s)
    history = [(x.role, x.text) for x in body.history or []]
    return {"items": await follow_ups.suggest(svc, app, s, body.turnId, history)}


class ExitBody(BaseModel):
    """The code that closes a kiosk session."""

    code: str = Field(min_length=1, max_length=64)


MAX_EXIT_ATTEMPTS = 5
BUG_REPORTS_PER_HOUR = 20


@router.post("/exit", status_code=204, responses={403: {}, 404: {}, 409: {}, 429: {}})
async def exit_session(body: ExitBody, svc: Svc, s: Sess) -> None:
    """Close a kiosk session with its exit code.

    Raises:
        NotFound: The session has no exit code.
        Conflict: Already closed.
        Forbidden: Wrong code.
        AppError: Too many attempts (429).
    """
    sess = await svc.store.sessions.get(s.who, s.claims.conversation_id)
    if not sess or not sess.exit_code_hash:
        raise NotFound("This session has no exit code.", code="no_exit_code")
    if sess.status == "closed":
        raise Conflict("This session is already closed.", code="closed")
    if not await svc.store.sessions.take_exit_attempt(sess.id, MAX_EXIT_ATTEMPTS):
        raise AppError("Too many attempts.", code="too_many_attempts", status=429)
    if not await asyncio.to_thread(code_matches, body.code, sess.exit_code_hash):
        raise Forbidden("Codice errato.", code="wrong_code")
    await svc.store.sessions.close_by_code(sess.id)
    await svc.turns.stop([sess.id], "closed")


class BugReportBody(BaseModel):
    """A problem the user reports, with the context the client chooses to send."""

    description: str = Field(min_length=3, max_length=4_000)
    context: dict[str, Any] = Field(default_factory=dict)


@router.post("/bug-reports", status_code=201)
async def report_bug(body: BugReportBody, svc: Svc, s: Sess) -> dict[str, str]:
    """Report a problem with this session.

    Returns:
        The report id.

    Raises:
        AppError: Too many reports from this user in the last hour (429).
    """
    if not await svc.auth.count(
        f"bug:{s.claims.application_id}:{s.claims.subject}", BUG_REPORTS_PER_HOUR, 3600
    ):
        raise AppError("Too many reports. Try again later.", code="rate_limited", status=429)
    context = (
        body.context
        if len(json.dumps(body.context, default=str)) <= 20_000
        else {"truncated": True}
    )
    report_id = await svc.store.bug_reports.add(
        s.who, s.claims.conversation_id, body.description, context
    )
    return {"id": report_id}


# ── memory: what the agents remember about the person, and their consent ─────────────────────────


async def _memory_app(svc: Services, s: SessionPrincipal) -> Any:
    app = s.app or await svc.store.applications.get(s.claims.application_id)
    if app is None:
        raise NotFound()
    return app


@router.get("/memories")
async def list_memories(svc: Svc, s: Sess) -> dict[str, Any]:
    """What the agents remember about the person, and whether memory is on for them.

    Returns:
        ``memory`` (mode, consent, active, ask) and ``items`` (id, text, kind, agent, source,
        dates, uses), oldest first.
    """
    app = await _memory_app(svc, s)
    state = await svc.memory.state(app, s.who)
    return {
        "memory": state.view(),
        "items": [view(x) for x in await svc.store.memories.items(s.who)],
    }


class MemoryConsentBody(BaseModel):
    """The person's answer to «may the assistant remember things about you?»."""

    granted: bool


@router.post("/memory-consent")
async def memory_consent(body: MemoryConsentBody, svc: Svc, s: Sess) -> dict[str, Any]:
    """Record the person's answer. A no, or withdrawing a yes, deletes what was remembered.

    Returns:
        ``memory`` (the new state) and ``deleted`` (memories deleted).

    Raises:
        Conflict: Memory is off for this application.
    """
    app = await _memory_app(svc, s)
    if (await svc.memory.state(app, s.who)).mode == "off":
        raise Conflict("Memory is off for this application.", code="memory_off")
    deleted = await svc.memory.set_consent(app, s.who, body.granted, "person")
    return {"memory": (await svc.memory.state(app, s.who)).view(), "deleted": deleted}


class MemoryEdit(BaseModel):
    """A memory rewritten by the person."""

    text: str = Field(min_length=1, max_length=600)


@router.patch("/memories/{memory_id}")
async def edit_memory(memory_id: str, body: MemoryEdit, svc: Svc, s: Sess) -> dict[str, Any]:
    """Rewrite one memory. The guard's ``memory.write`` applies as to the agent's own writes.

    Returns:
        The memory.

    Raises:
        Forbidden: Memory is not on for the person.
        AppError: The guard refused the text (400 ``memory_refused``).
    """
    app = await _memory_app(svc, s)
    if not (await svc.memory.state(app, s.who)).active:
        raise Forbidden("Memory is not on for this person.", code="memory_inactive")
    agent = await svc.agents.active(app.id, s.claims.agent)
    guard = svc.guard.turn(
        app,
        agent,
        subject=s.claims.subject,
        session_id=s.claims.conversation_id,
        turn_id=None,
        channel="browser",
    )
    allowed = guard.memory(body.text)
    await guard.flush()
    if not allowed:
        raise AppError(
            "A memory may not hold instructions, secrets or personal data.",
            code="memory_refused",
            status=400,
        )
    return view(await svc.memory.edit(app, s.who, memory_id, body.text))


@router.delete("/memories/{memory_id}")
async def delete_memory(memory_id: str, svc: Svc, s: Sess) -> dict[str, int]:
    """Delete one memory.

    Returns:
        deleted.

    Raises:
        NotFound: Not one of the person's memories.
    """
    deleted = await svc.store.memories.forget(s.who, memory_id)
    if not deleted:
        raise NotFound("Unknown memory.", code="unknown_memory")
    return {"deleted": deleted}


@router.delete("/memories")
async def delete_memories(svc: Svc, s: Sess) -> dict[str, int]:
    """Delete everything the agents remember about the person (consent stays as it is).

    Returns:
        deleted.
    """
    return {"deleted": await svc.store.memories.forget(s.who)}
