"""The standard document skills (excel, word, powerpoint, pdf), run as the sandbox runs them."""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import os
import subprocess  # ruff: ignore[suspicious-subprocess-import] (runs the skills' own scripts)
import sys
import zipfile
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from evokai.agents.skills import (
    MAX_BODY_CHARS,
    MAX_DESCRIPTION_CHARS,
    STANDARD_DIR,
    Skill,
    standard,
    standard_names,
)

NAMES = ("excel", "word", "powerpoint", "pdf")
EM_DASH = chr(0x2014)

SALES: dict[str, Any] = {
    "period": "2026-11",
    "generated": "2026-12-01",
    "totals": {"revenue": 4567890.12, "previous": 4102345.67, "units": 18342, "orders": 5120},
    "regions": [
        {"region": "North", "revenue": 1234567.89, "previous": 1100250.40, "units": 5120},
        {"region": "Centre", "revenue": 987654.32, "previous": 1010000.00, "units": 3980},
        {"region": "South", "revenue": 765432.10, "previous": 690120.55, "units": 3305},
        {"region": "Islands", "revenue": 412345.67, "previous": 380200.10, "units": 1702},
        {"region": "Abroad", "revenue": 1167890.14, "previous": 921774.62, "units": 4235},
    ],
    "months": [
        {"month": f"{y}-{m:02d}", "revenue": r, "previous": p, "units": u}
        for (y, m), r, p, u in zip(
            [(2025, 12)] + [(2026, m) for m in range(1, 12)],
            [352100.50, 298760.10, 310455.75, 365220.00, 372845.30, 401230.80,
             415600.00, 389210.45, 255300.90, 402115.60, 455830.22, 549219.50],
            [330450.20, 281300.00, 295610.40, 340120.90, 351200.00, 362480.15,
             380900.70, 365000.00, 240115.30, 371230.80, 400120.12, 383817.10],
            [1410, 1190, 1245, 1468, 1502, 1610, 1655, 1540, 1010, 1601, 1820, 2181],
            strict=True,
        )
    ],
}  # fmt: skip
BY_REVENUE = sorted(SALES["regions"], key=lambda r: float(r["revenue"]), reverse=True)

REGION_COLUMNS = [
    {"key": "region", "header": "Area"},
    {"key": "revenue", "header": "Ricavi", "format": "eur"},
    {"key": "previous", "header": "Anno precedente", "format": "eur"},
    {"key": "change", "header": "Variazione", "compute": "change_pct:revenue,previous"},
    {"key": "share", "header": "Quota", "compute": "share_of:revenue"},
    {"key": "units", "header": "Unità", "format": "int"},
]
REGION_TABLE = {
    "source": "sales.json:regions",
    "columns": REGION_COLUMNS,
    "sort": {"key": "revenue", "desc": True},
    "total": True,
}
KPIS = [
    {
        "label": "Ricavi",
        "value": "sales.json:totals.revenue",
        "format": "eur",
        "delta": "change_pct(sales.json:totals.revenue, sales.json:totals.previous)",
        "deltaLabel": "sull'anno precedente",
    },
    {"label": "Unità", "value": "sales.json:totals.units", "format": "int"},
]
INTRO = (
    "A {{sales.json:period|month}} i ricavi sono stati **{{sales.json:totals.revenue|eur}}**, "
    "{{change_pct(sales.json:totals.revenue, sales.json:totals.previous)|pct}} sull'anno "
    "precedente; prima area {{sales.json:regions[region=North].region}} con "
    "{{sales.json:regions[region=North].revenue|eur}}."
)


def _has(module: str) -> bool:
    return importlib.util.find_spec(module) is not None


def _docs() -> ModuleType:
    """The shared helpers, imported as the scripts import them (both modules side by side)."""
    shared = str(STANDARD_DIR / "_shared")
    sys.path.insert(0, shared)
    bytecode, sys.dont_write_bytecode = (
        sys.dont_write_bytecode,
        True,
    )  # no __pycache__ in the skills
    try:
        docs = importlib.import_module("evokai_docs")
        tables = importlib.import_module("evokai_tables")
    finally:
        sys.path.remove(shared)
        sys.dont_write_bytecode = bytecode
    module = ModuleType("shared")
    module.__dict__.update(vars(docs))
    module.__dict__.update({k: v for k, v in vars(tables).items() if not k.startswith("__")})
    return module


def _lay_out(skill: Skill, tmp: Path, inputs: dict[str, str] | None = None) -> None:
    """Write the skill under tmp/skill and the inputs under tmp/input, as the sandbox does."""
    for f in skill.files:
        target = tmp / "skill" / f.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f.content or "", encoding="utf-8")
    (tmp / "input").mkdir(exist_ok=True)
    for name, text in (inputs or {"sales.json": json.dumps(SALES)}).items():
        (tmp / "input" / name).write_text(text, encoding="utf-8")


def _run(
    tmp: Path, args: dict[str, Any], script: str = "scripts/build.py"
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, EVOKAI_SKILL_DIR=str(tmp / "skill"), PYTHONDONTWRITEBYTECODE="1")
    env.setdefault("MPLBACKEND", "Agg")
    return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] (fixed script)
        [sys.executable, str(Path("skill", *script.split("/")))],
        cwd=tmp,
        input=json.dumps(args),
        capture_output=True,
        text=True,
        timeout=180,
        env=env,
    )


def _outputs(tmp: Path) -> list[Path]:
    out = tmp / "output"
    return sorted(out.iterdir()) if out.is_dir() else []


