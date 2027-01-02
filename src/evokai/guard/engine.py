"""The guard of turns and runs: every control in one place, with its security events.

``Guard`` lives for the process (rate windows, concurrency counts, the optional classifier);
``TurnGuard`` lives for one turn or one server run and is what the turn engine calls at each step:

```
admit, check_input, for_model (spotlight, tokens), output filter, check_call, tool_result
```
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import hashlib
import hmac
import logging
import re
import time
import unicodedata
from collections.abc import Callable, Generator, Iterable, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from evokai.core import linear, webhost
from evokai.core.errors import AppError
from evokai.core.shared import MemoryState, SharedState
from evokai.core.util import clip, new_id, utcnow
from evokai.db import models as m
from evokai.guard import content, identifiers, injection, lanes, output, pii, secrets
from evokai.guard import tools as tp
from evokai.guard.ask import AskMatch, AskRules
from evokai.guard.classifiers import STRONG, Classifiers, Result, Source, error_class
from evokai.guard.config import Effective, resolve
from evokai.guard.detector import PiiDetector
from evokai.guard.excerpts import excerpt
from evokai.guard.extras import UNCHECKED, Extras, default_types, free_text
from evokai.guard.logfilter import log_masking
from evokai.guard.pictures import PictureReader, Shown
from evokai.guard.text import normalize, strip_invisible
from evokai.guard.totals import CallTotals
from evokai.guard.words import Words
from evokai.guard.written import View
from evokai.knowledge.tool import TOOL_NAME as KNOWLEDGE_TOOL
from evokai.knowledge.tool import mark_sources
from evokai.observability import telemetry

if TYPE_CHECKING:
    from evokai.agents.modules import RenderedModule

CLIENT_TOOL_PREFIX = "client_"
"""The model-facing prefix of custom client tools (``evokai.tools.custom.PREFIX``)."""

log = logging.getLogger("evokai.security")

RULES_CONTROL = "tools.rules"
"""What the events of a call that a rule refused are recorded under (``evokai.guard.ask``)."""
ALWAYS_ON = frozenset({RULES_CONTROL})
"""Controls that have no mode: they hold whenever a rule is written."""
SEVERITY = {
    "tools.rules": "medium",
    "input.injection": "high",
    "input.encoding": "medium",
    "input.size": "low",
    "input.secrets": "high",
    "input.unread": "low",
    "untrusted.injection": "high",
    "pii.model": "medium",
    "pii.history": "medium",
    "pii.logs": "low",
    "pii.browser": "medium",
    "output.secrets": "high",
    "output.system_prompt": "high",
    "output.links": "medium",
    "scope": "low",
    "memory.write": "medium",
    "tools.policy": "medium",
    "tools.args": "low",
    "tools.changes": "medium",
    "tools.rate": "medium",
    "tools.egress": "high",
    "tools.loop": "low",
    "turn.budget": "low",
    "abuse.rate": "medium",
    "abuse.concurrency": "medium",
    "abuse.length": "low",
}
SNIPPET_CHARS = 200
RUNNING_TTL = 900
"""Seconds a subject's count of running turns lives after its last new turn."""


def safe_snippet(text: str, known: tuple[str, ...] = ()) -> str:
    """A short excerpt fit for an event: identifiers masked, secrets removed, clipped.

    Returns:
        The excerpt.
    """
    s = secrets.redact(pii.mask(excerpt(text, 0, SNIPPET_CHARS * 3, 0)), known=known)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:SNIPPET_CHARS] + ("…" if len(s) > SNIPPET_CHARS else "")


class GuardRefused(AppError):
    """A request refused by an abuse limit (429)."""

    status = 429

    def __init__(self, code: str, message: str) -> None:
        """Create the refusal.

        Args:
            code: Stable code (``rate_limited``, ``too_busy``, ``conversation_too_long``).
            message: Text for the client.
        """
        super().__init__(message, code=code, status=429)


@dataclass
class InputDecision:
    """What becomes of a user's input."""

    text: str
    blocked: str | None = None
    """The control that refused it (the turn ends with a ``guard`` error), or None."""
    refusal: str | None = None
    """The agent's own refusal text (scope), shown instead of an error."""


def _protection(app: Any) -> dict[str, Any] | None:
    from evokai.protection import protection

    return protection(app)


def _checked_digest(text: str) -> str:
    """The digest a checked text is remembered by.

    Returns:
        The SHA-256 of the whole text, NFC-normalised and trimmed.
    """
    return hashlib.sha256(unicodedata.normalize("NFC", text).strip().encode()).hexdigest()


YIELD_CHARS = 4_000
"""A text longer than this gives the event loop back after it is read."""
Protect = Callable[..., str]
"""``protect(text, found, tool=None, key=())``: a text as the model may receive it, what was
found counted by type; ``tool`` is where it came from, ``key`` the names it is the value of in a
call's arguments, the nearest first."""
TextOf = tuple[str, str | None, Sequence[str]]
"""(text, tool, the names it is the value of)."""
PLACEHOLDER_NOTE = (
    "Personal data is replaced with placeholders such as [NAME_3f9a1c]. The same placeholder is "
    "the same value. Copy placeholders exactly as they are, in answers and in tool arguments: "
    "the real values are put back afterwards, so the person reads them. Never say that data is "
    "hidden or missing because of a placeholder, and never guess what is behind one."
)


