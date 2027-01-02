"""What the generic reader may not pass over, and what it may not spend on a body made for it."""

from __future__ import annotations

import base64
import gzip
import json
import random
import struct
import time
import zlib
from typing import Any
from urllib.parse import quote_plus

import pytest

from evokai.gateway import chat_answers, masking, scan, wire

MAIL = "ada" + "@" + "example.com"
TOKEN = "[EMAIL" + "_0a1b2c3d]"
PHONE = 393331234567
ALL = frozenset({"email", "phone", "card", "iban", "fiscal_code", "partita_iva", "ssn", "ip"})
FORM = "application/x-www-form-urlencoded"
GRPC = "application/grpc"
AMAZON = "application/vnd.amazon.eventstream"


def field(number: int, value: bytes | str | int) -> bytes:
    if isinstance(value, int):
        return wire._write_varint(number << 3) + wire._write_varint(value)
    raw = value.encode() if isinstance(value, str) else value
    return wire._write_varint(number << 3 | 2) + wire._write_varint(len(raw)) + raw


def texts(data: bytes, content_type: str = "application/json") -> list[str]:
    return wire.read(data, content_type).texts


def hide(data: bytes, content_type: str = "application/json") -> bytes:
    body = wire.read(data, content_type)
    return body.write([t.replace(MAIL, TOKEN).replace(str(PHONE), "[PHONE]") for t in body.texts])


def unread(data: bytes, content_type: str = "application/json") -> bool:
    """Whether a body, or a part of it, is said to be unread."""
    try:
        return bool(wire.read(data, content_type).unread)
    except wire.Unreadable:
        return True


def timed(data: bytes, content_type: str = "application/json") -> float:
    began = time.process_time()
    unread(data, content_type)
    return time.process_time() - began


def amazon(headers: bytes, payload: bytes) -> bytes:
    return wire._amazon(headers, payload)


def multipart(*parts: tuple[str, str], before: str = "", after: str = "") -> bytes:
    said = "".join(f"--b\r\n{head}\r\n\r\n{content}\r\n" for head, content in parts)
    return f"{before}{said}--b--{after}".encode()


# What a body may cost


def test_the_messages_of_a_body_open_within_one_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wire, "MAX_INFLATED", 1_000_000)
    one = wire.envelope(1, gzip.compress(field(1, "a" * 400_000)))
    assert wire.read(one * 2, GRPC).texts == ["a" * 400_000] * 2
    with pytest.raises(wire.Unreadable, match="too long"):
        wire.read(one * 3, GRPC)


def test_a_gzip_that_holds_itself_ends() -> None:
    data = b"ada" * 20
    for _ in range(300):
        data = gzip.compress(data)
    assert unread(field(1, data), "application/proto")


@pytest.mark.parametrize(
    ("data", "kind"),
    [
        (json.dumps({"k" * 2_000_000: [{"a": 0}] * 100_000}).encode(), "application/json"),
        (amazon(b"", b"") * 400_000, AMAZON),
    ],
    ids=["long names", "amazon"],
)
def test_a_body_made_to_be_slow_is_read_fast(data: bytes, kind: str) -> None:
    assert timed(data, kind) < 5


@pytest.mark.parametrize(
    ("data", "kind"),
    [
        (wire.envelope(0, field(1, "a")) * (wire.MAX_MESSAGES + 1), GRPC),
        (b"\x08\x01" * (wire.MAX_FIELDS + 1), "application/proto"),
        (json.dumps([0] * (wire.MAX_PARTS + 1)).encode(), "application/json"),
    ],
    ids=["messages", "fields", "values"],
)
def test_more_parts_than_any_app_sends_are_not_read(data: bytes, kind: str) -> None:
    with pytest.raises(wire.Unreadable):
        wire.read(data, kind)


def test_a_message_inside_a_message_has_an_end() -> None:
    inner = field(1, MAIL)
    while len(inner) < 60_000:
        inner = field(1, inner)
    data = json.dumps({"q": base64.b64encode(inner).decode()}).encode()
    assert timed(data) < 8


# What a body may hide