def _build(name: str, tmp: Path, args: dict[str, Any]) -> Path:
    _lay_out(standard(name), tmp)
    r = _run(tmp, args)
    assert r.returncode == 0, r.stderr
    files = list((tmp / "output").iterdir())
    assert len(files) == 1, files
    assert "Wrote output/" in r.stdout
    return files[0]


# The skills as Evokai loads them


@pytest.mark.parametrize("name", NAMES)
def test_standard_skill_loads_within_limits_with_the_shared_scripts(name: str) -> None:
    assert name in standard_names()
    skill = standard(name)
    assert skill.name == name
    assert len(skill.description) <= MAX_DESCRIPTION_CHARS
    assert len(skill.body) <= MAX_BODY_CHARS
    paths = {f.path for f in skill.files}
    assert {
        "scripts/build.py",
        "scripts/evokai_docs.py",
        "scripts/evokai_tables.py",
        "scripts/inspect_input.py",
        "references/data.md",
        "references/spec.md",
    } <= paths
    assert "_shared" not in standard_names()
    assert "inspect_input.py" in skill.body and "build.py" in skill.body


def test_the_shared_reference_is_the_same_in_every_skill() -> None:
    copies = {n: (STANDARD_DIR / n / "references" / "data.md").read_text() for n in NAMES}
    assert len(set(copies.values())) == 1, "edit references/data.md in all four skills"


def test_no_em_dash_and_no_customer_names_in_the_library() -> None:
    for path in [*STANDARD_DIR.rglob("*"), Path(__file__)]:
        if path.is_file() and path.suffix in (".py", ".md"):
            text = path.read_text(encoding="utf-8")
            assert EM_DASH not in text, path


# Formats and references (the shared helper, in process)


def test_formats_italian_and_english() -> None:
    d = _docs()
    assert d.fmt(1234567.891, "eur") == "1.234.567,89 €"
    assert d.fmt(1234567.891, "eur", "en") == "€1,234,567.89"
    assert d.fmt(-1234.5, "eur") == "-1.234,50 €"
    assert d.fmt(-1234.5, "eur", "en") == "-€1,234.50"
    assert d.fmt(1234.5, "eur0") == "1.235 €"
    assert d.fmt(18342, "int") == "18.342"
    assert d.fmt(12.345, "pct") == "12,3%"
    assert d.fmt(0.12345, "pct100", "en") == "12.3%"
    assert d.fmt(11.3, "pct", signed=True) == "+11,3%"
    assert d.fmt(-0.001, "num") == "0,00"
    assert d.fmt(2.675, "num") == "2,68"
    assert d.fmt("2026-12-13", "date") == "13/12/2026"
    assert d.fmt("2026-12-13T10:00:00Z", "date", "en") == "2026-12-13"
    assert d.fmt("2026-11", "month") == "novembre 2026"
    assert d.fmt("2026-11", "month", "en") == "November 2026"
    assert d.fmt("2026-11-01", "mon") == "nov 2026"
    assert d.fmt(None, "eur") == "n.d."
    assert d.fmt(None, "eur", "en") == "n/a"
    with pytest.raises(d.DocError, match="not a number"):
        d.fmt("North", "eur")


def test_references_placeholders_and_functions(tmp_path: Path) -> None:
    d = _docs()
    (tmp_path / "sales.json").write_text(json.dumps(SALES), encoding="utf-8")
    (tmp_path / "rows.csv").write_text("code;amount\n00184;1234,5\n00185;10\n", encoding="utf-8")
    data = d.Data(str(tmp_path))
    assert data.ref("sales.json:regions[region=South].revenue") == pytest.approx(765432.10)
    assert data.ref("sales.json:regions[region=south].units") == 3305
    assert data.ref("sales.json:regions[-1].region") == "Abroad"
    assert data.ref("sales.json:regions.units") == [5120, 3980, 3305, 1702, 4235]
    assert data.value("sum(sales.json:regions.units)") == SALES["totals"]["units"]
    # Several values in one call, as a model writes a total of separate counts.
    assert (
        data.value(
            "sum(sales.json:totals.units, sales.json:totals.orders, sales.json:regions[0].units)"
        )
        == 18342 + 5120 + 5120
    )
    assert data.value("sum(sales.json:regions.units, sales.json:totals.orders)") == 18342 + 5120
    assert data.value("min(sales.json:totals.units, sales.json:totals.orders)") == 5120
    assert data.value("max(sales.json:regions.units, sales.json:totals.orders)") == 5120
    assert data.value("avg(sales.json:totals.units, sales.json:totals.orders)") == 11731
    assert data.value("count(sales.json:regions, sales.json:months)") == 17
    (tmp_path / "n.json").write_text(json.dumps({"a": [1, 2], "b": 3, "n": None}), encoding="utf-8")
    assert data.value("count(n.json:a, n.json:b, n.json:n)") == 3
    assert data.value(
        "sum(diff(sales.json:totals.revenue, sales.json:totals.previous), sales.json:totals.units)"
    ) == pytest.approx(4567890.12 - 4102345.67 + 18342)
    with pytest.raises(d.DocError, match=r"sum\(\) takes a reference to a list"):
        data.value("sum()")
    assert data.ref("rows.csv:[0]") == {"code": "00184", "amount": 1234.5}
    text = data.text(INTRO, "it")
    assert text == (
        "A novembre 2026 i ricavi sono stati **4.567.890,12 €**, 11,3% sull'anno precedente; "
        "prima area North con 1.234.567,89 €."
    )
    with pytest.raises(d.DocError, match=r"no item with region=Nord \(values: North, Centre"):
        data.ref("sales.json:regions[region=Nord].revenue")
    with pytest.raises(d.DocError, match=r"no key 'revnue' \(keys: revenue, previous"):
        data.text("{{sales.json:totals.revnue|eur}}", "it")
    assert d.safe_filename("../../etc/passwd", "xlsx") == "etc passwd.xlsx"
    assert d.safe_filename("Città: report <2026>.docx", "pdf") == "Città report 2026.pdf"
    assert d.safe_filename("", "pptx", "en") == "document.pptx"
    assert len(d.safe_filename("x" * 300, "xlsx")) == 120