@dataclass
class TurnGuard:
    """The guard of one turn or run."""

    guard: Guard
    policy: Effective
    application_id: str
    agent: str
    subject: str | None
    session_id: str | None
    turn_id: str | None
    channel: str
    boundary: str
    origins: list[str] = field(default_factory=list)
    reader: bool | None = None
    """Whether a person reads the answer as it is (``pii.browser`` and ``output.links`` apply):
    None says so for the ``browser`` channel only; a server run answering an e-mail sets it, since
    the reply goes to a person too."""
    vault: pii.Vault | None = None
    extras: Extras | None = None
    scans: dict[str, bool] = field(default_factory=dict)
    """The PDFs with unread pages seen in this turn, and whether each was held back."""
    counted: bool = False
    """Whether this turn has its place among the person's running ones."""
    """The ``light`` and ``strong`` levels of ``pii.model`` (None at ``basic``)."""
    declared: tuple[pii.Identifier, ...] = ()
    """The application's own identifiers (``application.identifiers``)."""
    instructions: str = ""
    tags: list[str] = field(default_factory=list)
    """The session's tags (for the usage records of a billed classifier)."""
    ask: AskRules = field(default_factory=AskRules)
    """The ask rules of this turn or run: the deployment's, the application's and the agent's, for
    the subject's tags (``evokai.guard.ask``). They apply whatever the controls' modes: they only
    add confirmations."""
    events: list[dict[str, Any]] = field(default_factory=list)
    trace: Any = None
    """The turn's trace (``evokai.observability.tracing.Trace``): every event is also a span."""
    calls: tp.TurnCalls = field(default_factory=tp.TurnCalls)
    prompt_texts: list[str] = field(default_factory=list)
    """Text the system prompt carries beside the instructions (``add_prompt_text``)."""
    _held: set[str] = field(default_factory=set)
    """The calls whose amounts are held for a limit on a total (``judge``)."""
    _shingles: tuple[tuple[str, int], set[str]] | None = None
    _said: output.Said = field(default_factory=output.Said)
    """What the turn's steps said so far, for the leak check (``output.Said``)."""
    _leak_noted: bool = False
    _pii: dict[str, dict[str, int]] = field(default_factory=dict)
    _pii_unread_noted: bool = False
    _classifier_left: int | None = None
    unsure: int = 0
    """Texts the classifier could not read, or not whole."""
    _classifier_noted: set[tuple[str, str]] = field(default_factory=set)
    app: Any = None
    """The application, for its rules on models."""
    protection: dict[str, Any] | None = None
    """The application's data protection profile and residency (``evokai.protection``): a
    processor it excludes (a classifier, the code sandbox) is never sent data."""
    checked: set[str] = field(default_factory=set)
    """The digests of every input this guard checked, as it was given and as it went on, and of
    the prompts built from them (``mark_checked``): an input guardrail capability does not check
    exactly the same text twice. Only a whole text matches (``was_checked``), never a part of one:
    a prompt that merely contains a checked message is checked on its own."""
    neutralise: Callable[[str], str] | None = None
    """The application's inline markup made inert (``Markup.neutralise``): applied to what the
    person controls besides their typed text (attachment names and text, client tool results)
    on its way to the model, so nobody can write cues for the agent through them."""
    pictures: dict[str, Shown] = field(default_factory=dict)
    """The conversation's pictures this turn looked at, by id (:mod:`evokai.guard.attached`)."""
    offline: bool = False
    """A policy test (``evokai.policies``): no classifier is asked, events are neither logged
    nor traced (and never stored: nothing flushes them)."""

    # events

    def record(
        self,
        control: str,
        rule: str,
        action: str,
        *,
        snippet: str = "",
        details: dict[str, Any] | None = None,
        tool: str | None = None,
        direction: str | None = None,
        severity: str | None = None,
    ) -> None:
        """Record a security event (stored at the end of the turn, logged now)."""
        mode = "enforce" if control in ALWAYS_ON else self.policy.mode(control)
        row = {
            "id": new_id(),
            "application_id": self.application_id,
            "created_at": utcnow(),
            "control": control,
            "rule": rule[:60],
            "action": action,
            "mode": mode,
            "severity": severity or SEVERITY.get(control, "medium"),
            "direction": direction,
            "agent_name": self.agent[:80],
            "subject": self.subject,
            "session_id": self.session_id,
            "turn_id": self.turn_id,
            "tool": tool[:120] if tool else None,
            "snippet": safe_snippet(snippet, self.guard.known_secrets) if snippet else "",
            "details": details or {},
        }
        self.events.append(row)
        if self.offline:
            return
        if self.trace is not None:
            self.trace.event(
                "guard",
                f"guard {control}",
                control=control,
                rule=row["rule"],
                action=action,
                mode=mode,
                severity=row["severity"],
                direction=direction,
                tool=row["tool"],
            )
        log.log(
            logging.WARNING if action != "logged" else logging.INFO,
            "security_event",
            extra={
                "control": control,
                "rule": rule,
                "action": action,
                "mode": mode,
                "severity": row["severity"],
                "applicationId": self.application_id,
                "agent": self.agent,
                "turnId": self.turn_id,
                "tool": tool,
            },
        )

    def settle(self) -> None:
        """Record the personal data the turn met as events and trace spans.

        Called before the turn's trace is closed; ``flush`` then stores the events.
        """
        self._pii_events()

    async def flush(self) -> None:
        """Store the turn's events (failures are logged, never raised)."""
        self._pii_events()
        if not self.events:
            return
        rows, self.events = self.events, []
        await self.guard.store_events(rows)

    # input

    async def check_input(self, text: str) -> InputDecision:
        """Size, hidden text, injection and scope of a person's message.

        Returns:
            The (possibly cleaned) text and whether the turn may go on.
        """
        decision = await self._check_input(text)
        self.mark_checked(text, decision.text)
        return decision

    def mark_checked(self, *texts: str) -> None:
        """Record texts as checked: the same whole text is not checked again by the guardrail."""
        self.checked.update(_checked_digest(t) for t in texts if t)

    def was_checked(self, text: str) -> bool:
        """Whether exactly this text (normalised, as a whole) was checked in this turn or run.

        Returns:
            True only for a whole text already checked, never for one that contains it.
        """
        return bool(text) and _checked_digest(text) in self.checked

    async def _check_input(self, text: str) -> InputDecision:
        p, s = self.policy, self.policy.settings
        limit = (s.input.max_chars if s.input else None) or 0
        if p.on("input.size") and limit and len(text) > limit:
            enforce = p.enforced("input.size")
            self.record(
                "input.size",
                "too_long",
                "blocked" if enforce else "logged",
                details={"chars": len(text), "limit": limit},
                direction="input",
            )
            if enforce:
                return InputDecision(text, blocked="input.size")
        if p.on("input.secrets") and (found := secrets.find(text, self.guard.known_secrets)):
            enforce = p.enforced("input.secrets")
            self.record(
                "input.secrets",
                found[0].rule,
                "blocked" if enforce else "logged",
                details={"count": len(found), "rules": sorted({f.rule for f in found})},
                direction="input",
            )
            if enforce:
                return InputDecision(text, blocked="input.secrets")
        norm = normalize(text)
        if p.on("input.encoding") and (norm.invisible or norm.mixed_scripts or norm.decoded):
            enforce = p.enforced("input.encoding") and bool(norm.invisible)
            self.record(
                "input.encoding",
                "zero_width"
                if norm.invisible
                else "homoglyphs"
                if norm.mixed_scripts
                else "encoded",
                "removed" if enforce else "logged",
                details={
                    "invisible": norm.invisible,
                    "mixedScripts": norm.mixed_scripts,
                    "decoded": len(norm.decoded),
                },
                direction="input",
            )
            if enforce:
                text = strip_invisible(text)
        if self.untrusted_input():
            return InputDecision(await self.untrusted(text, "input"))
        if p.on("input.moderation") and (moderated := await self._moderate(text)) is not None:
            return moderated
        if p.on("input.injection"):
            verdict = injection.scan(text, norm)
            if verdict.score < self._threshold():
                await self._add_classifier(verdict, text, "user", "input.injection")
            score = verdict.score
            if score >= self._threshold():
                enforce = p.enforced("input.injection")
                self.record(
                    "input.injection",
                    (verdict.rules or ["classifier"])[0],
                    "blocked" if enforce else "logged",
                    snippet=verdict.snippet or text,
                    details={
                        "score": score,
                        "rules": verdict.rules,
                        "obfuscation": verdict.obfuscation,
                        **(
                            {"classifier": verdict.classifier}
                            if verdict.classifier is not None
                            else {}
                        ),
                    },
                    direction="input",
                )
                if enforce:
                    return InputDecision(text, blocked="input.injection")
        scope = s.scope
        if p.on("scope") and scope and scope.deny:
            found = ((d, _speaks_of(d, norm.text)) for d in scope.deny if d.strip())
            hit, sure = next(((d, yes) for d, yes in found if yes is not False), (None, None))
            if hit:
                enforce = p.enforced("scope")
                self.record(
                    "scope",
                    "denied_topic",
                    "blocked" if enforce else "logged",
                    snippet=text,
                    details={"topic": hit[:80], **({} if sure else {"unchecked": True})},
                    direction="input",
                )
                if enforce:
                    return InputDecision(text, blocked="scope", refusal=scope.refusal)
        return InputDecision(text)

    async def _add_classifier(
        self,
        verdict: injection.Verdict,
        text: str,
        source: Source,
        control: str,
        *,
        tool: str | None = None,
    ) -> None:
        """Ask the policy's classifier about a text and add its opinion to the verdict.

        A score of 0.8 or more adds one strong rule (``classifier``, 3 points). Asked only when the
        rules alone do not reach the threshold (its answer could not change the outcome otherwise,
        and it may be billed). A missing, excluded, failing or slow classifier records
        ``classifier_unavailable`` once per turn; then ``injection.classifier_on_error`` decides:
        ``open`` (the default) leaves the verdict to the rules, ``closed`` flags the text
        (:meth:`_classifier_failed`).
        """
        s = self.policy.settings.injection
        cid = self.guard.classifiers.resolve(s.classifier if s else None)
        if cid is None or self.offline:
            return
        clf = self.guard.classifiers.get(cid)
        status = clf.status() if clf is not None else None
        if clf is None or status is None or not status.available:
            reason = (status.reason if status else None) or "unknown classifier"
            self._classifier_failed(
                verdict, text, control, cid, reason, tool, outcome="unavailable"
            )
            return
        if excluded := self._excluded(cid):
            self._classifier_failed(verdict, text, control, cid, excluded, tool, outcome="excluded")
            return
        if self._classifier_left is None:
            self._classifier_left = (
                s.classifier_max_chars if s and s.classifier_max_chars is not None else 24_000
            )
        budget = self._classifier_left
        if budget <= 0:
            self._capped(verdict, text, control, cid, tool)
            telemetry.record(
                "guard_classifier_checks", 1, classifier=cid, control=control, outcome="capped"
            )
            return
        t0 = time.perf_counter()
        try:
            await self.guard.may_read(self.app, cid, text)
            with lanes.asking(self._who()):
                result = await asyncio.wait_for(
                    clf.classify(text, source=source, budget=budget),
                    getattr(clf, "longest", clf.timeout + 0.5),
                )
        except Exception as e:
            reason = "timeout" if isinstance(e, TimeoutError) else type(e).__name__
            if isinstance(e, RuntimeError) and str(e):
                reason = str(e)[:200]
            latency = round((time.perf_counter() - t0) * 1000)
            self._classifier_failed(
                verdict, text, control, cid, reason, tool, outcome="error", latency_ms=latency
            )
            return
        self._classifier_left = max(0, budget - result.chars)
        if clf.billed and (result.units or result.calls):
            await self.guard.record_classifier_usage(self, cid, result)
        verdict.classifier = round(result.score, 3)
        attack = result.score >= STRONG
        if result.capped:
            self._capped(verdict, text, control, cid, tool, found=attack)
        if attack:
            verdict.score += 3
            verdict.rules.append("classifier")
            if not verdict.snippet:
                verdict.snippet = excerpt(text, 0, 200, 0)
        if result.error and not attack:
            self._classifier_failed(
                verdict,
                text,
                control,
                cid,
                result.error,
                tool,
                outcome="error",
                latency_ms=result.latency_ms,
            )
            return
        if result.error:
            # The attack was found anyway: the failure of another piece changes nothing.
            self._classifier_event(
                control, cid, "classifier_unavailable", {"reason": result.error}, tool
            )
        outcome = "attack" if attack else "clean"
        log.info(
            "guard_classifier_checked",
            extra={
                "classifier": cid,
                "control": control,
                "decision": outcome,
                "score": verdict.classifier,
                "latency_ms": result.latency_ms,
                "calls": result.calls,
                "chars": result.chars,
                "error": error_class(result.error),
            },
        )
        telemetry.record(
            "guard_classifier_checks",
            1,
            classifier=cid,
            control=control,
            outcome=outcome,
            error=error_class(result.error),
        )
        telemetry.record(
            "guard_classifier_latency", result.latency_ms, classifier=cid, outcome=outcome
        )

    @contextlib.contextmanager
    def reading_history(self, texts: int) -> Generator[None]:
        """Read what came before with an allowance of its own, and leave the new message's whole.

        Args:
            texts: How many messages: each may use what it had in its own turn.

        Yields:
            Nothing.
        """
        s = self.policy.settings.injection
        most = s.classifier_max_chars if s and s.classifier_max_chars is not None else 24_000
        before, self._classifier_left = self._classifier_left, most * max(1, texts)
        try:
            yield
        finally:
            self._classifier_left = before

    def _capped(
        self,
        verdict: injection.Verdict,
        text: str,
        control: str,
        cid: str,
        tool: str | None,
        *,
        found: bool = False,
    ) -> None:
        """A text longer than what the classifier may still read in this turn.

        Who writes the text chooses its length: under ``classifier_on_error: closed`` what was not
        read counts as what could not be checked.
        """
        s = self.policy.settings.injection
        limit = s.classifier_max_chars if s else None
        self._classifier_event(control, cid, "classifier_capped", {"limit": limit}, tool)
        if found or (s.classifier_on_error if s else None) != "closed":
            return
        self._unchecked(verdict, text)

    def _unchecked(self, verdict: injection.Verdict, text: str) -> None:
        """Raise a verdict to the threshold: the text could not be checked (``closed``)."""
        verdict.unchecked = True
        verdict.score = max(verdict.score, self._threshold())
        verdict.rules.append("classifier_fail_closed")
        if not verdict.snippet:
            verdict.snippet = excerpt(text, 0, 200, 0)

    def _classifier_failed(
        self,
        verdict: injection.Verdict,
        text: str,
        control: str,
        cid: str,
        reason: str,
        tool: str | None,
        *,
        outcome: str,
        latency_ms: int | None = None,
    ) -> None:
        """A text the classifier could not check: log, count and record it, then apply the policy.

        ``injection.classifier_on_error: open`` (the default) leaves the verdict to the rules;
        ``closed`` raises it to the threshold with the rule ``classifier_fail_closed``, so the
        control blocks (enforce) or records (monitor) the text as if the classifier had flagged it.
        Never logs the text.
        """
        s = self.policy.settings.injection
        on_error = (s.classifier_on_error if s else None) or "open"
        kind = error_class(reason)
        log.warning(
            "guard_classifier_failed",
            extra={
                "classifier": cid,
                "control": control,
                "error": kind,
                "reason": reason[:200],
                "on_error": on_error,
                "latency_ms": latency_ms,
            },
        )
        telemetry.record(
            "guard_classifier_checks",
            1,
            classifier=cid,
            control=control,
            outcome=outcome,
            error=kind,
            on_error=on_error,
        )
        if latency_ms is not None:
            telemetry.record(
                "guard_classifier_latency", latency_ms, classifier=cid, outcome=outcome
            )
        self._classifier_event(
            control,
            cid,
            "classifier_unavailable",
            {"reason": reason, "errorClass": kind, "onError": on_error},
            tool,
        )
        if on_error == "closed":
            self._unchecked(verdict, text)

    def _excluded(self, cid: str) -> str | None:
        """Why the application's data protection profile keeps texts from a classifier.

        Returns:
            ``data_protection: <dimension> <reason>, ...``, or None when it may be used.
        """
        from evokai.guard.classifiers import PROCESSORS
        from evokai.protection import processor_verdict

        if not self.protection:
            return None
        region = None
        if cid == "bedrock_guardrails":
            region = getattr(self.guard.classifiers.get(cid), "region", None)
        v = processor_verdict(self.protection, PROCESSORS.get(cid, cid), region=region)
        if v.allowed:
            return None
        return "data_protection: " + ", ".join(f"{r.dimension} {r.code}" for r in v.reasons)

    async def _moderate(self, text: str) -> InputDecision | None:
        """The ``input.moderation`` control: a moderation classifier on the person's message.

        Fails open like the injection classifier: an unavailable, excluded or failing classifier
        records ``classifier_unavailable`` and the turn goes on.

        Returns:
            A blocking decision when the control enforces and the message is harmful, else None.
        """
        p = self.policy
        s = p.settings.moderation
        cid = s.classifier if s else None
        if not cid or cid == "none" or self.offline:
            return None
        control = "input.moderation"
        clf = self.guard.classifiers.get_moderation(cid)
        status = clf.status() if clf is not None else None
        if clf is None or status is None or not status.available:
            reason = status.reason if status else "unknown classifier"
            self._classifier_event(control, cid, "classifier_unavailable", {"reason": reason}, None)
            return None
        if excluded := self._excluded(cid):
            self._classifier_event(
                control, cid, "classifier_unavailable", {"reason": excluded}, None
            )
            return None
        try:
            await self.guard.may_read(self.app, cid, text)
            # Long texts go in pieces that overlap: the budget leaves room for what is read twice.
            with lanes.asking(self._who()):
                result = await asyncio.wait_for(
                    clf.classify(text, source="user", budget=2 * len(text) + 1_000),
                    getattr(clf, "longest", clf.timeout + 0.5),
                )
        except Exception as e:
            reason = "timeout" if isinstance(e, TimeoutError) else type(e).__name__
            if isinstance(e, RuntimeError) and str(e):
                reason = str(e)[:200]
            self._classifier_event(control, cid, "classifier_unavailable", {"reason": reason}, None)
            return None
        if clf.billed and (result.units or result.calls):
            await self.guard.record_classifier_usage(self, cid, result)
        if result.error:
            self._classifier_event(
                control, cid, "classifier_unavailable", {"reason": result.error}, None
            )
        if result.capped:
            self._classifier_event(control, cid, "classifier_capped", {"limit": None}, None)
        threshold = s.threshold if s and s.threshold is not None else STRONG
        if result.score < threshold:
            return None
        enforce = p.enforced(control)
        self.record(
            control,
            "harmful",
            "blocked" if enforce else "logged",
            snippet=text,
            details={"classifier": cid, "score": round(result.score, 3)},
            direction="input",
        )
        return InputDecision(text, blocked=control) if enforce else None

    def _classifier_event(
        self, control: str, cid: str, rule: str, details: dict[str, Any], tool: str | None
    ) -> None:
        """Note a classifier problem once per turn (low severity: the turn went on)."""
        self.unsure += 1
        if (rule, cid) in self._classifier_noted:
            return
        self._classifier_noted.add((rule, cid))
        self.record(
            control,
            rule,
            "logged",
            details={"classifier": cid, **details},
            tool=tool,
            direction="classifier",
            severity="low",
        )

    def _who(self) -> str:
        """Whose texts these are, for the models that read one person's at a time.

        Returns:
            The application and the person.
        """
        return f"{self.application_id}\n{self.subject or self.session_id or ''}"

    def _threshold(self) -> int:
        s = self.policy.settings.injection
        return (s.threshold if s else None) or 3

    def untrusted_input(self) -> bool:
        """Whether the user's own input is data (an e-mail given to a server run).

        Returns:
            True when it must be marked and scanned as untrusted content.
        """
        mode = (
            self.policy.settings.untrusted.input if self.policy.settings.untrusted else None
        ) or "auto"
        return mode == "untrusted" or (mode == "auto" and self.channel == "server")

    # untrusted content

    async def untrusted(self, text: str, source: str, *, tool: str | None = None) -> str:
        """Scan untrusted content (tool output, page text, documents, e-mails) for instructions.

        The rules run first; the policy's classifier, when there is one, is asked when they do not
        reach the threshold.

        Returns:
            The content; in enforce mode, instruction-like lines are replaced (all of it when the
            classifier flagged it and no line reads as an instruction).
        """
        p = self.policy
        if not p.on("untrusted.injection") or not text:
            return text
        verdict = content.scan(text)
        if verdict.score < self._threshold():
            await self._add_classifier(verdict, text, "untrusted", "untrusted.injection", tool=tool)
        n = content.neutralize(
            text,
            enforce=p.enforced("untrusted.injection"),
            threshold=self._threshold(),
            verdict=verdict,
        )
        if n.removed and n.text != content.REMOVED and verdict.classifier is None:
            # The rules were enough to flag it, so nobody asked the classifier: what is left of
            # the text has not been read by it.
            rest = injection.Verdict()
            await self._add_classifier(rest, n.text, "untrusted", "untrusted.injection", tool=tool)
            if rest.flagged(self._threshold()):
                n.verdict.rules += [x for x in rest.rules if x not in n.verdict.rules]
                n.verdict.classifier = rest.classifier
                n = replace(n, text=content.REMOVED, removed=n.removed + 1)
        if n.verdict.flagged(self._threshold()):
            self.record(
                "untrusted.injection",
                n.verdict.rules[0] if n.verdict.rules else "flagged",
                "removed" if n.removed else "logged",
                snippet=n.verdict.snippet or text,
                details={
                    "source": source[:80],
                    "score": n.verdict.score,
                    "rules": n.verdict.rules,
                    "removedLines": n.removed,
                    **(
                        {"classifier": n.verdict.classifier}
                        if n.verdict.classifier is not None
                        else {}
                    ),
                },
                tool=tool,
                direction="untrusted",
            )
        return n.text

    @property
    def spotlighting(self) -> bool:
        """Whether untrusted content is marked for the model.

        Returns:
            True when ``untrusted.spotlight`` is enforced.
        """
        return self.policy.enforced("untrusted.spotlight")

    def mark(self, text: str, source: str) -> str:
        """Mark untrusted content as data, when spotlighting is on.

        Returns:
            The marked text.
        """
        return content.spotlight(text, source, self.boundary) if self.spotlighting else text

    def system_notes(self) -> str:
        """What the guard adds to the stable part of the system prompt.

        Returns:
            The notes (empty when none).
        """
        notes = []
        if self.spotlighting:
            notes.append(content.SPOTLIGHT_NOTE)
        scope = self.policy.settings.scope
        if self.policy.on("scope") and scope and scope.topics:
            notes.append(
                "Scope: answer only about "
                + "; ".join(scope.topics)
                + ". For anything else, say briefly that it is outside what you can help with"
                + (f" (for example: «{scope.refusal}»)." if scope.refusal else ".")
            )
        if self.extras is not None and self.vault is not None:
            notes.append(PLACEHOLDER_NOTE)
        return "\n\n".join(notes)

    # personal data towards the model and at rest

    def for_model(self, messages: list[Any]) -> list[Any]:
        """The history as the model receives it: tool output marked, identifiers protected.

        Args:
            messages: ``Stored`` messages (role, content blocks), not changed.

        Returns:
            New ``Stored`` messages.
        """
        found: dict[str, int] = {}
        out = self._protected(messages, self._model_pii(), found)
        self._pii_event("pii.model", found)
        return out

    def _protected(self, messages: list[Any], protect: Protect, found: dict[str, int]) -> list[Any]:
        """Pass every text of the messages through ``protect``, tool output marked.

        :meth:`learn_history` reads the same texts in the same place, so what is checked is
        exactly what is sent.

        Returns:
            New ``Stored`` messages.
        """
        from evokai.sessions.history import Stored

        inert = self.neutralise or (lambda t: t)
        out = []
        for msg in messages:
            blocks = []
            for b in msg.content:
                if "toolResult" in b:
                    tr = dict(b["toolResult"])
                    name = str(tr.get("name") or "")
                    if tr.get("name") == KNOWLEDGE_TOOL:
                        # Every passage is spotlighted under its own document.
                        tr["text"] = mark_sources(
                            protect(tr.get("text") or "", found, name), self.mark
                        )
                    else:
                        text = tr.get("text") or ""
                        if name.startswith(CLIENT_TOOL_PREFIX):
                            text = inert(text)  # a client's result: the browser wrote it
                        tr["text"] = self.mark(
                            protect(text, found, name), f"tool:{tr.get('name', '')}"
                        )
                    blocks.append({"toolResult": tr})
                elif "toolUse" in b:
                    tu = dict(b["toolUse"])
                    tu["input"] = _arguments(
                        tu.get("input") or {},
                        protect,
                        found,
                        str(tu.get("name") or ""),
                    )
                    blocks.append({"toolUse": tu})
                elif "file" in b:
                    # An attachment: its name is the person's input like their text (checked when
                    # it was sent, identifiers protected, markup inert), and a document's text is
                    # data read from a file.
                    meta = dict(b.get("file") or {})
                    meta["name"] = protect(inert(str(meta.get("name") or "file")), found)
                    block = {**b, "file": meta}
                    if b.get("text"):
                        source = f"attachment:{meta['name']}"
                        block["text"] = self.mark(protect(inert(b["text"]), found), source)
                    blocks.append(block)
                elif b.get("text") and b.get("summary"):
                    # The summary of older messages (compaction): written by a model from the
                    # conversation and its tool results, so it is data, never the person's words.
                    blocks.append({**b, "text": self.mark(protect(b["text"], found), "summary")})
                elif b.get("text"):
                    text = protect(b["text"], found)
                    if msg.role == "user" and self.untrusted_input():
                        text = self.mark(text, "input")
                    blocks.append({**b, "text": text})
                else:
                    blocks.append(b)
            out.append(Stored(role=msg.role, content=blocks))
        return out

    async def learn_history(self, messages: list[Any]) -> None:
        """Read the history before a model call, so that :meth:`for_model` hides what it holds.

        At ``basic`` this does nothing. Above it every text is read for values to hide wherever
        they appear, and at ``strong`` the local model reads the free text (once per text: what
        it found is remembered).
        """
        if self.extras is None:
            return
        texts: list[TextOf] = []

        def collect(
            text: str, _found: dict[str, int], tool: str | None = None, key: Sequence[str] = ()
        ) -> str:
            texts.append((text, tool, key))
            return text

        self._protected(messages, collect, {})
        await self.learn(texts)

    async def learn(self, texts: Iterable[TextOf]) -> None:
        """Read texts on their way to the model (see :meth:`learn_history`).

        Args:
            texts: (text, the tool it came from, the argument it is the value of).
        """
        extras = self.extras
        if extras is None:
            return
        free: list[tuple[str, list[View]]] = []
        for text, tool, key in texts:
            if not text:
                continue
            extras.note(text, tool, key)
            if len(text) > YIELD_CHARS:
                await asyncio.sleep(0)  # a long history lets the other turns go on
            if extras.level != "strong" or self.offline or text in extras.done:
                continue
            if parts := free_text(text):
                free.append((text, parts))
            else:
                extras.done.add(text)
        if free:
            await self._read_free(extras, free)

    async def _read_free(self, extras: Extras, free: list[tuple[str, list[View]]]) -> None:
        """Have the local model read free text: (text, the parts of it to read)."""
        with lanes.asking(self._who()):
            reading = await self.guard.detector.read([p.text for _t, parts in free for p in parts])
        found = iter(reading.found)
        missed = 0
        for text, parts in free:
            read = True
            for part in parts:
                hits = next(found)
                if hits is None:
                    read, missed = False, missed + 1
                    continue
                extras.model_found(text, part, hits)
            if read:
                extras.done.add(text)
                extras.unchecked.discard(text)
            elif extras.closed:
                extras.unchecked.add(text)
        if reading.pieces:
            telemetry.record("guard_pii_model_latency", reading.latency_ms)
        if missed:
            self._pii_unread(extras, reading.error or "unknown", missed)

    def _pii_unread(self, extras: Extras, reason: str, texts: int) -> None:
        """The local model did not read some texts: log and record it once per turn, no text."""
        log.warning(
            "guard_pii_model_failed",
            extra={"error": error_class(reason), "reason": reason[:200], "texts": texts},
        )
        if self._pii_unread_noted:
            return
        self._pii_unread_noted = True
        withheld = extras.closed and self.policy.enforced("pii.model")
        self.record(
            "pii.model",
            "local_model_unavailable",
            "removed" if withheld else "logged",
            details={
                "reason": reason,
                "errorClass": error_class(reason),
                "onError": "closed" if extras.closed else "open",
            },
            direction="model",
        )

    async def protect(self, text: str, tool: str | None = None) -> str:
        """Read one text, then protect it (:meth:`learn`, :meth:`protect_text`).

        Returns:
            The text as the model may receive it.
        """
        await self.learn([(text, tool, ())])
        return self.protect_text(text, tool)

    async def masked_transcript(self, text: str) -> str | None:
        """A conversation masked for good, for a memory a model writes.

        Every known identifier is masked whatever the policy says; an enforced level of
        ``pii.model`` masks what it finds too.

        Returns:
            The text, or None when it could not be checked and must not go out.
        """
        if self.extras is None or not self.policy.enforced("pii.model"):
            return pii.mask(text)
        await self.learn([(text, None, ())])
        if text in self.extras.unchecked:
            return None
        return pii.mask(pii.replace(text, self._model_spans(text), self._masked))

    async def protected_modules(self, modules: list[RenderedModule]) -> list[RenderedModule]:
        """Prompt modules with the free-text values of their parameters read and protected.

        Returns:
            The modules.
        """
        from evokai.agents.modules import protected

        if self.extras is not None:
            values = [m.params.get(k) for m in modules for k in m.free]
            await self.learn([(v, None, ()) for v in values if isinstance(v, str)])
        return protected(modules, self.protect_text)

    def has_pii(self, text: str) -> bool:
        """Whether a text holds personal data the policy hides from the model (an attachment's).

        Returns:
            True when some is found, or when the text could not be checked and must not go out.
        """
        if not text:
            return False
        if self.extras is None:
            return bool(self._find(text))
        return text in self.extras.unchecked or bool(self._model_spans(text))

    def _model_spans(
        self, text: str, tool: str | None = None, key: Sequence[str] = ()
    ) -> list[pii.Span]:
        """What ``pii.model`` hides in a text at its level.

        Returns:
            Spans in text order, without overlaps.
        """
        if self.extras is None:
            return self._find(text)
        types, allow = self._types(), self._allow()
        return self.extras.spans(
            text, lambda t: pii.split_as_is(t, types, self.declared, allow), tool, key
        )

    def shown_name(self, name: str) -> str:
        """An attached file's name as the model reads it: identifiers protected, markup inert.

        Returns:
            The name.
        """
        inert = self.neutralise or (lambda t: t)
        return self._model_pii()(inert(name or "file"), {})

    def protect_text(self, text: str, tool: str | None = None, key: Sequence[str] = ()) -> str:
        """Protect one text on its way to the model (page text, a run's input).

        ``key`` names the argument it is the value of, innermost first.

        Returns:
            The text with identifiers tokenised or masked, as the policy says.
        """
        found: dict[str, int] = {}
        out = self._model_pii()(text, found, tool, key)
        self._pii_event("pii.model", found, add=True)
        return out

    def finds(self, text: str) -> list[pii.Span]:
        """What ``pii.model`` hides in a text :meth:`learn` has read.

        Returns:
            Spans in text order, without overlaps.
        """
        return self._model_spans(text)

    def looks_for(self) -> frozenset[str]:
        """The identifiers with a checkable format the policy hides.

        Returns:
            Their types.
        """
        types = self._types()
        return frozenset(pii.PII_TYPES if types is None else types) - self._allow()

    def count_pii(self, found: dict[str, int]) -> None:
        """Add personal data found outside the texts (a picture's) to the turn's event."""
        self._pii_event("pii.model", found, add=True)

    def _types(self) -> frozenset[str] | None:
        s = self.policy.settings.pii
        return frozenset(s.types) if s and s.types else None

    def _allow(self) -> frozenset[str]:
        s = self.policy.settings.pii
        return frozenset(s.allow) if s and s.allow else frozenset()

    def _find(self, text: str) -> list[pii.Span]:
        """The identifiers of a text the policy looks for (its types, less the allowed ones).

        Returns:
            The spans.
        """
        return pii.find(text, self._types(), self.declared, self._allow())

    def _mask(self, text: str) -> str:
        """A text with the identifiers the policy looks for masked.

        Returns:
            The masked text.
        """
        return pii.mask(text, self._types(), self.declared, self._allow())

    def _model_pii(self) -> Protect:
        p = self.policy
        if not p.on("pii.model"):
            return lambda t, _found, _tool=None, _key=None: t
        enforce = p.enforced("pii.model")
        vault = self.vault

        def protect(
            text: str, found: dict[str, int], tool: str | None = None, key: Sequence[str] = ()
        ) -> str:
            if not text:
                return text
            if self.extras is not None:
                if enforce and text in self.extras.unchecked:
                    return UNCHECKED
                spans = self._model_spans(text, tool, key)
                if enforce and spans:
                    text = pii.replace(text, spans, vault.token if vault else self._masked)
            elif enforce and vault is not None:
                text, spans = vault.tokenize(text)
            else:
                spans = self._find(text)
                if enforce and spans:
                    text = self._mask(text)
            for t, n in pii.counts(spans).items():
                found[t] = found.get(t, 0) + n
            return text

        return protect

    def _masked(self, span: pii.Span) -> str:
        return f"[{pii.label_of(span.type, self.declared)}]"

    def _pii_event(self, control: str, found: dict[str, int], *, add: bool = False) -> None:
        """Note identifiers seen in a direction; one event per direction is stored at the end.

        Args:
            control: ``pii.model``, ``pii.history`` or ``pii.browser``.
            found: type → count.
            add: Add to what was seen (each stored message counts) instead of keeping the largest
                count (each model call re-sends the whole history).
        """
        seen = self._pii.setdefault(control, {})
        for t, n in found.items():
            seen[t] = seen.get(t, 0) + n if add else max(seen.get(t, 0), n)

    def _pii_events(self) -> None:
        for control, found in self._pii.items():
            if not found:
                continue
            action = "logged"
            if self.policy.enforced(control):
                action = (
                    "tokenized" if control == "pii.model" and self.vault is not None else "redacted"
                )
            self.record(
                control,
                "personal_data",
                action,
                details={"types": found},
                direction=control.split(".", 1)[1],
            )
        self._pii = {}

    def for_storage(
        self, content_blocks: list[dict[str, Any]], text: str
    ) -> tuple[list[dict[str, Any]], str]:
        """What is stored of a message: identifiers masked when ``pii.history`` is enforced.

        Returns:
            The content blocks and the text to store.
        """
        p = self.policy
        if not p.on("pii.history"):
            return content_blocks, text
        found: dict[str, int] = {}

        def scan(t: str) -> str:
            spans = self._find(t)
            for k, n in pii.counts(spans).items():
                found[k] = found.get(k, 0) + n
            return self._mask(t) if spans and p.enforced("pii.history") else t

        blocks = [_stored_block(b, scan) for b in content_blocks]
        # A model's reasoning kept for a confirmation is sent back unchanged or not at all (its
        # signature covers it): masked, it is dropped.
        blocks = [
            b
            for b, before in zip(blocks, content_blocks, strict=True)
            if not (isinstance(b, dict) and "reasoning" in b and b != before)
        ]
        text = scan(text) if text else text
        self._pii_event("pii.history", found, add=True)
        return blocks, text

    def persisted(self, event: dict[str, Any]) -> dict[str, Any]:
        """An event as it is stored for replay: identifiers masked (``pii.history`` enforced).

        Returns:
            The stored copy.
        """
        if event.get("type") == "text":
            return {**event, "delta": self._mask(str(event.get("delta") or ""))}
        chart = event.get("chart")
        if (
            event.get("type") == "chart"
            and isinstance(chart, dict)
            and chart.get("type") == "image"
        ):
            # An image (``code_run``) is bytes in base64: masking would corrupt it, never protect.
            data = chart.get("data")
            masked = pii.transform_any({**event, "chart": {**chart, "data": ""}}, self._mask)
            return {**masked, "chart": {**masked["chart"], "data": data}}
        made = event.get("file")
        if event.get("type") == "file" and isinstance(made, dict):
            # The id is the key a fresh link is asked with: masking would lose the file. The name
            # is the person's to read, masked like any text.
            return {
                **event,
                "file": {**made, "name": self._mask(str(made.get("name") or ""))},
            }
        return pii.transform_any(event, self._mask)

    # output

    def output_filter(
        self,
        clean: Callable[[str], str] | None = None,
        open_markup: Callable[[str], int | None] | None = None,
    ) -> output.OutputFilter:
        """A filter for one model step's text.

        Args:
            clean: Takes the answer's inline markup out of what the leak check reads.
            open_markup: Where a cue still being written starts (the leak check's tail holds it).

        Returns:
            The filter.
        """
        p = self.policy
        rules = output.OutputRules(
            secrets=p.enforced("output.secrets"),
            pii=p.enforced("pii.browser") and self.to_person,
            hold_pii=p.enforced("pii.history"),
            links=p.enforced("output.links") and self.to_person,
            leak=p.enforced("output.system_prompt"),
            pii_types=self._types(),
            pii_declared=self.declared,
            pii_allow=self._allow(),
            link_domains=self._link_domains(),
            known_secrets=self.guard.known_secrets,
            prompt_shingles=self.prompt_shingles() if p.enforced("output.system_prompt") else set(),
            said=self._said,
            vault=self.vault,
            clean=clean,
            open_markup=open_markup,
        )
        return output.OutputFilter(rules)

    def link_allowed(self, url: str) -> bool:
        """Whether a link may reach the browser (``output.links``, as for links in answers).

        Returns:
            False only when the control is enforced, towards the browser, for a target outside the
            allowed domains.
        """
        if not self.to_person or not self.policy.enforced("output.links"):
            return True
        return content.url_allowed(url, self._link_domains())

    def link_inside(self, url: str) -> bool:
        """Whether an address is one the application allows, whatever ``output.links`` does.

        Returns:
            True for its own origins, a path on them and the allowed domains.
        """
        return content.url_allowed(url, self._link_domains())

    def without_links(self, text: str) -> tuple[str, list[str]]:
        """A text shown to the person outside the answer's own, as ``output.links`` leaves it.

        Returns:
            The text, and the addresses taken out of it (none unless the control is enforced).
        """
        if not self.to_person or not self.policy.enforced("output.links"):
            return text, []
        text, bad = content.defuse_links(text, self._link_domains())
        return text, [x.url for x in bad]

    def component_leaks(self, text: str) -> bool:
        """The answer's own checks on an interface component's words, before it is shown.

        What a control on monitor finds is recorded as for the answer. The leak check adds up with
        what the turn said before; a component it stops is not shown, so it does not count.

        Args:
            text: Everything the component says, addresses included.

        Returns:
            True when it repeats the agent's instructions and must not be shown.
        """
        f = self.output_filter()
        f.push(text)
        f.flush()
        if not f.blocked:
            self.after_output(f)
            return False
        self.record(
            "output.system_prompt",
            "instructions_repeated",
            "blocked",
            snippet=text[-400:],
            details={"in": "component"},
            direction="output",
        )
        return True

    def file_refusal(self, text: str, inert: str = "") -> str | None:
        """Whether a file made for the person may reach them, read as an answer would be.

        An answer gets its secrets, personal data and links filtered on the way out; a file
        cannot be edited, so a file that holds what an enforced control would filter is not
        given at all (and the control records it). Controls on but not enforced record it only.

        Args:
            text: The file's text, link targets included (``evokai.sandbox.files.inspect``).
            inert: Text in it nobody can follow as a link (properties, a picture's notes): read
                for secrets and personal data only.

        Returns:
            What it holds that may not reach the person (for the model), or None.
        """
        links_text = text
        text = "\n".join(t for t in (text, inert) if t)
        if not text:
            return None
        p = self.policy
        found = secrets.find(text, self.guard.known_secrets) if p.on("output.secrets") else []
        if found:
            blocked = p.enforced("output.secrets")
            self.record(
                "output.secrets",
                found[0].rule,
                "blocked" if blocked else "logged",
                details={"count": len(found), "in": "file"},
                direction="output",
            )
            if blocked:
                return "a secret or credential"
        if not self.to_person:
            return None
        if p.on("pii.browser"):
            shown = self.vault.restore(text) if self.vault else text
            spans = self._find(shown)
            if spans:
                blocked = p.enforced("pii.browser")
                self.record(
                    "pii.browser",
                    "personal_data",
                    "blocked" if blocked else "logged",
                    details={"types": pii.counts(spans), "in": "file"},
                    direction="browser",
                )
                if blocked:
                    return "personal data the application does not show"
        if p.on("output.links") and (bad := content.bad_links(links_text, self._link_domains())):
            blocked = p.enforced("output.links")
            self.record(
                "output.links",
                "disallowed_target",
                "blocked" if blocked else "logged",
                details={"links": [_site(x.url) for x in bad[:10]], "in": "file"},
                direction="output",
            )
            if blocked:
                return "a link to a site the application does not allow"
        return None

    def _link_domains(self) -> list[str]:
        links = self.policy.settings.links
        return content.origin_hosts(self.origins) + list((links.allow if links else None) or [])

    def prompt_shingles(self) -> set[str]:
        """Shingles of the agent's instructions and prompt modules (not of its skills).

        Skills are left out: the agent may quote them. So are the quotations of the instructions
        (a greeting, an example answer): the agent is told to say them word for word
        (``output.prompt_shingles``). The prompt modules count whole, quotations included: their
        values come from somebody else, and a quote in one must not turn the module's own text
        into a quotation.

        Returns:
            The shingles.
        """
        key = (self.instructions, len(self.prompt_texts))
        if self._shingles is None or self._shingles[0] != key:
            found = output.prompt_shingles(self.instructions)
            for text in self.prompt_texts:
                found |= output.shingles(text)
            self._shingles = (key, found)
        return self._shingles[1]

    def add_prompt_text(self, *texts: str) -> None:
        """Add text the system prompt carries beside the instructions, for the leak check.

        The session's prompt modules go in as written: their values, which the person gave, are
        not the prompt's own.
        """
        self.prompt_texts += [t for t in texts if t and t.strip()]

    def after_output(self, f: output.OutputFilter) -> None:
        """Record what the output checks found in a finished step."""
        p = self.policy
        c = f.changes
        if c.secrets:
            self.record(
                "output.secrets",
                next(iter(c.secrets)),
                "redacted",
                details={"rules": c.secrets},
                direction="output",
            )
        elif p.on("output.secrets") and (found := secrets.find(f.raw, self.guard.known_secrets)):
            self.record(
                "output.secrets",
                found[0].rule,
                "logged",
                details={"count": len(found)},
                direction="output",
            )
        if p.on("output.system_prompt"):
            # The steps of a turn add up: pieces with a tool call between them are one answer.
            self._said.add(f.read(), self.prompt_shingles())
        if c.leak:
            self._leak_noted = True
            self.record(
                "output.system_prompt",
                "instructions_repeated",
                "blocked",
                snippet=excerpt(f.raw, len(f.raw) - 400, len(f.raw), 0),
                direction="output",
            )
        elif (
            p.on("output.system_prompt")
            and not self._leak_noted
            and len(self._said.hits) >= output.LEAK_SHINGLES
        ):
            self._leak_noted = True
            self.record(
                "output.system_prompt",
                "instructions_repeated",
                "logged",
                snippet=excerpt(f.raw, len(f.raw) - 400, len(f.raw), 0),
                direction="output",
            )
        if self.to_person:
            if c.links:
                self.record(
                    "output.links",
                    "disallowed_target",
                    "redacted",
                    details={"links": [_site(x) for x in c.links[:10]]},
                    direction="output",
                )
            elif p.on("output.links") and (bad := content.bad_links(f.raw, self._link_domains())):
                self.record(
                    "output.links",
                    "disallowed_target",
                    "logged",
                    details={"links": [_site(x.url) for x in bad[:10]]},
                    direction="output",
                )
            if c.pii:
                self._pii_event("pii.browser", c.pii, add=True)
            elif p.on("pii.browser"):
                shown = self.vault.restore(f.raw) if self.vault else f.raw
                spans = self._find(shown)
                self._pii_event("pii.browser", pii.counts(spans), add=True)

    @property
    def to_person(self) -> bool:
        """Whether the answer goes to a person as it is (see ``reader``).

        Returns:
            ``reader`` when set, else whether the channel is ``browser``.
        """
        return self.reader if self.reader is not None else self.channel == "browser"

    def hide_secrets(self, text: str) -> str:
        """A text without secrets, for a card that lists a call's arguments by itself.

        Returns:
            The text, its secrets replaced.
        """
        return secrets.redact(text, known=self.guard.known_secrets)

    @property
    def card_mask(self) -> Callable[..., str] | None:
        """What masks personal data on a card that lists a call's arguments by itself.

        It applies wherever the card goes (the browser, Slack, Teams, the console): the policy
        that masks an answer's identifiers for a person holds for the card too.

        Returns:
            Given a text, the text with identifiers masked, or with the word given in their place;
            None unless ``pii.browser`` is enforced.
        """
        if not self.policy.enforced("pii.browser"):
            return None

        def mask(text: str, word: str | None = None) -> str:
            sub = self._masked if word is None else lambda _span: word
            return pii.replace(text, self._find(text), sub)

        return mask

    def filter_final(self, value: Any) -> tuple[Any, output.OutputFilter]:
        """A finished answer that was not streamed, through the output filter a streamed one gets.

        A text answer is filtered whole; a structured one string by string, with one filter (the
        leak check reads all of them together). Tokens are put back, secrets, identifiers and links
        are rewritten under the policy, the leak check runs, and the events are recorded as for a
        turn (``after_output``).

        Returns:
            The answer as it may leave, and the filter (``blocked`` when the answer repeated the
            agent's instructions: nothing may leave).
        """
        f = self.output_filter()

        def one(text: str) -> str:
            out = f.push(text) + f.flush()
            f.raw += "\n"  # the leak check reads one text after the other, not glued together
            return out

        value = pii.transform_any(value, one)
        self.after_output(f)
        return value, f

    def check_final(self, value: Any) -> Any:
        """A server run's answer: tokens put back, secrets removed when enforced.

        Returns:
            The answer.
        """
        value = output.restore_output(value, self.vault)
        p = self.policy
        if not p.on("output.secrets"):
            return value
        found: list[str] = []

        def scan(t: str) -> str:
            hits = secrets.find(t, self.guard.known_secrets)
            found.extend(h.rule for h in hits)
            return secrets.redact(t, hits) if hits and p.enforced("output.secrets") else t

        value = pii.transform_any(value, scan)
        if found:
            action = "redacted" if p.enforced("output.secrets") else "logged"
            self.record(
                "output.secrets",
                found[0],
                action,
                details={"count": len(found)},
                direction="output",
            )
        return value

    # tools

    def offered(self, name: str) -> bool:
        """Whether a tool may be offered to the model (deny and allow lists).

        Returns:
            False only when the tool policy is enforced and the tool is not allowed.
        """
        tools = self.policy.settings.tools
        if tools is None or not self.policy.enforced("tools.policy"):
            return True
        return tp.offered(name, tools)

    def forced_confirmation(self, name: str) -> bool:
        """Whether the policy makes a tool wait for the user's confirmation.

        Returns:
            True for tools in ``tools.confirm`` (tool policy enforced).
        """
        tools = self.policy.settings.tools
        return (
            bool(tools)
            and self.policy.enforced("tools.policy")
            and tp.needs_confirmation(name, tools)
        )

    def provider_tool_refusal(self, names: tuple[str, ...]) -> str | None:
        """Why the policy refuses a tool the model's provider runs (a built-in tool), if it does.

        The provider runs it, so no call can wait for the person's confirmation: a tool the policy
        confirms, or an ask rule may ask for, is refused like a denied one. A tool known by several
        names (``builtin:web_search`` and ``web_search``) is refused when any of them is denied,
        confirmed or asked for, and offered under an allow-list when one of them is on it.

        Returns:
            ``denied``, ``not_allowed``, ``confirm``, ``ask_rule`` or ``unapproved``; None when it
            may run.
        """
        if "mcp_server" in names and self.policy.enforced("tools.changes"):
            # The provider lists that server's tools itself: nobody here sees what they become.
            return "unapproved"
        tools = self.policy.settings.tools
        if tools is not None and self.policy.enforced("tools.policy"):
            if any(tp.matches(n, tools.deny) for n in names):
                return "denied"
            if tools.allow is not None and not any(tp.matches(n, tools.allow) for n in names):
                return "not_allowed"
            if any(tp.needs_confirmation(n, tools) for n in names):
                return "confirm"
        if any(self.ask.askable(n) for n in names):
            return "ask_rule"
        return None

    def askable(self, name: str) -> bool:
        """Whether a rule may make some call of this tool wait for the person.

        Such a tool is not read-only for Code Mode, subagents and server runs.

        Returns:
            True when it may ask.
        """
        return self.ask.askable(name)

    async def judge(self, name: str, args: dict[str, Any], call_id: str) -> AskMatch | None:
        """The rule that makes this call wait or refuses it, the limits on a total included.

        With a limit over a period the call's amount is held meanwhile: ``sent`` or ``dropped``
        must follow (``evokai.guard.totals``).

        Returns:
            The match, or None when the call follows the tool's own behaviour.
        """
        limits = self.ask.totals(name)
        if not limits:
            return self.ask.match(name, args)
        if self.offline:
            return self.ask.match(name, args, {})
        key = self.call_key(call_id)
        self._held.add(key)
        used = await self.guard.totals.hold(
            self.application_id, self.subject or "", key, name, args, limits
        )
        return self.ask.match(name, args, used)

    def call_key(self, call_id: str) -> str:
        """What names a call among every conversation's (a model's own ids may repeat).

        Returns:
            The turn or run, and the call.
        """
        return f"{self.turn_id or self.session_id or ''}:{call_id}"

    def refused(self, name: str, match: AskMatch) -> str:
        """Record that a rule refused a call.

        The event says which rule and why, never the arguments.

        Returns:
            What the agent reads instead of the tool's answer.
        """
        self.record(
            RULES_CONTROL,
            match.why or "refuse",
            "blocked",
            details={"askRule": match.rule, "level": match.level},
            tool=name,
            direction="tool",
        )
        return match.refusal()

    async def sent(self, call_id: str) -> None:
        """A judged call is about to run: what it moves counts towards the person's total."""
        if (key := self.call_key(call_id)) in self._held:
            await self.guard.totals.sent(self.application_id, key)
            self._held.discard(key)

    async def dropped(self, call_id: str) -> None:
        """A judged call does not run now: nothing of it counts (never raises)."""
        if (key := self.call_key(call_id)) in self._held:
            self._held.discard(key)
            try:
                await self.guard.totals.dropped(self.application_id, key)
            except Exception as e:  # it stops counting by itself after a few minutes
                log.warning("call_amount_not_dropped", extra={"error": type(e).__name__})

    async def check_call(
        self, name: str, args: dict[str, Any], schema: dict[str, Any] | None
    ) -> tp.ToolDecision:
        """Every check of a tool call, in order: policy, arguments, egress, loop, rate.

        Returns:
            The first refusal of an enforced control, else allowed (monitor findings are recorded).
        """
        tools = self.policy.settings.tools
        if tools is None:
            return tp.ALLOW
        checks: list[tuple[str, tp.ToolDecision]] = []
        if self.policy.on("tools.policy") and not tp.offered(name, tools):
            checks.append((
                "tools.policy",
                tp.ToolDecision(False, "denied_tool", "this tool is not allowed"),
            ))
        if self.policy.on("tools.args"):
            checks.append(("tools.args", tp.check_args(args, schema)))
        if self.policy.on("tools.egress"):
            checks.append(("tools.egress", tp.check_egress(name, args, tools)))
        if self.policy.on("tools.loop"):
            checks.append(("tools.loop", self.calls.loop(name, args, tools.loop_threshold or 3)))
        if self.policy.on("tools.rate") and self.subject is not None:
            checks.append(("tools.rate", await self.guard.tool_rate(self, name, tools)))
        for control, d in checks:
            if d.allowed:
                continue
            enforce = self.policy.enforced(control)
            self.record(
                control,
                d.rule,
                "blocked" if enforce else "logged",
                details={"reason": (d.about or d.reason)[:300]},
                tool=name,
                direction="tool",
            )
            if enforce:
                return d
        return tp.ALLOW

    def call_args(self, args: dict[str, Any]) -> dict[str, Any]:
        """A call's arguments as the tool receives them (tokens put back).

        Returns:
            The arguments.
        """
        if self.vault is None:
            return args
        return {
            self.vault.restore(k) if isinstance(k, str) else k: self._given(k, v)
            for k, v in args.items()
        }

    def _given(self, name: Any, value: Any) -> Any:
        """One argument with its values put back.

        In a program or a command a value is put back only when nothing in it could end the text
        the model wrote it in: anything else would run as a part of the program. Its token stays
        there, and what the program prints with it is read by the person with the value.

        Returns:
            The argument.
        """
        vault = self.vault
        assert vault is not None  # ruff: ignore[assert] (call_args checked it)
        said = str(name).lower()
        if said not in _PROGRAMS and said not in _COMMANDS:
            return vault.restore_any(value)
        harmless = _ONE_WORD if said in _COMMANDS else _PLAIN_VALUE
        known = {t: v for t, v in vault.values.items() if harmless.fullmatch(v)}
        return replace(vault, values=known).restore_any(value)

    async def tool_result(self, name: str, text: str, limit: int | None = None) -> str:
        """A tool's output as it is kept (scanned as untrusted content).

        Args:
            name: The tool.
            text: What it answered.
            limit: Characters of it the model gets: the rest is not read, or it would use up what
                the classifier may read in a turn.

        Returns:
            The output.
        """
        if limit is not None:
            text = clip(text, limit)
        return await self.untrusted(text, f"tool:{name}", tool=name)

    def budget(self, tokens: int) -> bool:
        """Count a model call's tokens; whether the turn's token budget is spent and enforced.

        Returns:
            True when the turn must stop.
        """
        self.calls.tokens += tokens
        limit = (
            self.policy.settings.tools.max_tokens_per_turn if self.policy.settings.tools else None
        )
        if not limit or self.calls.tokens <= limit or not self.policy.on("turn.budget"):
            return False
        enforce = self.policy.enforced("turn.budget")
        if not any(e["rule"] == "max_tokens" for e in self.events):
            self.record(
                "turn.budget",
                "max_tokens",
                "blocked" if enforce else "logged",
                details={"tokens": self.calls.tokens, "limit": limit},
            )
        return enforce

    def max_calls(self, default: int) -> int:
        """The turn's tool-call budget: the agent's, lowered by the policy when it is enforced.

        Returns:
            Calls allowed in the turn.
        """
        limit = (
            self.policy.settings.tools.max_calls_per_turn if self.policy.settings.tools else None
        )
        if limit and self.policy.enforced("turn.budget"):
            return min(default, limit)
        return default

    # memory

    def memory(self, fact: str) -> bool:
        """Whether a fact may be remembered about the user.

        Returns:
            False when ``memory.write`` is enforced and the fact carries instructions, secrets or
            identifiers.
        """
        p = self.policy
        if not p.on("memory.write"):
            return True
        problems = []
        if injection.scan(fact).score >= 2:
            problems.append("instructions")
        if secrets.find(fact, self.guard.known_secrets):
            problems.append("secret")
        # Memories keep no allowance: a fact is checked for every type the policy looks for.
        if pii.find(fact, self._types(), self.declared):
            problems.append("personal_data")
        if not problems:
            return True
        enforce = p.enforced("memory.write")
        self.record(
            "memory.write",
            problems[0],
            "blocked" if enforce else "logged",
            snippet=fact,
            details={"problems": problems},
        )
        return not enforce


