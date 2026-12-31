"""Personal data in pictures: what is read, covered, held back, and what is never decoded."""

from __future__ import annotations

import asyncio
import base64
import io
import itertools
import json
import os
import struct
import time
import zlib
from pathlib import Path
from typing import Any

import pytest
from pydantic_ai.messages import BinaryContent

from evokai.gateway import pictures as in_requests
from evokai.guard import ocr, ocr_files, pictures
from evokai.guard.config import SecurityPolicy, resolve
from tests.conftest import Env
from tests.knowledge_files import pdf
from tests.test_attachments_turns import _adm, _setup, _texts, _user_parts, send
from tests.test_gateway import Gate, Upstream, _gateway, message

np = pytest.importorskip("numpy")
Image = pytest.importorskip("PIL.Image")

MAIL = "ada.neri" + "@example.org"
KEY = "AKIA" + "ABCDEFGHIJKLMNOP"
WHITE, GREY = (255, 255, 255), (200, 200, 200)
CHAR, TALL = 10, 20


def line(text: str, x: float, y: float) -> ocr.Line:
    """A flat line whose characters are ``CHAR`` wide."""
    at = tuple(CHAR * (i + 0.5) for i in range(len(text)))
    return ocr.Line(text, 0.99, (x, y), (1.0, 0.0), (0.0, 1.0), CHAR * len(text), TALL, at)


class Fake:
    """Networks that read what they are told."""

    def __init__(self, *lines: ocr.Line, slow: float = 0.0) -> None:
        self.lines, self.slow, self.seen = list(lines), slow, []

    def read(self, picture: Any, until: float) -> list[ocr.Line]:
        self.seen.append(picture.copy())
        if self.slow:
            time.sleep(self.slow)
            if time.monotonic() > until:
                raise ocr.NotRead("timeout")
        return self.lines


def file(kind: str = "PNG", size: tuple[int, int] = (400, 100), **more: Any) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, GREY).save(out, kind, **more)
    return out.getvalue()


def opened(data: bytes) -> Any:
    return Image.open(io.BytesIO(data)).convert("RGB")


async def every(text: str) -> pictures.Found:  # ruff: ignore[unused-async]
    """Covers the word ``secret``."""
    out = pictures.Found()
    at = text.find("secret")
    out.add([(at, at + 6, "thing")] if at >= 0 else [], cover=True)
    return out


def reader(*lines: ocr.Line, **kw: Any) -> tuple[pictures.PictureReader, Fake]:
    fake = Fake(*lines, slow=kw.pop("slow", 0.0))
    return pictures.PictureReader(None, loader=lambda: fake, **kw), fake


async def test_only_what_was_found_is_painted_and_nothing_of_the_file_is_left() -> None:
    r, fake = reader(line("a secret here", 50, 40))
    exif = Image.Exif()
    exif[0x010E] = "the description"
    before = file("JPEG", exif=exif)
    out = await r.show(before, "image/jpeg", every, scope="x")
    assert (out.painted, out.kinds, out.unread) == (True, {"thing": 1}, "")
    now = opened(out.data)
    assert max(now.getpixel((95, 50))) < 20  # inside «secret»
    for x, y in ((55, 50), (160, 50), (95, 10), (95, 90)):  # the other words, above and below
        assert min(now.getpixel((x, y))) > 180
    assert b"the description" in before and b"the description" not in out.data
    again = await r.show(before, "image/jpeg", every, scope="x")
    assert (len(fake.seen), again.data, again.fresh) == (1, out.data, False)
    await r.show(before, "image/jpeg", every, scope="another policy")
    assert len(fake.seen) == 2


@pytest.mark.parametrize("kind", ["JPEG", "PNG"])
async def test_a_painted_copy_keeps_no_comment_and_no_profile(kind: str) -> None:
    said = b"scritto da Ada Neri"
    more: dict[str, Any] = {"icc_profile": b"\0" * 128 + said}
    if kind == "JPEG":
        more["comment"] = said
    before = file(kind, **more)
    assert (said in before) == (kind == "JPEG")  # a PNG's profile is compressed
    r, _ = reader(line("a secret here", 50, 40))
    out = await r.show(before, f"image/{kind.lower()}", every, scope="x")
    now = Image.open(io.BytesIO(out.data))
    assert out.painted and said not in out.data
    assert not {"comment", "icc_profile", "exif"} & set(now.info)