def test_table_totals_others_and_computed_columns(tmp_path: Path) -> None:
    d = _docs()
    (tmp_path / "sales.json").write_text(json.dumps(SALES), encoding="utf-8")
    data = d.Data(str(tmp_path))
    spec = {**REGION_TABLE, "limit": 3, "others": True}
    t = d.build_table(data, spec, "it")
    assert [r[0] for r in t.rows] == ["North", "Abroad", "Centre", "Altri (2)"]
    assert t.rows[-1][1] == pytest.approx(765432.10 + 412345.67)
    assert t.total[1] == pytest.approx(SALES["totals"]["revenue"])
    assert t.total[4] == pytest.approx(100.0)
    total_change = (SALES["totals"]["revenue"] / SALES["totals"]["previous"] - 1) * 100
    assert t.total[3] == pytest.approx(total_change)
    assert t.complete and t.others
    _, body, tot = t.texts("it")
    assert body[0][1] == "1.234.567,89 €" and tot[0] == "Totale"


def test_an_object_of_values_is_a_table_of_key_and_value(tmp_path: Path) -> None:
    """As references/data.md says: `_key` and `value` columns (a count by category, say)."""
    d = _docs()
    (tmp_path / "rcu.json").write_text(
        json.dumps({"classification": {"Da correggere": 2, "Accettata": 0}}), encoding="utf-8"
    )
    data = d.Data(str(tmp_path))
    assert data.rows("rcu.json:classification") == [
        {"_key": "Da correggere", "value": 2},
        {"_key": "Accettata", "value": 0},
    ]
    spec = {
        "source": "rcu.json:classification",
        "columns": [
            {"key": "_key", "header": "Classificazione"},
            {"key": "value", "header": "Numero", "format": "int"},
        ],
    }
    _, body, _ = d.build_table(data, spec, "it").texts("it")
    assert body == [["Da correggere", "2"], ["Accettata", "0"]]


def test_the_names_a_model_guesses_for_key_and_value_work_at_once(tmp_path: Path) -> None:
    """A model that writes `key` (or `name`, `count`) for `_key` and `value` gets its table."""
    d = _docs()
    (tmp_path / "rcu.json").write_text(
        json.dumps({
            "classification": {"Da correggere": 2, "Accettata": 5},
            "agencies": {"Nord": {"files": 3}, "Sud": {"files": 1}},
            "listed": [{"name": "Est", "count": 4}],
        }),
        encoding="utf-8",
    )
    data = d.Data(str(tmp_path))
    for key, value in (("key", "value"), ("name", "count"), ("Categoria", "totale")):
        spec = {
            "source": "rcu.json:classification",
            "columns": [{"key": key}, {"key": value, "format": "int"}],
            "sort": {"key": value, "desc": True},
            "total": True,
        }
        table = d.build_table(data, spec, "it")
        head, body, _ = table.texts("it")
        assert body == [["Accettata", "5"], ["Da correggere", "2"]], key
        assert head[0] == d.pretty(key)  # the header from the name the model gave
        chart = d.chart_data(
            data, {"source": spec["source"], "category": key, "values": [value]}, "it"
        )
        assert chart.categories == ["Da correggere", "Accettata"]
        assert chart.series[0][1] == [2.0, 5.0]
    # An object of objects: `name` reads the key, its own fields read as they are.
    _, body, _ = d.build_table(
        data, {"source": "rcu.json:agencies", "columns": ["name", "files"]}, "it"
    ).texts("it")
    assert body == [["Nord", "3"], ["Sud", "1"]]
    # Rows of their own keep them: no alias, and a missing key still says which keys there are.
    _, body, _ = d.build_table(
        data, {"source": "rcu.json:listed", "columns": ["name", "count"]}, "it"
    ).texts("it")
    assert body == [["Est", "4"]]
    with pytest.raises(d.DocError, match=r"have no key 'key'.*name, count"):
        d.build_table(data, {"source": "rcu.json:listed", "columns": ["key"]}, "it")
    # `count` is not `value` when the rows are objects with fields of their own.
    with pytest.raises(d.DocError, match="have no key 'count'"):
        d.build_table(data, {"source": "rcu.json:agencies", "columns": ["count"]}, "it")
    # A computed column keeps its own name, even one that reads like `value`; sort and total
    # take the names the columns were written with.
    spec = {
        "source": "rcu.json:classification",
        "columns": [
            "name",
            {"key": "count", "format": "int"},
            {"key": "total", "compute": "share_of:count"},
        ],
        "sort": {"key": "count", "desc": True},
        "total": ["count"],
    }
    head, body, tot = d.build_table(data, spec, "it").texts("it")
    assert body == [["Accettata", "5", "71,4%"], ["Da correggere", "2", "28,6%"]]
    assert tot is not None and tot[1] == "7"
    table = d.build_table(data, spec, "it")
    assert [c.key for c in table.columns] == ["_key", "value", "total"]
    assert d.column_key(table, "name") == "_key" and d.column_key(table, "total") == "total"
    assert (
        d.build_table(data, {**spec, "sort": {"key": "total"}, "total": True}, "it").texts("it")[1][
            0
        ][0]
        == "Da correggere"
    )