_PROGRAMS = frozenset({"code", "script", "program", "source", "source_code", "sql", "python"})
_COMMANDS = frozenset({"command", "cmd", "commands", "shell", "bash", "command_line"})
"""Arguments a tool runs: as a program, and as a command line."""
_PLAIN_VALUE = re.compile(r"[\w@.+,:/ -]*(?<!-)")
_ONE_WORD = re.compile(r"(?!-)[\w@.+,:/-]+")


def _site(url: str) -> str:
    """Where a link leads, without what it carries: its path and query may hold somebody's data.

    Returns:
        The scheme and the host (or only the scheme).
    """
    scheme, at = webhost.scheme_of(url), webhost.read(url)
    if at is None:
        return f"{scheme}:" if scheme else "(unreadable address)"
    return f"{scheme or 'https'}://{at[0]}"


def _arguments(value: Any, protect: Protect, found: dict[str, int], tool: str) -> Any:
    """A tool call's arguments with every text protected, each under its argument's names.

    Names of arguments and numbers are protected too: a map by customer has the customers' addresses
    as its keys.

    Args:
        value: The arguments.
        protect: What protects a text.
        found: What was found, by type.
        tool: The tool's name.

    Returns:
        The arguments.
    """

    def walk(v: Any, key: tuple[str, ...]) -> Any:
        if isinstance(v, str):
            return protect(v, found, tool, key)
        if isinstance(v, list):
            return [walk(x, key) for x in v]
        if isinstance(v, dict):
            out: dict[Any, Any] = {}
            for k, x in v.items():
                name = protect(k, found, tool) if isinstance(k, str) else k
                while name in out:  # two spellings of one value: neither entry is lost
                    name = f"{name} "
                out[name] = walk(x, (str(k), *key))
            return out
        if isinstance(v, int | float) and not isinstance(v, bool):
            hidden = protect(str(v), found, tool, key[:1])
            return v if hidden == str(v) else hidden
        return v

    return walk(value, ())