@pytest.mark.parametrize("text", ["a secret here", "a sunny day"])
async def test_only_the_first_picture_of_a_phones_photo_goes(text: str) -> None:
    out = io.BytesIO()
    behind = Image.new("RGB", (400, 100), (250, 0, 0))
    Image.new("RGB", (400, 100), GREY).save(out, "MPO", save_all=True, append_images=[behind])
    assert getattr(Image.open(io.BytesIO(out.getvalue())), "n_frames", 1) == 2
    r, fake = reader(line(text, 50, 40))
    shown = await r.show(out.getvalue(), "image/jpeg", every, scope="x")
    assert (shown.unread, shown.media_type, shown.painted) == ("", "image/jpeg", "secret" in text)
    now = Image.open(io.BytesIO(shown.data))
    assert (now.format, getattr(now, "n_frames", 1)) == ("JPEG", 1)
    assert min(opened(shown.data).getpixel((390, 90))) > 180 and len(fake.seen) == 1


async def test_a_picture_with_nothing_to_cover_goes_as_it_came(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    r, _ = reader(line("a sunny day", 50, 40))
    data = file()
    out = await r.show(data, "image/png", every, scope="x")
    assert (out.data, out.painted, out.kinds) == (data, False, {})
    with monkeypatch.context() as m:
        m.setattr(pictures, "_open", None)  # and it is not opened again at every step
        again = await r.show(data, "image/png", every, scope="x")
    assert (again.data, again.unread, again.fresh) == (data, "", False)


async def test_writing_seen_only_on_some_background_is_sent_as_it_was_read() -> None:
    # White on transparent: nothing to read on white, plain to see on black.
    ghost = Image.new("RGBA", (40, 40), (255, 255, 255, 0))
    ghost.putpixel((5, 5), (255, 255, 255, 255))
    ghost.putpixel((9, 9), (0, 0, 0, 255))
    out = io.BytesIO()
    ghost.save(out, "PNG")
    r, _ = reader()
    shown = await r.show(out.getvalue(), "image/png", every, scope="x")
    sent = Image.open(io.BytesIO(shown.data))
    assert sent.mode == "RGB"
    assert [sent.getpixel(p) for p in ((5, 5), (9, 9), (0, 0))] == [WHITE, (0, 0, 0), WHITE]


def _png_that_says(width: int, height: int) -> bytes:
    def chunk(name: bytes, body: bytes) -> bytes:
        crc = struct.pack(">I", zlib.crc32(name + body))
        return struct.pack(">I", len(body)) + name + body + crc

    head = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    body = chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(b"\0" * 100)) + chunk(b"IEND", b"")
    return b"\x89PNG\r\n\x1a\n" + body


def _moving() -> bytes:
    out = io.BytesIO()
    frames = [Image.new("RGB", (20, 20), c) for c in (WHITE, (0, 0, 0))]
    frames[0].save(out, "GIF", save_all=True, append_images=frames[1:])
    return out.getvalue()


def _tiff() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (20, 20)).save(out, "TIFF")
    return out.getvalue()


@pytest.mark.parametrize(
    ("data", "why"),
    [
        (_png_that_says(60_000, 60_000), "too_large"),
        (_png_that_says(30_000, 10), "too_large"),
        (b"\x89PNG" + b"x" * (pictures.MAX_BYTES + 1), "too_large"),
        (_moving(), "animated"),
        (file("JPEG")[:300], "damaged"),
        (_png_that_says(200, 200), "damaged"),
        (b"not a picture", "damaged"),
        (_tiff(), "damaged"),  # a decoder nobody needs here
        (b"", "damaged"),
    ],
)
async def test_a_hostile_picture_is_never_decoded(data: bytes, why: str) -> None:
    r, fake = reader(line("a secret here", 5, 5))
    out = await r.show(data, "image/png", every, scope="x")
    assert (out.unread, out.data, fake.seen) == (why, data, [])


