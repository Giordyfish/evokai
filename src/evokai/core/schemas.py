"""JSON Schemas somebody else wrote: checked and applied without trusting them.

A schema can ask for more than a comparison. ``$ref`` may name any address, which ``jsonschema``
fetches by itself; ``pattern`` may take Python's ``re`` minutes on a few characters, holding the
whole process; references may call each other until nothing is left. Here nothing is ever fetched,
only references inside the schema itself are followed, patterns run on RE2 (whose time is linear in
the text), and the schema of a remote server gets a fixed time to do its work.

Every use of ``jsonschema`` on a schema that comes from outside the code goes through this module.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections.abc import Callable, Iterator, Mapping
from contextvars import ContextVar
from functools import lru_cache
from typing import Any

import attrs
import re2
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError
from jsonschema.validators import extend
from referencing import Registry

from evokai.core.util import TtlCache

MAX_BYTES = 200_000
"""The longest remote schema that is looked at, as JSON."""
SECONDS = 0.25
"""What the schema of a remote server may take."""
REMEMBERED = 600
"""Seconds a verdict on a remote schema is kept: a slow one costs its time once."""
MAX_PATTERN = 1_000
MAX_PATTERN_TEXT = 10_000
"""The longest text a remote schema's pattern is run on."""

_DATA = frozenset({"const", "enum", "default", "examples"})
"""Keywords whose value is data: what looks like a reference there is none."""
_NAMED = frozenset({"properties", "patternProperties", "$defs", "definitions", "dependentSchemas"})
"""Keywords whose value names schemas: its keys are names, not keywords."""
_REFERENCES = ("$ref", "$dynamicRef", "$recursiveRef")


class SchemaError(ValueError):
    """A schema that cannot be used. Its text says why, without quoting the schema."""


class _Late(Exception):
    """The time is over."""


_until: ContextVar[float | None] = ContextVar("evokai_schema_until", default=None)
"""When the schema at work must have ended; None: it is one of an application's own."""


def _in_time() -> None:
    until = _until.get()
    if until is not None and time.monotonic() > until:
        raise _Late


def _options() -> re2.Options:
    out = re2.Options()
    out.log_errors = False
    out.max_mem = 1 << 20
    return out


_OPTIONS = _options()
_verdicts: TtlCache[bytes, str] = TtlCache(max_items=5_000, ttl_seconds=REMEMBERED)
"""Why a remote schema is not used, by its hash; empty: it is."""


@lru_cache(maxsize=512)
def _compiled(pattern: str) -> Any:
    """A pattern as RE2 runs it.

    Returns:
        It, or None when RE2 cannot (a lookaround, a backreference, too large).
    """
    try:
        return re2.compile(pattern, _OPTIONS)
    except (re2.error, UnicodeError):
        return None


def _matches(pattern: Any, text: str) -> bool | None:
    """Whether a pattern is found in a text.

    An application's own pattern RE2 cannot run is run by ``re``, as every other pattern an
    application writes; a remote server's is not run at all.

    Returns:
        The answer, or None when the pattern was not run.
    """
    _in_time()
    if not isinstance(pattern, str):
        return None
    remote = _until.get() is not None
    if remote and (len(pattern) > MAX_PATTERN or len(text) > MAX_PATTERN_TEXT):
        return None
    found = _compiled(pattern)
    try:
        if found is not None:
            return found.search(text) is not None
        return None if remote else re.search(pattern, text) is not None
    except (UnicodeError, re.error, re2.error):
        return None


def _pattern(validator: Any, pattern: Any, instance: Any, _: Any) -> Iterator[ValidationError]:
    if validator.is_type(instance, "string") and _matches(pattern, instance) is False:
        yield ValidationError(f"{instance!r} does not match {pattern!r}")


def _pattern_properties(
    validator: Any, patterns: Any, instance: Any, _: Any
) -> Iterator[ValidationError]:
    if not validator.is_type(instance, "object"):
        return
    for pattern, sub in patterns.items():
        for name, value in instance.items():
            if _matches(pattern, name):
                yield from validator.descend(value, sub, path=name, schema_path=pattern)


def _additional(
    validator: Any, allowed: Any, instance: Any, schema: Any
) -> Iterator[ValidationError]:
    if not validator.is_type(instance, "object"):
        return
    patterns = schema.get("patternProperties") or {}
    known = schema.get("properties") or {}
    extra = []
    for name in instance:
        if name in known:
            continue
        # A pattern that was not run might allow the name: it is not held against the call.
        if any(_matches(pattern, name) is not False for pattern in patterns):
            continue
        extra.append(name)
    if validator.is_type(allowed, "object"):
        for name in extra:
            yield from validator.descend(instance[name], allowed, path=name)
    elif not allowed and extra:
        names = ", ".join(repr(name) for name in sorted(extra))
        be = "was" if len(extra) == 1 else "were"
        yield ValidationError(f"Additional properties are not allowed ({names} {be} unexpected)")


def _unique(validator: Any, wanted: Any, instance: Any, _: Any) -> Iterator[ValidationError]:
    if not wanted or not validator.is_type(instance, "array"):
        return
    seen = {json.dumps(item, sort_keys=True, default=str) for item in instance}
    if len(seen) != len(instance):
        yield ValidationError(f"{instance!r} has non-unique elements")