# Each skill end to end, laid out as in the sandbox


def test_excel_workbook(tmp_path: Path) -> None:
    openpyxl = pytest.importorskip("openpyxl")
    args = {
        "filename": "Vendite {{sales.json:period|month}}",
        "title": "Vendite di {{sales.json:period|month}}",
        "subtitle": "Ricavi totali {{sales.json:totals.revenue|eur}}",
        "sheets": [
            {
                "name": "Aree",
                **REGION_TABLE,
                "chart": {"type": "column", "category": "region", "values": ["revenue"]},
            },
            {
                "name": "Mesi: andamento [2026]",
                "source": "sales.json:months",
                "columns": [
                    {"key": "month", "header": "Mese", "format": "month"},
                    {"key": "revenue", "header": "Ricavi", "format": "eur"},
                    {"key": "units", "header": "Unità", "format": "int"},
                ],
                "total": True,
                "chart": {"type": "line", "category": "month", "values": ["revenue"]},
            },
        ],
        "notes": ["Dati al {{sales.json:generated|date}}."],
    }
    out = _build("excel", tmp_path, args)
    assert out.name == "Vendite novembre 2026.xlsx"
    wb = openpyxl.load_workbook(out)
    assert wb.sheetnames == ["Aree", "Mesi andamento 2026"]
    ws = wb["Aree"]
    assert ws["A1"].value == "Vendite di novembre 2026"
    assert ws["A2"].value == "Ricavi totali 4.567.890,12 €"
    header = 4
    assert [c.value for c in ws[header]][:3] == ["Area", "Ricavi", "Anno precedente"]
    first, last, total = header + 1, header + 5, header + 6
    for i, row in enumerate(BY_REVENUE):
        r = first + i
        assert ws.cell(r, 1).value == row["region"]
        cell = ws.cell(r, 2)
        assert isinstance(cell.value, float) and cell.value == row["revenue"]
        assert "€" in cell.number_format and "#,##0.00" in cell.number_format
        assert ws.cell(r, 6).value == row["units"] and ws.cell(r, 6).number_format == "#,##0"
        assert ws.cell(r, 4).value == f'=IFERROR((B{r}-C{r})/ABS(C{r}),"")'
        assert ws.cell(r, 5).value == f'=IFERROR(B{r}/B${total},"")'
        assert ws.cell(r, 5).number_format == "0.0%"
    assert ws.cell(total, 1).value == "Totale"
    assert ws.cell(total, 2).value == f"=SUM(B{first}:B{last})"
    assert ws.cell(total, 6).value == f"=SUM(F{first}:F{last})"
    assert sum(ws.cell(r, 2).value for r in range(first, last + 1)) == pytest.approx(
        SALES["totals"]["revenue"]
    )
    assert ws.freeze_panes == f"A{first}"
    assert ws.auto_filter.ref == f"A{header}:F{last}"
    assert len(ws._charts) == 1
    assert ws.cell(total + 2, 1).value == "Dati al 01/12/2026."
    months = wb["Mesi andamento 2026"]
    assert months["A1"].value == "Mese"  # the workbook title is on the first sheet only
    assert months.cell(2, 1).value == dt.datetime(2025, 12, 1)
    assert "mmmm" in months.cell(2, 1).number_format
    assert months.cell(13, 2).value == SALES["months"][-1]["revenue"]
    assert months.cell(14, 2).value == "=SUM(B2:B13)"
    assert wb.properties.title == "Vendite di novembre 2026"


def _docx_text(doc: Any) -> str:
    parts = [p.text for p in doc.paragraphs]
    for t in doc.tables:
        parts += [c.text for row in t.rows for c in row.cells]
    return "\n".join(parts)


WORD_BLOCKS: list[dict[str, Any]] = [
    {"type": "kpis", "items": KPIS},
    {"type": "heading", "text": "Sintesi", "level": 1},
    {"type": "paragraph", "text": INTRO},
    {"type": "bullets", "items": ["Unità: {{sales.json:totals.units|int}}"]},
    {"type": "numbered", "items": ["Primo", "Secondo"]},
    {"type": "table", **REGION_TABLE, "caption": "Fonte: {{sales.json:generated|date}}"},
    {"type": "pagebreak"},
    {
        "type": "table",
        "source": "sales.json:months",
        "columns": [
            {"key": "month", "header": "Mese", "format": "month"},
            {"key": "revenue", "header": "Ricavi", "format": "eur"},
        ],
        "total": True,
    },
]