async def test_the_time_of_a_picture_is_bounded() -> None:
    r, _ = reader(line("a secret here", 50, 40), slow=0.3, timeout=0.1)
    assert (await r.show(file(), "image/png", every, scope="x")).unread == "timeout"
    # One waiting behind another has its own time to be read, but does not wait for ever.
    r, fake = reader(line("a secret here", 50, 40), slow=0.3)
    both = await asyncio.gather(
        *(
            r.show(file(size=(100 + i, 50)), "image/png", every, scope="x", wait=0.1)
            for i in range(2)
        )
    )
    assert [s.unread for s in both] == ["", "timeout"]
    await asyncio.sleep(0.4)
    assert len(fake.seen) == 1  # and once nobody waits for it, it is not read


async def test_nobodys_many_pictures_keep_the_others_waiting() -> None:
    r, _ = reader(line("a secret here", 50, 40), slow=0.05)
    ended: list[str] = []

    async def one(who: str, n: int) -> None:
        shown = await r.show(file(size=(100 + n, 50)), "image/png", every, scope=who, who=who)
        assert shown.painted
        ended.append(who)

    async with asyncio.TaskGroup() as group:
        for n in range(6):
            group.create_task(one("busy", n))
        await asyncio.sleep(0.01)
        group.create_task(one("other", 50))
    assert ended.index("other") <= 2
    assert not r._turns


async def test_known_findings_never_go_uncovered(monkeypatch: pytest.MonkeyPatch) -> None:
    r, fake = reader(line("a secret here", 50, 40), timeout=0.1)

    def late(*_: Any) -> Any:
        raise TimeoutError

    with monkeypatch.context() as m:
        m.setattr(pictures, "_paint", late)
        assert (await r.show(file(), "image/png", every, scope="x")).unread == pictures.UNPAINTED
    # What is remembered is used also by who may not read anything more.
    again = await r.show(file(), "image/png", every, scope="x", wait=0, unless="too_many")
    assert again.painted and len(fake.seen) == 1
    other = await r.show(file(size=(50, 50)), "image/png", every, scope="x", unless="too_many")
    assert (other.unread, len(fake.seen)) == ("too_many", 1)


async def test_without_the_networks_a_picture_is_not_read(tmp_path: Path) -> None:
    for folder in (None, str(tmp_path)):
        r = pictures.PictureReader(folder)
        assert not r.status().available and r.status().reason
        assert (await r.show(file(), "image/png", every, scope="x")).unread == "no_model"


async def test_findings_not_complete_are_not_remembered() -> None:
    r, fake = reader(line("a secret here", 50, 40))

    async def partly(text: str) -> pictures.Found:
        out = await every(text)
        out.whole = False
        return out

    for _ in range(2):
        assert (await r.show(file(), "image/png", partly, scope="x")).painted
    assert len(fake.seen) == 2

    async def withheld(_text: str) -> pictures.Found:  # ruff: ignore[unused-async]
        return pictures.Found(withheld=True)

    out = await r.show(file(), "image/png", withheld, scope="x")
    assert out.unread == pictures.UNCHECKED


def test_a_page_keeps_the_place_of_every_letter() -> None:
    lines = [line("right", 200, 41), line("below", 10, 90), line("left", 10, 40)]
    text, places = pictures.page(lines)
    assert text == "left right\nbelow"
    assert places[0] == (2, 0) and places[4] is None and places[5] == (0, 0)
    assert len(places) == len(text)


@pytest.mark.parametrize(
    ("kind", "text", "whole"),
    [
        ("codice_fiscale", "CF: NREDAA85T5OF2O5Z.", "NREDAA85T5OF2O5Z"),
        (
            "iban",
            "IBAN IT6O X054 2811 1010 0000 0123 456 grazie",
            "IT6O X054 2811 1010 0000 0123 456",
        ),
        ("card", "carta 4111 1l11 1111 1112", "4111 1l11 1111 1112"),
        ("email", "scrivi a ada.neri @example,org ora", "ada.neri @example,org"),
    ],
)
def test_a_code_with_a_letter_read_wrong_is_covered(kind: str, text: str, whole: str) -> None:
    marks = pictures.loose(text, {kind})
    assert any(whole in text[a:b] for a, b, _ in marks), marks
    assert pictures.loose(text, set()) == []


