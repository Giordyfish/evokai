"""The gateway proxy's site list: hosts outside the catalogue, blocked or passed unread.

Validation and matching, the PAC, the proxy's decisions and counts, the console route (owners
only, the console over the environment), and end to end through the real engine.
"""

from __future__ import annotations

import asyncio
import ssl
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from evokai.gateway.proxy import catalogue, sites, status
from evokai.gateway.proxy.catalogue import Host
from evokai.gateway.proxy.sites import SiteError, SiteList, normalise, parse
from tests.conftest import Env
from tests.proxy_harness import proxy_ca
from tests.test_gateway_proxy import OP, Gate, _gate, stack

PROXY = "/agent/v1/admin/proxy"


@pytest.fixture
async def gate(env: Env) -> Gate:
    return await _gate(env)


# Validation and normalisation


def test_a_site_is_normalised() -> None:
    assert normalise("Chat.Example.COM.") == Host("chat.example.com")
    assert normalise("  *.Example.org ") == Host("example.org", wildcard=True)
    assert normalise("bücher.example") == Host("xn--bcher-kva.example")
    assert normalise("xn--bcher-kva.example") == Host("xn--bcher-kva.example")


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ("", "proxy_site_invalid"),
        ("localhost", "proxy_site_invalid"),
        ("https://chat.example.com/", "proxy_site_invalid"),
        ("chat.example.com:443", "proxy_site_invalid"),
        ("a..example.com", "proxy_site_invalid"),
        ("-bad.example.com", "proxy_site_invalid"),
        ("under_score.example.com", "proxy_site_invalid"),
        ("chat.*.example.com", "proxy_site_invalid"),
        ("*", "proxy_site_invalid"),
        ("1.2.3", "proxy_site_invalid"),
        ("x" * 64 + ".example.com", "proxy_site_invalid"),
        ("203.0.113.7", "proxy_site_ip"),
        ("[2001:db8::1]", "proxy_site_ip"),
        ("2001:db8::1", "proxy_site_ip"),
        ("*.com", "proxy_site_suffix"),
        ("*.co.uk", "proxy_site_suffix"),
        ("*.com.au", "proxy_site_suffix"),
        ("*.github.io", "proxy_site_suffix"),
    ],
)
def test_a_bad_site_is_refused_with_its_code(raw: str, code: str) -> None:
    with pytest.raises(SiteError) as e:
        normalise(raw)
    assert e.value.code == code


def test_a_wildcard_under_a_country_code_company_is_allowed() -> None:
    # Only the obvious public suffixes are refused: a company's own domain is not one.
    assert normalise("*.example.co.uk") == Host("example.co.uk", wildcard=True)
    assert normalise("co.uk") == Host("co.uk")  # exact: it covers nothing else


@pytest.mark.parametrize(
    "raw",
    [
        "claude.ai",
        "API.Anthropic.com",
        "x.claudeusercontent.com",
        "*.claudeusercontent.com",
        "*.a.claudeusercontent.com",
        "*.anthropic.com",  # covers api.anthropic.com and the tunnelled assets
        "*.claude.ai",  # covers downloads.claude.ai
        "downloads.claude.ai",
        "chatgpt.com",
        "api.githubcopilot.com",
        "*.githubcopilot.com",
        "*.github.com",
        "*.githubusercontent.com",
        "evokai.check",
    ],
)
def test_a_site_of_the_catalogue_is_blocked_only_while_nobody_reads_it(raw: str) -> None:
    served = ["anthropic", "openai", "github"]
    for item, more in (
        ({"host": raw, "action": "pass"}, {}),
        ({"host": raw, "action": "block"}, {"served": served}),
    ):
        with pytest.raises(SiteError) as e:
            parse([item], strict=True, **more)
        assert e.value.code == "proxy_site_catalogue"
    block = [{"host": raw, "action": "block"}]
    assert len(parse(block, strict=False)) == (raw != "evokai.check")
    if raw != "evokai.check":
        [site] = parse(block, strict=True)
        assert parse(block, strict=True, served=served, kept=[site.entry]) == [site]