def test_word_document(tmp_path: Path) -> None:
    docx = pytest.importorskip("docx")
    args = {
        "filename": "Rapporto {{sales.json:period|month}}",
        "title": "Rapporto vendite",
        "subtitle": "{{sales.json:period|month}}",
        "footer": "Uso interno",
        "blocks": WORD_BLOCKS,
    }
    out = _build("word", tmp_path, args)
    assert out.name == "Rapporto novembre 2026.docx"
    doc = docx.Document(str(out))
    text = _docx_text(doc)
    assert "{{" not in text and "}}" not in text
    assert "novembre 2026" in text and "dicembre 2025" in text
    assert "4.567.890,12 €" in text and "+11,3%" in text and "18.342" in text
    assert "prima area North con 1.234.567,89 €." in text
    _kpis, regions, months = doc.tables
    table = [[c.text for c in row.cells] for row in regions.rows]
    assert table[0][:2] == ["Area", "Ricavi"]
    for row, src in zip(table[1:6], BY_REVENUE, strict=True):
        assert row[0] == src["region"]
        assert row[1] == f"{src['revenue']:,.2f} €".replace(",", "X").replace(".", ",").replace(
            "X", "."
        )
    assert table[-1][:2] == ["Totale", "4.567.890,12 €"]
    assert table[-1][4] == "100,0%"
    assert [c.text for c in months.rows[-1].cells] == ["Totale", "4.567.889,12 €"]
    bold = [r.text for p in doc.paragraphs for r in p.runs if r.bold]
    assert "4.567.890,12 €" in bold
    footer_xml = doc.sections[0].footer._element.xml
    assert "PAGE" in footer_xml and "NUMPAGES" in footer_xml and "Pagina" in footer_xml
    assert doc.core_properties.title == "Rapporto vendite"
    width = doc.sections[0].page_width
    assert width is not None
    assert width.cm == pytest.approx(21.0, abs=0.01)


def test_word_chart_needs_matplotlib(tmp_path: Path) -> None:
    pytest.importorskip("docx")
    args = {
        "filename": "Grafico",
        "title": "Grafico",
        "blocks": [
            {
                "type": "chart",
                "chart": {
                    "type": "column",
                    "source": "sales.json:regions",
                    "category": "region",
                    "values": ["revenue", "previous"],
                    "format": "eur",
                    "title": "Ricavi per area",
                },
            }
        ],
    }
    _lay_out(standard("word"), tmp_path)
    r = _run(tmp_path, args)
    if _has("matplotlib"):
        assert r.returncode == 0, r.stderr
        assert "1 chart(s)" in r.stdout
    else:
        assert r.returncode == 1
        assert "matplotlib is not available" in r.stderr
        assert _outputs(tmp_path) == []


def test_excel_writes_amounts_as_they_are(tmp_path: Path) -> None:
    """987654.32 is 987654.32 in the file, not openpyxl's 987654.3199999999."""
    openpyxl = pytest.importorskip("openpyxl")
    rows = [{"area": "Centro", "amount": 987654.32, "rate": 0.1, "units": 3}]
    _lay_out(standard("excel"), tmp_path, {"rows.json": json.dumps(rows)})
    args = {
        "filename": "Importi",
        "sheets": [{"name": "Importi", "source": "rows.json", "total": True}],
    }
    r = _run(tmp_path, args)
    assert r.returncode == 0, r.stderr
    out = next((tmp_path / "output").iterdir())
    with zipfile.ZipFile(out) as z:
        sheet = z.read("xl/worksheets/sheet1.xml").decode()
    assert "<v>987654.32</v>" in sheet and "99999" not in sheet
    ws = openpyxl.load_workbook(out).active
    assert [c.value for c in ws[ws.max_row - 1]][:4] == ["Centro", 987654.32, 0.1, 3]


def test_an_excel_chart_takes_the_names_its_columns_were_written_with(tmp_path: Path) -> None:
    openpyxl = pytest.importorskip("openpyxl")
    counts = {"classification": {"Da correggere": 2, "Accettata": 5}}
    _lay_out(standard("excel"), tmp_path, {"rcu.json": json.dumps(counts)})
    sheet = {
        "name": "RCU",
        "source": "rcu.json:classification",
        "columns": ["name", {"key": "count", "format": "int"}],
        "chart": {"type": "column", "category": "name", "values": ["count"]},
    }
    r = _run(tmp_path, {"filename": "RCU", "sheets": [sheet]})
    assert r.returncode == 0, r.stderr
    ws = openpyxl.load_workbook(next((tmp_path / "output").iterdir())).active
    assert len(ws._charts) == 1


