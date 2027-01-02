"""What follows here from what a company's directory says (SCIM, ``evokai.api.scim_routes``).

- **Who somebody is.** A person of the directory is a console user when the identity provider
  vouches for it: the directory's external id is their id there (``sub``, or Microsoft's ``oid``),
  or the provider said their e-mail is verified and it is the directory's. An e-mail nobody
  verified links nobody, also where the sign-in accepts one (``unverified_email``). They are a
  gateway person by the work e-mail the gateway's operators gave the key.
- **Somebody leaves.** Their console logins, the conversations and turns that run with them, their
  gateway keys with their computers and apps, and the answers being streamed to them all end, and
  signing in again is refused, also after the directory deleted them. If the directory brings them
  back they may sign in; a revoked key stays revoked.
- **Never through the directory.** It gives nobody a role: those come from the sign-in and its
  rules. It does not undo what an owner did by hand (a disabled console user stays disabled). And
  it cannot lock everybody out: the last way into the console, a deployment owner where no operator
  key is set, keeps the console alone, and the console says so.
- **Groups** give the profiles of a gateway (``evokai.gateway.profiles``). Once the directory
  provisions groups, they count for its people instead of those of their sign-in.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from typing import Any
from urllib.parse import urlsplit

import sqlalchemy as sa
from pydantic import BaseModel, Field

from evokai.assistant import delegation
from evokai.core.errors import Conflict
from evokai.core.util import is_email
from evokai.db import models as m
from evokai.gateway import ending
from evokai.identity import directory, made_keys, sso
from evokai.identity.directory_store import user_of
from evokai.privacy import Who, revoke_sessions
from evokai.shared_pages import policy as pages

log = logging.getLogger("evokai.directory")

SETTING = "scim"
"""The console setting with the tokens and the switch."""
SAID = "scim"
"""Who said a person's groups (``ApiKey.directory``)."""
MAX_OPENED = 50
MICROSOFT = (
    "login.microsoftonline.com",
    "login.microsoftonline.us",
    "login.partner.microsoftonline.cn",
    "sts.windows.net",
    ".ciamlogin.com",
)
"""The issuers whose ``oid`` is the person's id in the directory: elsewhere it is a claim like
another, which a person might write."""


class Token(BaseModel):
    """A directory's token (never its secret)."""

    id: str
    prefix: str
    hash: str
    groups: bool = True
    """Whether it may provision groups too."""
    by: str = ""
    created_at: str = ""
    ends_at: float | None = None
    """When a replaced one stops working (epoch seconds)."""


class Setup(BaseModel):
    """How the directory is connected."""

    tokens: list[Token] = Field(default_factory=list)
    only: bool = False
    """Only people of the directory may sign in with single sign-on."""


async def setup(store: Any) -> Setup:
    """How the directory is connected.

    Returns:
        It.
    """
    return Setup.model_validate(await store.console_settings.get(SETTING) or {})


def ids(claims: dict[str, Any]) -> list[str]:
    """The ids an ID token gives a person that a directory may know them by.

    Returns:
        ``sub``, and ``oid`` when Microsoft says it.
    """
    out = [str(claims.get("sub") or "")]
    if (oid := object_id(claims)) is not None:
        out.append(oid)
    return [x for x in out if x]


def object_id(claims: dict[str, Any]) -> str | None:
    """Microsoft's id of the person.

    Returns:
        It, or None from another provider.
    """
    host = (urlsplit(str(claims.get("iss") or "")).hostname or "").lower()
    ours = any(host == h or (h.startswith(".") and host.endswith(h)) for h in MICROSOFT)
    oid = claims.get("oid")
    return oid[:100] if ours and isinstance(oid, str) and oid else None


def verified_email(claims: dict[str, Any]) -> str | None:
    """The e-mail, only when the provider itself says it is verified.

    Returns:
        It in lower case, or None.
    """
    email = claims.get("email")
    if claims.get("email_verified") is not True or not isinstance(email, str):
        return None
    return email.strip().lower()[:320] or None


