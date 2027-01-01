"""What programs write is not somebody's: paths, sizes, lists of files, names of things.

The cases come from real conversations of coding tools, with the values changed. Beside each one is
what looks alike and is somebody's.
"""

from __future__ import annotations

import pytest

from evokai.gateway import levels, scan
from evokai.guard import pii, secrets
from evokai.guard.config import resolve
from evokai.guard.extras import Extras, default_types
from evokai.guard.pii import PII_TYPES
from evokai.guard.written import View

MOBILE = "333" + "1234567"
OTHER = "347" + "7654321"
DESK = "02" + " 48019283"
CARD = "4111" + "1111" * 3
MAIL = "ada" + "@" + "acme.com"


def extras(level: str = "strong", *, chat: bool = False) -> Extras:
    types = default_types(level)
    return Extras(level, types, frozenset(PII_TYPES), code=True, chat=chat)


def hidden(text: str, e: Extras | None = None) -> list[str]:
    e = e or extras()
    e.note(text)
    found = e.spans(text, lambda t: pii.split(t, frozenset(PII_TYPES), (), frozenset()))
    return [text[s.start : s.end] for s in found]


def read_as(text: str, value: str, kind: str, *, chat: bool = False) -> bool:
    """Whether a value the local model read in a text is hidden there."""
    e = extras(chat=chat)
    at = text.index(value)
    e.model_found(text, View(text), [(at, at + len(value), kind)])
    return any(value in x for x in hidden(text, e))


@pytest.mark.parametrize(
    "text",
    [
        f"/srv/run/{MOBILE}/out",
        f"cat C:\\work\\{MOBILE}\\log",
        f"copy-{MOBILE}.png",
        f"@acme/cache-npm-1.2.3-{MOBILE}.patch",
        f"/var/cache/nginx/client_temp/{MOBILE}, server: x",
        f"sha256:{MOBILE}",
        f"{MOBILE} bytes",
        f"lvm  active  {MOBILE[:9]}   12345678   9.1%",
        f"1-2-27-{MOBILE}-{OTHER}-12345678",
        "migrations 0" + "033-0034 ran",
        "shot from 2026-12-" + "03 18-22-10.png",
        f"12345.{MOBILE}",
        "drwxr-xr-x 1 root root 4096 " + "2026-12-31 18:33",
        "user" + "@1000.service",
        "543-" + "@pytest.mark.parametrize(",
        "+" + "@pytest.mark.parametrize(",
        "git clone git" + "@github.com:acme/shop.git",
    ],
)
def test_what_a_program_writes_is_nobodys(text: str) -> None:
    assert pii.find(text) == []
    assert scan.find_pii(text) == {}


@pytest.mark.parametrize(
    "text",
    [
        MOBILE,
        f"ring me on {MOBILE}.",
        f"Ada Rossi {MOBILE}",
        f"Ada;Rossi;{MOBILE};Roma",
        f"12   {MOBILE}   Milano",
        f"{MOBILE}   {OTHER}",
        f"{MOBILE}/{OTHER}",
        f"https://wa.me/{MOBILE}",
        f"Tel. {DESK}",
        f'{{"path": "/a/b", "mobile": "{MOBILE}"}}',
        f"+39 {MOBILE}",
        f"card {CARD}",
        f"card {CARD[:4]} {CARD[4:8]} {CARD[8:12]} {CARD[12:]} exp 11/29",
        f"write to {MAIL}",
    ],
)
def test_what_a_person_writes_is_still_found(text: str) -> None:
    assert pii.find(text)
    assert scan.find_pii(text)


def test_a_card_has_the_length_its_network_gives() -> None:
    def checked(start: str, size: int) -> str:
        body = start.ljust(size - 1, "1")
        return next(body + str(d) for d in range(10) if pii.luhn_ok(body + str(d)))

    for start, size, card in (
        ("4", 16, True),
        ("37", 15, True),
        ("4", 17, False),
        ("55", 18, False),
    ):
        text = f"id {checked(start, size)}"
        assert bool(pii.find(text)) is card, text
        assert bool(scan.find_pii(text)) is card, text


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("drwx 1 ada ada   99 oct 31 .", "ada ada"),
        ("read [[shop-front]] first", "shop-front"),
        ("### Ran Playwright code", "Ran Playwright"),
        ("whether Claude Desktop is signed in", "Claude Desktop"),
        ("summary: Grazie. A presto", "Grazie"),
    ],
)
def test_the_name_of_a_thing_is_not_a_persons(text: str, value: str) -> None:
    assert not read_as(text, value, "person_name")


@pytest.mark.parametrize("value", ["Ada Rossi", "ADA ROSSI", "Claude Monet", "Ada"])
def test_a_persons_name_is_hidden(value: str) -> None:
    assert read_as(f"written by {value} today", value, "person_name")


