"""An approval's correction: merged over the proposal, checked against the agent's schema."""

from __future__ import annotations

from typing import Any

import pytest

from evokai.workflows.corrections import TEXT_SCHEMA, CorrectionError, apply_correction

AB = {"type": "object", "properties": {"a": {"type": "string"}, "b": {"type": "integer"}}}


def _refused(
    schema: dict[str, Any], values: Any, fields: list[str] | None = None
) -> CorrectionError:
    with pytest.raises(CorrectionError) as e:
        apply_correction(schema, fields, {"a": "x", "b": 1}, values)
    return e.value


def test_a_partial_correction_merges_over_the_proposal() -> None:
    assert apply_correction(AB, None, {"a": "x", "b": 1}, {"b": 2}) == (
        {"a": "x", "b": 2},
        [{"field": "b", "before": 1, "after": 2}],
    )


def test_an_unchanged_value_is_no_change() -> None:
    assert apply_correction(AB, None, {"a": "x", "b": 1}, {"b": 1}) == ({"a": "x", "b": 1}, [])


def test_a_field_outside_fields_is_refused() -> None:
    e = _refused(AB, {"b": 2}, fields=["a"])
    assert e.code == "field_not_editable" and e.extra["problems"] == ["b: not editable"]


def test_a_value_outside_the_enum_names_its_path() -> None:
    schema = {"type": "object", "properties": {"kind": {"enum": ["x", "y"]}}}
    e = _refused(schema, {"kind": "z"})
    assert e.code == "invalid_values" and e.extra["problems"][0].startswith("kind:")


def test_null_is_accepted_on_a_nullable_field() -> None:
    schema = {"type": "object", "properties": {"days": {"type": ["integer", "null"]}}}
    corrected, changes = apply_correction(schema, None, {"days": 3}, {"days": None})
    assert corrected == {"days": None} and changes == [
        {"field": "days", "before": 3, "after": None}
    ]


def test_a_nested_object_is_validated_whole() -> None:
    schema = {
        "type": "object",
        "properties": {
            "customer": {
                "type": "object",
                "required": ["found"],
                "properties": {"found": {"type": "boolean"}},
            }
        },
    }
    e = _refused(schema, {"customer": {}})
    assert e.code == "invalid_values"
    assert e.extra["problems"] == ["customer: 'found' is a required property"]


def test_text_output_is_corrected_as_a_string() -> None:
    assert apply_correction(TEXT_SCHEMA, None, "Hi", "Hello") == (
        "Hello",
        [{"field": "text", "before": "Hi", "after": "Hello"}],
    )


def test_text_output_refuses_an_object() -> None:
    with pytest.raises(CorrectionError) as e:
        apply_correction(TEXT_SCHEMA, None, "Hi", {"text": "x"})
    assert e.value.code == "invalid_values"


def test_values_must_be_an_object_for_an_object_schema() -> None:
    assert _refused(AB, "x").code == "invalid_values"


def test_changes_follow_the_schema_order() -> None:
    _, changes = apply_correction(AB, None, {"a": "x", "b": 1}, {"b": 2, "a": "y"})
    assert [c["field"] for c in changes] == ["a", "b"]


def test_a_field_left_as_proposed_is_not_checked_again() -> None:
    # A masked run stores "[PHONE]", which no longer matches the pattern the agent's answer met.
    schema = {
        "type": "object",
        "properties": {
            "phone": {"type": "string", "pattern": "^[0-9 +]+$"},
            "note": {"type": "string"},
        },
    }
    proposal = {"phone": "[PHONE]", "note": "call"}
    corrected, changes = apply_correction(schema, ["note"], proposal, {"note": "call tomorrow"})
    assert corrected == {"phone": "[PHONE]", "note": "call tomorrow"}
    assert [c["field"] for c in changes] == ["note"]


def test_a_changed_field_that_breaks_the_pattern_is_still_refused() -> None:
    schema = {
        "type": "object",
        "properties": {"phone": {"type": "string", "pattern": "^[0-9 +]+$"}},
    }
    with pytest.raises(CorrectionError) as e:
        apply_correction(schema, None, {"phone": "123"}, {"phone": "abc"})
    assert e.value.code == "invalid_values" and e.value.extra["problems"][0].startswith("phone:")