def test_ordinary_text_has_the_shape_of_nothing() -> None:
    text = (
        "Il cliente ha chiesto informazioni sulla fattura 2041 del 7 novembre 2026, "
        "PRECIPITEVOLISSIMEVOLMENTE, codice ordine 12345, totale 1.284,50 euro. TOTALE GENERALE"
    )
    assert pictures.loose(text, set(pictures._LOOSE)) == []


def test_the_lines_of_a_map() -> None:
    found = np.zeros((200, 400), np.float32)
    found[20:30, 40:240] = 0.9
    found[100:106, 300:380] = 0.9
    found[150, 5:9] = 0.9  # a speck
    found[180:190, 40:240] = 0.3  # too faint
    flat = sorted(ocr.boxes(found, 2.0, 2.0), key=lambda b: b.y)
    assert [(round(b.x), round(b.y), b.angle) for b in flat] == [(280, 50, 0.0), (680, 206, 0.0)]
    assert flat[0].half > 200 and flat[0].half_height > 10  # grown to hold the letters
    y, x = np.mgrid[0:200, 0:400]
    slope = 0.2
    band = np.abs((y - 100) - slope * (x - 200)) < 5
    (one,) = ocr.boxes((band & (x > 50) & (x < 350)).astype(np.float32), 1.0, 1.0)
    assert one.angle == pytest.approx(np.arctan(slope), abs=0.02)
    assert ocr.boxes(np.zeros((32, 32), np.float32), 1.0, 1.0) == []


def test_more_lines_than_are_read_is_a_picture_not_read() -> None:
    page = np.zeros((4 * 1_001, 32), np.float32)
    page[::4, 4:20] = 1
    with pytest.raises(ocr.NotRead, match="too_large"):
        ocr.boxes(page, 1.0, 1.0)
    assert len(ocr.boxes(page[: 4 * 1_000], 1.0, 1.0)) == 1_000