def test_the_list_refuses_duplicates_bad_actions_and_too_many() -> None:
    with pytest.raises(SiteError) as e:
        parse(
            [{"host": "Chat.Example.com", "action": "block"}, {"host": "chat.example.com."}],
            strict=True,
        )
    assert e.value.code == "proxy_site_action"
    with pytest.raises(SiteError) as e:
        parse(
            [
                {"host": "Chat.Example.com", "action": "block"},
                {"host": "chat.example.com.", "action": "pass"},
            ],
            strict=True,
        )
    assert e.value.code == "proxy_site_duplicate"
    # An exact name and the wildcard over it are two sites.
    both = parse(
        [{"host": "example.com", "action": "block"}, {"host": "*.example.com", "action": "block"}],
        strict=True,
    )
    assert [s.entry for s in both] == ["example.com", "*.example.com"]
    many = [{"host": f"s{i}.example.com", "action": "block"} for i in range(sites.MAX_SITES + 1)]
    with pytest.raises(SiteError) as e:
        parse(many, strict=True)
    assert e.value.code == "proxy_sites_too_many"
    with pytest.raises(SiteError) as e:
        parse({"host": "x"}, strict=True)
    assert e.value.code == "proxy_sites"


def test_a_lenient_list_skips_what_it_cannot_hold() -> None:
    items: list[Any] = [
        {"host": "chat.example.com", "action": "block"},
        {"host": "claude.ai", "action": "pass"},
        {"host": "*.com", "action": "block"},
        "not a site",
        {"host": "chat.example.com", "action": "pass"},
        {"host": "files.example.org", "action": "pass"},
    ]
    assert [s.as_dict() for s in parse(items, strict=False)] == [
        {"host": "chat.example.com", "action": "block"},
        {"host": "files.example.org", "action": "pass"},
    ]
    assert parse(None, strict=False) == [] and parse("x", strict=False) == []


def test_an_exact_site_wins_over_a_wildcard_and_a_wildcard_skips_its_domain() -> None:
    listed = SiteList(
        parse(
            [
                {"host": "*.example.com", "action": "block"},
                {"host": "docs.example.com", "action": "pass"},
                {"host": "*.eu.example.com", "action": "pass"},
            ],
            strict=True,
        )
    )
    hit = listed.match("chat.example.com")
    assert hit is not None and hit.action == "block"
    hit = listed.match("DOCS.example.com.")
    assert hit is not None and hit.action == "pass"
    hit = listed.match("a.eu.example.com")
    assert hit is not None and hit.entry == "*.eu.example.com"
    assert listed.match("example.com") is None  # *.x matches subdomains only
    assert listed.match("notexample.com") is None


# The PAC


def test_the_pac_sends_blocked_and_passed_sites_to_the_proxy() -> None:
    listed = parse(
        [
            {"host": "chat.example.com", "action": "block"},
            {"host": "*.example.org", "action": "block"},
            {"host": "files.example.net", "action": "pass"},
            {"host": "*.cdn.example.net", "action": "pass"},
        ],
        strict=True,
    )
    pac = catalogue.pac(
        catalogue.intercepted(["anthropic"]),
        "proxy.example.com:3128",
        blocked=[s.host for s in listed if s.action == "block"],
        passed=[s.host for s in listed if s.action == "pass"],
    )
    target = '"PROXY proxy.example.com:3128"'
    assert f'if (host == "chat.example.com") return {target};' in pac
    assert f'if (dnsDomainIs(host, ".example.org")) return {target};' in pac
    # Passed sites go to the proxy over HTTPS only (it tunnels port 443 alone).
    assert 'var https = shExpMatch(url, "https:*");' in pac
    assert f'if (host == "files.example.net") return (https ? {target[:-1]}" : "DIRECT");' in pac
    assert 'dnsDomainIs(host, ".cdn.example.net")) return (https ?' in pac
    # Every exact name before any domain, so an exact site wins over a wildcard.
    lines = pac.splitlines()
    last_exact = max(i for i, x in enumerate(lines) if "host ==" in x)
    first_domain = min(i for i, x in enumerate(lines) if "dnsDomainIs" in x)
    assert last_exact < first_domain
    assert 'if (host == "claude.ai")' in pac and '"evokai.check"' in pac
    # A blocked site never falls back to DIRECT; a passed one follows the fallback.
    direct = catalogue.pac(
        (),
        "proxy.example.com:3128",
        fallback="direct",
        blocked=[Host("chat.example.com")],
        passed=[Host("files.example.net")],
    )
    assert 'if (host == "chat.example.com") return "PROXY proxy.example.com:3128";' in direct
    assert '(https ? "PROXY proxy.example.com:3128; DIRECT" : "DIRECT")' in direct
    plain = catalogue.pac(catalogue.intercepted(["anthropic"]), "proxy.example.com:3128")
    assert "shExpMatch" not in plain


