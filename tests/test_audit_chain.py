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


# tampering, and then the log goes on: nothing it writes may cover what was done


C = m.AuditChain


async def _entry(env: Env, n: int) -> m.AuditEntry:
    async with env.svc.db.read() as s:
        return (await s.execute(sa.select(E).where(*_at(env, n)))).scalar_one()


async def _tamper(env: Env, **values: Any) -> None:
    await _sql(env, sa.update(C).where(C.id == env.app_id).values(**values))


def _forged(env: Env, **values: Any) -> dict[str, Any]:
    row = {"id": new_id(), "at": utcnow(), "application_id": env.app_id, "actor": WHO}
    row |= {"actor_kind": "sso", "action": "agent.put", "target": "", "ip": ""}
    return {**row, "correlation_id": "", **values}


async def test_the_last_entries_removed_and_the_head_moved_back_stay_reported(env: Env) -> None:
    await _write(env, 6)
    n, _ = await _head(env)
    last = await _entry(env, n - 3)
    await _sql(env, sa.delete(E).where(E.chain == env.app_id, E.chain_seq > n - 3))
    await _tamper(env, seq=n - 3, mac=last.chain_mac)
    assert await _kinds(env) == [("head_changed", n - 3)]
    await _write(env, 2)
    # The log goes on, whole from here, and what was done is never covered.
    r = await env.svc.store.audit.verify(env.app_id)
    assert not r.ok and r.last == n - 1
    assert [(p["kind"], p["seq"]) for p in r.problems] == [("head_changed", n - 3)]
    # Nor can the mark be taken away: the head's signature covers it.
    await _tamper(env, marks={})
    await _write(env)
    assert [k for k, _ in await _kinds(env)] == ["head_changed"]


@pytest.mark.parametrize(
    "change",
    [
        {"before": 40},
        {"started_at": utcnow() + timedelta(days=400)},
        {"sig": "0" * 64},
        {"key": "nobody"},
        {"seq": 2**62},
        {"seq": -4},
        {"base_seq": 2**62, "base_mac": "1" * 64},
    ],
)
async def test_any_change_of_the_head_is_marked_when_the_log_goes_on(
    env: Env, change: dict[str, Any]
) -> None:
    await _write(env, 3)
    n, _ = await _head(env)
    await _tamper(env, **change)
    await _write(env, 2)
    r = await env.svc.store.audit.verify(env.app_id)
    kind = "other_key" if "key" in change else "head_changed"
    assert [p["kind"] for p in r.problems] == [kind]
    assert r.last == n + 2 and r.checked == n + 2  # both were written, after the true last one


async def test_the_first_entries_removed_and_the_base_moved_stay_reported(env: Env) -> None:
    await _write(env, 6)
    n, _ = await _head(env)
    base = await _entry(env, n - 3)
    await _sql(env, sa.delete(E).where(E.chain == env.app_id, E.chain_seq <= n - 3))
    await _tamper(env, base_seq=n - 3, base_mac=base.chain_mac)
    await _write(env)
    assert [k for k, _ in await _kinds(env)] == ["head_changed"]


async def test_a_head_that_was_deleted_is_marked_and_the_log_goes_on(env: Env) -> None:
    await _write(env, 3)
    n, _ = await _head(env)
    await _sql(env, sa.delete(C).where(C.id == env.app_id))
    assert [k for k, _ in await _kinds(env)] == ["head_missing"]
    await _write(env)
    r = await env.svc.store.audit.verify(env.app_id)
    assert [p["kind"] for p in r.problems] == ["head_missing"] and r.last == n + 1


async def test_an_entry_put_where_the_next_one_goes_does_not_stop_the_log(env: Env) -> None:
    await _write(env, 2)
    n, _ = await _head(env)
    planted = _forged(env, chain=env.app_id, chain_seq=n + 1, chain_mac="0" * 64)
    planted |= {"chain_key": audit_chain.key_name(env.svc.store.audit.keys.current)}
    await _sql(env, sa.insert(E).values(**planted))
    await _write(env, 2)
    r = await env.svc.store.audit.verify(env.app_id)
    assert {p["kind"] for p in r.problems} == {"beyond_head", "loose"} and r.last == n + 2
    assert [p["id"] for p in r.problems if p["kind"] == "loose"] == [planted["id"]]


