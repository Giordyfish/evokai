"""Rotating the deployment's keys: encryption keys with ``evokai rekey``, signing keys with key ids
and verify-only previous keys, keyed hashes that outlive both."""

from __future__ import annotations

import logging

import jwt
import pytest
import sqlalchemy as sa
from cryptography.fernet import Fernet

from evokai.core.config import Settings
from evokai.core.errors import ConfigError, Unauthorized
from evokai.core.security import Keyring, key_id
from evokai.db import models as m
from evokai.identity import console
from evokai.privacy import subject_key
from evokai.rekey import rekey
from tests.conftest import Env

OLD_SIGNING = "old-signing-key-" + "o" * 32
NEW_SIGNING = "new-signing-key-" + "n" * 32
OLD_FERNET = Fernet.generate_key().decode()
NEW_FERNET = Fernet.generate_key().decode()


def _keyring(**kw: object) -> Keyring:
    return Keyring(Settings(**kw))  # ty: ignore[invalid-argument-type]


def test_key_lists_are_read_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVOKAI_ENCRYPTION_KEYS", f"{NEW_FERNET}, {OLD_FERNET}")
    monkeypatch.setenv("EVOKAI_SIGNING_KEYS_PREVIOUS", f'["{OLD_SIGNING}"]')
    s = Settings()
    assert s.encryption_keys == [NEW_FERNET, OLD_FERNET]
    assert s.signing_keys_previous == [OLD_SIGNING]


def test_the_first_encryption_key_encrypts_and_every_one_decrypts() -> None:
    old = _keyring(encryption_key=OLD_FERNET, signing_key=OLD_SIGNING)
    stored = old.encrypt("mcp-secret")
    both = _keyring(encryption_keys=[NEW_FERNET, OLD_FERNET], signing_key=NEW_SIGNING)
    assert both.decrypt(stored) == "mcp-secret"
    fresh = both.encrypt("new-secret")
    assert _keyring(encryption_keys=[NEW_FERNET]).decrypt(fresh) == "new-secret"
    # The single key of before still decrypts next to a list (as its last key).
    kept = _keyring(encryption_keys=[NEW_FERNET], encryption_key=OLD_FERNET)
    assert kept.decrypt(stored) == "mcp-secret"
    assert kept.decrypt(kept.encrypt("x")) == "x"
    assert _keyring(encryption_keys=[NEW_FERNET]).decrypt(kept.encrypt("x")) == "x"


def test_a_secret_no_key_decrypts_is_logged_and_counted(caplog: pytest.LogCaptureFixture) -> None:
    stored = _keyring(encryption_key=OLD_FERNET).encrypt("mcp-secret")
    new = _keyring(encryption_keys=[NEW_FERNET])
    with caplog.at_level(logging.ERROR, logger="evokai.security"):
        assert new.decrypt(stored) is None
    assert new.decrypt_failures == 1
    assert any(r.getMessage() == "decrypt_failed" for r in caplog.records)
    assert "mcp-secret" not in caplog.text


def test_tokens_carry_a_key_id_and_previous_keys_still_verify() -> None:
    old = _keyring(signing_key=OLD_SIGNING)
    token, _, _ = old.mint({"aud": "app", "sub": "u1", "agt": "a", "cid": "c"}, 300)
    assert jwt.get_unverified_header(token)["kid"] == key_id(OLD_SIGNING)
    rotated = _keyring(
        signing_key=NEW_SIGNING, signing_keys_previous=[OLD_SIGNING], hash_key=OLD_SIGNING
    )
    assert rotated.verify(token).subject == "u1"
    fresh, _, _ = rotated.mint({"aud": "app", "sub": "u2"}, 300)
    assert jwt.get_unverified_header(fresh)["kid"] == key_id(NEW_SIGNING)
    assert rotated.verify(fresh).subject == "u2"
    # Once the old key is dropped, what it signed is refused; so is a token from an unknown key.
    with pytest.raises(Unauthorized):
        _keyring(signing_key=NEW_SIGNING).verify(token)
    stranger = _keyring(signing_key="another-key-" + "x" * 32)
    with pytest.raises(Unauthorized):
        rotated.verify(stranger.mint({"aud": "app", "sub": "u3"}, 300)[0])
    # A token from before key ids (no kid) is tried with each key.
    legacy = jwt.encode(
        {"iss": "evokai", "aud": "app", "sub": "u4", "iat": 1, "exp": 4_000_000_000, "jti": "j"},
        OLD_SIGNING,
        algorithm="HS256",
    )
    assert rotated.verify(legacy).subject == "u4"
    # The console's cookie follows the same keys.
    login = console.ConsoleLogin("op", None, 4_000_000_000, key_id="fp")
    cookie = console.issue(old, login)
    assert console.read(rotated, cookie).kind == "op"


