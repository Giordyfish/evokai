"""JSON Schemas somebody else wrote: checked and applied without trusting them.

A schema can ask for more than a comparison. ``$ref`` may name any address, which ``jsonschema``
fetches by itself; ``pattern`` may take Python's ``re`` minutes on a few characters, holding the
whole process; references may call each other until nothing is left. Here nothing is ever fetched,
only references inside the schema itself are followed, patterns never run on ``re`` (see
``evokai.core.linear``), and every schema gets a fixed time to do its work: a remote server's a
short one, past which what costs too much is left out; an application's own a longer one.

Every use of ``jsonschema`` on a schema that comes from outside the code goes through this module.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable, Generator, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from typing import Any

import attrs
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError
from jsonschema.validators import extend
from referencing import Registry

from evokai.core.linear import MAX_PATTERN as LINEAR_PATTERN
from evokai.core.linear import Pattern, PatternError, compiled
from evokai.core.util import TtlCache

MAX_BYTES = 200_000
"""The longest remote schema that is looked at, as JSON."""
SECONDS = 0.25
"""What the schema of a remote server may take."""
OWN_SECONDS = 2.0
"""What an application's own schema may take, on one value."""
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


_until: ContextVar[float] = ContextVar("evokai_schema_until")
"""When the schema at work must have ended, in the time this thread has worked."""
_remote: ContextVar[bool] = ContextVar("evokai_schema_remote", default=False)
"""Whether the schema at work is a remote server's."""


def _in_time() -> None:
    if time.thread_time() > _until.get():
        raise _Late


class _TooSlow(SchemaError):
    """The schema took longer than it may."""


def _within[T](work: Callable[[], T], seconds: float, *, remote: bool) -> T:
    """Do the work in its time, which is this thread's own: a busy computer is no fault of a schema.

    What is late is tried once more. Python may stop to clean its memory in the middle of a schema
    that costs nothing, and would do so again only much later.

    Returns:
        What the work returns. :class:`SchemaError` when it is late twice.
    """
    try:
        with _budget(seconds, remote=remote):
            return work()
    except _TooSlow:
        with _budget(seconds, remote=remote):
            return work()


@contextmanager
def _budget(seconds: float, *, remote: bool) -> Generator[None]:
    until = _until.set(time.thread_time() + seconds)
    whose = _remote.set(remote)
    try:
        yield
    finally:
        _remote.reset(whose)
        _until.reset(until)


_verdicts: TtlCache[bytes, str] = TtlCache(max_items=5_000, ttl_seconds=REMEMBERED)
"""Why a remote schema is not used, by its hash; empty: it is."""


@lru_cache(maxsize=512)
def _compiled(pattern: str) -> Pattern | None:
    """A pattern ready to run.

    Returns:
        It, or None when it is not a regular expression.
    """
    try:
        return compiled(pattern)
    except PatternError:
        return None


def _matches(pattern: Any, text: str) -> bool | None:
    """Whether a pattern is found in a text.

    An application's own pattern RE2 cannot run gets a time limit, and past it the schema is not
    applied; a remote server's is not run at all.

    Returns:
        The answer, or None when the pattern was not run.

    Raises:
        SchemaError: An application's own pattern takes too long.
    """
    _in_time()
    if not isinstance(pattern, str):
        return None
    remote = _remote.get()
    if remote and (len(pattern) > MAX_PATTERN or len(text) > MAX_PATTERN_TEXT):
        return None
    if len(pattern) > LINEAR_PATTERN:
        raise SchemaError("a pattern of the schema is too long")
    found = _compiled(pattern)
    if found is None or (remote and not found.linear):
        return None
    try:
        return found.plain(text) if remote else found.search(text)
    except PatternError:
        raise SchemaError("a pattern of the schema takes too long to run") from None
    except UnicodeError:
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


def _evaluated(validator: Any, instance: Any, schema: Any) -> set[str]:
    """The names of an object that a schema looks at, those its valid parts look at included.

    ``jsonschema`` has the same walk, but with every pattern on ``re``.

    Returns:
        The names.
    """
    _in_time()
    if not isinstance(schema, dict):
        return set()
    out: set[str] = set()
    for key in ("$ref", "$dynamicRef"):
        if (ref := schema.get(key)) is not None:
            there = validator._resolver.lookup(ref)
            at = validator.evolve(schema=there.contents, _resolver=there.resolver)
            out |= _evaluated(at, instance, there.contents)
    out |= (schema.get("properties") or {}).keys() & instance.keys()
    for pattern in schema.get("patternProperties") or {}:
        out |= {name for name in instance if _matches(pattern, name)}

    def fits(value: Any, part: Any) -> bool:
        return next(iter(validator.descend(value, part)), None) is None

    for key in ("additionalProperties", "unevaluatedProperties"):
        if (part := schema.get(key)) is not None:
            out |= {name for name, value in instance.items() if fits(value, part)}
    for name, part in (schema.get("dependentSchemas") or {}).items():
        if name in instance:
            out |= _evaluated(validator, instance, part)
    for key in ("allOf", "oneOf", "anyOf"):
        for part in schema.get(key) or []:
            if fits(instance, part):
                out |= _evaluated(validator, instance, part)
    if "if" in schema:
        held = fits(instance, schema["if"])
        if held:
            out |= _evaluated(validator, instance, schema["if"])
        branch = "then" if held else "else"
        if branch in schema:
            out |= _evaluated(validator, instance, schema[branch])
    return out


def _unevaluated(
    validator: Any, wanted: Any, instance: Any, schema: Any
) -> Iterator[ValidationError]:
    if not validator.is_type(instance, "object"):
        return
    known = _evaluated(validator, instance, schema)
    extra = [
        name
        for name, value in instance.items()
        if name not in known
        and next(iter(validator.descend(value, wanted, path=name)), None) is not None
    ]
    if extra:
        names = ", ".join(repr(name) for name in sorted(extra))
        be = "was" if len(extra) == 1 else "were"
        yield ValidationError(f"Unevaluated properties are not allowed ({names} {be} unexpected)")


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
    "unevaluatedProperties": _unevaluated,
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
    seen: set[tuple[int, bool]] = set()  # a part may be there many times, or hold itself
    while todo:
        part, names = todo.pop()
        if isinstance(part, (list, dict)):
            if (id(part), names) in seen:
                continue
            seen.add((id(part), names))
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
        _TooSlow: The time was over.
        SchemaError: Something else did.
    """
    try:
        return list(kind(schema, registry=Registry()).iter_errors(value))
    except _Late:
        raise _TooSlow("the schema takes too long to apply") from None
    except SchemaError:
        raise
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
    _within(lambda: _well_formed(_OWN, schema), OWN_SECONDS, remote=False)


def errors(schema: dict[str, Any], value: Any) -> list[ValidationError]:
    """What an application's own schema has to say of a value.

    Returns:
        The errors, by their place in the value. :class:`SchemaError` when the schema
        cannot be applied, or takes too long.
    """
    _only_local(schema)
    return _sorted(_within(lambda: _run(_OWN, schema, value), OWN_SECONDS, remote=False))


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
    return _sorted(_within(lambda: _run(_REMOTE, schema, value), SECONDS, remote=True))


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
        try:
            _within(lambda: _well_formed(_REMOTE, schema), SECONDS, remote=True)
            why = ""
        except SchemaError as e:
            why = str(e)
        _verdicts.set(key, why)
    if why:
        raise SchemaError(why)


def _sorted(found: list[ValidationError]) -> list[ValidationError]:
    # As text: a place may mix names and positions.
    return sorted(found, key=lambda e: [str(p) for p in e.absolute_path])
