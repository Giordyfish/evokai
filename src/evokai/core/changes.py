"""What changed in the console reaches every instance at once.

Each process keeps short caches of the database (which version of an agent is active, an
application's MCP servers, a gateway, the system policy, the modules, the console's sign-on) and
drops its own when it saves a change. ``connect`` tells the other instances too, over
``evokai.core.bus``: they drop theirs in the same moment. Without a shared Redis, or if a message is
lost, the caches still expire on their own after a few seconds, as they always did.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from evokai.services import Services

TOPIC = "changed"


def connect(svc: Services) -> None:
    """Announce this instance's changes, and apply the others'."""

    def tell(what: str, **ids: str) -> None:
        svc.bus.tell(TOPIC, what=what, **ids)

    async def changed(body: dict[str, Any]) -> None:
        await _apply(svc, body)

    svc.agents.announce = lambda app: tell("agents", app=app)
    svc.mcp.announce = lambda app: tell("servers", app=app)
    svc.gateway.announce = lambda gateway: tell("gateway", gateway=gateway)
    svc.auth.announce = lambda: tell("keys")
    svc.bus.on(TOPIC, changed)


def announce(svc: Services, what: str) -> None:
    """Tell the other instances that a deployment setting changed.

    Args:
        svc: The services.
        what: ``policy``, ``modules``, ``sso`` or ``proxy``.
    """
    svc.bus.tell(TOPIC, what=what)


async def _apply(svc: Services, body: dict[str, Any]) -> None:
    what = body["what"]
    if what == "agents":
        svc.agents.drop(body["app"])
    elif what == "servers":
        svc.mcp.drop(body["app"])
    elif what == "gateway":
        svc.gateway.drop(body["gateway"])
    elif what == "keys":
        svc.auth.drop()
    elif what == "policy":
        from evokai import policies

        await policies.load_system(svc.store)
    elif what == "modules":
        from evokai import module_jobs
        from evokai.core import modules

        modules.forget(svc.store)
        if svc.modules_on is not None:  # a process that runs the modules' jobs (not the proxy)
            await module_jobs.apply(svc, await modules.enabled(svc))
    elif what == "proxy":
        from evokai.api.proxy_routes import forget

        forget()
    elif what == "sso":
        from evokai.identity import sso

        sso.forget_metadata()
