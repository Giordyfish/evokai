"""Pictures made to keep their reader busy, and what stands beside a picture."""

from __future__ import annotations

import base64
import io
import json
import struct
import time
import zlib
from collections.abc import Callable
from typing import Any

import pytest

from evokai.gateway import checks
from evokai.gateway import pictures as in_requests
from evokai.guard import attached, pictures
from evokai.guard.config import SecurityPolicy, resolve
from tests.conftest import Env
from tests.test_gateway import Gate, Upstream, _gateway, message
from tests.test_gateway_pictures import block, rules, said, talk
from tests.test_pictures import KEY, MAIL, ON, Fake, _b64, every, file, line, opened, reader

Image = pytest.importorskip("PIL.Image")

GREY = (200, 200, 200)


def quickly(work: Callable[[], Any], seconds: float = 15) -> Any:
    start = time.process_time()
    out = work()
    assert time.process_time() - start < seconds
    return out


def _segment(code: int, body: bytes) -> bytes:
    return bytes([0xFF, code]) + struct.pack(">H", len(body) + 2) + body


def _chunk(name: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + name + body + struct.pack(">I", zlib.crc32(name + body))


@pytest.fixture
async def gate(env: Env) -> Gate:
    return await _gateway(env, Upstream())


# Files made to take for ever


@pytest.mark.parametrize("cut", [0, 2])
async def test_a_photo_with_a_million_pieces_of_words_takes_a_moment(cut: int) -> None:
    photo = file("JPEG")
    many = photo[:2] + _segment(0xE1, b"Exif\x00\x00" + b"x" * 8) * 400_000 + photo[2:]
    many = many[: len(many) - cut]
    r, fake = reader(line("a secret here", 50, 40))
    start = time.process_time()
    shown = await r.show(many, "image/jpeg", every, scope="x")
    assert time.process_time() - start < 15
    assert shown.unread == "too_large" and not fake.seen
    assert quickly(lambda: pictures.size_of(many)) is None


async def test_a_gif_of_comments_takes_a_moment() -> None:
    gif = file("GIF")
    at = gif.index(b"\x2c")
    many = gif[:at] + (b"\x21\xfe" + b"\x01x" * 200_000 + b"\x00") * 10 + gif[at:]
    r, _ = reader(line("a sunny day", 50, 40))
    start = time.process_time()
    shown = await r.show(many, "image/gif", every, scope="x")
    assert time.process_time() - start < 15
    assert not shown.unread and len(shown.data) < 10_000


async def test_a_picture_drawn_again_and_again_is_refused() -> None:
    out = io.BytesIO()
    Image.new("RGB", (400, 100), GREY).save(out, "JPEG", progressive=True)
    photo = out.getvalue()
    last = photo.rindex(b"\xff\xda")
    r, fake = reader(line("a secret here", 50, 40))
    assert (await r.show(photo, "image/jpeg", every, scope="x")).painted
    many = photo[:-2] + photo[last:-2] * 60 + photo[-2:]
    assert (await r.show(many, "image/jpeg", every, scope="x")).unread == "too_large"
    png = file()
    at = png.index(b"IDAT") - 4
    parts = png[:at] + _chunk(b"teSt", b"") * 60_000 + png[at:]
    assert (await r.show(parts, "image/png", every, scope="x")).unread == "too_large"
    assert len(fake.seen) == 1


@pytest.mark.parametrize("kind", ["PNG", "JPEG", "GIF", "WEBP"])
def test_the_size_of_a_picture_is_read_without_opening_it(kind: str) -> None:
    data = file(kind, size=(321, 123))
    assert pictures.size_of(data) == (321, 123) == pictures.size_of(data[:700])
    if kind == "WEBP":
        assert pictures.size_of(file(kind, size=(321, 123), lossless=True)) == (321, 123)
    assert pictures.size_of(data[:5]) is None


# What a picture says of itself


@pytest.mark.parametrize("kind", ["JPEG", "PNG", "WEBP"])
async def test_a_picture_with_nothing_to_cover_says_nothing_of_itself(kind: str) -> None:
    exif = Image.Exif()
    exif[0x010E] = "taken by Ada Rossi"
    r, fake = reader(line("a sunny day", 50, 40))
    before = file(kind, exif=exif)
    assert b"Ada Rossi" in before
    for _ in range(3):
        shown = await r.show(before, f"image/{kind.lower()}", every, scope="x")
        assert b"Ada Rossi" not in shown.data and not shown.unread and not shown.painted
        assert opened(shown.data).tobytes() == opened(before).tobytes()  # the very same points
    assert len(fake.seen) == 1


@pytest.mark.parametrize("kind", ["JPEG", "PNG", "WEBP"])
@pytest.mark.parametrize("text", ["a sunny day", "a secret"])
async def test_a_photo_taken_sideways_stays_upright(kind: str, text: str) -> None:
    exif = Image.Exif()
    exif[0x0112] = 6
    r, fake = reader(line(text, 50, 40))
    shown = await r.show(file(kind, exif=exif), f"image/{kind.lower()}", every, scope="x")
    assert opened(shown.data).size == (100, 400) == fake.seen[0].size


# A request with many


async def test_the_same_picture_many_times_is_covered_once(
    gate: Gate, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate.env.svc.guard.pictures.use(lambda: Fake(line(MAIL, 20, 20)))
    await gate.policy(ON)
    painted: list[int] = []
    paint = pictures._paint

    def counted(*args: Any) -> Any:
        painted.append(1)
        return paint(*args)

    monkeypatch.setattr(pictures, "_paint", counted)
    data = _b64(file())
    for step in (1, 2):
        assert (await gate.send(talk(*[block(data) for _ in range(30)]))).status_code == 200
        sent = said(gate)["messages"][0]["content"][1:]
        assert len(sent) == 30 and len({json.dumps(b) for b in sent}) == 1
        assert sent[0]["type"] == "image" and data not in json.dumps(sent)
        assert len(painted) == step


@pytest.mark.parametrize("limit", ["PAINTING", "WRITTEN"])
async def test_past_the_limit_one_to_cover_does_not_go(
    gate: Gate, monkeypatch: pytest.MonkeyPatch, limit: str
) -> None:
    gate.env.svc.guard.pictures.use(lambda: Fake(line(MAIL, 20, 20)))
    await gate.policy({**ON, "modes": {**ON["modes"], "input.unread": "monitor"}})
    data = _b64(file())
    assert (await gate.send(talk(block(data)))).status_code == 200
    monkeypatch.setattr(in_requests, limit, -1)
    assert (await gate.send(talk(block(data)))).status_code == 200
    assert said(gate)["messages"][0]["content"][1]["text"] == in_requests.NOTE
    new = message("look")
    new["messages"][0]["content"].append(block(data))
    assert (await gate.send(new)).status_code == 451
    assert ("unread_picture", "blocked") in await rules(gate, "input.unread")


def test_an_empty_picture_is_written_and_not_drawn() -> None:
    for size in ((1, 1), (9, 3), (1024, 1024), (6_000, 6_500)):
        in_requests._empty.cache_clear()
        made = quickly(lambda size=size: in_requests._empty(size), 2)
        picture = Image.open(io.BytesIO(made))
        assert picture.size == size and len(made) < 60_000
        assert picture.convert("L").getextrema() == (255, 255)


# What stands beside a picture


PNG = "data:image/png;base64," + _b64(file())


@pytest.mark.parametrize(
    ("piece", "free", "text"),
    [
        ({"image_url": PNG, "note": KEY, "data": "short"}, True, [KEY, "short"]),
        ({"image_url": {"url": PNG, "note": KEY}, "type": "image_url"}, False, [KEY]),
        ({"inlineData": {"mimeType": "image/png", "data": _b64(file()), "x": KEY}}, False, [KEY]),
        (
            {
                "type": "document",
                "title": "about her",
                "context": KEY,
                "source": {"type": "base64", "media_type": "application/pdf", "data": "A" * 80},
            },
            False,
            ["about her", KEY],
        ),
        (block(_b64(file())), False, []),
        ({"type": "input_image", "image_url": PNG, "detail": "auto"}, False, []),
    ],
)
def test_what_stands_beside_a_picture_is_still_checked(
    piece: dict[str, Any], free: bool, text: list[str]
) -> None:
    body = {"response": piece} if free else {"content": [piece]}
    view = in_requests.without(body, {id(piece)})
    new = view["response"] if free else view["content"][0]
    assert all(t in new["text"] for t in text) and "base64" not in new["text"]
    assert bool(text) or len(new["text"]) < 20
    assert set(new) <= {"type", "text"}


async def test_a_secret_beside_a_clean_picture_stops_the_request(env: Env) -> None:
    env.svc.guard.pictures.use(lambda: Fake(line("a sunny day", 20, 20)))
    policy = resolve(SecurityPolicy.model_validate(ON), None)
    assert attached.on(policy)
    answer = {"name": "look", "response": {"image_url": PNG, "log": f"the key is {KEY}"}}
    body = {"contents": [{"role": "user", "parts": [{"functionResponse": answer}]}]}
    looked = await in_requests.look(
        env.svc.guard, policy, body, lambda *_: None, kind="gemini", who="x"
    )
    assert any(KEY in t for t in checks.content_strings([looked.view["contents"]])[0])
    assert base64.b64decode(PNG.partition(",")[2]) == file()
