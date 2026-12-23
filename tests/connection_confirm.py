"""The last step of a per-user connection in tests: the code the callback page hands back."""

from __future__ import annotations

import json
import re
from typing import Any

import httpx

from tests.conftest import Env


def page_code(page: str) -> str:
    """The confirmation code in the callback page's script.

    Returns:
        The code.
    """
    found = re.search(r"var m=(\{.*?\}),o=", page)
    assert found, page
    return str(json.loads(found.group(1))["code"])


async def confirm(env: Env, cb: httpx.Response, s: dict[str, str], provider: str) -> Any:
    """Confirm with the session that started the flow, as the browser client does.

    Returns:
        The response of the complete call.
    """
    return await env.client.post(
        f"/agent/v1/session/connections/{provider}/complete",
        json={"code": page_code(cb.text)},
        headers=s,
    )