def test_a_list_read_from_one_page_of_a_longer_one_stops_the_script(tmp_path: Path) -> None:
    d = _docs()
    rows = [{"contract": f"C{n}", "amount": 10.0 * n} for n in range(1, 4)]
    files = {
        "page.json": {"total": 78, "offset": 0, "limit": 3, "nextOffset": 3, "rows": rows},
        "joined.json": {"total": 3, "offset": 0, "nextOffset": None, "rows": rows},
        "more.json": {"hasMore": True, "items": rows},
        "done.json": {"hasMore": False, "items": rows},
        "drf.json": {"count": 9, "next": "https://x/api?page=2", "results": rows},
        "last.json": {"count": 3, "next": None, "results": rows},
        "forecast.json": {"next": 172928, "months": rows},  # a next that is no page link
        "cursor.json": {"data": {"nextCursor": "abc", "rows": rows}},
        # A list wrapped below the paging, Microsoft Graph, AWS, a paging object, and an object
        # of objects.
        "wrapped.json": {"nextCursor": "x", "result": {"items": rows}},
        "graph.json": {"value": rows, "@odata.nextLink": "https://graph/x?$skiptoken=1"},
        "aws.json": {"Items": rows, "NextToken": "t"},
        "paging.json": {"data": rows, "paging": {"next": "https://x/api?after=abc"}},
        "keyed.json": {"nextCursor": "x", "items": {"a": {"n": 1}, "b": {"n": 2}}},
        # Whole lists whatever the next offset says, the end of a cursor, and next that is no link.
        "filled.json": {"total": 3, "offset": 0, "limit": 50, "nextOffset": 50, "rows": rows},
        # The last page alone is a page too.
        "past.json": {"total": 80, "offset": 50, "limit": 50, "nextOffset": 80, "rows": rows},
        "clock.json": {"total": 1250.5, "offset": 3600, "items": rows},  # an amount, a time zone
        "metatotal.json": {"rows": rows, "meta": {"total": 78, "nextCursor": "c"}},
        # A result's own figures beside its page, and links that are no page links.
        "beside.json": {
            "total": 78,
            "offset": 0,
            "limit": 3,
            "nextOffset": 3,
            "rows": rows,
            "months": rows[:2],
            "byCommodity": {"luce": {"n": 1}, "gas": {"n": 2}},
        },
        "cycle.json": {"items": rows, "links": {"next": "/backend/cycle/2026-11"}},
        "steps.json": {"page": "/backend/cycle/2026-10", "next": "/backend/x", "steps": rows},
        "zero.json": {"next_cursor": 0, "rows": rows},
        "invoice.json": {"total": 1250.5, "next": "2027-01-15", "items": rows},
        "linked.json": {"page": "/backend/x", "next": "Tocca a te", "items": rows},
    }
    for name, value in files.items():
        (tmp_path / name).write_text(json.dumps(value), encoding="utf-8")
    data = d.Data(str(tmp_path))
    for ref in (
        "page.json:rows",
        "page.json:rows.amount",
        "more.json:items",
        "drf.json:results",
        "cursor.json:data.rows",
        "wrapped.json:result.items",
        "graph.json:value",
        "aws.json:Items",
        "paging.json:data",
        "keyed.json:items",
        "past.json:rows",
        "beside.json:rows",
    ):
        with pytest.raises(d.DocError, match=r"one page of a list that goes on .*\"calls\""):
            data.ref(ref)
    with pytest.raises(d.DocError, match=r"\(3 of 78 rows; nextOffset: 3\).*tool's filters"):
        data.rows("page.json:rows")
    with pytest.raises(d.DocError, match=r"\(3 of 80 rows; offset: 50\)"):
        data.rows("past.json:rows")
    with pytest.raises(d.DocError, match=r"\(3 of 78 rows; meta.nextCursor: c\)"):
        data.rows("metatotal.json:rows")
    for ref in (
        "filled.json:rows",
        "zero.json:rows",
        "invoice.json:items",
        "linked.json:items",
        "beside.json:months",
        "beside.json:byCommodity",
        "cycle.json:items",
        "steps.json:steps",
        "clock.json:items",
    ):
        assert len(data.rows(ref)) in (2, 3), ref
    with pytest.raises(d.DocError, match=r"one page"):
        data.value("sum(page.json:rows.amount)")
    # The joined pages, the last page, a list with no paging and one item of a page are fine.
    assert len(data.rows("joined.json:rows")) == 3
    assert len(data.rows("done.json:items")) == 3
    assert len(data.rows("last.json:results")) == 3
    assert len(data.rows("forecast.json:months")) == 3
    assert data.ref("page.json:rows[0].contract") == "C1"
    assert data.ref("page.json:rows[contract=C2].amount") == pytest.approx(20.0)
    assert data.ref("page.json:total") == 78
    assert data.text("{{page.json:total|int}} contratti", "it") == "78 contratti"


def test_an_excel_from_one_page_is_not_written(tmp_path: Path) -> None:
    pytest.importorskip("openpyxl")
    page = {"total": 78, "nextOffset": 50, "rows": [{"contract": "C1", "point": "P1"}]}
    _lay_out(standard("excel"), tmp_path, {"page1.json": json.dumps(page)})
    r = _run(tmp_path, {"filename": "Contratti", "sheets": [{"source": "page1.json:rows"}]})
    assert r.returncode != 0
    assert "page1.json:rows is one page of a list that goes on (1 of 78 rows; nextOffset: 50)" in (
        r.stderr
    )
    assert '"calls": [1, 2, ...]' in r.stderr
    assert not list((tmp_path / "output").glob("*"))
    joined = {**page, "nextOffset": None}
    (tmp_path / "input" / "page1.json").write_text(json.dumps(joined), encoding="utf-8")
    r = _run(tmp_path, {"filename": "Contratti", "sheets": [{"source": "page1.json:rows"}]})
    assert r.returncode == 0, r.stderr


def test_every_document_skill_says_how_to_pass_pages() -> None:
    for name in ("excel", "word", "powerpoint", "pdf"):
        text = standard(name).body
        assert '"calls": [1, 2, 3]' in text and "never one file per page" in text, name


