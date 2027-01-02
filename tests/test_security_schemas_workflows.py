"""Schemas, templates, patterns and workflows somebody else wrote never hold the process."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import pytest

from evokai.agents import modules
from evokai.core import schemas, yamls
from evokai.core.errors import BadRequest
from evokai.workflows import definitions as wd
from evokai.workflows import expressions as ex

SLOW = "a" * 60 + "!"


def _seconds(what: Callable[[], Any]) -> float:
    began = time.process_time()
    what()
    return time.process_time() - began


# ── an application's own schemas ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "schema",
    [
        {"pattern": "^(?=a)(a|aa)+$"},
        {"type": ["object", "string"], "pattern": r"^(a|aa)+\1$"},
    ],
)
def test_a_pattern_of_an_application_has_a_time_limit(schema: dict[str, Any]) -> None:
    def run() -> None:
        with pytest.raises(schemas.SchemaError, match="too long"):
            schemas.errors(schema, SLOW)

    assert _seconds(run) < 5


def test_patterns_re2_cannot_run_still_work() -> None:
    schema = {"type": "string", "pattern": r"^(?!admin)\w+$"}
    schemas.check(schema)
    assert schemas.errors(schema, "ada") == []
    assert schemas.errors(schema, "admin1")
    named = {"patternProperties": {"^(?!x-)": {"type": "integer"}}, "unevaluatedProperties": False}
    assert schemas.errors(named, {"a": 1}) == []
    assert [e.validator for e in schemas.errors(named, {"x-a": 1})] == ["unevaluatedProperties"]


def test_references_that_double_at_each_step_stop() -> None:
    defs: dict[str, Any] = {
        f"a{i}": {"allOf": [{"$ref": f"#/$defs/a{i + 1}"}, {"$ref": f"#/$defs/a{i + 1}"}]}
        for i in range(40)
    }
    schema = {"type": "object", "$ref": "#/$defs/a0", "$defs": {**defs, "a40": {"type": "object"}}}
    schemas.check(schema)

    def run() -> None:
        with pytest.raises(schemas.SchemaError, match="too long"):
            schemas.errors(schema, {})

    assert _seconds(run) < 8


def test_a_schema_that_holds_itself_is_read_once() -> None:
    schema: dict[str, Any] = {"type": "object"}
    schema["properties"] = {"a": schema}
    schemas._only_local(schema)


def test_unevaluated_properties_counts_as_the_standard_says() -> None:
    schema = {
        "properties": {"a": {}},
        "allOf": [{"properties": {"b": {"type": "integer"}}}],
        "if": {"properties": {"kind": {"const": "x"}}, "required": ["kind"]},
        "then": {"patternProperties": {"^c": {}}},
        "else": {"$ref": "#/$defs/d"},
        "$defs": {"d": {"dependentSchemas": {"d": {"properties": {"d": {}, "e": {}}}}}},
        "unevaluatedProperties": {"type": "null"},
    }
    for value, fine in (
        ({"a": 1, "b": 2}, True),
        ({"kind": "x", "c1": 1}, True),
        ({"c1": 1}, False),
        ({"d": 1, "e": 1}, True),
        ({"e": 1}, False),
        ({"z": None}, True),
    ):
        assert (schemas.errors(schema, value) == []) is fine, value


# ── workflow definitions ─────────────────────────────────────────────────────────────────────────

WAIT = {"id": "w", "kind": "wait", "seconds": 1}


def _bomb(key: str) -> str:
    lines = ["a0: &a0 [x, x, x, x, x, x, x, x, x, x]"]
    lines.extend(f"a{i}: &a{i} [" + ", ".join([f"*a{i - 1}"] * 10) + "]" for i in range(1, 9))
    return "\n".join([*lines, f"{key}: *a8"])


@pytest.mark.parametrize(
    "text",
    [
        "input_schema: &s\n  properties:\n    a: *s\n  type: object\n",
        _bomb("vars"),
        "steps: " + "[" * 50_000,
    ],
)
def test_a_document_that_grows_or_holds_itself_is_refused(text: str) -> None:
    def run() -> None:
        defn, problems, _ = wd.parse_text(text)
        assert defn is None and problems

    assert _seconds(run) < 20


def test_an_alias_still_works_in_a_workflow() -> None:
    text = "name: twice\nvars: {a: &t [1, 2], b: *t}\nsteps:\n  - {id: w, kind: wait, seconds: 0}\n"
    defn, problems, _ = wd.parse_text(text)
    assert problems == [] and defn is not None and defn.vars == {"a": [1, 2], "b": [1, 2]}


def test_too_many_steps_end_the_check_at_once() -> None:
    branch = {"name": "b", "steps": [{**WAIT, "id": f"s{i}"} for i in range(100)]}
    many = {
        "name": "big",
        "steps": [
            {"id": f"p{i}", "kind": "parallel", "branches": [branch] * 10} for i in range(100)
        ],
    }

    def run() -> None:
        defn, problems = wd.parse(many)
        assert defn is None and [p.path for p in problems] == ["steps"]

    assert _seconds(run) < 2


def test_every_problem_gets_its_line_from_one_reading() -> None:
    steps = "\n".join(
        f"  - {{id: s{i}, kind: notify, url: 'https://example.com/{'{{ nope }}' * 20}'}}"
        for i in range(90)
    )

    def run() -> None:
        _, problems, _ = wd.parse_text(f"name: many\nsteps:\n{steps}\n")
        assert len(problems) == wd.MAX_PROBLEMS
        assert {p.line for p in problems} >= {3, 4}

    assert _seconds(run) < 10


def test_choices_are_looked_at_once_and_repeats_found_in_one_pass() -> None:
    def defn(templates: list[str], names: list[str]) -> dict[str, Any]:
        props = {f"p{i}": {"type": "string", "enum": t} for i, t in enumerate(templates)}
        return {
            "name": "pick",
            "vars": {"rows": [{"n": n} for n in names]},
            "steps": [
                {
                    "id": "a",
                    "kind": "agent",
                    "agent": "x",
                    "input": "hi",
                    "output_schema": {"type": "object", "properties": props},
                }
            ],
        }

    pick = "{{ vars.rows | pluck('n') }}"
    names = [str(i) for i in range(3_000)]

    def run() -> None:
        assert wd.parse(defn([pick] * 2_000, names))[1] == []

    assert _seconds(run) < 5
    _, problems = wd.parse(defn([pick], ["a", "b", "a"]))
    assert [(p.path, p.code) for p in problems] == [("vars.rows[2].n", "twice")]
    spaced: list[str] = [
        "{{" + " " * i + "vars.rows | pluck('n') }}" for i in range(wd.MAX_CHOICES + 1)
    ]
    _, problems = wd.parse(defn(spaced, ["a"]))
    assert [p.message for p in problems] == ["more than 100 different lists of choices"]


# ── expressions ──────────────────────────────────────────────────────────────────────────────────


def test_templates_are_read_in_one_pass() -> None:
    text = "{{" * 200_000

    def run() -> None:
        assert ex.check_template(text) == [("", "an opening '{{' without its closing '}}'")]
        assert ex.render(text[:90_000], {}) == text[:90_000]

    assert _seconds(run) < 2


def test_two_parts_are_two_values_and_one_keeps_its_type() -> None:
    assert ex.render("{{ 1 }} and {{ 2 }}", {}) == "1 and 2"
    assert ex.render(" {{ [1, 2] }} ", {}) == [1, 2]
    assert ex.render("{{ 1 }} {{ open", {}) == "1 {{ open"


@pytest.mark.parametrize(
    "text",
    [
        "{{ [1] in vars }}",
        "{{ input.big * input.big * input.big }}",
        "{{ input.list | join(input.long) }}",
        "{{ 1 / 0 }}",
    ],
)
def test_whatever_goes_wrong_is_an_expression_error(text: str) -> None:
    ctx = {
        "vars": {"a": 1},
        "input": {"big": 1 << 2_000, "list": ["x"] * 50_000, "long": "y" * 90_000},
    }
    with pytest.raises(ex.ExpressionError):
        ex.render(text, ctx)


def test_a_template_s_reads_come_from_its_parsed_form() -> None:
    reads = ex.reads({"a": ["{{ steps['draft'].output }}"], "b": "steps.no.output {{ now.iso }}"})
    assert reads.steps == {"draft"} and reads.roots == {"steps", "now"} and not reads.any_step
    assert ex.reads("{{ steps[input.which].output }}").any_step
    own = ex.reads("{{ steps.ok.output.values.a }}", without=("steps", "ok", "output", "values"))
    assert not own.steps and not own.any_step


# ── prompt modules ───────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("pattern", ["^(a|aa)+$", "^((a+))+$", "^(?=a)(a|aa)+$"])
def test_a_prompt_parameter_s_pattern_never_holds_the_process(pattern: str) -> None:
    prop = {"type": "string", "maxLength": 200, "pattern": pattern}
    schema = {"type": "object", "properties": {"p": {**prop, "default": "a" * 80 + "!"}}}

    def run() -> None:
        with pytest.raises(BadRequest):
            modules.check_parameters_schema(schema)
        with pytest.raises(BadRequest):
            modules.validate_params(
                {"type": "object", "properties": {"p": prop}}, {"p": "a" * 80 + "!"}
            )

    assert _seconds(run) < 5


def test_loops_that_print_nothing_stop() -> None:
    xs = ["a"] * 200
    text = "{{#xs}}{{#each @root.xs}}{{#each @root.xs}}{{#each @root.xs}}{{/each}}"
    text += "{{/each}}{{/each}}{{/xs}}"

    def run() -> None:
        with pytest.raises(BadRequest, match="too much work"):
            modules.render_text(text, "handlebars", {"xs": xs})

    assert _seconds(run) < 10
    fine = "{{#each xs}}{{#each @root.xs}}.{{/each}}{{/each}}"
    assert len(modules.render_text(fine, "handlebars", {"xs": xs})) == 40_000


def test_each_is_counted_however_it_is_written() -> None:
    schema = {"type": "object", "properties": {}}
    with pytest.raises(BadRequest, match="at most 2 each"):
        modules.check_module_template("{{~#each data}}{{/each}}" * 3, schema, {"a": "b"})


def test_yaml_is_read_by_the_shared_reader() -> None:
    with pytest.raises(yamls.YamlError):
        yamls.load(_bomb("x"))


@pytest.mark.parametrize("remote", [False, True])
def test_a_pause_in_the_middle_does_not_refuse_a_good_schema(
    monkeypatch: pytest.MonkeyPatch, remote: bool
) -> None:
    clock, pauses = [0.0], [30.0]

    def spent() -> float:
        # Python stops once for half a minute, as when it cleans its memory.
        clock[0] += pauses.pop() if pauses and clock[0] else 0.000_001
        return clock[0]

    monkeypatch.setattr(schemas.time, "thread_time", spent)
    schema = {"type": "object", "properties": {f"pause_{remote}": {"type": "string"}}}
    (schemas.check_remote if remote else schemas.check)(schema)
    assert not pauses
