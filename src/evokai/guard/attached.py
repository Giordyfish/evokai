"""A conversation's pictures on their way to the model: read, covered or held back.

The switch is ``security.pii.model.pictures`` of the application or the agent; what is covered is
what ``pii.model`` and ``input.secrets`` enforce (on ``monitor`` they only count), and a picture
that could not be read follows ``input.unread`` (:mod:`evokai.guard.pictures`).
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from evokai.guard import pictures
from evokai.guard.scans import has_unread_pages

if TYPE_CHECKING:
    from evokai.attachments import Prepared
    from evokai.guard.engine import TurnGuard

WITHHELD = "not sent to you: its text could not be checked"
"""What the model reads in place of a picture that was held back."""
PDF = "pdf_without_text"


def asked(policy: Any) -> bool:
    """Whether a policy asks for pictures to be read.

    Returns:
        The switch.
    """
    s = policy.settings.pii
    return bool(s and s.model and s.model.pictures)


def on(policy: Any) -> bool:
    """Whether a policy has pictures read: the switch, and a control that looks for something.

    Returns:
        True when it does.
    """
    if not asked(policy):
        return False
    words = policy.words is not None and bool(policy.words.hide)
    return policy.on("pii.model") or policy.on("input.secrets") or words


def scope_of(policy: Any, *more: Any) -> str:
    """Everything the findings in a picture depend on, for what is remembered of it.

    Returns:
        A text, different for policies that look for different things.
    """
    modes = [policy.mode("pii.model"), policy.mode("input.secrets")]
    return json.dumps([policy.settings.pii.model_dump(mode="json"), modes, *map(repr, more)])


async def _find(guard: TurnGuard, text: str) -> pictures.Found:
    """What an application's policy covers and counts in the text of a picture.

    Returns:
        The findings.
    """
    out = pictures.Found()
    policy = guard.policy
    if policy.on("pii.model"):
        await guard.learn([(text, None, ())])
        extras = guard.extras
        if extras is not None:
            out.whole = extras.level != "strong" or text in extras.done
            out.withheld = policy.enforced("pii.model") and text in extras.unchecked
        types = guard.looks_for()
        out.add(
            [(s.start, s.end, s.type) for s in guard.finds(text)] + pictures.loose(text, types),
            cover=policy.enforced("pii.model"),
        )
    if policy.on("input.secrets"):
        out.add(
            pictures.secret_marks(text, guard.guard.known_secrets),
            cover=policy.enforced("input.secrets"),
        )
    return out


async def shown(guard: TurnGuard, file_id: str, data: bytes, media_type: str) -> pictures.Shown:
    """A picture of the conversation as the model may receive it, with its events recorded.

    Each picture is looked at once in a turn, however many model calls the turn makes.

    Returns:
        It (``held`` when it must not go).
    """
    seen = guard.pictures.get(file_id)
    if seen is not None:
        return seen
    policy = guard.policy
    reader = guard.guard.pictures
    out = await reader.show(
        data,
        media_type,
        lambda text: _find(guard, text),
        scope=scope_of(
            policy, guard.application_id, guard.declared, guard.guard.detector.status().available
        ),
        who=f"{guard.application_id}:{guard.subject or ''}",
    )
    guard.pictures[file_id] = out
    if out.unread:
        _unread(guard, out)
        return out
    secrets = {k: n for k, n in out.kinds.items() if k.startswith(pictures.SECRET)}
    guard.count_pii({k: n for k, n in out.kinds.items() if k not in secrets})
    if secrets:
        rules = sorted(k.removeprefix(pictures.SECRET) for k in secrets)
        guard.record(
            "input.secrets",
            rules[0],
            "removed" if policy.enforced("input.secrets") else "logged",
            details={"count": sum(secrets.values()), "rules": rules, "picture": True},
            direction="input",
        )
    return out


def _unread(guard: TurnGuard, out: pictures.Shown) -> None:
    """What could not be read: ``input.unread`` says whether it goes."""
    policy = guard.policy
    # A text the policy withholds when it is not checked is withheld in a picture too, and so is a
    # picture whose personal data was found and could not be covered.
    out.held = policy.enforced("input.unread") or out.unread in pictures.HELD
    if policy.on("input.unread") or out.held:
        guard.record(
            "input.unread",
            "unread_picture",
            "blocked" if out.held else "logged",
            details={"reason": out.unread},
            direction="input",
        )


def _a_scan(guard: TurnGuard, file_id: str, media_type: str) -> bool:
    """A PDF with pages nobody could read: ``input.unread`` says whether it goes.

    Returns:
        True when it is held back. Its event is recorded once in a turn.
    """
    scan = pictures.Shown(b"", media_type, unread=PDF)
    if file_id in guard.scans:
        return guard.scans[file_id]
    _unread(guard, scan)
    guard.scans[file_id] = scan.held
    return scan.held


async def stops(guard: TurnGuard, files: list[Prepared]) -> bool:
    """Whether one of a message's new files keeps it from being sent.

    A PDF without a text of its own (a scan) is pictures too, and is not read: it is treated as a
    picture that could not be.

    Returns:
        True when it does.
    """
    if not on(guard.policy):
        return False
    held = False
    for p in files:
        if p.image:
            held = (await shown(guard, p.id, p.data, p.media_type)).held or held
        elif p.kind == "pdf" and (p.text is None or await has_unread_pages(p.data)):
            held = _a_scan(guard, p.id, p.media_type) or held
    return held


async def for_model(
    guard: TurnGuard, wanted: list[dict[str, Any]], data: dict[str, bytes]
) -> tuple[list[dict[str, Any]], dict[str, bytes], dict[str, Any]]:
    """The files of a history the model reads as they are, with their pictures looked at.

    Args:
        guard: The turn's.
        wanted: Their metadata.
        data: Their bytes, by id.

    Returns:
        The metadata and the bytes of those that go, and a note for each one held back, by id.
    """
    if not on(guard.policy):
        return wanted, data, {}
    going: list[dict[str, Any]] = []
    new = dict(data)
    held: dict[str, Any] = {}
    for f in wanted:
        file_id, kind = str(f["id"]), str(f["mediaType"])
        if file_id in data and kind.startswith("image/"):
            out = await shown(guard, file_id, data[file_id], kind)
            if out.held:
                held[file_id] = WITHHELD
                continue
            new[file_id] = out.data
            f = {**f, "mediaType": out.media_type}
        elif (
            file_id in data and kind == "application/pdf" and await has_unread_pages(data[file_id])
        ):
            if _a_scan(guard, file_id, kind):
                held[file_id] = WITHHELD
                continue
        going.append(f)
    return going, new, held
