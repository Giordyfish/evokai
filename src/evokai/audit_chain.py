"""The audit log's hash chain: whether an entry was changed, removed or added behind Evokai's back.

One chain for each application and one for the deployment, because each application chooses how long
its entries are kept: a chain across all of them would break at the first deletion.

```
entry n:  mac = HMAC(key, chain, n, mac of n-1, the entry, commitment to the person)
head:     the last number and mac, the last deleted number and mac, signed too
```

- **Writers.** An entry takes its number with an ``UPDATE`` of the head, in the transaction that
  writes it: the row lock (the database's write lock on SQLite) puts writers and copies in line.
- **Retention** deletes only from the start of a chain, after checking what it deletes, and the head
  remembers where it now begins.
- **A head that was changed** is never signed again as if nothing happened: before every entry its
  signature is checked, and one that does not hold leaves a mark in the head for good.
- **A person's erasure.** The actor and the address are not in the mac themselves: a commitment
  to them is, with a random salt. Erasing them deletes the salt, so nobody can try names against
  the commitment, and writes down which entries were erased. A data subject is only ever in the
  log as a keyed hash, so their erasure changes no entry.
- **Entries from before** have no number. How many there are and when the chain began are in the
  head: one more, or a later one, is a problem.

It shows tampering by whoever can write to the database but does not have ``EVOKAI_HASH_KEY``. It
does not stop them, and it does not show: a change by somebody with the key; a database put back
whole to an earlier moment, unless a head noted elsewhere is given to compare (``expect``); what
was never written.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import re
import secrets
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa

from evokai.core.util import new_id, utcnow
from evokai.db import models as m

log = logging.getLogger("evokai.audit")

DEPLOYMENT = "deployment"
"""The chain of the changes to the deployment itself."""
START = "0" * 64
FORGET = "audit.forget"
ERASED = "erased"
PAGE = 1_000
MAX_PROBLEMS = 50
EXPECT = re.compile(r"^(\d{1,18}):([0-9a-f]{64})$")
MARKS = frozenset({"head_changed", "head_missing", "beyond_head", "other_key"})
"""What a head remembers for good, each with the number it was found at."""
_LAST = 2**53
_SIGNED = ("role", "actor_kind", "action", "target", "before", "after", "correlation_id")


@dataclass(frozen=True)
class Keys:
    """The key that signs, and those that signed before."""

    current: bytes
    previous: tuple[bytes, ...] = ()

    @classmethod
    def of(cls, keyring: Any) -> Keys:
        """The keys of a deployment, from ``EVOKAI_HASH_KEY`` (the signing key when unset).

        Returns:
            Them.
        """
        old = [k for k in keyring._verifying.values() if k != keyring.hash_key]
        return cls(_derive(keyring.hash_key), tuple(_derive(k) for k in old))

    def named(self, name: str | None) -> bytes | None:
        """The key with a name.

        Returns:
            The key, or None when this deployment does not have it.
        """
        return next((k for k in (self.current, *self.previous) if key_name(k) == name), None)


def _derive(secret: str) -> bytes:
    return hashlib.sha256(f"evokai-audit:{secret}".encode()).digest()


def key_name(key: bytes) -> str:
    """A key's name in the log: says which one signed, nothing about it.

    Returns:
        12 hex characters.
    """
    return hashlib.sha256(b"evokai-audit-key:" + key).hexdigest()[:12]


def _mac(key: bytes, *parts: Any) -> str:
    text = json.dumps(parts, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hmac.new(key, text.encode(), hashlib.sha256).hexdigest()


def _utc(value: datetime) -> datetime:
    return (value if value.tzinfo else value.replace(tzinfo=UTC)).astimezone(UTC)


def _at(value: datetime) -> str:
    return _utc(value).isoformat()


def plain(value: Any) -> Any:
    """A value as JSON gives it back, so that what is signed is what is read.

    Returns:
        The value.
    """
    return json.loads(json.dumps(value, default=str))


def person_of(key: bytes, salt: str, actor: str, ip: str) -> str:
    """The commitment to who made a change and from where.

    Returns:
        Hex.
    """
    return _mac(key, "person", salt, actor, ip)


def mac_of(key: bytes, e: m.AuditEntry) -> str:
    """The mac of an entry, from what it says and the mac before it.

    Returns:
        Hex.
    """
    said = [getattr(e, f) for f in _SIGNED]
    head = (e.chain, e.chain_seq, e.chain_prev, e.id, _at(e.at), e.application_id)
    return _mac(key, "entry", *head, *said, e.chain_person)


def head_mac(key: bytes, h: m.AuditChain) -> str:
    """The signature of a head.

    Returns:
        Hex.
    """
    where = (h.id, h.seq, h.mac, h.base_seq, h.base_mac)
    return _mac(key, "head", *where, h.before, _at(h.started_at), h.marks, h.key)


def _head_problem(keys: Keys, h: m.AuditChain) -> str | None:
    """What is wrong with a head's signature.

    Returns:
        ``other_key`` or ``head_changed``; None when it holds.
    """
    key = keys.named(h.key)
    if key is None:
        return "other_key"
    return None if hmac.compare_digest(head_mac(key, h), h.sig) else "head_changed"


def _unsigned(application_id: str | None) -> tuple[Any, ...]:
    """Which entries of an application are from before the chain (or written past it).

    Returns:
        The conditions.
    """
    e = m.AuditEntry
    owner = (
        e.application_id.is_(None) if application_id is None else e.application_id == application_id
    )
    return owner, e.chain_seq.is_(None), e.chain.is_(None)


async def _locked(s: Any, keys: Keys, chain: str, application_id: str | None) -> m.AuditChain:
    """The head of a chain, held until the transaction ends (made the first time).

    A head that was changed behind Evokai's back is never signed again as if nothing happened: the
    log goes on, and the head keeps a mark, signed with it, that every later check reports.

    Returns:
        The head, whose signature holds.
    """
    c, e = m.AuditChain, m.AuditEntry
    # A write first: it takes the row's lock, and on SQLite the database's, before anything is read.
    hold = sa.update(c).where(c.id == chain).values(touched_at=utcnow())
    made = not (await s.execute(hold)).rowcount
    if made:
        s.add(
            c(
                id=chain,
                seq=0,
                mac=START,
                base_seq=0,
                base_mac=START,
                before=0,
                marks={},
                key="",
                sig="",
                started_at=utcnow(),
            )
        )
        await s.flush()
    q = sa.select(c).where(c.id == chain).execution_options(populate_existing=True)
    head = (await s.execute(q)).scalar_one()
    if made:
        q = sa.select(sa.func.count(), sa.func.max(e.at)).where(*_unsigned(application_id))
        head.before, latest = (await s.execute(q)).one()
        if latest is not None:  # the clock of another copy may be a little ahead
            head.started_at = max(_utc(latest), _utc(head.started_at))
    problem = None if made else _head_problem(keys, head)
    q = sa.select(e.id).where(e.chain == chain, e.chain_seq > head.seq).limit(1)
    if problem is None and (await s.execute(q)).first() is not None:
        # Numbers after the last one: with a head just made, the one there was is gone.
        problem = "head_missing" if made else "beyond_head"
    if problem is not None:
        await _go_on(s, keys, head, application_id, problem)
    if made or problem is not None:
        _sign(keys, head)
        await s.flush()
    return head


async def _go_on(
    s: Any, keys: Keys, head: m.AuditChain, application_id: str | None, problem: str
) -> None:
    """Mark a head that does not match its signature or its entries, and find where to go on.

    The entries stay as they are, except those that stand in the way without a valid mac: they
    lose their number (and are reported as ``loose``), or nothing could be written any more.
    """
    e = m.AuditEntry
    log.error("audit_chain_broken", extra={"chain": head.id, "problem": problem})
    kept = head.marks if isinstance(head.marks, dict) else {}
    marks = {k: v for k, v in kept.items() if k in MARKS and isinstance(v, int)}
    if problem != "beyond_head":
        q = sa.select(sa.func.count()).where(*_unsigned(application_id))
        head.before = min(max(head.before, 0), (await s.execute(q)).scalar_one())
        head.started_at = min(_utc(head.started_at), utcnow())
    end = await _end(s, keys, head.id, last=True)
    stop = 0 if end is None else int(end.chain_seq or 0)
    head.marks = {problem: stop if problem == "head_missing" else min(max(head.seq, 0), _LAST)}
    head.marks |= marks
    if end is not None:
        head.seq, head.mac = stop, str(end.chain_mac)
    elif not 0 <= head.seq <= _LAST:
        head.seq, head.mac = 0, START
    await s.execute(
        sa
        .update(e)
        .where(e.chain == head.id, e.chain_seq > head.seq)
        .values(chain_seq=None)
        .execution_options(synchronize_session=False)
    )
    if end is None:
        head.base_seq, head.base_mac = head.seq, head.mac
        return
    q = sa.select(e.chain_prev).where(e.chain == head.id, e.chain_seq == head.base_seq + 1)
    if head.base_seq == stop and head.base_mac == head.mac:
        return
    if (await s.execute(q)).scalar_one_or_none() != head.base_mac:
        first = await _end(s, keys, head.id, last=False) or end
        head.base_seq, head.base_mac = int(first.chain_seq or 1) - 1, str(first.chain_prev)


async def _end(s: Any, keys: Keys, chain: str, *, last: bool) -> m.AuditEntry | None:
    """The last (or first) entry of a chain that is not a false one.

    An entry signed with a key this deployment does not have cannot be told from a true one.

    Returns:
        The entry, or None.
    """
    e = m.AuditEntry
    at = _LAST + 1 if last else 0
    while True:
        q = sa.select(e).where(
            e.chain == chain, e.chain_seq < at if last else e.chain_seq > at, e.chain_seq >= 1
        )
        q = q.order_by(e.chain_seq.desc() if last else e.chain_seq).limit(PAGE)
        rows = list((await s.execute(q)).scalars().all())
        for row in rows:
            key = keys.named(row.chain_key)
            if row.chain_mac and (key is None or mac_of(key, row) == row.chain_mac):
                return row
            at = int(row.chain_seq or 0)
        if len(rows) < PAGE:
            return None


async def append(s: Any, keys: Keys, fields: dict[str, Any]) -> m.AuditEntry:
    """Write an entry at the end of its chain, in the caller's transaction.

    Returns:
        The entry.
    """
    chain = fields.get("application_id") or DEPLOYMENT
    head = await _locked(s, keys, chain, fields.get("application_id"))
    given = {
        "target": "",
        "ip": "",
        "correlation_id": "",
        "role": None,
        **fields,
        "before": plain(fields.get("before")),
        "after": plain(fields.get("after")),
    }
    salt = secrets.token_hex(16)
    number = head.seq + 1
    e = m.AuditEntry(id=new_id(), at=utcnow(), **given)
    e.chain, e.chain_seq, e.chain_prev = chain, number, head.mac
    e.chain_key, e.chain_salt = key_name(keys.current), salt
    e.chain_person = person_of(keys.current, salt, e.actor, e.ip)
    e.chain_mac = mac = mac_of(keys.current, e)
    s.add(e)
    head.seq, head.mac = number, mac
    _sign(keys, head)
    await s.flush()
    return e


def _sign(keys: Keys, head: m.AuditChain) -> None:
    head.key = key_name(keys.current)
    head.sig = head_mac(keys.current, head)


async def outlived(db: Any, application_id: str | None, cutoff: datetime) -> bool:
    """Whether an application has entries older than a moment, in the chain or from before it.

    Asked on its own, before ``trim``: a transaction that reads first and writes later is refused
    by SQLite when another one wrote in between.

    Returns:
        True when it has.
    """
    e = m.AuditEntry
    chain = application_id or DEPLOYMENT
    async with db.read() as s:
        q = sa.select(e.id).where(e.at < cutoff).limit(1)
        for mine in ((e.chain == chain,), _unsigned(application_id)):
            if (await s.execute(q.where(*mine))).first() is not None:
                return True
    return False


async def trim(s: Any, keys: Keys, application_id: str | None, cutoff: datetime) -> int:
    """Delete the entries older than a moment: from the start of the chain, and from before it.

    An entry with an earlier time after a later one (the clocks of two copies differ) waits for
    the one before it. What is about to go is checked first: when an entry was changed (its time,
    to have it deleted) nothing of the chain is deleted, and the check goes on reporting it. An
    entry signed with a key this deployment does not have cannot be checked: it goes, and the head
    keeps a mark.

    Returns:
        How many.
    """
    e = m.AuditEntry
    chain = application_id or DEPLOYMENT
    head = await _locked(s, keys, chain, application_id)
    n = await _trim_before(s, head, application_id, cutoff)
    n += await _trim_chain(s, keys, head, cutoff)
    if n:
        _sign(keys, head)
        await s.flush()
    # Entries that lost their number (``_go_on``).
    loose = sa.delete(e).where(e.chain == chain, e.chain_seq.is_(None), e.at < cutoff)
    r = await s.execute(loose.execution_options(synchronize_session=False))
    return n + int(r.rowcount or 0)


async def _trim_before(
    s: Any, head: m.AuditChain, application_id: str | None, cutoff: datetime
) -> int:
    unsigned = _unsigned(application_id)
    old = sa.delete(m.AuditEntry).where(*unsigned, m.AuditEntry.at < cutoff)
    r = await s.execute(old.execution_options(synchronize_session=False))
    gone = int(r.rowcount or 0)
    if gone:
        # No room is left for others in their place.
        left = (await s.execute(sa.select(sa.func.count()).where(*unsigned))).scalar_one()
        head.before = min(max(head.before - gone, 0), left)
    return gone


async def _trim_chain(s: Any, keys: Keys, head: m.AuditChain, cutoff: datetime) -> int:
    e = m.AuditEntry
    mine = (e.chain == head.id, e.chain_seq > head.base_seq)
    first = sa.select(sa.func.min(e.chain_seq)).where(*mine, e.at >= cutoff)
    keep = (await s.execute(first)).scalar_one_or_none()
    upto = head.seq if keep is None else min(keep - 1, head.seq)
    at, mac, unknown = head.base_seq, head.base_mac, None
    while at < upto:
        q = sa.select(e).where(e.chain == head.id, e.chain_seq > at, e.chain_seq <= upto)
        rows = list((await s.execute(q.order_by(e.chain_seq).limit(PAGE))).scalars().all())
        for row in rows:
            problem = _entry_problem(keys, row)
            if problem == "other_key":
                unknown = unknown or int(row.chain_seq or 0)
            elif problem is not None:
                return 0
            if row.chain_seq != at + 1 or row.chain_prev != mac:
                return 0
            at, mac = at + 1, str(row.chain_mac)
            s.expunge(row)
        if not rows:
            return 0
    if upto <= head.base_seq:
        return 0
    if upto == head.seq and mac != head.mac:
        return 0
    r = await s.execute(
        sa.delete(e).where(*mine, e.chain_seq <= upto).execution_options(synchronize_session=False)
    )
    if unknown is not None:
        head.marks = {"other_key": unknown, **head.marks}
    head.base_seq, head.base_mac = upto, mac
    return int(r.rowcount or 0)


def ranges(numbers: Iterable[int]) -> list[list[int]]:
    """Numbers as ranges, ends included.

    Returns:
        ``[[first, last], ...]``.
    """
    out: list[list[int]] = []
    for n in sorted(numbers):
        if out and n == out[-1][1] + 1:
            out[-1][1] = n
        else:
            out.append([n, n])
    return out


async def chains_of(db: Any, actor: str) -> list[tuple[str, str | None]]:
    """The chains with entries of an actor.

    Returns:
        ``(chain, application id)`` of each, always in the same order.
    """
    e = m.AuditEntry
    async with db.read() as s:
        q = sa.select(e.chain).where(e.actor == actor, e.chain.is_not(None)).distinct()
        names = sorted((await s.execute(q)).scalars().all())
    return [(c, None if c == DEPLOYMENT else c) for c in names]


async def forget(
    s: Any, keys: Keys, chains: list[tuple[str, str | None]], actor: str, by: str
) -> int:
    """Erase who made some changes, and from where, leaving what was changed.

    Args:
        s: The session, in a transaction.
        keys: The keys.
        chains: The chains with entries of theirs (``chains_of``).
        actor: The actor exactly as the log names it (``sso:<e-mail>``).
        by: Who erases.

    Returns:
        How many entries.
    """
    e = m.AuditEntry
    gone = {"actor": ERASED, "ip": ""}
    n = 0
    for chain, application_id in chains:
        await _locked(s, keys, chain, application_id)
        mine = (e.chain == chain, e.actor == actor)
        numbered = sa.select(e.chain_seq).where(*mine, e.chain_seq.is_not(None))
        numbers = (await s.execute(numbered)).scalars().all()
        if not numbers:
            continue
        change = sa.update(e).where(*mine).values(**gone, chain_salt=None)
        await s.execute(change.execution_options(synchronize_session=False))
        n += len(numbers)
        await append(
            s,
            keys,
            {
                "application_id": application_id,
                "actor": by,
                "actor_kind": "cli",
                "action": FORGET,
                "after": {"entries": ranges(numbers)},
            },
        )
    r = await s.execute(
        sa
        .update(e)
        .where(e.actor == actor)
        .values(**gone)
        .execution_options(synchronize_session=False)
    )
    return n + int(r.rowcount or 0)


# verification


def _entry_problem(keys: Keys, row: m.AuditEntry) -> str | None:
    """What is wrong with an entry by itself.

    Returns:
        ``other_key`` or ``changed``; None when it is as it was written.
    """
    key = keys.named(row.chain_key)
    if key is None:
        return "other_key"
    if not hmac.compare_digest(mac_of(key, row), str(row.chain_mac)):
        return "changed"
    if row.chain_salt is None:
        same = row.actor == ERASED and not row.ip
    else:
        same = person_of(key, row.chain_salt, row.actor, row.ip) == row.chain_person
    return None if same else "changed"


@dataclass
class Report:
    """What a check of one chain found."""

    chain: str
    checked: int = 0
    first: int | None = None
    last: int | None = None
    head: str | None = None
    """``number:mac`` of the last entry: noted elsewhere, it shows a log put back to earlier."""
    before: int = 0
    """Entries from before the chain: nothing is known of them."""
    deleted: int = 0
    """The number up to which retention deleted."""
    erased: int = 0
    problems: list[dict[str, Any]] = field(default_factory=list)
    """``kind``, ``seq`` (where) and ``id`` (which entry), at most ``MAX_PROBLEMS``."""

    @property
    def ok(self) -> bool:
        """Whether nothing is wrong.

        Returns:
            True when intact.
        """
        return not self.problems

    def found(self, kind: str, seq: int | None = None, ident: str | None = None) -> None:
        """Write down a problem."""
        if len(self.problems) < MAX_PROBLEMS:
            self.problems.append({"kind": kind, "seq": seq, "id": ident})

    def view(self) -> dict[str, Any]:
        """The report as JSON.

        Returns:
            Its fields, and ok.
        """
        return {
            "chain": self.chain,
            "ok": self.ok,
            "checked": self.checked,
            "first": self.first,
            "last": self.last,
            "head": self.head,
            "beforeChain": self.before,
            "deletedUpTo": self.deleted,
            "erased": self.erased,
            "problems": self.problems,
        }


async def chains(db: Any) -> list[str]:
    """Every chain there is, the deployment's first.

    Returns:
        Their names.
    """
    async with db.read() as s:
        names = (await s.execute(sa.select(m.AuditChain.id))).scalars().all()
    return [DEPLOYMENT, *sorted(x for x in names if x != DEPLOYMENT)]


async def verify(
    db: Any, keys: Keys, application_id: str | None, expect: str | None = None
) -> Report:
    """Check a chain from its start to its head.

    Args:
        db: The database.
        keys: The keys.
        application_id: The application; None: the deployment's chain.
        expect: A head noted earlier (``number:mac``) that must still be in the chain.

    Returns:
        The report.

    Raises:
        ValueError: ``expect`` is not a head.
    """
    wanted = EXPECT.match(expect.strip()) if expect else None
    if expect and wanted is None:
        raise ValueError("a head is number:mac, as a check prints it")
    for _ in range(3):
        report, was = await _verify(db, keys, application_id, wanted)
        if report.ok or {p["kind"] for p in report.problems} == {"not_the_noted_head"}:
            return report
        async with db.read() as s:
            c = m.AuditChain
            q = sa.select(c.base_seq, c.seq).where(c.id == report.chain)
            now = (await s.execute(q)).first()
            if (tuple(now) if now else None) == was:
                return report
        # Retention or an erasure changed the chain while it was read: look again.
    return report


async def _verify(
    db: Any, keys: Keys, application_id: str | None, wanted: re.Match[str] | None
) -> tuple[Report, tuple[int, int] | None]:
    c, e = m.AuditChain, m.AuditEntry
    chain = application_id or DEPLOYMENT
    out = Report(chain)
    owner = (
        e.application_id.is_(None) if application_id is None else e.application_id == application_id
    )
    async with db.read() as s:
        head = (await s.execute(sa.select(c).where(c.id == chain))).scalar_one_or_none()
        unsigned = _unsigned(application_id)
        out.before = (await s.execute(sa.select(sa.func.count()).where(*unsigned))).scalar_one()
        # An entry moved to another application, or whose chain was renamed, is in neither.
        stray = sa.select(e.id).where(owner, e.chain_seq.is_not(None), e.chain != chain).limit(1)
        if (lost := (await s.execute(stray)).scalar_one_or_none()) is not None:
            out.found("moved", None, lost)
        # A number without a chain, or a chain without a number: in no place at all.
        nowhere = sa.or_(
            sa.and_(owner, e.chain_seq.is_not(None), e.chain.is_(None)),
            sa.and_(e.chain == chain, e.chain_seq.is_(None)),
        )
        q = sa.select(e.id).where(nowhere).limit(1)
        if (lost := (await s.execute(q)).scalar_one_or_none()) is not None:
            out.found("loose", None, lost)
        if head is None:
            some = sa.select(e.id).where(e.chain == chain).limit(1)
            if (await s.execute(some)).first() is not None or wanted is not None:
                out.found("head_missing")
            return out, None
        if (problem := _head_problem(keys, head)) is not None:
            out.found(problem, head.seq)
        for kind, seq in head.marks.items() if isinstance(head.marks, dict) else ():
            if kind in MARKS and kind != problem:
                out.found(kind, seq)
        q = sa.select(e.id).where(*unsigned, e.at > head.started_at).limit(1)
        late = (await s.execute(q)).scalar_one_or_none()
        if late is not None or out.before > head.before:
            out.found("outside", None, late)
        q = sa.select(e.chain_seq, e.id).where(e.chain == chain, e.chain_seq <= head.base_seq)
        if (low := (await s.execute(q.limit(1))).first()) is not None:
            out.found("loose", *low)
        out.deleted, out.head = head.base_seq, f"{head.seq}:{head.mac}" if head.seq else None
        prev, at = head.base_mac, head.base_seq
        erased: dict[int, str] = {}
        noted: list[list[int]] = []
        seen: str | None = head.base_mac if wanted and int(wanted[1]) == head.base_seq else None
        while at < head.seq:
            q = (
                sa
                .select(e)
                .where(e.chain == chain, e.chain_seq > at, e.chain_seq <= head.seq)
                .order_by(e.chain_seq)
                .limit(PAGE)
            )
            rows = list((await s.execute(q)).scalars().all())
            s.expunge_all()
            if not rows:
                break
            if wanted:
                number = int(wanted[1])
                seen = next((x.chain_mac for x in rows if x.chain_seq == number), seen)
            # The signatures of a page take a while: the others' requests go on meanwhile.
            await asyncio.to_thread(_check_page, out, keys, rows, (prev, at), erased, noted)
            prev, at = str(rows[-1].chain_mac), int(rows[-1].chain_seq or 0)
            out.last = at
        if at != head.seq:
            out.found("missing", at + 1)
        elif prev != head.mac:
            out.found("head_changed", head.seq)
        q = sa.select(e.id).where(e.chain == chain, e.chain_seq > head.seq).limit(1)
        extra = (await s.execute(q)).scalar_one_or_none()
        if extra is not None:
            q = sa.select(c.seq).where(c.id == chain)
            if (await s.execute(q)).scalar_one_or_none() == head.seq:
                out.found("beyond_head", head.seq + 1, extra)
    out.erased = len(erased)
    for n, ident in erased.items():
        if not any(a <= n <= b for a, b in noted):
            out.found("erased_unrecorded", n, ident)
    if wanted and int(wanted[1]) >= head.base_seq and seen != wanted[2]:
        out.found("not_the_noted_head", int(wanted[1]))
    return out, (head.base_seq, head.seq)


def _check_page(
    out: Report,
    keys: Keys,
    rows: list[m.AuditEntry],
    last: tuple[str, int],
    erased: dict[int, str],
    noted: list[list[int]],
) -> None:
    """Check some entries in a row, after the ``last`` one's mac and number."""
    prev, at = last
    for row in rows:
        n = int(row.chain_seq or 0)
        if n != at + 1:
            out.found("missing", at + 1)
        elif row.chain_prev != prev:
            out.found("link", n, row.id)
        _check(out, keys, row, erased, noted)
        out.first = out.first or n
        out.checked += 1
        prev, at = str(row.chain_mac), n


def _check(
    out: Report, keys: Keys, row: m.AuditEntry, erased: dict[int, str], noted: list[list[int]]
) -> None:
    """Check one entry against its own mac."""
    n = int(row.chain_seq or 0)
    if (problem := _entry_problem(keys, row)) is not None:
        out.found(problem, n, row.id)
        return
    if row.chain_salt is None:
        erased[n] = row.id
    if row.action == FORGET and isinstance(row.after, dict):
        noted += [x for x in row.after.get("entries") or [] if isinstance(x, list) and len(x) == 2]