def test_keyed_hashes_outlive_a_rotation_of_the_signing_key() -> None:
    before = _keyring(signing_key=OLD_SIGNING)
    rotated = _keyring(
        signing_key=NEW_SIGNING, signing_keys_previous=[OLD_SIGNING], hash_key=OLD_SIGNING
    )
    assert subject_key(rotated.hash_key, "app", "ada") == subject_key(before.hash_key, "app", "ada")
    with pytest.raises(ConfigError, match="EVOKAI_HASH_KEY"):
        _keyring(
            production=True,
            signing_key=NEW_SIGNING,
            signing_keys_previous=[OLD_SIGNING],
            encryption_key=NEW_FERNET,
        )


def test_signed_links_from_a_previous_key_stay_valid() -> None:
    old = _keyring(signing_key=OLD_SIGNING)
    sig = old.mac("knowledge-file:d1:99")[:40]
    rotated = _keyring(signing_key=NEW_SIGNING, signing_keys_previous=[OLD_SIGNING])
    assert rotated.mac_matches("knowledge-file:d1:99", sig, 40)
    assert not _keyring(signing_key=NEW_SIGNING).mac_matches("knowledge-file:d1:99", sig, 40)


async def test_rekey_encrypts_every_stored_secret_with_the_new_key(env: Env) -> None:
    old = _keyring(encryption_key=OLD_FERNET)
    await env.svc.store.mcp_servers.put(
        env.app_id,
        "billing",
        url="https://billing.example/mcp",
        auth="secret",
        secret_encrypted=old.encrypt("mcp-secret"),
        timeout_seconds=30,
        tool_prefix="",
        connector=None,
        config=None,
    )
    app = await env.svc.store.applications.get(env.app_id)
    assert app is not None
    await env.svc.store.applications.update(
        env.app_id, defaults={**(app.defaults or {}), "cost_alert_secret": old.encrypt("hook")}
    )
    await env.svc.store.console_settings.put(
        "sso", {"issuer": "https://idp.example", "client_secret_encrypted": old.encrypt("cs")}, "t"
    )
    stranger = _keyring(encryption_key=Fernet.generate_key().decode()).encrypt("lost")
    await env.svc.store.mcp_servers.put(
        env.app_id,
        "lost",
        url="https://lost.example/mcp",
        auth="secret",
        secret_encrypted=stranger,
        timeout_seconds=30,
        tool_prefix="",
        connector=None,
        config=None,
    )
    new_key = Fernet.generate_key().decode()
    rotated = _keyring(encryption_keys=[new_key, OLD_FERNET])
    # A dry run changes nothing.
    dry = await rekey(env.svc.db, rotated, dry_run=True)
    assert dry.rotated >= 3
    report = await rekey(env.svc.db, rotated)
    assert report.rotated == dry.rotated
    assert (
        len(report.unreadable) == 1
        and "evokai_mcp_servers.secret_encrypted" in report.unreadable[0]
    )
    only_new = _keyring(encryption_keys=[new_key])
    async with env.svc.db.session() as db:
        servers = {
            s.name: s for s in (await db.execute(sa.select(m.McpServerRecord))).scalars().all()
        }
        app_row = await db.get(m.Application, env.app_id)
        sso = await db.get(m.ConsoleSetting, "sso")
    assert only_new.decrypt(servers["billing"].secret_encrypted or "") == "mcp-secret"
    assert servers["lost"].secret_encrypted == stranger  # left as it was
    assert app_row is not None and only_new.decrypt(app_row.defaults["cost_alert_secret"]) == "hook"
    assert sso is not None and only_new.decrypt(sso.value["client_secret_encrypted"]) == "cs"