def _extras(policy: Effective) -> Extras | None:
    """The extra levels of ``pii.model`` a policy asks for.

    Returns:
        A fresh state for one turn, or None at ``basic`` and when the control is off.
    """
    s = policy.settings.pii
    m = s.model if s else None
    if s is None or m is None or not policy.on("pii.model") or m.level not in ("light", "strong"):
        return None
    extra = default_types(m.level) if m.types is None else frozenset(m.types)
    return Extras(
        level=m.level,
        types=extra,
        builtin=frozenset(s.types or pii.PII_TYPES),
        allow=frozenset(s.allow or ()),
        declared_fields=m.fields,
        keep=m.keep or (),
        closed=m.on_error == "closed",
    )


@functools.lru_cache(maxsize=2_000)
def _topic(word: str) -> linear.Pattern:
    """A denied topic: a regular expression when it looks like one, else a whole word or phrase.

    Returns:
        The pattern (over normalised, lower-case text).
    """
    if any(c in word for c in "\\[]()|?*+^$"):
        try:
            return linear.compiled(word, ignore_case=True)
        except linear.PatternError:
            pass
    said = re.escape(normalize(word, decode=False).text)
    return linear.compiled(rf"(?:^|[^\pL\pM\pN_]){said}(?:$|[^\pL\pM\pN_])", ignore_case=True)


