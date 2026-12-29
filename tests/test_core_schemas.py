"""JSON Schemas of strangers: nothing is fetched, nothing holds the process."""

from __future__ import annotations

import http.server
import threading
import time
from collections.abc import Iterator
from typing import Any

import pytest

from evokai.core import schemas
from evokai.guard import tools as guard_tools
from evokai.mcp import client


def obj(**props: Any) -> dict[str, Any]:
    return {"type": "object", "properties": props}


SLOW = "a" * 40 + "!"


@pytest.fixture
def inside() -> Iterator[tuple[str, list[str]]]:
    """A server only this machine reaches, and what it was asked."""
    asked: list[str] = []

    class Inside(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            asked.append(self.path)
            body = b'{"type": "object", "required": ["INTERNAL-NAME"]}'
            self.send_response(200)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            """Quiet."""

    server = http.server.HTTPServer(("127.0.0.1", 0), Inside)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", asked
    server.shutdown()
    server.server_close()


def test_a_reference_to_another_document_is_never_followed(
    inside: tuple[str, list[str]],
) -> None:
    at, asked = inside
    addresses = (f"{at}/latest", f"{at}/x#/a", "file:///etc/hostname", "other.json", "//x/y")
    for to in addresses:
        for schema in (
            {"type": "object", "$ref": to},
            obj(a={"$ref": to}),
            obj(a={"anyOf": [{"$dynamicRef": to}]}),
            {**obj(a={"$ref": "#/$defs/b"}), "$defs": {"b": {"$ref": to}}},
        ):
            with pytest.raises(schemas.SchemaError) as e:
                schemas.remote_errors(schema, {"a": 1})
            assert "INTERNAL" not in str(e.value) and at not in str(e.value)
            with pytest.raises(schemas.SchemaError):
                schemas.check(schema)
            # Not held against the call: the tool's own server reads the arguments.
            assert guard_tools.check_args({"a": 1}, schema).allowed
            assert client.output_schema({"name": "t", "outputSchema": schema}) is None
    # A base address of the schema's own does not make a local reference a remote one.
    for based in (
        {"$id": f"{at}/base", "$ref": "#missing"},
        {"$id": f"{at}/base", **obj(a={"$id": "sub", "$ref": "#/$defs/none"})},
    ):
        with pytest.raises(schemas.SchemaError):
            schemas.remote_errors(based, {"a": 1})
    assert asked == []


def test_ordinary_schemas_work_as_before() -> None:
    schema = {
        **obj(
            day={"$ref": "#/$defs/day"},
            items={"type": "array", "uniqueItems": True, "items": {"type": "integer"}},
            kind={"enum": ["a", "b"]},
        ),
        "$schema": "http://json-schema.org/draft-07/schema#",
        "patternProperties": {"^x-": {"type": "string"}},
        "additionalProperties": False,
        "required": ["day"],
        "$defs": {"day": {"type": "string", "pattern": r"^\d{4}-\d{2}$"}},
    }
    good = {"day": "2026-12", "items": [1, 2], "kind": "a", "x-note": "y"}
    assert schemas.remote_errors(schema, good) == [] == schemas.errors(schema, good)
    for bad, word in (
        ({"day": "december"}, "does not match"),
        ({}, "'day' is a required property"),
        ({"day": "2026-12", "items": [1, 1]}, "non-unique"),
        ({"day": "2026-12", "x-note": 3}, "is not of type 'string'"),
        ({"day": "2026-12", "other": 3}, "Additional properties are not allowed ('other' was"),
        ({"day": "2026-12", "kind": "c"}, "is not one of"),
    ):
        for apply in (schemas.remote_errors, schemas.errors):
            (error,) = apply(schema, bad)
            assert word in error.message
        assert not guard_tools.check_args(bad, schema).allowed
    # A property that is called like a keyword is a property.
    named = obj(**{"$ref": {"type": "string"}, "pattern": {"type": "string"}})
    assert schemas.remote_errors(named, {"$ref": "x", "pattern": "("}) == []
    assert len(schemas.remote_errors(named, {"$ref": 1})) == 1
    # Data that looks like a reference is data.
    assert schemas.remote_errors(obj(a={"const": {"$ref": "http://x"}}), {}) == []


@pytest.mark.parametrize(
    "schema",
    [
        obj(a={"pattern": "^(a+)+$"}),
        # A part cannot bring back a validator that runs patterns with ``re``.
        obj(a={"$schema": "http://json-schema.org/draft-07/schema#", "pattern": "^(a+)+$"}),
        {"patternProperties": {"^(a+)+$": False}},
        {"patternProperties": {"^(a+)+$": {}}, "additionalProperties": False},
        {"patternProperties": {"^(a+)+$": {}}, "unevaluatedProperties": False},
        obj(a={"pattern": "^(?=a)(a+)+$"}),
        obj(a={"pattern": "(" + "|".join("[a-z]{100}x" for _ in range(80)) + ")$"}),
        {
            "$ref": "#/$defs/n0",
            "$defs": {
                f"n{i}": {"allOf": [{"$ref": f"#/$defs/n{i + 1}"}] * 2} if i < 40 else {}
                for i in range(41)
            },
        },
        {"$ref": "#"},
        obj(b={"items": {"enum": list(range(20_000))}}),
        {"allOf": [{}] * 60_000},
    ],
)
def test_no_schema_of_a_server_holds_the_process(schema: dict[str, Any]) -> None:
    value = {"a": SLOW, SLOW: 1, "b": [-1] * 20_000}
    t0 = time.perf_counter()
    guard_tools.check_args(value, schema)
    client.output_schema({"name": "t", "outputSchema": schema})
    client.structured_result({"structuredContent": value}, schema, "t")
    assert time.perf_counter() - t0 < 5  # each step has ``SECONDS``; the machine may be busy


def test_what_is_no_schema_is_said_without_its_content() -> None:
    for schema in (["x"], "x", {"type": "SECRET"}, {"required": "SECRET"}, {"a": {1, 2}}):
        with pytest.raises(schemas.SchemaError) as e:
            schemas.check_remote(schema)
        assert "SECRET" not in str(e.value)


def test_an_applications_own_pattern_still_runs_in_full() -> None:
    """RE2 has no lookaheads: an owner's pattern that needs one is run as it always was."""
    schema = obj(code={"type": "string", "pattern": r"^(?!0)\d+$"})
    schemas.check(schema)
    assert schemas.errors(schema, {"code": "12"}) == []
    assert len(schemas.errors(schema, {"code": "012"})) == 1
    # A server's is left out instead: its server reads the value anyway.
    assert schemas.remote_errors(schema, {"code": "012"}) == []


def test_content_that_does_not_fit_its_schema_is_dropped() -> None:
    schema = {**obj(n={"type": "integer"}), "required": ["n"]}
    assert client.structured_result({"structuredContent": {"n": 1}}, schema, "t")[0] == {"n": 1}
    assert client.structured_result({"structuredContent": {"n": "x"}}, schema, "t") == (None, None)