@pytest.mark.parametrize("seed", ["a", "1", "a1", "A1b2-", "IT60 ", "ab@", "a.b,", "1234 "])
def test_the_time_of_the_loose_patterns_grows_with_the_text(seed: str) -> None:
    text = seed * (100_000 // len(seed))
    start = time.perf_counter()
    pictures.loose(text, {"codice_fiscale", "iban", "card", "email"})
    assert time.perf_counter() - start < 1


def test_a_tax_code_read_with_a_wrong_letter_is_covered() -> None:
    types = {"codice_fiscale"}
    for said, found in (
        ("cod. NREDAA80A41H50IX, nato", True),  # an I for a 1
        ("internazionalizza", False),
        ("1234567890123456", False),
    ):
        assert bool(pictures.loose(said, types)) == found


def test_a_long_picture_is_cut_in_parts_that_overlap() -> None:
    assert ocr.tiles(640) == [(0, 640)]
    parts = ocr.tiles(6400)
    assert parts[0][0] == 0 and parts[-1][1] == 6400
    assert all(b - a == ocr.TILE for a, b in parts)
    assert all(x[1] - y[0] >= 64 for x, y in itertools.pairwise(parts))


# In a conversation

ON = {
    "modes": {"pii.model": "enforce", "input.secrets": "enforce"},
    "pii": {"model": {"pictures": True}},
}


async def _policy(env: Env, security: dict[str, Any]) -> None:
    r = await env.client.put("/agent/v1/admin/security", json=security, headers=_adm(env))
    assert r.status_code == 200, r.text


def _images(env: Env) -> list[BinaryContent]:
    items = _user_parts(env.script.seen[-1][1])
    return [x for x in items if isinstance(x, BinaryContent)]


async def _events(env: Env) -> list[tuple[str, str, str]]:
    r = await env.client.get("/agent/v1/admin/security/events", headers=_adm(env))
    return [(e["control"], e["rule"], e["action"]) for e in r.json()["items"]]


async def test_a_picture_of_a_conversation_is_covered_at_every_turn(env: Env) -> None:
    fake = Fake(line(f"write to {MAIL}", 20, 20), line(f"key {KEY}", 20, 60))
    env.svc.guard.pictures.use(lambda: fake)
    await _policy(env, ON)
    tok = await _setup(env)
    r = await send(env, tok, "What does it say?", ("a.png", file()))
    assert r.status_code == 200, r.text
    (sent,) = _images(env)
    now = opened(sent.data)
    for y, dark in ((30, 150), (70, 100)):
        assert max(now.getpixel((dark, y))) < 20
        assert min(now.getpixel((30, y))) > 180
    r = await send(env, tok, "And then?")
    assert r.status_code == 200, r.text
    assert [i.data for i in _images(env)] == [sent.data] and len(fake.seen) == 1
    events = await _events(env)
    assert ("input.secrets", "aws_access_key", "removed") in events
    assert any(c == "pii.model" and a in ("tokenized", "redacted") for c, _, a in events)
    assert MAIL not in json.dumps(events)


async def test_off_unless_chosen(env: Env) -> None:
    fake = Fake(line(MAIL, 20, 20))
    env.svc.guard.pictures.use(lambda: fake)
    await _policy(env, {"modes": ON["modes"]})
    tok = await _setup(env)
    assert (await send(env, tok, "Look", ("a.png", file()))).status_code == 200
    assert opened(_images(env)[0].data).getpixel((50, 30)) == GREY and fake.seen == []


async def test_monitor_counts_and_changes_nothing(env: Env) -> None:
    env.svc.guard.pictures.use(lambda: Fake(line(MAIL, 20, 20)))
    await _policy(env, {**ON, "modes": {"pii.model": "monitor"}})
    tok = await _setup(env)
    assert (await send(env, tok, "Look", ("a.png", file()))).status_code == 200
    assert opened(_images(env)[0].data).getpixel((50, 30)) == GREY
    assert ("pii.model", "personal_data", "logged") in await _events(env)


@pytest.mark.parametrize("mode", ["off", "monitor", "enforce"])
@pytest.mark.parametrize("what", ["a.gif", "scan.pdf"])
async def test_one_that_cannot_be_read_follows_the_control(env: Env, mode: str, what: str) -> None:
    env.svc.guard.pictures.use(Fake)
    await _policy(env, {**ON, "modes": {**ON["modes"], "input.unread": mode}})
    tok = await _setup(env)
    data = _moving() if what == "a.gif" else pdf([None])
    r = await send(env, tok, "Look", (what, data))
    found = [e for e in await _events(env) if e[0] == "input.unread"]
    if mode == "enforce":
        assert '"code":"guard"' in r.text.replace(" ", "") and env.script.seen == []
        assert found == [("input.unread", "unread_picture", "blocked")]
        return
    assert len(_images(env)) == 1
    assert found == ([] if mode == "off" else [("input.unread", "unread_picture", "logged")])


async def test_an_older_picture_the_policy_now_holds_becomes_a_note(env: Env) -> None:
    env.svc.guard.pictures.use(Fake)
    tok = await _setup(env)
    assert (await send(env, tok, "Look", ("a.gif", _moving()))).status_code == 200
    await _policy(env, {**ON, "modes": {**ON["modes"], "input.unread": "enforce"}})
    r = await send(env, tok, "And then?")
    assert r.status_code == 200 and _images(env) == []
    assert "could not be checked" in _texts(_user_parts(env.script.seen[-1][1]))


# In the requests of people's AI tools


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


SHAPES: dict[str, Any] = {
    "messages": lambda d: {
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "t1",
                        "content": [
                            {
                                "type": "image",
                                "source": {"type": "base64", "media_type": "image/png", "data": d},
                            }
                        ],
                    }
                ],
            }
        ]
    },
    "responses": lambda d: {
        "input": [
            {
                "role": "user",
                "content": [{"type": "input_image", "image_url": f"data:image/png;base64,{d}"}],
            }
        ]
    },
    "chat": lambda d: {
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{d}"}}
                ],
            }
        ]
    },
    "gemini": lambda d: {
        "contents": [
            {"role": "user", "parts": [{"inline_data": {"mime_type": "image/png", "data": d}}]}
        ]
    },
}