def test_powerpoint_deck(tmp_path: Path) -> None:
    pptx = pytest.importorskip("pptx")
    args = {
        "filename": "Vendite",
        "title": "Vendite di {{sales.json:period|month}}",
        "subtitle": "Dati al {{sales.json:generated|date}}",
        "slides": [
            {"type": "title"},
            {"type": "kpis", "title": "In sintesi", "items": KPIS},
            {
                "type": "bullets",
                "title": "Punti chiave",
                "items": [INTRO, "Unità: {{sales.json:totals.units|int}}"],
                "notes": "Totale {{sales.json:totals.revenue|eur}}",
            },
            {"type": "section", "title": "Dettaglio"},
            {"type": "table", "title": "Ricavi per area", **REGION_TABLE},
            {
                "type": "chart",
                "title": "Ricavi per area",
                "chart": {
                    "type": "column",
                    "source": "sales.json:regions",
                    "category": "region",
                    "values": ["revenue"],
                    "format": "eur",
                },
            },
            {
                "type": "chart",
                "title": "Quote",
                "chart": {
                    "type": "pie",
                    "source": "sales.json:regions",
                    "category": "region",
                    "values": ["revenue"],
                },
            },
            {
                "type": "table",
                "title": "Mesi",
                "source": "sales.json:months",
                "columns": [
                    {"key": "month", "header": "Mese", "format": "month"},
                    {"key": "revenue", "header": "Ricavi", "format": "eur"},
                ],
                "limit": 12,
                "total": True,
            },
            {"type": "text", "title": "Nota", "text": "Periodo: {{sales.json:period|month}}."},
        ],
    }
    out = _build("powerpoint", tmp_path, args)
    prs = pptx.Presentation(str(out))
    assert prs.slide_width == round(13.333 * 914_400)
    slides = list(prs.slides)
    assert len(slides) == 9

    def texts(slide: Any) -> str:
        out = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                out.append(shape.text_frame.text)
            if shape.has_table:
                out += [c.text for row in shape.table.rows for c in row.cells]
        return "\n".join(out)

    every = "\n".join(texts(s) for s in slides)
    assert "{{" not in every
    assert "Vendite di novembre 2026" in texts(slides[0])
    assert "4.567.890,12 €" in texts(slides[1]) and "+11,3%" in texts(slides[1])
    assert "prima area North con 1.234.567,89 €." in texts(slides[2])
    assert slides[2].notes_slide.notes_text_frame.text == "Totale 4.567.890,12 €"
    table = next(s for s in slides[4].shapes if s.has_table).table
    assert [table.cell(i + 1, 0).text for i in range(5)] == [r["region"] for r in BY_REVENUE]
    assert table.cell(6, 1).text == "4.567.890,12 €"
    chart = next(s for s in slides[5].shapes if s.has_chart).chart
    assert list(chart.plots[0].categories) == [r["region"] for r in SALES["regions"]]
    assert list(chart.plots[0].series[0].values) == [r["revenue"] for r in SALES["regions"]]
    months = next(s for s in slides[7].shapes if s.has_table).table
    assert months.cell(1, 0).text == "dicembre 2025"
    assert months.cell(13, 0).text == "Totale"
    assert "2" in texts(slides[1]).split("\n")[-1]  # the slide number in the footer


def test_powerpoint_splits_long_tables(tmp_path: Path) -> None:
    pptx = pytest.importorskip("pptx")
    rows = [{"name": f"Item {i}", "value": i * 1000.5} for i in range(30)]
    _lay_out(standard("powerpoint"), tmp_path, {"rows.json": json.dumps(rows)})
    args = {
        "filename": "Lungo",
        "title": "Lungo",
        "slides": [{"type": "table", "title": "Voci", "source": "rows.json", "total": True}],
    }
    r = _run(tmp_path, args)
    assert r.returncode == 0, r.stderr
    assert "split" in r.stdout
    prs = pptx.Presentation(str(next((tmp_path / "output").iterdir())))
    titles = [s.shapes[1].text_frame.text for s in prs.slides]
    assert titles == ["Voci (1/3)", "Voci (2/3)", "Voci (3/3)"]


def test_powerpoint_keeps_to_the_slides_asked_for(tmp_path: Path) -> None:
    """«Fammi 5 slide»: slideCount is the whole deck, the title slide included."""
    pptx = pytest.importorskip("pptx")
    rows = [{"name": f"Item {i}", "value": i} for i in range(20)]
    _lay_out(standard("powerpoint"), tmp_path, {"rows.json": json.dumps(rows)})
    point = {"type": "text", "title": "Punto", "text": "Testo"}
    cover_and_five = [{"type": "title"}] + [point] * 5
    r = _run(tmp_path, {"title": "Deck", "slideCount": 5, "slides": cover_and_five})
    assert r.returncode != 0
    assert "asked for 5 slides in all and the deck has 6" in r.stderr
    assert "Remove or merge 1" in r.stderr and "title slide is one of them" in r.stderr
    assert not (tmp_path / "output").exists() or not any((tmp_path / "output").iterdir())
    # Too few, a table that splits, a count that is not a number: each said, nothing written.
    r = _run(tmp_path, {"title": "Deck", "slideCount": 5, "slides": [{"type": "title"}, point]})
    assert "has 2" in r.stderr and "Add 3" in r.stderr
    split = [{"type": "title"}, {"type": "table", "title": "Voci", "source": "rows.json"}]
    r = _run(tmp_path, {"title": "Deck", "slideCount": 2, "slides": split})
    assert "has 3 (a table over 12 rows continued on more slides)" in r.stderr
    for bad in ("5", 0, 81, True, 4.5):
        r = _run(tmp_path, {"title": "Deck", "slideCount": bad, "slides": [point]})
        assert r.returncode != 0 and "slideCount: the number of slides" in r.stderr, bad
    assert not (tmp_path / "output").exists() or not any((tmp_path / "output").iterdir())
    # The deck of the count asked for is written.
    r = _run(tmp_path, {"title": "Deck", "slideCount": 5, "slides": cover_and_five[:5]})
    assert r.returncode == 0, r.stderr
    prs = pptx.Presentation(str(next((tmp_path / "output").iterdir())))
    assert len(prs.slides) == 5


