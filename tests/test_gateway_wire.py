"""The generic reader: every text found and written back, in formats nobody described."""

from __future__ import annotations

import base64
import gzip
import json
import random
import re
import struct
import zlib
from collections.abc import Callable
from urllib.parse import parse_qs, urlencode

import pytest

from evokai.gateway import wire

MAIL = "ada" + "@" + "example.com"
TOKEN = "[EMAIL" + "_0a1b2c3d]"
VALUES = {TOKEN: MAIL}


def hide(data: bytes, content_type: str = "", encoding: str = "") -> bytes:
    """A body with the address hidden, as the gateway does it."""
    body = wire.read(data, content_type, encoding)
    assert body.write(list(body.texts)) == data
    return body.write([t.replace(MAIL, TOKEN) for t in body.texts])


def show(data: bytes, content_type: str, size: int, encoding: str = "") -> bytes:
    """An answer that arrives in pieces, with the address back."""
    a = wire.Answer(VALUES, content_type, encoding)
    out = [a.feed(data[i : i + size]) for i in range(0, len(data), size)]
    return b"".join(out) + a.finish()


def field(number: int, value: bytes | str | int) -> bytes:
    if isinstance(value, int):
        return wire._write_varint(number << 3) + wire._write_varint(value)
    raw = value.encode() if isinstance(value, str) else value
    return wire._write_varint(number << 3 | 2) + wire._write_varint(len(raw)) + raw


def one(data: bytes, number: int) -> bytes:
    found = wire.fields(data)
    assert found is not None
    return next(data[v:e] for n, _, v, e in found if n == number)


def test_an_answer_that_is_one_protobuf_message() -> None:
    plain = field(1, field(2, f"write to {MAIL}"))
    hidden = hide(plain, "application/proto")
    for size in (1, 5, 1000):
        assert show(hidden, "application/proto", size) == plain


# Requests


def test_json_inside_json_and_nothing_else_changes() -> None:
    body = {
        "id": "7f0c1a52-3a7e-4a57-9f0e-0f8f3f1f5d11",
        "messages": [{"text": f"write to {MAIL}"}],
        "inner": json.dumps({"q": f'say "{MAIL}"'}),
        "session_token": MAIL,
        "n": 3.5,
    }
    new = json.loads(hide(json.dumps(body, indent=1).encode(), "application/json"))
    assert new["messages"][0]["text"] == f"write to {TOKEN}"
    assert json.loads(new["inner"]) == {"q": f'say "{TOKEN}"'}
    assert (new["id"], new["session_token"], new["n"]) == (body["id"], MAIL, 3.5)


def test_a_form_as_google_sends_it() -> None:
    inner = json.dumps([[f"mail {MAIL}, è urgente", 0], ["it"]])
    data = urlencode({"f.req": json.dumps([None, inner]), "at": "AbC:123"}).encode()
    new = parse_qs(hide(data, "application/x-www-form-urlencoded;charset=UTF-8").decode())
    assert json.loads(json.loads(new["f.req"][0])[1])[0][0] == f"mail {TOKEN}, è urgente"
    assert new["at"] == ["AbC:123"]


def test_a_nested_protobuf_message_keeps_its_lengths() -> None:
    message = field(1, f"please write to {MAIL} " * 9) + field(2, 1) + field(13, "u" * 40)
    data = field(1, field(2, field(1, message) + field(3, 7))) + field(15, b"\x00\xff" * 8)
    new = hide(data, "application/proto")
    text = one(one(one(one(new, 1), 2), 1), 1).decode()
    assert text == f"please write to {TOKEN} " * 9
    assert one(one(one(one(new, 1), 2), 1), 13) == b"u" * 40
    assert one(new, 15) == b"\x00\xff" * 8


@pytest.mark.parametrize("squeezed", [False, True])
def test_the_messages_of_a_stream_are_read_one_by_one(squeezed: bool) -> None:
    raw = field(1, f"hello {MAIL}")
    payload = gzip.compress(raw) if squeezed else raw
    data = wire.envelope(int(squeezed), payload) + wire.envelope(2, b"{}")
    new = wire.envelopes(hide(data, "application/connect+proto", "gzip"))
    assert new is not None
    first = gzip.decompress(new[0][1]) if squeezed else new[0][1]
    assert one(first, 1) == f"hello {TOKEN}".encode()
    assert new[1] == (2, b"{}")