async def vouched_email(svc: Any, user: m.ConsoleUser | None) -> str | None:
    """The address of a console user as somebody vouches for it.

    Returns:
        The one the provider verified, the one the company's directory has for them, or the one
        the provider gave when the deployment says it trusts those; None for an address anybody
        could have written.
    """
    if user is None:
        return None
    if user.verified_email:
        return user.verified_email
    row = await svc.store.directory.user(user.directory_id) if user.directory_id else None
    if row is not None and row.email:
        return row.email
    cfg, _ = await sso.configured(svc.store, svc.settings, svc.keyring)
    return user.email or None if cfg is not None and cfg.unverified_email else None


async def console_ids(svc: Any, user: m.ConsoleUser) -> frozenset[str]:
    """Who a console user is, to compare with who asked (``evokai.guard.approvers``).

    Returns:
        Their ids, hashed. An address nobody vouches for is an id like any other: it can show
        that two people are the same one, never that they are not.
    """
    return svc.approvals.identities.of(user.sub, user.email, email=await vouched_email(svc, user))


# Signing in


async def admit(svc: Any, claims: dict[str, Any], *, console: bool) -> m.DirectoryUser | None:
    """Let somebody who signed in with the provider go on, unless the directory says no.

    Args:
        svc: Services.
        claims: The verified ID token's.
        console: They are going to the console, not to a gateway's pages.

    Returns:
        The person of the directory they are, or None when it does not know them.

    Raises:
        SsoError: The directory deactivated them (``left``), or only its people may sign in
            (``not_in_directory``).
    """
    row = await svc.store.directory.known(ids(claims), verified_email(claims), svc.keyring.hash_key)
    if row is None:
        if not (await setup(svc.store)).only or (console and await _last_owner(svc, claims)):
            return None
        raise sso.SsoError("not_in_directory")
    if row.active or (console and row.console_kept):
        return row
    if console and await _last_owner(svc, claims):
        await svc.store.directory.keep_console(row.id)
        return row
    raise sso.SsoError("left")


def same_person(row: m.DirectoryUser, key: m.ApiKey, claims: dict[str, Any]) -> bool:
    """Whether a gateway key found by e-mail is of the person the provider's ids say.

    An e-mail nobody verified may be anybody's: it never gives somebody another's key.

    Args:
        row: The person of the directory who signed in.
        key: The key.
        claims: The verified ID token's.

    Returns:
        True for a key already theirs, or that nobody has and whose e-mail is an address the
        directory gives them, or that the provider itself verified.
    """
    if key.directory_id is not None:
        return key.directory_id == row.id
    theirs = user_of(row).addresses() if row.deleted_at is None else set()
    return address_of(key.label, key.email) in {*theirs, verified_email(claims)} - {None}


def address_of(label: str, email: str | None) -> str | None:
    """The e-mail a gateway key is known by.

    Returns:
        Its own, else its label when that is one; None when it has none.
    """
    said = (email or label).strip().lower()
    return said if is_email(said) else None


async def _last_owner(svc: Any, claims: dict[str, Any]) -> bool:
    """Whether somebody who signs in is a deployment owner already, and the only way in.

    Returns:
        True for them alone.
    """
    user = await svc.store.console_users.by_subject(str(claims["iss"]), str(claims["sub"]))
    return user is not None and _owns(user) and not await _way_in(svc, {user.id})


def _owns(user: m.ConsoleUser) -> bool:
    return not user.disabled and (user.roles or {}).get("*") == "owner"


async def _way_in(svc: Any, but: set[str]) -> bool:
    """Whether somebody else can still own the deployment.

    Args:
        svc: Services.
        but: Console users that do not count.

    Returns:
        True with an operator key, or another owner who may sign in with the provider of now.
    """
    if svc.settings.operator_key:
        return True
    cfg, _ = await sso.configured(svc.store, svc.settings, svc.keyring)
    only = (await setup(svc.store)).only
    for user in await svc.store.console_users.all():
        if user.id in but or not _owns(user) or (cfg is not None and user.issuer != cfg.issuer):
            continue
        if only and user.directory_id is None:
            continue
        if await svc.store.directory.allows(user.directory_id):
            return True
    return False