# The proxy


async def test_the_proxy_blocks_and_tunnels_listed_sites_on_443_only(gate: Gate) -> None:
    await gate.env.svc.store.console_settings.put(
        "proxy",
        {
            "sites": [
                {"host": "chat.example.com", "action": "block"},
                {"host": "*.example.org", "action": "pass"},
            ]
        },
        "test",
    )
    p = gate.proxy
    await p.refresh()
    assert p.connect("chat.example.com", 443) is None
    assert p.connect("files.example.org", 443) == "tunnel"
    assert p.connect("files.example.org", 80) is None
    assert p.connect("example.org", 443) is None
    assert p.connect("other.example.net", 443) is None
    assert p.connect("claude.ai", 443) == "intercept"  # the catalogue first
    assert p.connect("downloads.claude.ai", 443) == "tunnel"
    # Attempts are counted per site entry, never per subdomain or request.
    now = datetime(2026, 11, 20, 12, tzinfo=UTC).timestamp()
    p.clock = lambda: now
    assert p.note_site("chat.example.com", "10.0.0.5") == "block"
    assert p.note_site("chat.example.com", "10.0.0.5") == "block"
    assert p.note_site("a.example.org", "10.0.0.6") == "pass"
    assert p.note_site("b.example.org", "10.0.0.6") == "pass"
    assert p.note_site("claude.ai", "10.0.0.5") is None
    assert p.note_site("other.example.net", "10.0.0.5") is None
    assert p.site_counts.snapshot(now) == {
        "2026-11-20": {"chat.example.com": {"block": 2}, "*.example.org": {"pass": 2}}
    }


async def test_the_console_sites_override_the_environment(env: Env) -> None:
    gate = await _gate(env, proxy_sites=[{"host": "chat.example.com", "action": "block"}])
    p = gate.proxy
    assert p.connect("files.example.org", 443) is None
    hit = p.settings.sites.match("chat.example.com")
    assert hit is not None and hit.action == "block"
    # A console setting without sites leaves the environment's list in force.
    await env.svc.store.console_settings.put("proxy", {"unidentified": "block"}, "test")
    await p.refresh()
    assert p.settings.sites.match("chat.example.com") is not None
    # Its own list, even empty, replaces it.
    await env.svc.store.console_settings.put(
        "proxy", {"sites": [{"host": "files.example.org", "action": "pass"}]}, "test"
    )
    await p.refresh()
    assert p.settings.sites.match("chat.example.com") is None
    assert p.connect("files.example.org", 443) == "tunnel"
    await env.svc.store.console_settings.put("proxy", {"sites": []}, "test")
    await p.refresh()
    assert p.settings.sites.match("files.example.org") is None


def test_site_counts_keep_seven_days_and_survive_a_restart() -> None:
    day = 24 * 3600
    t0 = datetime(2026, 11, 1, 10, tzinfo=UTC).timestamp()
    c = status.SiteCounts()
    c.note("chat.example.com", "block", t0)
    c.note("chat.example.com", "block", t0 + day)
    snap = c.snapshot(t0 + day)
    assert snap == {
        "2026-11-01": {"chat.example.com": {"block": 1}},
        "2026-11-02": {"chat.example.com": {"block": 1}},
    }
    again = status.SiteCounts()
    again.load(snap, t0 + day)
    again.load({"bad": "shape", "2026-11-02": {"x": {"block": -3, "pass": "n"}}}, t0 + day)
    again.note("chat.example.com", "block", t0 + day)
    assert again.snapshot(t0 + day)["2026-11-02"]["chat.example.com"] == {"block": 2}
    assert list(again.snapshot(t0 + 7 * day)) == ["2026-11-02"]
    assert again.snapshot(t0 + 8 * day) == {}