def test_a_name_learned_is_left_in_the_name_of_a_program_or_of_a_variable() -> None:
    e = extras()
    e.keep = ("claude",)
    e.__post_init__()
    text = "Rosa Bianchi wrote it"
    e.model_found(text, View(text), [(0, 12, "person_name")])
    assert hidden("ask Rosa Bianchi", e) == ["Rosa Bianchi"]
    assert hidden("rosa-bianchi.pdf", e)
    assert hidden("env['ROSA_TOKEN']", e) == []


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("whether Shop prod and stage respond", "Shop prod"),
        ("for g in rg-shop-prod rg-shop-stage", "shop-prod"),
        ("PR 12 and list the files", "PR 12"),
        ("Sprint Review 2026 - notes", "Sprint Review 2026"),
        ("[SEC-20] April", "SEC-20"),
    ],
)
def test_a_thing_is_not_an_address(text: str, value: str) -> None:
    assert not read_as(text, value, "address")


@pytest.mark.parametrize(
    "value", ["Via Roma 12", "221B Baker Street", "Hauptstraße 5", "Rosenthal 12"]
)
def test_a_street_is_hidden(value: str) -> None:
    assert read_as(f"lives at {value}, second floor", value, "address")


@pytest.mark.parametrize(
    "text",
    [
        "it goes via HTTP\n200 in 3 ms",
        "sent via the proxy 443",
        "anthropic via api 12",
        "out via Roma 2027.1.3 today",
        "    address: order.address,\n",
        "  const x = { address: order.address })",
    ],
)
def test_by_means_of_is_not_a_street(text: str) -> None:
    assert hidden(text, extras("light")) == []


def test_a_street_in_small_letters_is_one() -> None:
    assert hidden("abito in via roma 12", extras("light")) == ["via roma 12"]
    assert hidden("address: 12 High Road", extras("light")) == ["12 High Road"]


def test_a_recent_day_is_a_birth_only_when_something_says_so() -> None:
    day = "2026" + "-12-08"
    assert not read_as(f"as every stage (owner, {day}). From", day, "birth_date")
    assert read_as(f"the baby was born, {day}", day, "birth_date")
    old = "1981" + "-12-08"
    assert read_as(f"Ada, {old}", old, "birth_date")


def test_an_acronym_or_a_size_is_not_a_sensitive_fact() -> None:
    for value in ("AWS", "CI GPU", "12.3 GB di 200 GB"):
        assert not read_as(f"about {value} now", value, "sensitive"), value
    for value in ("HIV", "M5S", "celiac disease"):
        assert read_as(f"about {value} now", value, "sensitive"), value


def test_bare_digits_are_a_document_only_when_something_says_so() -> None:
    size = "4567" + "8901"
    for kind in ("identity_document", "customer_code"):
        assert not read_as(f"2026-12-31 10:22   {size} players.json", size, kind)
        assert read_as(f"passport {size}", size, kind)
        assert read_as(f"{size} is mine", size, kind, chat=True)


def test_the_id_of_a_run_in_a_list_is_not_a_vat_number() -> None:
    start = "3012345" + "058"
    vat = next(start + str(d) for d in range(10) if pii.luhn_ok(start + str(d)))
    for text, found in (
        (f"in_progress\t\tCI\tmain\t{vat}\t4m", False),
        (f"{vat}\tRelease\tcompleted", False),
        (f"Acme Ltd\t{vat}", True),
        (vat, True),
    ):
        assert bool(pii.find(text)) is found, text
        assert bool(scan.find_pii(text)) is found, text


@pytest.mark.parametrize(
    "line",
    [
        "secret=$(pass show db/admin)",
        "client_secret = session.client_secret,",
        "--query '{n:name,secret:properties.activeSecret,x:y}'",
        "sed 's/secret:[^\"]*/secret: .../'",
        'see [x](http://mx.acme.com))","b":"[a' + "@acme.com](mailto:a",
    ],
)
def test_an_expression_is_not_a_secret(line: str) -> None:
    assert secrets.find(line) == []
    assert scan.find_secrets(line) == []


@pytest.mark.parametrize(
    "line",
    [
        "password=" + "Summer.Winter9",
        "secret: " + "summer.winter",
        "db://ada:" + "hunter22" + "@db.acme.com/x",
        'password = "' + "session.client_secret" + '"',
    ],
)
def test_a_secret_is_still_found(line: str) -> None:
    assert secrets.find(line)
    assert scan.find_secrets(line)


def test_the_sentence_after_password_is_not_one() -> None:
    e = extras("light")
    assert hidden("- **Password:** the nine new ones are in the team vault", e) == []
    for line in (
        "Password: correct horse battery staple",
        "Password: use hunter2 for the first time only",
    ):
        assert hidden(line, extras("light")), line


def test_a_chat_opens_its_level_as_a_chat() -> None:
    policy = resolve({"modes": {"pii.model": "enforce"}, "pii": {"model": {"level": "light"}}})
    for chat in (True, False):
        level = levels.open_(policy, chat=chat)
        assert level is not None
        assert level.extras.chat is chat
