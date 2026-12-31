"""The person's own words on their computer: always to hide, and never to hide.

They are kept where the person's keys are, in a file only they can read (``profile``): not in the
gateway's policy, whose versions are kept and which a company's server knows. The guard has them in
memory (``Guard.words``), nothing logs them, and the record only counts them.

On a computer that follows a company, the company's rules win: what it never hides stays as written,
and the person's own list of what never to hide waits until they leave. Their words to hide hold,
because they only add; the company is not told about them.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from evokai import policies
from evokai.core.errors import BadRequest
from evokai.db import models as m
from evokai.desktop import profile
from evokai.gateway import rules
from evokai.guard import SecurityPolicy
from evokai.guard.words import LONGEST, MOST, SHORTEST, Words, clean, same

KEPT = "words"


@dataclass
class Own:
    """The words of the person at this computer."""

    desk: Any

    def kept(self) -> Words:
        """The words as the person wrote them.

        Returns:
            Them.
        """
        said = profile.read(self.desk.home).get(KEPT)
        said = said if isinstance(said, dict) else {}

        def read(name: str) -> tuple[str, ...]:
            found = said.get(name)
            return tuple(w for w in found if isinstance(w, str)) if isinstance(found, list) else ()

        return Words(read("hide"), read("never"))

    async def hold(self, gw: m.Application) -> None:
        """Give the words that hold now to the guard."""
        await self._adopt(gw)
        words = self.kept()
        if self.desk.company.rules is not None:
            pii = rules.policy(self.desk.svc.guard, gw).settings.pii
            words = Words(words.hide).but((pii.model.keep if pii and pii.model else None) or ())
        self.desk.svc.guard.words = words or None

    async def _adopt(self, gw: m.Application) -> None:
        """Take the words never to hide that an older version kept in the policy."""
        if self.desk.company.rules is not None:
            return  # the policy of now is the company's
        policy = SecurityPolicy.model_validate(gw.security or {})
        model = policy.pii.model if policy.pii else None
        if model is None or not model.keep:
            return
        words = self.kept()
        taken = {same(w) for w in (*words.hide, *words.never)}
        more = [w for w in _once(model.keep) if same(w) not in taken]
        self._write(words.hide, (*words.never, *more))
        said = policy.stored() or {}
        del said["pii"]["model"]["keep"]
        content = policies.PolicyContent(
            security=SecurityPolicy.model_validate(said), data_protection=None
        )
        await policies.save_application(
            self.desk.svc, gw, content, by="desktop", force=True, parts=("security",)
        )
        self.desk.svc.gateway.forget(gw.id)

    def _write(self, hide: Iterable[str], never: Iterable[str]) -> None:
        profile.write(self.desk.home, **{KEPT: {"hide": list(hide), "never": list(never)}})

    async def choose(self, hide: list[str], never: list[str]) -> None:
        """Keep the person's words. What never to hide is refused where a company decides it.

        Args:
            hide: Always to hide.
            never: Never to hide (the same as now on a computer that follows a company).

        Raises:
            BadRequest: A word too short to be looked for, too many of them, or one in both lists.
        """
        hide, never = _once(hide), _once(never)
        before = self.kept()
        if never != list(before.never):
            self.desk.company.deciding()
        # What is kept already may come from a version with other limits: it holds nobody up.
        for word in (
            *(w for w in hide if w not in before.hide),
            *(w for w in never if w not in before.never),
        ):
            if len(word) > LONGEST or sum(c.isalnum() for c in word) < SHORTEST:
                raise BadRequest(
                    f"A word needs {SHORTEST} letters or digits, and {LONGEST} characters at most.",
                    code="word_length",
                )
        if len(hide) > max(MOST, len(before.hide)) or len(never) > max(MOST, len(before.never)):
            raise BadRequest(f"{MOST} words for each list at most.", code="too_many_words")
        if {same(w) for w in hide} & {same(w) for w in never}:
            raise BadRequest("The same word is in both lists.", code="word_twice")
        self._write(hide, never)
        await self.hold(await self.desk._gateway())

    def view(self) -> dict[str, Any]:
        """The lists, for the Protection page.

        Returns:
            hide, never.
        """
        words = self.kept()
        return {"hide": list(words.hide), "never": list(words.never)}


def _once(words: Iterable[str]) -> list[str]:
    """The words, clean, each one once.

    Returns:
        Them, in their order.
    """
    out: dict[str, str] = {}
    for word in words:
        if tidy := clean(word):
            out.setdefault(same(tidy), tidy)
    return list(out.values())