def _not_run(*_: Any) -> Iterator[ValidationError]:
    """These look for patterns by themselves, with ``re``: a remote schema does without.

    Yields:
        Nothing.
    """
    yield from ()


def _timed(check: Callable[..., Any]) -> Callable[..., Iterator[ValidationError]]:
    def run(validator: Any, value: Any, instance: Any, schema: Any) -> Iterator[ValidationError]:
        _in_time()
        for error in check(validator, value, instance, schema) or ():
            _in_time()
            yield error

    return run


_KEYWORDS: dict[str, Any] = {
    **Draft202012Validator.VALIDATORS,
    "pattern": _pattern,
    "patternProperties": _pattern_properties,
    "additionalProperties": _additional,
    "uniqueItems": _unique,
}


def _same_class(self: Any, **changes: Any) -> Any:
    """A validator for a part of the schema.

    ``jsonschema`` would pick the class a part names in its own ``$schema``: one that fetches and
    runs patterns with ``re``.

    Returns:
        The validator.
    """
    return attrs.evolve(self, **changes)


def _validator(keywords: Mapping[str, Any]) -> Any:
    made = extend(Draft202012Validator, {k: _timed(check) for k, check in keywords.items()})
    made.evolve = _same_class  # type: ignore[method-assign]
    return made


_OWN: Any = _validator(_KEYWORDS)
_REMOTE: Any = _validator({**_KEYWORDS, "unevaluatedProperties": _not_run})


def _only_local(schema: Any) -> None:
    """Refuse a reference that leaves the schema.

    Raises:
        SchemaError: There is one.
    """
    todo: list[tuple[Any, bool]] = [(schema, False)]  # (value, whether its keys are names)
    while todo:
        part, names = todo.pop()
        if isinstance(part, list):
            todo += [(item, False) for item in part]
        elif isinstance(part, dict):
            for key, value in part.items():
                if names:
                    todo.append((value, False))
                elif key in _REFERENCES:
                    if not isinstance(value, str) or not value.startswith("#"):
                        raise SchemaError("the schema refers to another document")
                elif key not in _DATA:
                    todo.append((value, key in _NAMED))


def _run(kind: Any, schema: Any, value: Any) -> list[ValidationError]:
    """Every error, or :class:`SchemaError` for whatever else goes wrong.

    Returns:
        The errors.

    Raises:
        SchemaError: Something did.
    """
    try:
        return list(kind(schema, registry=Registry()).iter_errors(value))
    except _Late:
        raise SchemaError("the schema takes too long to apply") from None
    except Exception as e:
        # What a library says may hold a part of the schema or of the value.
        raise SchemaError(f"the schema cannot be applied ({type(e).__name__})") from None


def _well_formed(kind: Any, schema: Any) -> None:
    if not isinstance(schema, dict):
        raise SchemaError("the schema is not an object")
    _only_local(schema)
    errors = _run(kind, Draft202012Validator.META_SCHEMA, schema)
    if errors:
        at = "/".join(str(p)[:60] for p in list(errors[0].absolute_path)[:8]) or "(root)"
        raise SchemaError(f"not a valid JSON Schema (at {at})")


def check(schema: Any) -> None:
    """Whether an application's own schema can be used.

    :class:`SchemaError` when it is not a valid schema, or refers to another document.
    """
    _well_formed(_OWN, schema)


def errors(schema: dict[str, Any], value: Any) -> list[ValidationError]:
    """What an application's own schema has to say of a value.

    Returns:
        The errors, by their place in the value. :class:`SchemaError` when the schema
        cannot be applied.
    """
    _only_local(schema)
    return _sorted(_run(_OWN, schema, value))


def remote_errors(schema: Any, value: Any) -> list[ValidationError]:
    """What the schema of a remote server has to say of a value.

    What costs too much is left out instead of refused: a pattern RE2 cannot run, a pattern on a
    very long text, ``unevaluatedProperties``.

    Args:
        schema: The schema, whatever the server sent.
        value: The value.

    Returns:
        The errors, by their place in the value. :class:`SchemaError` when the schema
        cannot be used (see :func:`check_remote`).
    """
    check_remote(schema)
    token = _until.set(time.monotonic() + SECONDS)
    try:
        return _sorted(_run(_REMOTE, schema, value))
    finally:
        _until.reset(token)


def check_remote(schema: Any) -> None:
    """Whether the schema of a remote server can be used.

    Raises:
        SchemaError: It is not a schema, refers to another document, is too long or too slow.
    """
    try:
        text = json.dumps(schema, ensure_ascii=False).encode()
    except (TypeError, ValueError, RecursionError):
        raise SchemaError("the schema is not JSON") from None
    if len(text) > MAX_BYTES:
        raise SchemaError("the schema is too long")
    key = hashlib.sha256(text).digest()
    why = _verdicts.get(key)
    if why is None:
        token = _until.set(time.monotonic() + SECONDS)
        try:
            _well_formed(_REMOTE, schema)
            why = ""
        except SchemaError as e:
            why = str(e)
        finally:
            _until.reset(token)
        _verdicts.set(key, why)
    if why:
        raise SchemaError(why)


def _sorted(found: list[ValidationError]) -> list[ValidationError]:
    # As text: a place may mix names and positions.
    return sorted(found, key=lambda e: [str(p) for p in e.absolute_path])
