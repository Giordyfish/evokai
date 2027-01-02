"""SCIM 2.0 as a company's directory speaks it: resources, filters and patches (RFC 7643, 7644).

Nothing here touches the database. The shapes are those Microsoft Entra ID and Okta document, with
their liberties: operations named ``Add`` and ``Replace``, ``active`` as the text ``"False"``,
several attributes in the value of an operation without a path, members removed by a list or by a
filter in the path.

Evokai keeps little of a person: the user name, the external id, the names, the work e-mail and
whether they are active. Every other attribute a directory sends (titles, phones, managers) is
accepted and not kept, so that a mapping nobody trimmed does not stop the provisioning.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any

from fastapi.responses import JSONResponse

from evokai.core.util import is_email

USER = "urn:ietf:params:scim:schemas:core:2.0:User"
GROUP = "urn:ietf:params:scim:schemas:core:2.0:Group"
ENTERPRISE = "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User"
LIST = "urn:ietf:params:scim:api:messages:2.0:ListResponse"
PATCH = "urn:ietf:params:scim:api:messages:2.0:PatchOp"
ERROR = "urn:ietf:params:scim:api:messages:2.0:Error"
MEDIA = "application/scim+json"

MAX_PAGE = 200
PAGE = 100
MAX_TEXT = 300
MAX_OPERATIONS = 1_000
MAX_MEMBERS = 20_000
MAX_CHANGES = 100_000
"""Members a group change may name in all its operations."""


class ScimError(Exception):
    """A request refused, in SCIM's shape."""

    def __init__(
        self, status: int, detail: str, kind: str = "", headers: dict[str, str] | None = None
    ) -> None:
        """Create it.

        Args:
            status: The HTTP status.
            detail: What is wrong, for who reads the directory's log.
            kind: SCIM's word for it (``uniqueness``, ``invalidFilter``...), when there is one.
            headers: More headers of the answer.
        """
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.kind = kind
        self.headers = headers

    def response(self) -> JSONResponse:
        """The answer.

        Returns:
            It.
        """
        body = {"schemas": [ERROR], "status": str(self.status), "detail": self.detail}
        if self.kind:
            body["scimType"] = self.kind
        return JSONResponse(body, self.status, headers=self.headers, media_type=MEDIA)


def not_found(what: str) -> ScimError:
    """What is asked for is not there.

    Returns:
        The error.
    """
    return ScimError(404, f"{what} not found.")


# People


@dataclass(frozen=True)
class User:
    """What is kept of a person of the directory."""

    user_name: str
    external_id: str | None = None
    display_name: str = ""
    given_name: str = ""
    family_name: str = ""
    formatted: str = ""
    email: str = ""
    """The work e-mail (the primary one, else the first)."""
    active: bool = True

    def addresses(self) -> set[str]:
        """The e-mails that are this person's: the work one, and the user name when it is one.

        Returns:
            Them, in lower case.
        """
        both = (self.email.strip().lower(), self.user_name.strip().lower())
        return {x for x in both if is_email(x)}

    def name(self) -> str:
        """The person's name, as it is shown.

        Returns:
            It, or the user name.
        """
        whole = f"{self.given_name} {self.family_name}".strip()
        return self.display_name or self.formatted or whole or self.user_name


def boolean(value: Any) -> bool:
    """A boolean, also as the text Entra sends.

    Returns:
        It.

    Raises:
        ScimError: It is neither.
    """
    if isinstance(value, list) and len(value) == 1:  # an older shape of Entra's
        value = value[0].get("value") if isinstance(value[0], dict) else value[0]
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in {"true", "false"}:
        return value.strip().lower() == "true"
    raise ScimError(400, "«active» must be true or false.", "invalidValue")


def text(value: Any, name: str) -> str:
    """A text of a resource.

    Returns:
        It, trimmed (empty for null).

    Raises:
        ScimError: It is something else, or too long.
    """
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > MAX_TEXT:
        raise ScimError(
            400, f"«{name}» must be a text of {MAX_TEXT} characters at most.", "invalidValue"
        )
    return value.strip()


