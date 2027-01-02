"""A ChatGPT login names somebody only when OpenAI signed it."""

from __future__ import annotations

import base64
import json
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from evokai.gateway.proxy import signed
from evokai.gateway.proxy.identity import Key
from evokai.gateway.proxy.signed import Signatures
from tests import proxy_fixtures as fx
from tests.conftest import Env
from tests.test_gateway_proxy import _gate
from tests.test_gateway_proxy_openai import codex_http

OURS, OTHERS = (rsa.generate_private_key(65537, 2048) for _ in range(2))


def _jwk(key: rsa.RSAPrivateKey, kid: str) -> dict[str, Any]:
    made = json.loads(RSAAlgorithm.to_jwk(key.public_key()))
    return {**made, "kid": kid, "alg": "RS256", "use": "sig"}


def _login(key: rsa.RSAPrivateKey = OURS, kid: str = "k1", **more: Any) -> str:
    middle = fx.chatgpt_jwt().split(".")[1]
    claims = json.loads(base64.urlsafe_b64decode(middle + "=" * (-len(middle) % 4)))
    return jwt.encode({**claims, **more}, key, algorithm="RS256", headers={"kid": kid})


class Keys:
    """OpenAI's page of keys."""

    def __init__(self, *kids: str) -> None:
        self.kids, self.asked, self.status = list(kids or ("k1",)), 0, 200

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/.well-known/jwks.json"
        self.asked += 1
        return httpx.Response(self.status, json={"keys": [_jwk(OURS, k) for k in self.kids]})

    def signatures(self) -> Signatures:
        return Signatures(httpx.AsyncClient(transport=httpx.MockTransport(self)))


def _key(token: str) -> Key:
    return Key("openai", "jwt", token)


@pytest.fixture(autouse=True)
def _known_address(monkeypatch: pytest.MonkeyPatch) -> None:
    async def request(http: httpx.AsyncClient, method: str, url: str, **_: Any) -> httpx.Response:
        return await http.request(method, url)

    monkeypatch.setattr(signed.outbound, "request", request)


async def test_only_openais_own_key_makes_a_login() -> None:
    page = Keys()
    check = page.signatures()
    assert await check.check(_key(_login())) == "genuine"
    assert await check.check(_key(_login(exp=1))) == "genuine"  # the provider says if it is over
    assert await check.check(_key(_login(OTHERS))) == "forged"
    assert await check.check(_key(fx.chatgpt_jwt())) == "forged"
    head, _, tail = _login().split(".")
    other = _login(sub="somebody else").split(".")[1]
    assert await check.check(_key(f"{head}.{other}.{tail}")) == "forged"
    hs = jwt.encode({"iss": signed.ISSUER}, "x" * 32, algorithm="HS256", headers={"kid": "k1"})
    assert await check.check(_key(hs)) == "forged"
    assert await check.check(_key(_login(iss="https://elsewhere.example"))) == "unknown"
    assert page.asked == 1


async def test_a_new_key_is_looked_for_but_not_at_every_request() -> None:
    page = Keys()
    check = page.signatures()
    assert await check.check(_key(_login(kid="k1"))) == "genuine"
    page.kids.append("k2")
    for n in range(5):
        assert await check.check(_key(_login(kid="k2", n=n))) == "unknown"
    assert page.asked == 1
    check._asked = None  # some minutes later
    assert await check.check(_key(_login(kid="k2"))) == "genuine"


async def test_without_the_keys_nothing_is_decided() -> None:
    page = Keys()
    page.status = 503
    check = page.signatures()
    for token in (_login(), _login(OTHERS), fx.chatgpt_jwt()):
        assert await check.check(_key(token)) == "unreachable"
    assert page.asked == 1


async def test_a_forged_login_is_nobodys_whatever_the_provider_answers(env: Env) -> None:
    gate = await _gate(env, ("openai",))
    gate.proxy.signatures = Keys().signatures()
    await gate.proxy.refresh()
    good, bad = _login(), _login(OTHERS)
    assert (await gate.send(codex_http("hello", token=good))).verdict is None
    d = await gate.send(codex_http("hello", token=bad))
    assert d.verdict is not None
    await gate.proxy.confirm(codex_http("hello", token=bad))
    d = await gate.send(codex_http("hello", token=bad))
    assert d.verdict is not None