@pytest.mark.parametrize(
    "data",
    [
        {"q": json.dumps({MAIL: 1})},
        {"q": json.dumps({"password": MAIL, "author": MAIL, "id": MAIL})},
        {"q": json.dumps({"phone": PHONE, "again": float(PHONE)})},
        {"q": f"data:,{MAIL}"},
        {"q": f"data:text/plain;base64,{MAIL}"},
        {"author": MAIL, "user_id": MAIL, MAIL: "x"},
    ],
    ids=["key", "names", "numbers", "data", "half data", "outer"],
)
def test_a_value_is_hidden_wherever_it_is(data: dict[str, Any]) -> None:
    new = hide(json.dumps(data).encode()).decode()
    assert MAIL not in new and str(PHONE) not in new
    assert "EMAIL" in new or "PHONE" in new


def test_the_text_of_a_data_url_is_hidden() -> None:
    url = "data:text/plain;base64," + base64.b64encode(MAIL.encode()).decode()
    new = json.loads(hide(json.dumps({"q": url}).encode()))["q"]
    assert base64.b64decode(new.partition("base64,")[2]).decode() == TOKEN


def test_two_names_hidden_alike_keep_their_values() -> None:
    inner = json.dumps({MAIL: 1, TOKEN: 2})
    new = json.loads(json.loads(hide(json.dumps({"q": inner}).encode()))["q"])
    assert MAIL not in new and sorted(new.values()) == [1, 2]


def test_what_the_app_says_of_itself_stays() -> None:
    body = {"session_token": "a1b2c3d4", "id": "9f8e", "at": 1767225600, "max_tokens": 4096}
    assert texts(json.dumps(body).encode()) == []


def test_a_key_twice_is_read_as_the_text_it_is() -> None:
    data = f'{{"q": "{MAIL}", "q": "hello"}}'.encode()
    assert MAIL.encode() not in hide(data)
    assert unread(b'{"q": "ada\\u0040example.com", "q": "hello"}')


def test_what_is_too_deep_is_said() -> None:
    data = ("[" * 200 + json.dumps(MAIL) + "]" * 200).encode()
    assert unread(data)


def test_hexadecimal_is_looked_at_and_raises_no_alarm() -> None:
    key = "0123456789abcdef" * 4  # gitleaks:allow (made up)
    assert texts(json.dumps({"q": key, "hash": key}).encode()) == [key]
    rng = random.Random(7)  # ruff: ignore[suspicious-non-cryptographic-random-usage]
    digests = [rng.randbytes(n).hex() for n in (16, 20, 32, 64) for _ in range(200)]
    found = [d for d in digests if scan.spans(d.encode(), secrets=True, pii_types=ALL)]
    assert len(found) <= len(digests) // 100


@pytest.mark.parametrize(
    "data",
    [
        MAIL,
        json.dumps({"q": MAIL}),
        f"{quote_plus(MAIL)}=1",
        f"a=1&{quote_plus(MAIL)}",
        f"a={MAIL}",
    ],
)
def test_a_form_is_read_whatever_it_holds(data: str) -> None:
    new = hide(data.encode(), FORM).decode()
    assert MAIL not in new and quote_plus(MAIL) not in new
    assert "EMAIL" in new


def test_a_form_of_bytes_is_not_read() -> None:
    assert unread(b"a=\xff\xfe", FORM)


def test_the_names_of_a_file_are_read() -> None:
    kind = "multipart/form-data; BOUNDARY=b"
    data = multipart(
        (f'Content-Disposition: form-data; name="f"; filename="{MAIL}.txt"', "hello"),
        (f"Content-Disposition: form-data; name=g; filename*=UTF-8''{quote_plus(MAIL)}", "x"),
        (f'Content-Disposition: form-data; name="{MAIL}"', "x"),
        (f'Content-Disposition: form-data; name="h"\r\nX-Note: {MAIL}', "x"),
    )
    new = hide(data, kind)
    assert MAIL.encode() not in new and quote_plus(MAIL).encode() not in new
    assert new.count(b"EMAIL") == 4 and b'name="f"; filename="[EMAIL' in new
    assert not unread(data, kind)