async def entry(svc: Any, user: m.ConsoleUser) -> tuple[str, bool]:
    """Whether a console user may sign in now, as far as Evokai decides it.

    Returns:
        ``open``, ``disabled``, ``left`` or ``not_in_directory``, and whether the directory let
        them go and the console alone was left to them.
    """
    row = await svc.store.directory.user(user.directory_id) if user.directory_id else None
    kept = row is not None and not row.active and bool(row.console_kept)
    if user.disabled:
        return "disabled", kept
    if user.directory_id and (row is None or not (row.active or kept)):
        return "left", kept
    if not user.directory_id and (await setup(svc.store)).only:
        return "not_in_directory", kept
    return "open", kept


async def roles_gone(svc: Any, claims: dict[str, Any]) -> None:
    """Somebody the provider vouches for signed in and has no role any more.

    The roles of their last sign-in also hold where they are not there to sign in: what they
    share, what they approve from a channel. The last way into the console keeps its own.

    Args:
        svc: Services.
        claims: The verified ID token's.
    """
    user = await svc.store.console_users.by_subject(str(claims["iss"]), str(claims["sub"]))
    if user is None or not user.roles or (_owns(user) and not await _way_in(svc, {user.id})):
        return
    await svc.store.console_users.no_roles(user.id)
    await svc.auth.forget_user(user.id)


async def signed_in(svc: Any, user: m.ConsoleUser, row: m.DirectoryUser | None) -> None:
    """Remember which person of the directory a console user is, once they signed in."""
    if row is not None and user.directory_id != row.id:
        await svc.store.directory.link_console(user.id, row.id)
    if _owns(user):
        await settle(svc)


# Following the directory


async def follow(svc: Any, row: m.DirectoryUser) -> dict[str, Any]:
    """Make everything here agree with what the directory says of a person now.

    It may be done again: what is already so stays.

    Args:
        svc: Services.
        row: The person, as they were just stored.

    Returns:
        What it touched, for the audit log: consoleUsers, keysRevoked, consoleKept, and the keys
        of applications they made, which go on working (``made_keys.Made.noted``).
    """
    store = svc.store
    cfg, _ = await sso.configured(store, svc.settings, svc.keyring)
    users = await store.directory.console_of(row, cfg.issuer if cfg else None)
    for user in users:
        if user.directory_id != row.id:
            await store.directory.link_console(user.id, row.id)
    keys = await _keys(svc, row)
    out: dict[str, Any] = {"consoleUsers": len(users)}
    if row.active:
        for user in users:
            await svc.auth.forget_user(user.id)
        await share_groups(svc, user_ids=[row.id])
        await settle(svc)
        await svc.auth.forget_cached_keys()
        return out
    mine = {u.id for u in users}
    if any(_owns(u) for u in users) and not await _way_in(svc, mine):
        await store.directory.keep_console(row.id)
        log.warning("directory_kept_last_owner", extra={"person": row.id[:8]})
        out["consoleKept"] = True
    else:
        await store.directory.unkeep(row.id)
        for user in users:
            await end_console(svc, user.id)
    out |= _noted((await made_keys.of(store, sorted(mine))).values())
    await _off_pages(svc, row)
    out["keysRevoked"] = sum([await ending.revoke(svc, k) for k in keys])
    await svc.auth.forget_cached_keys()  # also what each instance knew of their e-mail
    return out


async def _off_pages(svc: Any, row: m.DirectoryUser) -> None:
    """End a person's visits to the pages shared with who signs in.

    A deleted person's addresses are gone: their visits end with their cookie, within hours.
    """
    emails = sorted(user_of(row).addresses()) if row.deleted_at is None else []
    for page in await svc.store.shared_pages.with_sign_in() if emails else ():
        for email in emails:
            visitor = pages.subject(page.id, email)
            who = Who(page.application_id, visitor)
            await revoke_sessions(svc.store, who, svc.keyring.hash_key)
            await svc.auth.forget_revocation(page.application_id, visitor)