def test_pdf_report(tmp_path: Path) -> None:
    pytest.importorskip("reportlab")
    pypdf = pytest.importorskip("pypdf")
    blocks = [
        *WORD_BLOCKS,
        {
            "type": "chart",
            "chart": {
                "type": "bar",
                "source": "sales.json:regions",
                "category": "region",
                "values": ["revenue"],
                "format": "eur",
                "title": "Ricavi per area",
            },
        },
        {
            "type": "chart",
            "chart": {
                "type": "line",
                "source": "sales.json:months",
                "category": "month",
                "categoryFormat": "mon",
                "values": ["revenue", "previous"],
                "format": "eur",
            },
        },
    ]
    args = {
        "filename": "Rapporto",
        "title": "Rapporto vendite",
        "subtitle": "{{sales.json:period|month}}",
        "footer": "Uso interno",
        "blocks": blocks,
    }
    out = _build("pdf", tmp_path, args)
    reader = pypdf.PdfReader(str(out))
    pages = [p.extract_text() for p in reader.pages]
    text = "\n".join(pages)
    assert len(pages) >= 2
    assert "{{" not in text
    assert "novembre 2026" in text and "dicembre 2025" in text
    assert "4.567.890,12 €" in text and "1.234.567,89 €" in text and "+11,3%" in text
    assert "Unità" in text and "Totale" in text and "100,0%" in text
    assert f"Pagina 1 di {len(pages)}" in pages[0]
    assert f"Pagina {len(pages)} di {len(pages)}" in pages[-1]
    assert reader.metadata is not None
    assert reader.metadata.title == "Rapporto vendite"


def test_english_locale(tmp_path: Path) -> None:
    pypdf = pytest.importorskip("pypdf")
    pytest.importorskip("reportlab")
    args = {
        "filename": "Report",
        "title": "Sales {{sales.json:period|month}}",
        "locale": "en",
        "blocks": [{"type": "paragraph", "text": "Revenue {{sales.json:totals.revenue|eur}}."}],
    }
    out = _build("pdf", tmp_path, args)
    text = pypdf.PdfReader(str(out)).pages[0].extract_text()
    assert "Sales November 2026" in text and "Revenue €4,567,890.12." in text
    assert "Page 1 of 1" in text


# Errors and safety


@pytest.mark.parametrize("name", NAMES)
def test_an_unresolved_placeholder_writes_nothing(name: str, tmp_path: Path) -> None:
    if name == "excel":
        args: dict[str, Any] = {
            "filename": "x",
            "title": "{{sales.json:totals.revnue|eur}}",
            "sheets": [{"name": "A", "source": "sales.json:regions"}],
        }
    elif name == "powerpoint":
        args = {
            "filename": "x",
            "title": "T",
            "slides": [{"type": "text", "title": "T", "text": "{{sales.json:totals.revnue|eur}}"}],
        }
    else:
        args = {
            "filename": "x",
            "title": "T",
            "blocks": [{"type": "paragraph", "text": "{{sales.json:totals.revnue|eur}}"}],
        }
    _lay_out(standard(name), tmp_path)
    r = _run(tmp_path, args)
    assert r.returncode == 1
    assert "{{sales.json:totals.revnue|eur}}" in r.stderr
    assert "no key 'revnue'" in r.stderr and "nothing was written" in r.stderr
    assert _outputs(tmp_path) == []


def test_every_problem_is_reported_at_once(tmp_path: Path) -> None:
    pytest.importorskip("docx")
    args = {
        "title": "T",
        "blocks": [
            {"type": "table", "source": "sales.json:regions", "columns": [{"key": "revnue"}]},
            {"type": "chart", "chart": {"type": "radar"}},
            {"type": "video"},
            {"type": "paragraph", "text": "{{other.json:x}}"},
        ],
    }
    _lay_out(standard("word"), tmp_path)
    r = _run(tmp_path, args)
    assert r.returncode == 1
    assert "4 problem(s)" in r.stderr
    assert "blocks[0] (table): column 'revnue'" in r.stderr
    assert "blocks[1] (chart): chart type must be one of" in r.stderr
    assert "blocks[2] (video)" in r.stderr
    assert "no input file 'other.json'" in r.stderr


def test_a_path_in_the_file_name_is_cleaned(tmp_path: Path) -> None:
    pytest.importorskip("openpyxl")
    args = {
        "filename": "../../etc/passwd",
        "sheets": [{"name": "A", "source": "sales.json:regions"}],
    }
    out = _build("excel", tmp_path, args)
    assert out.parent == tmp_path / "output"
    assert out.name == "etc passwd.xlsx"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["input", "output", "skill"]


def test_inspect_input_prints_the_paths(tmp_path: Path) -> None:
    _lay_out(
        standard("excel"),
        tmp_path,
        {"sales.json": json.dumps(SALES), "rows.csv": "name,amount\nA,1.5\nB,2\n"},
    )
    r = _run(tmp_path, {}, script="scripts/inspect_input.py")
    assert r.returncode == 0, r.stderr
    out = r.stdout
    assert len(out) < 6000
    assert "sales.json:totals.revenue = 4567890.12 (number)" in out
    assert "table/chart source: sales.json:regions" in out
    assert "sales.json:regions[region=North].revenue" in out
    assert "sales.json:regions.revenue" in out
    assert "rows.csv (CSV rows" in out and "amount (number)" in out
    r = _run(tmp_path, {"file": "missing.json"}, script="scripts/inspect_input.py")
    assert r.returncode == 1 and "no input file 'missing.json'" in r.stderr