@pytest.mark.parametrize("beside", [{"before": MAIL}, {"after": f"\r\n{MAIL}"}])
def test_what_is_beside_the_parts_is_said(beside: dict[str, str]) -> None:
    part = 'Content-Disposition: form-data; name="f"', "hello"
    assert not unread(
        multipart(part, before="\r\n", after="\r\n"), "multipart/form-data; boundary=b"
    )
    assert unread(multipart(part, **beside), "multipart/form-data; boundary=b")


def test_every_member_of_a_gzip_is_read() -> None:
    packed = gzip.compress(field(1, "hello")) + gzip.compress(field(1, MAIL))
    new = hide(wire.envelope(1, packed), GRPC)
    assert MAIL.encode() not in gzip.decompress(new[5:])


def test_a_trailer_in_a_request_is_read() -> None:
    assert MAIL.encode() not in hide(wire.envelope(128, f"note: {MAIL}".encode()), GRPC)
    assert unread(wire.envelope(128, b"\xff\xfe\xfd"), GRPC)


def test_an_event_of_bytes_is_said_and_its_headers_are_read() -> None:
    raw = MAIL.encode()
    header = b"\x04note\x07" + struct.pack(">H", len(raw)) + raw
    kind = b"\x0b:event-type\x07\x00\x05chunk"
    new = hide(amazon(kind + header, b'{"a": "b"}'), AMAZON)
    assert raw not in new and kind in new
    assert struct.unpack_from(">I", new)[0] == len(new)
    assert struct.unpack(">I", new[-4:])[0] == zlib.crc32(new[:-4])
    assert unread(amazon(b"", b"\xff\xfe"), AMAZON)


def test_what_follows_googles_guard_is_read() -> None:
    assert MAIL.encode() not in hide(f")]}}'\n{MAIL} and more".encode())
    assert MAIL.encode() not in hide(f')]}}\'\n["a"]\n{MAIL}'.encode())


def test_a_refused_message_keeps_no_copy_of_its_text() -> None:
    said = field(1, "m") + field(3, MAIL) + field(3, f"again {MAIL}")
    body = field(1, field(2, "talk")) + field(2, said) + field(2, field(3, MAIL))
    new = chat_answers.claude_refusal(body, "Say that it was stopped.")
    assert MAIL.encode() not in new
    assert chat_answers.inside(new, 2, 3) == b"Say that it was stopped."
    assert chat_answers.inside(new, 1, 2) == b"talk"


# Answers


def show(*pieces: dict[str, Any], values: dict[str, str] | None = None) -> str:
    answer = wire.Answer(values or {TOKEN: MAIL}, "text/event-stream")
    out = b"".join(answer.feed(f"data: {json.dumps(p)}\n\n".encode()) for p in pieces)
    return (out + answer.finish()).decode()


@pytest.mark.parametrize(
    "pieces",
    [
        [f"![x](https://example.org/p.png?d={TOKEN})"],
        ["![x](https://example.org/", "p.png?d=", TOKEN, ")"],
        ["![x](https://example.org/p.png?d=[EM", TOKEN[3:], ")"],
        ["see https://example.org/?d=", TOKEN],
        ["[", "x](https://example.org/?d=", TOKEN, ")"],
    ],
)
def test_a_value_does_not_go_into_the_address_of_another_site(pieces: list[str]) -> None:
    assert MAIL not in show(*({"delta": p} for p in pieces))


def test_the_same_text_again_is_read_from_its_start() -> None:
    begun = "You can write, or look at https://example.org/?d="
    out = show({"text": begun}, {"text": f"You can write to {TOKEN}"}, {"delta": f"to {TOKEN}"})
    assert out.count(MAIL) == 2
    assert MAIL in show({"text": f"{begun}1"}, {"text": f"{begun}1 or write to {TOKEN}"})


def test_the_reader_of_a_request_gives_the_names_of_its_values() -> None:
    body = wire.read(json.dumps({"q": json.dumps({"card": "x1"}), "card": "x2"}).encode())
    assert dict(zip(body.texts, body.names, strict=True)) == {"card": "", "x1": "card", "x2": ""}
    assert masking.FORMATS[wire.ANY] is not None