def test_attempts_are_summed_over_instances_for_seven_days() -> None:
    now = datetime(2026, 11, 20, 12, tzinfo=UTC)
    beats = [
        {"sites": {"2026-11-20": {"chat.example.com": {"block": 3}}}},
        {
            "sites": {
                "2026-11-14": {"chat.example.com": {"block": 1}, "*.example.org": {"pass": 4}},
                "2026-11-13": {"chat.example.com": {"block": 100}},
            }
        },
        {"sites": "broken"},
        {},
    ]
    assert status.site_attempts(beats, now) == {
        "chat.example.com": {"block": 4},
        "*.example.org": {"pass": 4},
    }


# The console


async def test_owners_save_the_site_list_and_the_pac_follows(gate: Gate, tmp_path: Path) -> None:
    env = gate.env
    env.svc.settings.proxy_public_address = "proxy.example.com:3128"
    env.svc.settings.proxy_ca_cert = proxy_ca(tmp_path).cert
    pac = (await env.client.get("/agent/proxy.pac")).text
    assert "chat.example.com" not in pac
    body = {
        "unidentified": "block",
        "sites": [
            {"host": "Chat.Example.com", "action": "block"},
            {"host": "*.Example.org.", "action": "pass"},
        ],
    }
    r = await env.client.put(f"{PROXY}/settings", json=body, headers=OP)
    assert r.status_code == 200, r.text
    assert r.json()["value"]["sites"] == [
        {"host": "chat.example.com", "action": "block"},
        {"host": "*.example.org", "action": "pass"},
    ]
    # The PAC served by this process changes at once (its cache is dropped on save).
    pac = (await env.client.get("/agent/proxy.pac")).text
    assert 'if (host == "chat.example.com") return "PROXY proxy.example.com:3128";' in pac
    assert 'dnsDomainIs(host, ".example.org")) return (https ?' in pac
    await gate.proxy.refresh()
    assert gate.proxy.connect("a.example.org", 443) == "tunnel"
    entries = await env.svc.store.audit.query(None, everything=True, action="proxy.settings")
    assert entries and (entries[0].after or {}).get("sites") == r.json()["value"]["sites"]
    # A save that leaves the list out keeps it.
    r = await env.client.put(f"{PROXY}/settings", json={"unidentified": "record"}, headers=OP)
    assert len(r.json()["value"]["sites"]) == 2
    # Attempts reported by an instance show per site.
    gate.proxy.note_site("chat.example.com", "10.0.0.5")
    await status.beat(env.svc, gate.proxy, 3128, "proxy-1")
    v = (await env.client.get(PROXY, headers=OP)).json()
    assert v["sites"] == {"chat.example.com": {"block": 1}}
    # Back to the environment.
    r = await env.client.delete(f"{PROXY}/settings", headers=OP)
    assert r.json()["value"]["sites"] == []
    assert "chat.example.com" not in (await env.client.get("/agent/proxy.pac")).text


@pytest.mark.parametrize(
    ("site", "code"),
    [
        ({"host": "203.0.113.7", "action": "block"}, "proxy_site_ip"),
        ({"host": "*.com", "action": "block"}, "proxy_site_suffix"),
        ({"host": "claude.ai", "action": "block"}, "proxy_site_catalogue"),
        ({"host": "not a host", "action": "block"}, "proxy_site_invalid"),
        ({"host": "chat.example.com", "action": "allow"}, "proxy_site_action"),
    ],
)
async def test_a_bad_site_is_a_400_with_its_code(
    gate: Gate, site: dict[str, str], code: str
) -> None:
    r = await gate.env.client.put(f"{PROXY}/settings", json={"sites": [site]}, headers=OP)
    assert r.status_code == 400, r.text
    assert code in r.text
    assert await gate.env.svc.store.console_settings.get("proxy") is None


async def test_duplicates_and_extra_fields_are_refused(gate: Gate) -> None:
    client = gate.env.client
    dup = [{"host": "chat.example.com", "action": "block"}] * 2
    r = await client.put(f"{PROXY}/settings", json={"sites": dup}, headers=OP)
    assert r.status_code == 400 and "proxy_site_duplicate" in r.text
    extra = [{"host": "chat.example.com", "action": "block", "note": "x"}]
    r = await client.put(f"{PROXY}/settings", json={"sites": extra}, headers=OP)
    assert r.status_code in (400, 422)


