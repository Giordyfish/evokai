"""The AI services people meet on the web, and which of them are blocked.

``ai_services.json`` lists them: what each is for, the company behind it, the country that company
is based in, and its domains (each covers its subdomains). The country says whose law the company
answers to first; it does not say where a person's data is processed.

A choice (:class:`AiBlocks`) blocks by group (every service, a region, a kind) or one by one, with
exceptions. It names groups, not domains, so a service added to the catalogue later follows it.
Three rules keep it from breaking what works:

- what Evokai reads is never blocked here: its own rules decide there;
- the services of the providers in use (``spare``) are not among «the others»: a group never blocks
  them, naming one does;
- what programs are built on (the ``developer`` kind alone: model APIs, model hosts) is blocked only
  by its own kind or one by one.

The company proxy (``evokai.gateway.proxy``) and Evokai Desktop (``evokai.desktop.others``) apply
it: the PAC file sends the domains of the blocked services to an address that refuses them. No TLS
is opened, so it needs no certificate.

The domains start from two public lists, checked and completed by hand: ``category-ai-cn`` and
``category-ai-!cn`` of v2fly/domain-list-community (MIT) and nullgen-inc/ai-blocklist (CC0-1.0).
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Annotated, Any, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field

from evokai.core.errors import BadRequest

Region = Literal["cn", "eu", "us", "other"]
Kind = Literal[
    "chat",
    "search",
    "writing",
    "images",
    "voice",
    "meetings",
    "coding",
    "agents",
    "companions",
    "developer",
]
REGIONS: tuple[str, ...] = get_args(Region)
KINDS: tuple[str, ...] = get_args(Kind)
"""In the order the console shows them. ``images`` is pictures and video, ``voice`` is speech and
music, ``companions`` is characters to talk to."""
DEVELOPER = "developer"
EU = frozenset(
    "AT BE BG CY CZ DE DK EE ES FI FR GR HR HU IE IT LT LU LV MT NL PL PT RO SE SI SK"
    " IS LI NO".split()
)
"""The European Union, and the three countries of the European Economic Area with the same data
protection law."""
SETTING = "block_ais"
"""The key of a choice in a gateway's settings, in the ``proxy`` setting and on a computer."""
ENTRY = "ai:"
"""How the attempts on a service are counted beside those on the listed sites."""

ServiceId = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")]


@dataclass(frozen=True)
class Service:
    """A service of the catalogue."""

    id: str
    name: str
    company: str
    country: str
    """Where the company is based (ISO 3166)."""
    kinds: tuple[str, ...]
    domains: tuple[str, ...]
    provider: str | None = None
    """The provider of Evokai's own that it is (``evokai.gateway.proxy.catalogue``), if any."""

    @property
    def region(self) -> str:
        """The part of the world whose law its company answers to first."""
        if self.country in EU:
            return "eu"
        return {"CN": "cn", "HK": "cn", "US": "us"}.get(self.country, "other")

    @property
    def infrastructure(self) -> bool:
        """Whether only programs use it."""
        return self.kinds == (DEVELOPER,)

    def view(self) -> dict[str, Any]:
        """What the console shows.

        Returns:
            id, name, company, country, region, kinds, domains, provider.
        """
        return {
            "id": self.id,
            "name": self.name,
            "company": self.company,
            "country": self.country,
            "region": self.region,
            "kinds": list(self.kinds),
            "domains": list(self.domains),
            "provider": self.provider,
        }


@cache
def catalogue() -> dict[str, Service]:
    """Every service, by id.

    Returns:
        Them, in the file's order.
    """
    rows = json.loads(Path(__file__).with_name("ai_services.json").read_text(encoding="utf-8"))
    return {
        r["id"]: Service(
            r["id"],
            r["name"],
            r["company"],
            r["country"],
            tuple(r["kinds"]),
            tuple(r["domains"]),
            r.get("provider"),
        )
        for r in rows
    }


class AiBlocks(BaseModel):
    """Which AI services are blocked."""

    model_config = ConfigDict(extra="forbid")
    all: bool = False
    """Every service but those in use and what programs are built on."""
    regions: list[Region] = Field(default_factory=list, max_length=len(REGIONS))
    kinds: list[Kind] = Field(default_factory=list, max_length=len(KINDS))
    services: list[ServiceId] = Field(default_factory=list, max_length=1000)
    """Blocked one by one."""
    allowed: list[ServiceId] = Field(default_factory=list, max_length=1000)
    """Never blocked, whatever the groups say."""

    def stored(self) -> dict[str, Any]:
        """The choice as it is kept: each name once, in the catalogue's order.

        Returns:
            It; a service both blocked and allowed is allowed.
        """
        allowed = set(self.allowed)
        named = set(self.services) - allowed
        return {
            "all": self.all,
            "regions": [r for r in REGIONS if r in self.regions],
            "kinds": [k for k in KINDS if k in self.kinds],
            "services": [i for i in catalogue() if i in named],
            "allowed": [i for i in catalogue() if i in allowed],
        }