def _low(d: dict[str, Any]) -> dict[str, Any]:
    """Attribute names compare without case (RFC 7643, 2.1).

    Returns:
        The dictionary with its keys in lower case.
    """
    return {str(k).lower(): v for k, v in d.items()}


def _work(emails: Any) -> str:
    """The work e-mail of a list of them.

    Returns:
        The primary work one, else a work one, else the primary, else the first.

    Raises:
        ScimError: It is not a list of e-mails.
    """
    if emails is None:
        return ""
    if isinstance(emails, str):
        return text(emails, "emails")
    if isinstance(emails, dict):
        emails = [emails]
    if not isinstance(emails, list) or not all(isinstance(e, dict) for e in emails):
        raise ScimError(400, "«emails» must be a list of e-mails.", "invalidValue")
    rows = [_low(e) for e in emails]
    rows = [e for e in rows if e.get("value")]

    def rank(e: dict[str, Any]) -> tuple[bool, bool]:
        return (str(e.get("type") or "").lower() == "work", e.get("primary") in {True, "true"})

    return text(max(rows, key=rank)["value"], "emails") if rows else ""


SETTERS: dict[str, Callable[[User, Any], User]] = {
    "username": lambda u, v: replace(u, user_name=text(v, "userName")),
    "externalid": lambda u, v: replace(u, external_id=text(v, "externalId") or None),
    "displayname": lambda u, v: replace(u, display_name=text(v, "displayName")),
    "name.givenname": lambda u, v: replace(u, given_name=text(v, "name.givenName")),
    "name.familyname": lambda u, v: replace(u, family_name=text(v, "name.familyName")),
    "name.formatted": lambda u, v: replace(u, formatted=text(v, "name.formatted")),
    "emails": lambda u, v: replace(u, email=_work(v)),
    "active": lambda u, v: replace(u, active=boolean(v)),
}
"""What is kept, by the attribute's path in lower case."""


def _set(u: User, path: str, value: Any) -> User:
    """Change one attribute.

    Returns:
        The person (the same, when the attribute is not kept).
    """
    if path == "name":
        if value is None:
            value = {"givenName": None, "familyName": None, "formatted": None}
        for k, v in _low(value).items() if isinstance(value, dict) else ():
            u = _set(u, f"name.{k}", v)
        return u
    setter = SETTERS.get(path)
    return setter(u, value) if setter else u


def _checked(u: User) -> User:
    if not u.user_name:
        raise ScimError(400, "«userName» is required.", "invalidValue")
    return u


def user_of(body: Any, before: User | None = None) -> User:
    """The person a whole resource describes (create and replace).

    Args:
        body: The request's.
        before: The person as they are, when they are replaced: ``active`` and ``externalId``
            stay theirs when the body does not say them (Okta leaves the second out).

    Returns:
        Them.

    Raises:
        ScimError: It is not a person.
    """
    if not isinstance(body, dict):
        raise ScimError(400, "The body must be a SCIM resource.", "invalidSyntax")
    u = User(user_name="")
    if before is not None:
        u = replace(u, active=before.active, external_id=before.external_id)
    for k, v in _low(body).items():
        u = _set(u, k, v)
    return _checked(u)


# Patches


