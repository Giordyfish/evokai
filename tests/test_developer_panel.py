"""The chat's developer panel is allowed by the session token (``developer`` at mint)."""

from evokai.core.security import SessionClaims
from tests.conftest import ORIGIN, Env


async def _allowed(env: Env, token: str) -> bool:
    r = await env.client.get(
        "/agent/v1/session", headers={"Authorization": f"Bearer {token}", "Origin": ORIGIN}
    )
    assert r.status_code == 200, r.text
    return r.json()["developer"]


async def test_only_a_token_minted_for_it_allows_the_panel(env: Env) -> None:
    assert await _allowed(env, (await env.token())["token"]) is False
    assert await _allowed(env, (await env.token(developer=True))["token"]) is True


def test_only_true_counts(env: Env) -> None:
    ring = env.svc.keyring
    claims = {"aud": "a", "sub": "s", "agt": "x", "cid": "c"}
    made: list[SessionClaims] = [
        ring.verify(ring.mint({**claims, "dev": v}, 60)[0]) for v in ("yes", 1, True)
    ]
    assert [c.developer for c in made] == [False, False, True]