def unknown(choice: AiBlocks) -> list[str]:
    """The services a choice names that the catalogue does not have.

    Returns:
        Their ids.
    """
    return sorted({*choice.services, *choice.allowed} - set(catalogue()))


def checked(choice: AiBlocks) -> dict[str, Any]:
    """A choice somebody saves.

    Returns:
        It, as it is kept.

    Raises:
        BadRequest: It names a service the catalogue does not have (``ai_service_unknown``).
    """
    if missing := unknown(choice):
        raise BadRequest(
            f"Unknown AI service: {', '.join(missing)[:200]}.", code="ai_service_unknown"
        )
    return choice.stored()


def of(raw: Any) -> AiBlocks:
    """A choice as it was kept, or as another version of Evokai sent it.

    A word this version does not know is left out; the rest holds.

    Returns:
        The choice (nothing blocked when it is not one).
    """
    raw = raw if isinstance(raw, Mapping) else {}

    def known(key: str, words: Iterable[str]) -> list[Any]:
        said = raw.get(key)
        said = said if isinstance(said, list) else []
        return [w for w in words if w in said]

    return AiBlocks(
        all=raw.get("all") is True,
        regions=known("regions", REGIONS),
        kinds=known("kinds", KINDS),
        services=known("services", catalogue()),
        allowed=known("allowed", catalogue()),
    )


def chosen(settings: Any, stored: Any) -> AiBlocks:
    """What the company proxy blocks: the console's choice when it has one, else the environment's.

    Args:
        settings: The deployment's settings (``EVOKAI_PROXY_BLOCK_AIS``).
        stored: The ``proxy`` console setting, or None.

    Returns:
        The choice.
    """
    if isinstance(stored, Mapping) and isinstance(stored.get(SETTING), Mapping):
        return of(stored[SETTING])
    return of(getattr(settings, "proxy_block_ais", None))


def blocked(
    choice: AiBlocks, *, read: Iterable[str] = (), spare: Iterable[str] = ()
) -> frozenset[str]:
    """The services a choice blocks.

    Args:
        choice: The choice.
        read: Evokai's providers whose traffic it reads: never blocked here.
        spare: Evokai's providers in use: blocked only by name.

    Returns:
        Their ids.
    """
    reading, using = set(read), set(spare)
    regions, kinds = set(choice.regions), set(choice.kinds)
    named, allowed = set(choice.services), set(choice.allowed)

    def holds(s: Service) -> bool:
        if s.id in allowed or (s.provider and s.provider in reading):
            return False
        if s.id in named:
            return True
        if s.provider and s.provider in using:
            return False
        if s.infrastructure:
            return DEVELOPER in kinds
        return choice.all or s.region in regions or not kinds.isdisjoint(s.kinds)

    return frozenset(s.id for s in catalogue().values() if holds(s))


class Blocks:
    """The domains of some blocked services, for matching a host: the longest name wins."""

    def __init__(self, ids: Iterable[str] = ()) -> None:
        """Index the domains.

        A domain of a service that is not blocked, under one that is, stays open.
        """
        self.ids = frozenset(ids)
        every = {d: s for s in catalogue().values() for d in s.domains}
        self._services = {d: s for d, s in every.items() if s.id in self.ids}
        opened = {
            d
            for d, s in every.items()
            if s.id not in self.ids and any(p in self._services for p in _parents(d))
        }
        self.domains: dict[str, bool] = {
            d: d in self._services for d in every if d in self._services or d in opened
        }
        """Each domain, and whether it is refused (else it goes direct)."""

    def __bool__(self) -> bool:
        """Whether something is blocked.

        Returns:
            True when it is.
        """
        return bool(self._services)

    def match(self, host: str) -> Service | None:
        """The blocked service a host belongs to.

        Returns:
            It, or None.
        """
        host = host.lower().rstrip(".")
        name = next((d for d in (host, *_parents(host)) if d in self.domains), "")
        return self._services.get(name)


def _parents(name: str) -> list[str]:
    """The names above a name (``a.b.c``: ``b.c``, ``c``).

    Returns:
        Them, the longest first.
    """
    labels = name.split(".")
    return [".".join(labels[i:]) for i in range(1, len(labels))]