_PATH = re.compile(
    r"(?:urn:ietf:params:scim:schemas:core:2\.0:(?:User|Group):)?"
    r"(?P<attr>[A-Za-z$][\w$-]*)(?:\[(?P<filter>.*)\])?(?:\.(?P<sub>[A-Za-z$][\w$-]*))?",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Operation:
    """One step of a patch."""

    op: str
    """``add``, ``replace`` or ``remove``."""
    path: str
    """In lower case, without a filter; empty: the attributes are in the value."""
    filter: str
    value: Any


def operations(body: Any) -> list[Operation]:
    """The steps of a ``PATCH``.

    Returns:
        Them, in order.

    Raises:
        ScimError: It is not a patch.
    """
    rows = _low(body).get("operations") if isinstance(body, dict) else None
    if not isinstance(rows, list) or not rows or len(rows) > MAX_OPERATIONS:
        raise ScimError(400, "«Operations» must list the changes.", "invalidSyntax")
    return [_operation(row) for row in rows]


def _operation(row: Any) -> Operation:
    said = _low(row) if isinstance(row, dict) else {}
    op = str(said.get("op") or "").lower()
    if op not in {"add", "replace", "remove"}:
        raise ScimError(400, "«op» must be add, replace or remove.", "invalidSyntax")
    path, value = said.get("path") or "", said.get("value")
    if not isinstance(path, str) or len(path) > 1_000:
        raise ScimError(400, "«path» is not a path.", "invalidPath")
    if not path:
        if op == "remove":
            raise ScimError(400, "A removal needs a path.", "noTarget")
        if not isinstance(value, dict):
            raise ScimError(400, "Without a path the value must be a resource.", "invalidValue")
        return Operation(op, "", "", value)
    if path.lower().startswith("urn:") and not _PATH.fullmatch(path):
        return Operation(op, path.lower(), "", value)  # an extension's: never kept
    found = _PATH.fullmatch(path.strip())
    if found is None:
        raise ScimError(400, f"«{path[:100]}» is not a path.", "invalidPath")
    sub = f".{found['sub']}" if found["sub"] else ""
    return Operation(op, f"{found['attr']}{sub}".lower(), found["filter"] or "", value)


def patched(u: User, steps: list[Operation]) -> User:
    """A person after a patch.

    Returns:
        Them.
    """
    for s in steps:
        if not s.path:
            for k, v in s.value.items():
                u = _one(u, _operation({"op": s.op, "path": str(k), "value": v}))
        else:
            u = _one(u, s)
    return _checked(u)


def _one(u: User, s: Operation) -> User:
    value = None if s.op == "remove" else s.value
    if s.path in {"emails", "emails.value"} and s.filter:
        wanted = [c for c in parse(s.filter) if c.path == "type"]
        if wanted and wanted[0].value.lower() != "work":
            return u  # a home or another address: not kept
        if s.op != "remove" and isinstance(value, str):
            return replace(u, email=text(value, "emails"))
    if s.path == "emails.value":
        return replace(u, email=text(value, "emails"))
    if s.path == "active" and s.op == "remove":
        raise ScimError(400, "«active» cannot be removed.", "mutability")
    return _set(u, s.path, value)


# Groups


@dataclass
class GroupChange:
    """What a patch does to a group."""

    name: str | None = None
    external_id: str | None = None
    replaced: bool = False
    """The members are all replaced (by ``add``, after what else the patch says)."""
    add: list[str] = field(default_factory=list)
    remove: set[str] = field(default_factory=set)


def member_ids(value: Any) -> list[str]:
    """The ids of a list of members.

    Returns:
        Them, once each.

    Raises:
        ScimError: It is not a list of members.
    """
    rows = [] if value is None else value if isinstance(value, list) else [value]
    ids = [_low(r).get("value") if isinstance(r, dict) else r for r in rows]
    if len(ids) > MAX_MEMBERS or not all(isinstance(i, str) and 0 < len(i) <= 100 for i in ids):
        raise ScimError(400, "«members» must list the members by their id.", "invalidValue")
    return list(dict.fromkeys(str(i) for i in ids))


def group_name(value: Any) -> str:
    """A group's name.

    Returns:
        It.

    Raises:
        ScimError: It is empty.
    """
    name = text(value, "displayName")
    if not name:
        raise ScimError(400, "«displayName» is required.", "invalidValue")
    return name


def group_change(steps: list[Operation]) -> GroupChange:
    """What a patch does to a group.

    Returns:
        The change.
    """
    out = GroupChange()
    for s in steps:
        if s.path:
            _group_step(out, s)
        else:
            for k, v in s.value.items():
                _group_step(out, _operation({"op": s.op, "path": str(k), "value": v}))
    return out


def _one_member(said: str) -> list[str]:
    """The member a filter means: ``value eq "<id>"`` and nothing else.

    Returns:
        Their id.

    Raises:
        ScimError: It says something else, which must never be read as everybody.
    """
    conditions = parse(said)
    if len(conditions) != 1 or conditions[0].path != "value" or not conditions[0].value:
        raise ScimError(400, "Members are chosen by «value eq» only.", "invalidFilter")
    return [conditions[0].value]


def _group_step(out: GroupChange, s: Operation) -> None:
    if s.path == "displayname" and s.op != "remove":
        out.name = group_name(s.value)
    elif s.path == "externalid":
        out.external_id = "" if s.op == "remove" else text(s.value, "externalId")
    elif s.path == "members":
        ids = _one_member(s.filter) if s.filter else member_ids(s.value)
        if s.op == "add":
            out.remove -= set(ids)
            out.add = list(dict.fromkeys([*out.add, *ids]))
        elif s.op == "remove" and (s.filter or s.value is not None):  # an empty list: nobody
            gone = set(ids)
            out.remove |= gone
            out.add = [i for i in out.add if i not in gone]
        elif s.op == "replace" and s.filter:
            raise ScimError(400, "Members are added, removed or replaced whole.", "invalidPath")
        else:  # everybody goes, or everybody is replaced
            out.replaced, out.add, out.remove = True, ids, set()
        if len(out.add) + len(out.remove) > MAX_CHANGES:
            raise ScimError(400, f"At most {MAX_CHANGES} members in a request.", "tooMany")


# Filters


@dataclass(frozen=True)
class Condition:
    """``path eq "value"``."""

    path: str
    """In lower case (``emails.value`` whatever way it was written)."""
    value: str


_CONDITION = re.compile(
    r"""\s*(?P<path>[A-Za-z][\w:.$-]*)(?:\[(?P<inner>[^\]]*)\](?:\.(?P<sub>\w+))?)?
        \s+(?P<op>[A-Za-z]{2})\s+(?P<value>"(?:[^"\\]|\\.)*"|true|false)\s*""",
    re.VERBOSE | re.IGNORECASE,
)
_AND = re.compile(r"and\s", re.IGNORECASE)


def parse(said: str) -> list[Condition]:
    """The conditions of a filter, all of them needed.

    Only ``eq`` and ``and`` are understood, which is what directories send: anything else is
    refused, because an answer to another question would be worse.

    Returns:
        Them.
    """
    out, at = [], 0
    refused = ScimError(400, "Only filters with «eq» and «and» are supported.", "invalidFilter")
    if len(said) > 2_000:
        raise refused
    while at < len(said):
        found = _CONDITION.match(said, at)
        if found is None or found["op"].lower() != "eq":
            raise refused
        path = found["path"].lower()
        for urn in (USER, GROUP):
            path = path.removeprefix(f"{urn.lower()}:")
        if found["inner"] is not None:  # emails[type eq "work"].value
            path = f"{path}.{(found['sub'] or 'value').lower()}"
        raw = found["value"]
        value = re.sub(r"\\(.)", r"\1", raw[1:-1]) if raw.startswith('"') else raw.lower()
        out.append(
            Condition({"emails": "emails.value", "members": "members.value"}.get(path, path), value)
        )
        at = found.end()
        if at < len(said):
            joined = _AND.match(said, at)
            if joined is None or joined.end() >= len(said):
                raise refused
            at = joined.end()
    if not out:
        raise refused
    return out


def page(start: str | None, count: str | None) -> tuple[int, int]:
    """Which part of a list is asked for.

    Returns:
        startIndex (from 1) and how many at most.

    Raises:
        ScimError: They are not numbers.
    """
    try:
        first = max(1, int(start)) if start else 1
        many = min(MAX_PAGE, max(0, int(count))) if count else PAGE
    except ValueError:
        raise ScimError(400, "startIndex and count are numbers.", "invalidValue") from None
    return first, many


def listed(rows: list[dict[str, Any]], total: int, first: int) -> dict[str, Any]:
    """A page of a list.

    Returns:
        The ListResponse.
    """
    return {
        "schemas": [LIST],
        "totalResults": total,
        "startIndex": first,
        "itemsPerPage": len(rows),
        "Resources": rows,
    }


def shown(resource: dict[str, Any], only: str | None, without: str | None) -> dict[str, Any]:
    """A resource with the attributes a request asks for.

    Args:
        resource: The resource.
        only: ``attributes``, separated by commas.
        without: ``excludedAttributes``.

    Returns:
        It; ``id`` and ``schemas`` are always there.
    """

    def names(said: str | None) -> set[str]:
        parts = (x.strip().lower().rsplit(":", 1)[-1] for x in (said or "").split(","))
        return {x.split(".")[0] for x in parts if x}

    keep, drop, always = names(only), names(without), {"id", "schemas"}
    return {
        k: v
        for k, v in resource.items()
        if k in always or ((not keep or k.lower() in keep) and k.lower() not in drop)
    }


# What the service can do


def config() -> dict[str, Any]:
    """``/ServiceProviderConfig``.

    Returns:
        It.
    """
    no = {"supported": False}
    return {
        "schemas": ["urn:ietf:params:scim:schemas:core:2.0:ServiceProviderConfig"],
        "patch": {"supported": True},
        "bulk": {**no, "maxOperations": 0, "maxPayloadSize": 0},
        "filter": {"supported": True, "maxResults": MAX_PAGE},
        "changePassword": no,
        "sort": no,
        "etag": no,
        "authenticationSchemes": [
            {
                "type": "oauthbearertoken",
                "name": "Bearer token",
                "description": "The token made in Evokai's console, under Access.",
                "primary": True,
            }
        ],
    }


def resource_types() -> list[dict[str, Any]]:
    """``/ResourceTypes``.

    Returns:
        Users and groups.
    """
    return [
        {
            "schemas": ["urn:ietf:params:scim:schemas:core:2.0:ResourceType"],
            "id": name,
            "name": name,
            "endpoint": f"/{name}s",
            "schema": schema,
        }
        for name, schema in (("User", USER), ("Group", GROUP))
    ]


def _attribute(name: str, kind: str = "string", **more: Any) -> dict[str, Any]:
    return {
        "name": name,
        "type": kind,
        "multiValued": False,
        "required": False,
        "caseExact": False,
        "mutability": "readWrite",
        "returned": "default",
        "uniqueness": "none",
        **more,
    }


def schemas() -> list[dict[str, Any]]:
    """``/Schemas``: only what is kept.

    Returns:
        The schemas of users and groups.
    """
    names = [_attribute(n) for n in ("formatted", "givenName", "familyName")]
    mail = [_attribute("value"), _attribute("type"), _attribute("primary", "boolean")]
    member = [_attribute("value"), _attribute("display", mutability="readOnly")]
    of = {
        USER: [
            _attribute("userName", required=True, uniqueness="server"),
            _attribute("externalId", caseExact=True),
            _attribute("displayName"),
            _attribute("name", "complex", subAttributes=names),
            _attribute("emails", "complex", multiValued=True, subAttributes=mail),
            _attribute("active", "boolean"),
        ],
        GROUP: [
            _attribute("displayName", required=True, uniqueness="server"),
            _attribute("externalId", caseExact=True),
            _attribute("members", "complex", multiValued=True, subAttributes=member),
        ],
    }
    return [
        {
            "schemas": ["urn:ietf:params:scim:schemas:core:2.0:Schema"],
            "id": urn,
            "name": urn.rsplit(":", 1)[-1],
            "attributes": rows,
        }
        for urn, rows in of.items()
    ]
