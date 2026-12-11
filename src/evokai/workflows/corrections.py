"""An approval's correction: the approver's values merged over an agent's proposal and checked.

The schema is the agent step's ``output_schema`` (or the agent's own); an agent that answers text
has ``TEXT_SCHEMA`` and its correction is the whole new text.
"""

from __future__ import annotations

from typing import Any

from jsonschema import Draft202012Validator

from evokai.core.errors import BadRequest

TEXT_SCHEMA: dict[str, Any] = {"type": "string"}
"""The schema of an agent that answers text."""

TEXT_FIELD = "text"
"""The name a text answer's change carries."""


class CorrectionError(BadRequest):
    """A correction that does not fit the proposal's schema (``problems``: path and message)."""

    def __init__(self, code: str, problems: list[str]) -> None:
        """Create the error.

        Args:
            code: ``invalid_values`` or ``field_not_editable``.
            problems: ``path: message`` each.
        """
        super().__init__("The corrected values have problems.", code=code)
        self.extra = {"problems": problems}


def _is_text(schema: dict[str, Any]) -> bool:
    return schema.get("type") == "string"


def _problems(
    schema: dict[str, Any], value: Any, root: str, sent: set[str] | None = None
) -> list[str]:
    """The schema's problems with ``value``, each prefixed with its path.

    With ``sent``, a problem inside a top-level field the approver did not send is left out: the
    agent's answer already met the schema there, and a masked run stores placeholders (``[PHONE]``)
    that may no longer match a pattern the approver cannot change.

    Returns:
        One ``path: message`` line per problem, in path order.
    """
    errors = sorted(
        (
            e
            for e in Draft202012Validator(schema).iter_errors(value)
            if sent is None or not e.absolute_path or e.absolute_path[0] in sent
        ),
        key=lambda e: list(e.absolute_path),
    )
    return [f"{'.'.join(str(p) for p in e.absolute_path) or root}: {e.message}" for e in errors]


def apply_correction(
    schema: dict[str, Any], fields: list[str] | None, proposal: Any, values: Any
) -> tuple[Any, list[dict[str, Any]]]:
    """Merge the approver's values over the proposal and check the result.

    Args:
        schema: The proposal's JSON schema (``TEXT_SCHEMA`` for a text answer).
        fields: The top-level fields the approver may change (None: all of them).
        proposal: The agent's output.
        values: The changed fields only (an object), or the whole new text.

    Returns:
        The corrected output and its changes (``{field, before, after}``, top-level fields in the
        schema's order; ``text`` for a text answer).

    Raises:
        CorrectionError: A field that may not be changed (``field_not_editable``) or values the
            schema refuses (``invalid_values``).
    """
    if _is_text(schema):
        if not isinstance(values, str):
            raise CorrectionError("invalid_values", [f"{TEXT_FIELD}: the correction is a text"])
        problems = _problems(schema, values, TEXT_FIELD)
        if problems:
            raise CorrectionError("invalid_values", problems)
        changed = values != proposal
        return values, (
            [{"field": TEXT_FIELD, "before": proposal, "after": values}] if changed else []
        )
    if not isinstance(values, dict):
        raise CorrectionError("invalid_values", ["values: the correction is an object of fields"])
    props = schema.get("properties")
    order = list(props) if isinstance(props, dict) else []
    editable = set(fields) if fields is not None else (set(order) if order else None)
    if editable is not None:
        refused = [f"{k}: not editable" for k in values if k not in editable]
        if refused:
            raise CorrectionError("field_not_editable", refused)
    before = proposal if isinstance(proposal, dict) else {}
    corrected = {**before, **values}
    problems = _problems(schema, corrected, "values", set(values))
    if problems:
        raise CorrectionError("invalid_values", problems)
    keys = order + [k for k in values if k not in order]
    changes = [
        {"field": k, "before": before.get(k), "after": corrected[k]}
        for k in keys
        if k in values and corrected[k] != before.get(k)
    ]
    return corrected, changes