@pytest.mark.parametrize("where", ["no chain", "zero", "negative", "no number"])
async def test_an_entry_in_no_place_of_the_chain_is_found_and_retention_goes_on(
    env: Env, where: str
) -> None:
    await _write(env, 3)
    n, _ = await _head(env)
    place: dict[str, Any] = {
        "no chain": {"chain": None, "chain_seq": n + 40},
        "zero": {"chain": env.app_id, "chain_seq": 0},
        "negative": {"chain": env.app_id, "chain_seq": -3},
        "no number": {"chain": env.app_id, "chain_seq": None},
    }[where]
    await _sql(env, sa.insert(E).values(**_forged(env, **place)))
    assert [k for k, _ in await _kinds(env)] == ["loose"]
    async with env.svc.db.session() as s:
        keys = env.svc.store.audit.keys
        soon = utcnow() + timedelta(seconds=1)
        await _sqlin(s, sa.update(E).where(E.chain_seq <= 0).values(at=soon))
        assert await audit_chain.trim(s, keys, env.app_id, utcnow()) >= n
    r = await env.svc.store.audit.verify(env.app_id)
    assert r.deleted == n and (r.ok if where == "no number" else not r.ok)


async def _sqlin(s: Any, statement: Any) -> None:
    await s.execute(statement.execution_options(synchronize_session=False))


# retention


async def test_retention_deletes_from_the_start_and_the_rest_still_holds(env: Env) -> None:
    await _write(env, 6)
    n, noted = await _head(env)
    old = utcnow() - timedelta(days=900)
    # Two old ones, a recent one, then an old one again: the clocks of two copies.
    keys = env.svc.store.audit.keys
    async with env.svc.db.session() as s:
        head = await audit_chain._locked(s, env.svc.store.audit.keys, env.app_id, env.app_id)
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


@pytest.mark.parametrize("change", ["at", "target", "actor", "link"])
async def test_retention_deletes_nothing_when_an_entry_was_changed(env: Env, change: str) -> None:
    await _write(env, 4)
    n, _ = await _head(env)
    old = utcnow() - timedelta(days=900)
    values: dict[str, Any] = {"at": {}, "target": {"target": "x"}, "actor": {"actor": "sso:x@y.z"}}
    values["link"] = {"chain_prev": "0" * 64}
    # Made old, so that the next purge deletes them and signs what is left.
    await _sql(env, sa.update(E).where(E.chain == env.app_id).values(at=old))
    await _sql(env, sa.update(E).where(*_at(env, n)).values(at=old, **values[change]))
    assert await env.svc.store.audit.purge(400) == 0
    r = await env.svc.store.audit.verify(env.app_id)
    assert r.deleted == 0 and r.checked == n and ("changed", n) in await _kinds(env)


async def test_retention_goes_on_past_a_lost_key_and_keeps_a_mark(env: Env) -> None:
    await _write(env, 3)
    n, _ = await _head(env)
    env.svc.store.audit.keys = audit_chain.Keys(b"y" * 32)  # and the former one is lost
    async with env.svc.db.session() as s:
        soon = utcnow() + timedelta(days=1)
        assert await audit_chain.trim(s, env.svc.store.audit.keys, env.app_id, soon) == n
    await _write(env)
    assert [k for k, _ in await _kinds(env)] == ["other_key"]


async def test_no_room_is_left_for_false_entries_from_before_the_chain(env: Env) -> None:
    app = new_id()
    for days in (900, 800, 2):
        at = utcnow() - timedelta(days=days)
        await _sql(env, sa.insert(E).values(**_forged(env, application_id=app, at=at)))
    await _write(env, app=app)
    async with env.svc.db.session() as s:
        keys = env.svc.store.audit.keys
        cutoff = utcnow() - timedelta(days=400)
        assert await audit_chain.trim(s, keys, app, cutoff) == 2
    r = await env.svc.store.audit.verify(app)
    assert r.ok and r.before == 1
    false = _forged(env, application_id=app, at=utcnow() - timedelta(days=1))
    await _sql(env, sa.insert(E).values(**false))
    assert await _kinds(env, app=app) == [("outside", None)]
    # In the place of the true one, but written after the chain began.
    await _sql(
        env,
        sa.delete(E).where(E.application_id == app, E.id != false["id"], E.chain_seq.is_(None)),
    )
    assert await _kinds(env, app=app) == []  # a date from before: nothing is known of those
    await _sql(env, sa.update(E).where(E.id == false["id"]).values(at=utcnow()))
    r = await env.svc.store.audit.verify(app)
    assert [(p["kind"], p["id"]) for p in r.problems] == [("outside", false["id"])]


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