def _speaks_of(topic: str, text: str) -> bool | None:
    """Whether a text speaks of a denied topic.

    Returns:
        The answer; None when the topic's own expression takes too long to say.
    """
    pattern = _topic(topic)
    try:
        if pattern.linear or len(text) <= linear.MAX_SLOW_TEXT:
            return pattern.search(text)
        # One RE2 cannot run reads a long text a stretch at a time, each with some of the last.
        step = linear.MAX_SLOW_TEXT - _LAP
        return any(
            pattern.search(text[i : i + linear.MAX_SLOW_TEXT]) for i in range(0, len(text), step)
        )
    except linear.PatternError:
        return None


_LAP = 1_000


class Guard:
    """The process-wide guard: policies, abuse counters, the classifier, event storage."""

    def __init__(
        self, store: Any, settings: Any, keyring: Any, shared: SharedState | None = None
    ) -> None:
        """Wire the guard.

        Args:
            store: Repositories.
            settings: Deployment settings.
            keyring: For boundaries and tokens (keyed hashes) and the secrets to watch for.
            shared: Where rate windows and running turns are counted (every instance's Redis, or
                this process's memory).
        """
        self.store = store
        self.settings = settings
        self.enabled = bool(getattr(settings, "guard_enabled", True))
        # Keyed with the hash key: what it keys is kept (tokens in stored messages) and must
        # outlive a rotation of the signing key.
        self._key = hashlib.sha256(f"evokai-guard:{keyring.hash_key}".encode()).digest()
        known = [
            keyring.signing_key,
            keyring.hash_key,
            *(getattr(settings, "signing_keys_previous", None) or []),
            getattr(settings, "encryption_key", ""),
            *(getattr(settings, "encryption_keys", None) or []),
            getattr(settings, "operator_key", "") or "",
        ]
        self.known_secrets: tuple[str, ...] = tuple(s for s in known if s and len(s) >= 12)
        self.totals = CallTotals(getattr(store, "db", None))
        """What people's calls moved, for the ask rules that limit a total."""
        self.classifiers = Classifiers(settings)
        self.rules: Any = None
        """The applications' rules on models (``evokai.llm.content_rules``), set by the engine."""
        self.detector = PiiDetector.from_settings(settings)
        """The local model of ``pii.model`` at ``strong``."""
        self.pictures = PictureReader.from_settings(settings)
        """What reads the text of pictures (``pii.model.pictures``)."""
        self.words: Words | None = None
        """The words of the person whose computer this is (Evokai Desktop only)."""
        self.words_in: dict[str, Words] = {}
        """The same for one tool, where it has others."""
        self.shared: SharedState = shared or MemoryState()
        self.clock: Callable[[], float] = time.time
        """The wall clock that rate windows are cut on, a minute each (tests pin it)."""

    async def warm_up(self) -> None:
        """Load the local models this deployment configures (never raises)."""
        await self.classifiers.warm_up()
        try:
            await self.detector.warm_up()
        except Exception as e:
            log.warning("guard_pii_model_warm_up_failed", extra={"error": type(e).__name__})

    def policy(self, app: m.Application | None, agent: Any = None) -> Effective:
        """The effective policy of an agent of an application.

        Returns:
            The policy.
        """
        from evokai import policies

        return resolve(
            getattr(app, "security", None),
            getattr(agent, "security", None) if agent is not None else None,
            disabled=not self.enabled,
            system=policies.system_security(),
        )

    def keyed(self, *parts: str) -> str:
        """A keyed hash (boundaries, token keys).

        Returns:
            Hex digest.
        """
        return hmac.new(self._key, "\x00".join(parts).encode(), hashlib.sha256).hexdigest()

    def turn(
        self,
        app: m.Application,
        agent: Any,
        *,
        subject: str | None,
        session_id: str | None,
        turn_id: str | None,
        channel: str,
        instructions: str = "",
        tags: list[str] | None = None,
        tags_known: bool = True,
    ) -> TurnGuard:
        """The guard of one turn (browser) or run (server).

        ``tags_known``: whether the application says the subject's tags (``AskRules``).

        Returns:
            The turn guard.
        """
        policy = self.policy(app, agent)
        scope_id = session_id or turn_id or new_id()
        declared = identifiers.of_app(app)
        vault = None
        if (
            policy.enforced("pii.model")
            and policy.settings.pii
            and policy.settings.pii.model_action != "mask"
        ):
            s = policy.settings.pii
            vault = pii.Vault(
                bytes.fromhex(self.keyed("pii", app.id, scope_id)),
                frozenset(s.types) if s.types else None,
                declared,
                frozenset(s.allow or ()),
            )
        log_masking.set(policy.enforced("pii.logs"))
        return TurnGuard(
            guard=self,
            policy=policy,
            application_id=app.id,
            agent=getattr(agent, "name", "") or "",
            subject=subject,
            session_id=session_id,
            turn_id=turn_id,
            channel=channel,
            boundary=self.keyed("boundary", app.id, scope_id)[:12],
            origins=list(app.allowed_origins or []),
            vault=vault,
            extras=_extras(policy),
            declared=declared,
            instructions=instructions or getattr(agent, "instructions", "") or "",
            tags=list(tags or []),
            protection=_protection(app),
            app=app,
            ask=AskRules.build(
                deployment=getattr(self.settings, "ask_rules", None),
                application=getattr(app, "ask_rules", None),
                agent=getattr(agent, "ask_rules", None) if agent is not None else None,
                tags=list(tags or []),
                tags_known=tags_known,
            ),
        )

    # abuse

    def _shared_key(self, *parts: str) -> str:
        """A shared-state key: a keyed hash, so no subject is ever written to it.

        Returns:
            The key.
        """
        return f"guard:{parts[0]}:{self.keyed(*parts)[:40]}"

    async def _window(self, *key: str) -> int:
        """Count one more in the current minute of a window (every instance together).

        Returns:
            The minute's count.
        """
        bucket = str(int(self.clock() // 60))
        return await self.shared.incr(self._shared_key(*key, bucket), 120)

    async def _note(
        self, tg: TurnGuard, control: str, rule: str, action: str, details: dict[str, Any]
    ) -> None:
        key = self._shared_key("noted", tg.application_id, tg.subject or "", control)
        first = await self.shared.set_once(key, "1", 10)
        if not first and action == "logged":
            return
        tg.record(control, rule, action, details=details, direction="abuse")

    def _running_key(self, tg: TurnGuard) -> str:
        return self._shared_key("active", tg.application_id, tg.subject or "")

    async def admit(self, tg: TurnGuard, *, turns_so_far: int | None = None) -> None:
        """Abuse limits of a new turn or run: rate, concurrency, conversation length.

        An enforced limit raises ``GuardRefused`` (429); its event is stored at once.
        """
        p, a = tg.policy, tg.policy.settings.abuse
        if a is None:
            return
        refusal: GuardRefused | None = None
        kind = "run" if tg.channel == "server" else "turn"
        rate = a.runs_per_minute if kind == "run" else a.requests_per_minute
        if p.on("abuse.rate") and rate:
            n = await self._window("abuse", tg.application_id, tg.subject or "", kind)
            if n > rate:
                enforce = p.enforced("abuse.rate")
                await self._note(
                    tg,
                    "abuse.rate",
                    "requests_per_minute",
                    "blocked" if enforce else "logged",
                    {"count": n, "limit": rate},
                )
                if enforce:
                    refusal = GuardRefused(
                        "rate_limited", "Too many requests. Try again in a minute."
                    )
        if refusal is None and p.on("abuse.concurrency") and a.concurrent_turns and kind == "turn":
            # Counted first and read after: turns that start together see each other.
            running = await self.shared.acquire(self._running_key(tg), RUNNING_TTL) - 1
            tg.counted = True
            if running >= a.concurrent_turns:
                enforce = p.enforced("abuse.concurrency")
                await self._note(
                    tg,
                    "abuse.concurrency",
                    "concurrent_turns",
                    "blocked" if enforce else "logged",
                    {"running": running, "limit": a.concurrent_turns},
                )
                if enforce:
                    refusal = GuardRefused(
                        "too_busy", "Too many answers in progress. Wait for one to finish."
                    )
        limit = a.max_turns_per_conversation
        if (
            refusal is None
            and p.on("abuse.length")
            and limit
            and turns_so_far is not None
            and turns_so_far >= limit
        ):
            enforce = p.enforced("abuse.length")
            await self._note(
                tg,
                "abuse.length",
                "max_turns_per_conversation",
                "blocked" if enforce else "logged",
                {"turns": turns_so_far, "limit": limit},
            )
            if enforce:
                refusal = GuardRefused(
                    "conversation_too_long", "This conversation is too long. Start a new one."
                )
        if refusal is not None:
            await self.not_started(tg)
            await tg.flush()
            raise refusal

    async def not_started(self, tg: TurnGuard) -> None:
        """Give back the place of a turn that was admitted and did not start."""
        if tg.counted:
            tg.counted = False
            await self.shared.release(self._running_key(tg))

    async def started(self, tg: TurnGuard) -> None:
        """Count a running turn of the subject (concurrency, every instance together).

        The count expires after ``RUNNING_TTL`` seconds without a new turn, so the turns of an
        instance that died do not hold the subject back for good.
        """
        if not tg.counted:
            await self.shared.acquire(self._running_key(tg), RUNNING_TTL)
            tg.counted = True

    async def finished(self, tg: TurnGuard) -> None:
        """A turn of the subject ended."""
        tg.counted = False
        await self.shared.release(self._running_key(tg))

    async def tool_rate(self, tg: TurnGuard, name: str, settings: Any) -> tp.ToolDecision:
        """Count a tool call against its rate limit.

        Returns:
            The decision.
        """
        rate = tp.rate_for(name, settings)
        if rate is None:
            return tp.ALLOW
        pattern, limit = rate
        n = await self._window(
            "tool", tg.application_id, tg.subject or "", pattern if pattern != "*" else name
        )
        if n > limit:
            return tp.ToolDecision(
                False, "rate", f"{name} was called {n} times this minute (limit {limit})"
            )
        return tp.ALLOW

    async def record_classifier_usage(self, tg: TurnGuard, cid: str, result: Result) -> None:
        """Record a billed classification as usage (kind ``guard``), so caps and reports count it.

        ``input_tokens`` holds the billed text units, ``characters`` the characters sent. Never
        raises: accounting must not fail a turn.
        """
        from evokai.db.repositories import Who
        from evokai.guard.classifiers import PROCESSORS
        from evokai.llm.prices import classifier_cost_micro_usd, guardrail_cost_micro_usd

        try:
            await self.store.usage.record(
                Who(tg.application_id, tg.subject or ""),
                tg.tags,
                agent_name=tg.agent[:80],
                session_id=tg.session_id,
                turn_id=tg.turn_id,
                kind="guard",
                model=cid,
                input_tokens=result.units,
                characters=result.chars,
                cost_micro_usd=guardrail_cost_micro_usd(result.units)
                if cid == "bedrock_guardrails"
                else classifier_cost_micro_usd(PROCESSORS.get(cid, cid), result.units),
                latency_ms=result.latency_ms,
            )
        except Exception as e:
            log.warning("guard_usage_not_recorded", extra={"error": type(e).__name__})

    async def may_read(self, app: Any, classifier: str, text: str) -> None:
        """Read the application's rules on models before a classifier gets a text.

        Args:
            app: The application (None: nobody's, as in a policy tried by hand).
            classifier: Its id.
            text: The text.

        Raises:
            RuntimeError: It has rules, and nothing here reads them.
        """
        if app is None or not getattr(app, "model_rules", None):
            return
        if self.rules is None:
            raise RuntimeError("the rules on models cannot be read")
        from evokai.guard.classifiers import PROCESSORS

        await self.rules.check(app, PROCESSORS.get(classifier, classifier), [text])

    async def store_events(self, rows: Iterable[dict[str, Any]]) -> None:
        """Store events (never raises: a failing store must not fail a turn)."""
        try:
            await self.store.security_events.add_many(list(rows))
        except Exception as e:
            log.warning("security_events_not_stored", extra={"error": type(e).__name__})


def _stored_block(block: Any, scan: Any) -> Any:
    """A content block with its identifiers masked.

    An attachment keeps its id, type and hash (only its name and text are scanned), so it still
    finds its file.

    Returns:
        The block.
    """
    if isinstance(block, dict) and isinstance(block.get("file"), dict):
        f = block["file"]
        out = {**block, "file": {**f, "name": scan(str(f.get("name") or ""))}}
        if block.get("text"):
            out["text"] = scan(block["text"])
        return out
    return pii.transform_any(block, scan)