def _noted(made: Iterable[made_keys.Made]) -> dict[str, Any]:
    whole = made_keys.Made()
    for x in made:
        whole.keys += x.keys
        whole.gateway += x.gateway
    return whole.noted()


async def _keys(svc: Any, row: m.DirectoryUser) -> list[m.ApiKey]:
    """A person's live gateway keys, linked to them.

    Returns:
        The keys.
    """
    found = {k.id: k for k in await svc.store.directory.keys_of(row.id)}
    for email in sorted(user_of(row).addresses()) if row.deleted_at is None else ():
        for key in await svc.store.applications.gateway_keys_at(email):
            if key.directory_id is None:
                await svc.store.directory.link_key(key.id, row.id)
                found[key.id] = key
    return list(found.values())


def _opened_at(user_id: str) -> str:
    return f"console:opened:{user_id}"


async def opened(svc: Any, user_id: str, conversation_id: str) -> None:
    """Remember for a while a conversation a console user opened to try an agent.

    Its token ends with their access; this is to stop also the turn that is running.
    """
    before = json.loads(await svc.shared.get(_opened_at(user_id)) or "[]")
    now = [*[x for x in before if x != conversation_id][-MAX_OPENED + 1 :], conversation_id]
    ttl = svc.settings.session_token_max_ttl + 600
    await svc.shared.set(_opened_at(user_id), json.dumps(now), ttl)


async def end_console(svc: Any, user_id: str) -> None:
    """End a console user's logins, and the conversations and turns that run with them."""
    await svc.auth.forget_user(user_id)
    tried = json.loads(await svc.shared.get(_opened_at(user_id)) or "[]")
    await end_login(svc, delegation.login_subject("sso", user_id, None), tried)


async def end_login(svc: Any, subject: str, tried: list[str] | None = None) -> None:
    """End what a console login began in the assistant: its sessions and the running turns.

    Args:
        svc: Services.
        subject: The login's (``delegation.login_subject``).
        tried: Other conversations it opened, to stop too.
    """
    s = m.Session
    async with svc.store.db.session() as db:
        q = sa.select(s.id, s.application_id).where(s.subject == subject)
        rows = (await db.execute(q)).all()
    for app_id in {r.application_id for r in rows}:
        await revoke_sessions(svc.store, Who(app_id, subject), svc.keyring.hash_key)
        await svc.auth.forget_revocation(app_id, subject)
    await svc.turns.stop([*(r.id for r in rows), *(tried or [])], "revoked")


async def settle(svc: Any) -> None:
    """Take the console from who was left it only as the last way in, once there is another."""
    for row in await svc.store.directory.kept():
        users = [u for u in await svc.store.console_users.all() if u.directory_id == row.id]
        if await _way_in(svc, {u.id for u in users}):
            await svc.store.directory.unkeep(row.id)
            for user in users:
                await end_console(svc, user.id)


# Gateway people


async def free(svc: Any, email: str | None, but: str | None = None) -> None:
    """Refuse an address that is another live gateway key's, as its e-mail or as its label.

    Args:
        svc: Services.
        email: The address (``address_of``).
        but: The key that is changed.

    Raises:
        Conflict: Somebody has it, on this gateway or another (``email_taken``).
    """
    if email and any(k.id != but for k in await svc.store.applications.gateway_keys_at(email)):
        raise Conflict(
            "This e-mail already has a live gateway key: a person belongs to one gateway.",
            code="email_taken",
        )


async def still_free(svc: Any, key_id: str, email: str | None) -> None:
    """After a key was stored with an address: of two stored together, only the first stays.

    The other one is revoked, and refused as ``free`` does.
    """
    if not email:
        return
    first = next(iter(await svc.store.applications.gateway_keys_at(email)), None)
    if first is None or first.id == key_id:
        return
    if (key := await svc.store.applications.key(key_id)) is not None:
        await ending.revoke(svc, key)
    await free(svc, email, key_id)