def test_a_message_written_as_hexadecimal_inside_another() -> None:
    inner = field(1, field(2, f"look for {MAIL} in the file"))
    data = field(1, inner.hex()) + field(2, field(1, "7f0c1a52-3a7e-4a57-9f0e-0f8f3f1f5d11"))
    new = bytes.fromhex(one(hide(data, "application/proto"), 1).decode())
    assert one(one(new, 1), 2) == f"look for {TOKEN} in the file".encode()


def test_files_text_is_read_and_a_picture_is_said() -> None:
    parts = (
        b'--b\r\nContent-Disposition: form-data; name="f"; filename="a.csv"\r\n\r\n'
        + f"name;mail\nAda;{MAIL}\n".encode()
        + b'\r\n--b\r\nContent-Disposition: form-data; name="g"; filename="p.png"\r\n'
        + b"Content-Type: image/png\r\n\r\n\x89PNG\x00\x01\xff\r\n--b--\r\n"
    )
    kind = "multipart/form-data; boundary=b"
    assert hide(parts, kind) == parts.replace(MAIL.encode(), TOKEN.encode())
    assert wire.read(parts, kind).unread == {"image": 1}


def test_a_file_as_base64_in_json() -> None:
    text = base64.b64encode(f"Ada wrote from {MAIL} yesterday evening".encode()).decode()
    pdf = base64.b64encode(b"%PDF-1.7 " + bytes(range(256))).decode()
    data = json.dumps({"files": [{"content": text}, {"content": pdf}]}).encode()
    new = json.loads(hide(data, "application/json"))
    assert TOKEN in base64.b64decode(new["files"][0]["content"]).decode()
    assert new["files"][1]["content"] == pdf
    assert wire.read(data, "application/json").unread == {"file": 1}


@pytest.mark.parametrize(
    ("data", "kind"),
    [
        (b"\x9f\x8e\x7d" * 40, "application/octet-stream"),
        (b"\x9f\x8e\x7d" * 40, "application/proto"),
        (b"\x00\x00\x00\x00\x03\x9f\x8e\x7d", "application/grpc"),
        (b"not a boundary", "multipart/form-data"),
    ],
)
def test_what_cannot_be_opened_is_said(data: bytes, kind: str) -> None:
    with pytest.raises(wire.Unreadable):
        wire.read(data, kind)


def test_random_messages_come_back_byte_for_byte() -> None:
    rng = random.Random(7)  # ruff: ignore[suspicious-non-cryptographic-random-usage]

    def message(depth: int) -> bytes:
        out = b""
        for _ in range(rng.randint(1, 5)):
            n = rng.randint(1, 40)
            pick = rng.random()
            if pick < 0.3 and depth:
                out += field(n, message(depth - 1))
            elif pick < 0.6:
                out += field(n, "".join(rng.choices("ab \n\"'è{[:*1", k=rng.randint(0, 60))))
            elif pick < 0.8:
                out += field(n, rng.randbytes(rng.randint(0, 90)))
            else:
                out += field(n, rng.randint(0, 1 << 60))
        return out

    for _ in range(3000):
        data = message(3)
        body = wire.read(data, "application/proto")
        assert body._again(lambda _w, t: t) == data


# Answers


def sse(*texts: str) -> bytes:
    events = [f"event: m\ndata: {json.dumps({'delta': {'text': t}})}\n\n" for t in texts]
    return ("".join(events) + "data: [DONE]\n\n").encode()


@pytest.mark.parametrize("size", [1, 7, 4096])
@pytest.mark.parametrize("cut", range(1, len(TOKEN)))
def test_a_placeholder_cut_anywhere_comes_back(cut: int, size: int) -> None:
    out = show(sse("to ", TOKEN[:cut], TOKEN[cut:] + " now", " [x]"), "text/event-stream", size)
    texts = re.findall(r'"text": ?("(?:[^"\\]|\\.)*")', out.decode())
    assert "".join(json.loads(t) for t in texts) == f"to {MAIL} now [x]"
    assert len(texts) == 4 and out.endswith(b"data: [DONE]\n\n")