@pytest.mark.parametrize("shape", SHAPES)
async def test_the_pictures_of_every_format(env: Env, shape: str) -> None:
    env.svc.guard.pictures.use(lambda: Fake(line(MAIL, 20, 20)))
    policy = resolve(SecurityPolicy.model_validate(ON))
    before = _b64(file())
    body = SHAPES[shape](before)
    events: list[Any] = []

    async def look() -> in_requests.Looked:
        return await in_requests.look(
            env.svc.guard,
            policy,
            body,
            lambda *a: events.append(a),
            kind="gemini" if shape == "gemini" else "anthropic",
            who="g:k",
        )

    out = await look()
    assert out.changed and before not in json.dumps(body)
    (picture,) = in_requests.blocks(body)
    assert max(opened(picture.data() or b"").getpixel((50, 30))) < 20
    assert list(in_requests.blocks(out.view)) == []  # nothing left that no check could read
    assert events == [("pii.model", "picture", "removed", {"types": {"email": 1}})]
    body = SHAPES[shape](before)
    assert (await look()).changed and len(events) == 1  # the history comes back: counted once


@pytest.fixture
async def gate(env: Env) -> Gate:
    return await _gateway(env, Upstream())


async def test_a_gateway_sends_the_covered_picture_and_still_tells_the_unread(gate: Gate) -> None:
    gate.env.svc.guard.pictures.use(lambda: Fake(line(MAIL, 20, 20)))
    await gate.policy({**ON, "modes": {**ON["modes"], "input.unread": "enforce"}})

    def body(data: bytes) -> dict[str, Any]:
        out = message("what is in this picture?")
        source = {"type": "base64", "media_type": "image/png", "data": _b64(data)}
        out["messages"][0]["content"].append({"type": "image", "source": source})
        return out

    r = await gate.send(body(file()))
    assert r.status_code == 200, r.text
    (picture,) = in_requests.blocks(json.loads(gate.up.calls[-1].content))
    assert max(opened(picture.data() or b"").getpixel((50, 30))) < 20
    assert not [e for e in await gate.events() if e.control == "input.unread"]
    r = await gate.send(body(_moving()))
    assert r.status_code >= 400 and len(gate.up.calls) == 1


# The files, and the real networks


def test_a_file_that_is_not_the_expected_one_is_not_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        ocr_files.urllib.request, "urlopen", lambda *_a, **_k: io.BytesIO(b"something else")
    )
    with pytest.raises(ocr_files.FetchError, match="unexpected SHA-256"):
        ocr_files.fetch(tmp_path)
    assert not ocr_files.present(tmp_path) and list(tmp_path.iterdir()) == []
    assert ocr_files.main([]) == 2


@pytest.mark.skipif(
    not ocr_files.present(Path(os.environ.get("EVOKAI_OCR_MODEL", "/nowhere"))),
    reason="EVOKAI_OCR_MODEL is not a folder with the networks",
)
@pytest.mark.parametrize("turn", [0, 4, 90, 180])
async def test_the_real_networks(turn: int) -> None:
    from PIL import ImageDraw, ImageFont

    page = Image.new("RGB", (900, 260), WHITE)
    draw = ImageDraw.Draw(page)
    font = ImageFont.load_default(34)
    draw.text((40, 40), "Nulla di nuovo, arrivato ieri", font=font, fill=(0, 0, 0))
    draw.text((40, 120), f"Scrivimi a {MAIL} oggi", font=font, fill=(0, 0, 0))
    page = page.rotate(turn, expand=True, fillcolor=WHITE)
    out = io.BytesIO()
    page.save(out, "PNG")
    r = pictures.PictureReader(os.environ["EVOKAI_OCR_MODEL"], timeout=60)
    texts: list[str] = []

    async def mails(text: str) -> pictures.Found:  # ruff: ignore[unused-async]
        texts.append(text)
        found = pictures.Found()
        found.add(pictures.loose(text, {"email"}), cover=True)
        return found

    shown = await r.show(out.getvalue(), "image/png", mails, scope="x")
    assert MAIL in texts[0] and "arrivato" in texts[0]
    await r.show(shown.data, "image/png", mails, scope="x")
    assert "@" not in texts[1] and "arrivato" in texts[1] and "oggi" in texts[1]