async def may_move(svc: Any, key: m.ApiKey, email: str | None) -> None:
    """Refuse to hand the key of somebody the directory knows to somebody it does not.

    Who had it still holds its secret, and the directory would no longer say when they leave.

    Raises:
        Conflict: The new address is nobody's in the directory (``other_person``).
    """
    if key.directory_id is None or not email:
        return
    if await svc.store.directory.known((), email, svc.keyring.hash_key) is None:
        raise Conflict(
            "This key belongs to a person of the company's directory, and the directory does not "
            "know the new e-mail. Make a new key for who has it.",
            code="other_person",
        )


async def may_join(svc: Any, email: str | None) -> None:
    """Refuse a gateway key for somebody the directory deactivated.

    Raises:
        Conflict: They left (``left``).
    """
    if email and await left(svc, email):
        raise Conflict("The company's directory deactivated this person.", code="left")


async def left(svc: Any, email: str) -> bool:
    """Whether the directory deactivated or deleted who has this e-mail.

    Returns:
        True when it did.
    """
    row = await svc.store.directory.known((), email, svc.keyring.hash_key)
    return row is not None and not row.active


async def joined(svc: Any, key_id: str, email: str | None) -> None:
    """Link a gateway key that was just given an e-mail to its person, with their groups.

    Raises:
        Conflict: They left while the key was being given: it is revoked (``left``).
    """
    row = await svc.store.directory.known((), email, svc.keyring.hash_key) if email else None
    if row is not None and not row.active:
        if (key := await svc.store.applications.key(key_id)) is not None:
            await ending.revoke(svc, key)
        raise Conflict("The company's directory deactivated this person.", code="left")
    key = await svc.store.applications.key(key_id)
    if key is not None and key.directory and key.directory_id != (row.id if row else None):
        await svc.store.applications.place_key(key_id, None)  # the groups of who had it before
    await svc.store.directory.link_key(key_id, row.id if row is not None else None)
    if row is not None:
        await share_groups(svc, user_ids=[row.id])


async def share_groups(
    svc: Any, *, user_ids: list[str] | None = None, gateway_id: str | None = None
) -> None:
    """Give gateway people the groups the directory puts them in now.

    Args:
        svc: Services.
        user_ids: Only these people of the directory.
        gateway_id: Only the people of this gateway.
    """
    store = svc.store
    provisioned = await store.directory.has_groups()
    changed = False
    for key in await store.directory.linked_keys(user_ids=user_ids, gateway_id=gateway_id):
        before = key.directory or {}
        if not provisioned and before.get("from") != SAID:
            continue  # what their sign-in said counts
        mine = await _groups_now(svc, key)
        if mine is None or (
            mine == list(before.get("groups") or []) and before.get("from") == SAID
        ):
            continue
        # Two changes at once: who writes last reads again after writing, so what stays is never
        # what the other one read before its own change.
        while mine is not None:
            await store.applications.place_key(key.id, directory.said(mine, SAID))
            now = await _groups_now(svc, key)
            mine = now if now != mine else None
        changed = True
    if changed:
        await svc.auth.forget_cached_keys()


async def _groups_now(svc: Any, key: m.ApiKey) -> list[str] | None:
    """The groups a gateway person gets profiles by, as the directory has them at this moment.

    A profile names a group by its id or its name. A group called like another one's id does not
    stand in for it: whoever may name a group would choose the rules that hold for them.

    Returns:
        Them; None when the gateway is not there any more.
    """
    gw = await svc.store.applications.get(key.application_id)
    return None if gw is None else await groups_for(svc, gw, key.directory_id)


async def groups_for(svc: Any, gw: m.Application, user_id: str | None) -> list[str]:
    """The groups of a person of the directory that count on a gateway (``_groups_now``).

    Returns:
        Them.
    """
    rows = await svc.store.directory.groups_of(user_id)
    taken = await svc.store.directory.ids_like([r.name for r in rows])
    names = []
    for r in rows:
        if taken.get(r.name_key, {r.id}) <= {r.id}:
            names.append(r.name)
        if r.external_id:
            names.append(r.external_id)
    return directory.kept(gw, names)