def test_a_placeholder_one_letter_at_a_time() -> None:
    out = show(sse(*f"a {TOKEN} b[c"), "text/event-stream", 50).decode()
    texts = re.findall(r'"text": ?("(?:[^"\\]|\\.)*")', out)
    assert "".join(json.loads(t) for t in texts) == f"a {MAIL} b[c"


def test_an_answer_that_repeats_all_it_said_so_far() -> None:
    whole = f"write to {TOKEN} today"
    cuts = [whole[:n] for n in range(4, len(whole) + 1, 3)] + [whole]
    data = "\n".join(json.dumps({"text": c}) for c in cuts) + "\n"
    last = show(data.encode(), "application/json", 11).decode().strip().split("\n")[-1]
    assert json.loads(last) == {"text": f"write to {MAIL} today"}


def test_messages_of_a_connect_answer() -> None:
    def told(text: str) -> bytes:
        return wire.envelope(0, field(2, field(1, text)))

    data = told("to ") + told(TOKEN[:9]) + told(TOKEN[9:] + "!") + wire.envelope(2, b"{}")
    out = wire.envelopes(show(data, "application/connect+proto", 5))
    assert out is not None
    said = b"".join(one(one(p, 2), 1) for _, p in out[:3])
    assert said.decode() == f"to {MAIL}!" and out[3] == (2, b"{}")


def test_googles_chunks_keep_their_lengths_right() -> None:
    def chunk(text: str) -> str:
        body = json.dumps([["wrb.fr", None, json.dumps([None, [text]])]], ensure_ascii=False)
        return f"{len(body) + 1}\n{body}\n"

    data = ")]}'\n\n" + chunk("ciao è") + chunk(f"a {TOKEN}") + chunk("fine")
    out = show(data.encode(), "application/json; charset=utf-8", 13).decode()
    assert out.startswith(")]}'\n\n") and out.count("wrb.fr") == 3
    sizes = re.findall(r"^(\d+)\n(.*)\n", out[6:], re.MULTILINE)
    assert [int(n) for n, _ in sizes] == [len(b) + 1 for _, b in sizes]
    assert json.loads(json.loads(sizes[1][1])[0][2]) == [None, [f"a {MAIL}"]]


def test_amazons_event_stream_keeps_its_checksums() -> None:
    head = b"\x0b:event-type\x07\x00\x05chunk"
    data = b"".join(
        wire._amazon(head, json.dumps({"content": t}).encode()) for t in ("x ", TOKEN, "y")
    )
    out = show(data, "application/vnd.amazon.eventstream", 9)
    said = ""
    while out:
        size = wire.amazon_size(out)
        assert size is not None
        assert struct.unpack(">I", out[size - 4 : size])[0] == zlib.crc32(out[: size - 4])
        said += json.loads(out[12 + len(head) : size - 4])["content"]
        out = out[size:]
    assert said == f"x {MAIL}y"


def test_records_of_a_socket_and_lines_with_a_prefix() -> None:
    joiner = wire.Joiner(VALUES)

    def read(reader: wire.Reader, data: bytes) -> bytes:
        return reader.body(data, "")

    sent = f'{{"type":1,"arguments":[{{"text":"{TOKEN}"}}]}}\x1e{{"type":6}}\x1e'.encode()
    assert joiner.push(sent, read) == [sent.replace(TOKEN.encode(), MAIL.encode())]
    line = f'15:[{{"op":"append","value":"{TOKEN}"}}]\n'.encode()
    assert show(line, "text/plain", 6) == line.replace(TOKEN.encode(), MAIL.encode())


def test_a_compressed_answer_goes_out_open() -> None:
    data = json.dumps({"text": f"{TOKEN}"}).encode()
    assert json.loads(show(gzip.compress(data), "application/json", 8, "gzip")) == {"text": MAIL}


@pytest.mark.parametrize("make", [lambda: b"\xff\xfe\x00broken" * 5, lambda: b'{"half": "'])
def test_an_answer_that_cannot_be_read_passes_as_it_is(make: Callable[[], bytes]) -> None:
    assert show(make(), "application/json", 4) == make()