async def test_the_environment_list_shows_until_the_console_saves_one(env: Env) -> None:
    gate = await _gate(
        env,
        proxy_sites=[
            {"host": "chat.example.com", "action": "block"},
            {"host": "claude.ai", "action": "pass"},  # skipped: catalogue
        ],
    )
    settings = (await env.client.get(PROXY, headers=OP)).json()["settings"]
    assert settings["environment"]["sites"] == [{"host": "chat.example.com", "action": "block"}]
    assert settings["value"]["sites"] == settings["environment"]["sites"]
    r = await env.client.put(f"{PROXY}/settings", json={"sites": []}, headers=OP)
    assert r.json()["value"]["sites"] == []
    assert r.json()["environment"]["sites"] == [{"host": "chat.example.com", "action": "block"}]
    await gate.proxy.refresh()
    assert gate.proxy.settings.sites.match("chat.example.com") is None


async def test_only_owners_change_the_site_list(gate: Gate) -> None:
    r = await gate.env.client.put(
        f"{PROXY}/settings", json={"sites": [{"host": "chat.example.com", "action": "block"}]}
    )
    assert r.status_code == 401


# End to end


async def test_end_to_end_a_blocked_site_is_refused_and_a_passed_one_tunnelled(
    tmp_path: Path,
) -> None:
    sites_env = [
        {"host": "chat.example.com", "action": "block"},
        {"host": "pass.example.net", "action": "pass"},
    ]
    async with stack(tmp_path, proxy_sites=sites_env) as s:
        assert s.upstream_ca is not None
        async with s.client() as pc:
            with pytest.raises(httpx.ProxyError, match="403"):
                await pc.get("https://chat.example.com/")
        # The passed site's TLS is the site's own: the PC trusts only the upstream's CA here.
        trust = ssl.create_default_context(cafile=str(s.upstream_ca))
        trust.verify_flags &= ~ssl.VERIFY_X509_STRICT  # the fake upstream's CA is minimal
        upstream = httpx.AsyncClient(proxy=s.url, verify=trust, timeout=10)
        async with upstream as pc:
            r = await pc.get("https://pass.example.net/some/page")
            assert r.status_code == 200
        async with httpx.AsyncClient(proxy=s.url, timeout=10) as plain:
            r = await plain.get("http://chat.example.com/")
            assert r.status_code == 403 and b"blocked by the company's policy" in r.content
        counts = s.gate.proxy.site_counts.snapshot()
        today = next(iter(counts.values()))
        assert today["chat.example.com"] == {"block": 2}
        assert today["pass.example.net"] == {"pass": 1}


async def test_end_to_end_a_read_host_cannot_be_tunnelled_by_naming_a_passed_one(
    tmp_path: Path,
) -> None:
    sites_env = [{"host": "pass.example.net", "action": "pass"}]
    async with stack(tmp_path, proxy_sites=sites_env) as s:
        assert s.upstream_ca is not None
        trust = ssl.create_default_context(cafile=str(s.upstream_ca))
        trust.verify_flags &= ~ssl.VERIFY_X509_STRICT

        async def handshake(connect_to: str) -> bool:
            reader, writer = await asyncio.open_connection("127.0.0.1", s.engine.port)
            try:
                line = f"CONNECT {connect_to}:443 HTTP/1.1\r\nHost: {connect_to}\r\n\r\n"
                writer.write(line.encode())
                await writer.drain()
                assert b" 200" in await reader.readuntil(b"\r\n\r\n")
                try:
                    await writer.start_tls(trust, server_hostname="pass.example.net")
                except ssl.SSLError:
                    return False
                return True
            finally:
                writer.close()

        # The passed site itself: its own certificate, unread.
        assert await handshake("pass.example.net") is True
        # A CONNECT to a host the proxy reads, with the passed site's name in SNI: not tunnelled
        # (the proxy opens TLS, and cannot sign for that name).
        assert await handshake("api.anthropic.com") is False
