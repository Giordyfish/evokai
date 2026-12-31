"""The audit log's hash chain: writers, tampering, retention, erasure (``evokai.audit_chain``)."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

import pytest
import sqlalchemy as sa

from evokai import audit_chain, cli
from evokai.core.util import new_id, utcnow
from evokai.db import models as m
from tests.conftest import Env
from tests.test_call_approvals import ADMIN, _adm, _as, _user

E = m.AuditEntry
WHO = "sso:anna@example.org"


async def _write(env: Env, n: int = 1, actor: str = WHO, app: str | None = "") -> None:
    for i in range(n):
        await env.svc.store.audit.add(
            application_id=env.app_id if app == "" else app,
            actor=actor,
            actor_kind="sso",
            role="owner",
            action="agent.put",
            target=f"desk-{i}",
            before={"n": i, "x": 1.5, "name": "perché"},
            after=None,
            ip="192.0.2.7",
        )


async def _sql(env: Env, statement: Any) -> None:
    """What somebody with the database, and not the key, does."""
    async with env.svc.db.session() as s:
        await s.execute(statement)


async def _kinds(env: Env, expect: str | None = None, app: str | None = "") -> list[Any]:
    r = await env.svc.store.audit.verify(env.app_id if app == "" else app, expect)
    return [(p["kind"], p["seq"]) for p in r.problems]


async def _head(env: Env) -> tuple[int, str]:
    r = await env.svc.store.audit.verify(env.app_id)
    assert r.ok and r.head
    return int(r.head.split(":")[0]), r.head


def _at(env: Env, n: int) -> Any:
    return (E.chain == env.app_id, E.chain_seq == n)


async def test_entries_follow_one_another_in_the_chain_of_their_application(env: Env) -> None:
    start = (await env.svc.store.audit.verify(env.app_id)).checked
    await _write(env, 3)
    await _write(env, 2, app=None)
    mine = await env.svc.store.audit.verify(env.app_id)
    assert mine.ok and mine.checked == start + 3 and mine.last == start + 3
    whole = await env.svc.store.audit.verify(None)
    assert whole.ok and whole.chain == "deployment" and whole.checked >= 2


async def test_several_copies_never_take_the_same_place(env: Env) -> None:
    n, _ = (await _write(env), await _head(env))[1]
    await asyncio.gather(*(_write(env) for _ in range(12)))
    r = await env.svc.store.audit.verify(env.app_id)
    assert r.ok and r.last == n + 12


async def test_two_copies_that_begin_the_same_chain(env: Env) -> None:
    app = new_id()
    await asyncio.gather(*(_write(env, app=app) for _ in range(6)))
    r = await env.svc.store.audit.verify(app)
    assert r.ok and r.checked == 6


@pytest.mark.parametrize(
    "change",
    [
        {"target": "other"},
        {"before": {"n": 1, "x": 1.5}},
        {"after": {"n": 2}},
        {"action": "agent.delete"},
        {"actor": "sso:bruno@example.org"},
        {"ip": "198.51.100.1"},
        {"role": "viewer"},
        {"at": utcnow() - timedelta(days=1)},
        {"chain_person": "0" * 64},
    ],
)
async def test_a_changed_entry_is_found_where_it_is(env: Env, change: dict[str, Any]) -> None:
    await _write(env, 5)
    n, _ = await _head(env)
    await _sql(env, sa.update(E).where(*_at(env, n - 2)).values(**change))
    assert await _kinds(env) == [("changed", n - 2)]


async def test_a_removed_an_added_and_a_moved_entry_are_found(env: Env) -> None:
    await _write(env, 6)
    n, _ = await _head(env)
    await _sql(env, sa.delete(E).where(*_at(env, n - 3)))
    assert ("missing", n - 3) in await _kinds(env)
    # The last ones removed.
    await _sql(env, sa.delete(E).where(E.chain == env.app_id, E.chain_seq >= n - 1))
    assert ("missing", n - 1) in await _kinds(env)


async def test_an_entry_written_by_hand_is_found(env: Env) -> None:
    await _write(env, 2)
    n, _ = await _head(env)
    row = {"id": new_id(), "at": utcnow(), "application_id": env.app_id, "actor": WHO}
    row |= {
        "actor_kind": "sso",
        "action": "agent.put",
        "target": "",
        "ip": "",
        "correlation_id": "",
    }
    await _sql(env, sa.insert(E).values(**row))
    assert await _kinds(env) == [("outside", None)]
    await _sql(env, sa.delete(E).where(E.id == row["id"]))
    await _sql(
        env, sa.insert(E).values(**row, chain=env.app_id, chain_seq=n + 1, chain_mac="0" * 64)
    )
    assert await _kinds(env) == [("beyond_head", n + 1)]
    # And the head moved to include it: its signature does not hold, nor does the entry's.
    c = m.AuditChain
    await _sql(env, sa.update(c).where(c.id == env.app_id).values(seq=n + 1, mac="0" * 64))
    found = {k for k, _ in await _kinds(env)}
    assert "head_changed" in found and found & {"other_key", "changed"}


async def test_an_entry_given_to_another_application_is_found(env: Env) -> None:
    await _write(env, 3)
    n, _ = await _head(env)
    await _sql(env, sa.update(E).where(*_at(env, n - 1)).values(application_id="other"))
    assert await _kinds(env) == [("changed", n - 1)]
    assert ("moved", None) in await _kinds(env, app="other")


async def test_a_log_put_back_to_earlier_needs_the_head_noted_elsewhere(env: Env) -> None:
    await _write(env, 2)
    c = m.AuditChain
    async with env.svc.db.read() as s:
        old = (await s.execute(sa.select(c).where(c.id == env.app_id))).scalar_one()
        kept = {x.name: getattr(old, x.name) for x in c.__table__.columns}
    n, first = await _head(env)
    await _write(env, 3)
    _, last = await _head(env)
    assert await _kinds(env, first) == [] and await _kinds(env, last) == []
    await _sql(env, sa.delete(E).where(E.chain == env.app_id, E.chain_seq > n))
    await _sql(env, sa.update(c).where(c.id == env.app_id).values(**kept))
    assert await _kinds(env) == []  # what the docs say it cannot see
    assert await _kinds(env, last) == [("not_the_noted_head", n + 3)]
    with pytest.raises(ValueError, match="number:mac"):
        await env.svc.store.audit.verify(env.app_id, "nonsense")


async def test_another_key_is_named_and_a_former_signing_key_still_reads(env: Env) -> None:
    await _write(env, 2)
    keys = env.svc.store.audit.keys
    assert isinstance(keys, audit_chain.Keys)
    other = audit_chain.Keys(b"x" * 32)
    r = await audit_chain.verify(env.svc.db, other, env.app_id)
    assert {p["kind"] for p in r.problems} == {"other_key"}
    env.svc.store.audit.keys = audit_chain.Keys(b"x" * 32, (keys.current,))
    await _write(env)
    assert await _kinds(env) == []


# retention


async def test_retention_deletes_from_the_start_and_the_rest_still_holds(env: Env) -> None:
    await _write(env, 6)
    n, noted = await _head(env)
    old = utcnow() - timedelta(days=900)
    # Two old ones, a recent one, then an old one again: the clocks of two copies.
    keys = env.svc.store.audit.keys
    async with env.svc.db.session() as s:
        head = await audit_chain._locked(s, env.app_id, env.app_id)
        rows = (
            (await s.execute(sa.select(E).where(E.chain == env.app_id).order_by(E.chain_seq)))
            .scalars()
            .all()
        )
        prev = audit_chain.START
        for r in rows:
            if (r.chain_seq or 0) <= n - 4 or r.chain_seq == n - 2:
                r.at = old
            r.chain_prev, r.chain_mac = prev, None
            r.chain_mac = prev = audit_chain.mac_of(keys.current, r)
        head.mac = prev
        audit_chain._sign(keys, head)
    assert await _kinds(env) == []
    assert await env.svc.store.audit.purge(400) >= n - 4
    r = await env.svc.store.audit.verify(env.app_id)
    assert r.ok and (r.deleted, r.first, r.checked) == (n - 4, n - 3, 4)
    await _write(env)
    assert await _kinds(env) == [] and await env.svc.store.audit.purge(400) == 0
    assert (n, noted) != await _head(env)


async def test_retention_can_empty_a_chain(env: Env) -> None:
    await _write(env, 2)
    n, _ = await _head(env)
    async with env.svc.db.session() as s:
        future = utcnow() + timedelta(days=1)
        assert await audit_chain.trim(s, env.svc.store.audit.keys, env.app_id, future) == n
    r = await env.svc.store.audit.verify(env.app_id)
    assert r.ok and r.checked == 0 and r.deleted == n
    await _write(env)
    r = await env.svc.store.audit.verify(env.app_id)
    assert r.ok and r.first == n + 1


async def test_entries_from_before_are_counted_apart_and_still_expire(env: Env) -> None:
    app = new_id()
    row = {"application_id": app, "actor": WHO, "actor_kind": "sso", "action": "agent.put"}
    for days in (1, 2, 3):
        at = utcnow() - timedelta(days=days)
        await _sql(env, sa.insert(E).values(id=new_id(), at=at, **row))
    r = await env.svc.store.audit.verify(app)
    assert r.ok and (r.before, r.checked, r.head) == (3, 0, None)
    await _write(env, app=app)
    r = await env.svc.store.audit.verify(app)
    assert r.ok and (r.before, r.checked) == (3, 1)
    await _sql(
        env, sa.delete(E).where(E.application_id == app, E.at < utcnow() - timedelta(days=2))
    )
    assert (await env.svc.store.audit.verify(app)).ok


# a person's erasure


async def test_erasing_who_made_changes_keeps_the_chain_and_is_written_down(env: Env) -> None:
    await _write(env, 2)
    await _write(env, actor="sso:bruno@example.org")
    await _write(env)
    await _write(env, app=None)
    assert await env.svc.store.audit.forget(WHO, "cli") == 4
    assert await env.svc.store.audit.forget(WHO, "cli") == 0
    r = await env.svc.store.audit.verify(env.app_id)
    assert r.ok and r.erased == 3 and (await env.svc.store.audit.verify(None)).ok
    async with env.svc.db.read() as s:
        rows = [*(await s.execute(sa.select(E))).scalars()]
    assert not [x for x in rows if "anna" in str(vars(x))]
    assert len([x for x in rows if x.actor == "sso:bruno@example.org" and x.ip]) == 1
    noted = [x for x in rows if x.action == audit_chain.FORGET and x.application_id == env.app_id]
    assert len(noted) == 1 and len((noted[0].after or {})["entries"]) == 2


async def test_an_erasure_nobody_wrote_down_is_found(env: Env) -> None:
    await _write(env, 2)
    n, _ = await _head(env)
    gone = {"actor": audit_chain.ERASED, "ip": "", "chain_salt": None}
    await _sql(env, sa.update(E).where(*_at(env, n)).values(**gone))
    assert await _kinds(env) == [("erased_unrecorded", n)]


# the console and the command


async def test_a_role_of_the_application_checks_its_own_log(env: Env) -> None:
    await _write(env, 2)
    viewer = await _user(env, "vic", "viewer")
    r = await _as(env, viewer, "audit/verify", method="GET", base=f"{ADMIN}/")
    assert r.status_code == 200 and r.json()["ok"] and "problems" in r.json()
    r = await _as(env, viewer, "audit/verify", method="GET", base="/v1/console/")
    assert r.status_code == 404  # as for every page of the deployment: not theirs to know of
    assert (await env.client.get(f"{ADMIN}/audit/verify")).status_code == 401
    url = f"{ADMIN}/audit/verify"
    r = await env.client.get(url, params={"expect": "x"}, headers=_adm(env))
    assert r.status_code == 400 and r.json()["error"] == "audit_head"
    n, _ = await _head(env)
    await _sql(env, sa.update(E).where(*_at(env, n)).values(target="other"))
    r = await env.client.get(url, headers=_adm(env))
    [p] = r.json()["problems"]
    assert not r.json()["ok"] and (p["kind"], p["seq"]) == ("changed", n)


def test_the_command_asks_before_it_erases(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import io

    monkeypatch.setattr("sys.stdin", io.StringIO("no\n"))
    monkeypatch.setattr("evokai.services.build_services", lambda _s: pytest.fail("ran"))
    assert cli.main(["audit", "forget", WHO]) == 1
    assert "nothing erased" in capsys.readouterr().out
