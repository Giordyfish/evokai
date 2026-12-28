"""Excel workbooks as text: the cells as a person sees them, and the whole file for the code."""

from __future__ import annotations

import datetime as dt
import io
import zipfile
from typing import Any

import openpyxl
import pytest

from evokai.attachments import (
    KINDS,
    MAX_TEXT_CHARS,
    AttachmentError,
    Prepared,
    media_type_of,
    prepare,
    sniff,
)
from evokai.knowledge import excel
from evokai.knowledge.extract import Unreadable
from evokai.sandbox.tool import attachments_asked, parse_files, tool_def
from tests.conftest import Env, Tool
from tests.test_attachments_store import grant
from tests.test_attachments_turns import _adm, _h, _texts, _user_parts, files
from tests.test_code_files import FakeKept, _enable


def saved(wb: Any) -> bytes:
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def workbook(**sheets: list[list[Any]]) -> bytes:
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        for row in rows:
            ws.append(row)
    return saved(wb)


def repacked(data: bytes, change: dict[str, Any]) -> bytes:
    """The workbook with some parts changed (a function of the part's text) or added."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as z, zipfile.ZipFile(out, "w") as w:
        for n in z.namelist():
            text = z.read(n)
            w.writestr(n, change[n](text.decode()) if n in change else text)
    return out.getvalue()


SHEET = "xl/worksheets/sheet1.xml"


def read(data: bytes) -> Prepared:
    return prepare("a.xlsx", data, kinds=set(KINDS), max_bytes=10_000_000)


def test_cells_read_as_a_person_sees_them() -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Orders"
    ws.append(["Code", "Day", "Share", "Amount", None, "Note", "When"])
    ws.append([
        "00123",
        dt.date(2026, 11, 3),
        0.125,
        28299.65,
        None,
        "a|b\nc",
        dt.datetime(2026, 11, 3, 9, 5),
    ])
    ws["C2"].number_format = "0.0%"
    ws.append([])
    ws.append([None, None, None, 0.1 + 0.2, True, dt.time(9, 30), dt.timedelta(hours=26)])
    text, cut = excel.text(saved(wb), 10_000)
    assert not cut
    assert text.splitlines() == [
        "# Sheet «Orders» (rows: 3, columns: 7)",
        "| Code | Day | Share | Amount |  | Note | When |",
        "| 00123 | 2026-11-03 | 12.5% | 28299.65 |  | a/b c | 2026-11-03 09:05 |",
        "|  |  |  | 0.3 | TRUE | 9:30:00 | 26:00:00 |",
    ]


def test_a_formula_gives_its_last_value_or_itself() -> None:
    data = workbook(S=[["=A2*2"], [21]])
    assert "| =A2*2 |" in excel.text(data, 1_000)[0]
    kept = repacked(
        data, {SHEET: lambda t: t.replace("<v></v>", "<v>42</v>").replace("<v />", "<v>42</v>")}
    )
    assert "| 42 |" in excel.text(kept, 1_000)[0]


def test_hidden_sheets_are_marked_and_empty_ones_left_out() -> None:
    wb = openpyxl.Workbook()
    wb.active.title = "Empty"
    h = wb.create_sheet("Costs")
    h.sheet_state = "hidden"
    h["C3"] = "only"
    text, _ = excel.text(saved(wb), 1_000)
    assert text == "# Sheet «Costs» (rows: 1, columns: 3, hidden)\n|  |  | only |"


def test_a_long_sheet_is_cut_at_a_row_and_leaves_room_for_the_others() -> None:
    long = [[i, f"customer {i}", i * 1.5] for i in range(5_000)]
    p = read(workbook(Long=long, Short=[["total", 7]]))
    assert p.kind == "xlsx" and p.truncated and p.text is not None
    assert len(p.text) < MAX_TEXT_CHARS
    assert "(rows: 5,000, columns: 3)\n[Only the first " in p.text
    assert p.text.endswith("# Sheet «Short» (rows: 1, columns: 2)\n| total | 7 |")
    rows = [x for x in p.text.split("\n\n")[0].splitlines() if x.startswith("| ")]
    assert f"Only the first {len(rows):,} rows" in p.text
    last = len(rows) - 1
    assert rows[-1].startswith(f"| {last} | customer {last} | ")


@pytest.mark.parametrize(
    ("code", "kind"),
    [
        ("General", "number"),
        ("#,##0.00\\ [$€-410]", "number"),
        ('0.00 "days"', "number"),
        ("[Red]0.0", "number"),
        ("0%", "percent"),
        ("dd/mm/yyyy", "date"),
        ("[$-410]d mmmm yyyy", "date"),
        ("mmm-yy", "date"),
        ("hh:mm", "time"),
        ("mm:ss.0", "time"),
        ("yyyy-mm-dd hh:mm:ss.000", "datetime"),
        ("[h]:mm", "elapsed"),
    ],
)
def test_number_formats(code: str, kind: str) -> None:
    assert excel.kind_of(code) == kind


def test_the_two_calendars_of_excel() -> None:
    assert excel.shown("46329", "date") == "2026-11-03"
    assert excel.shown("1", "date") == "1900-01-01"
    assert excel.shown("61", "date") == "1900-03-01"
    assert excel.shown("44867", "date", mac=True) == "2026-11-03"


def test_what_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    data = workbook(S=[["a", 1]])
    assert sniff("whatever.bin", data) == "xlsx"
    assert media_type_of("xlsx").endswith("spreadsheetml.sheet")
    with pytest.raises(AttachmentError):  # the old format, and a file with a password
        sniff("a.xls", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(600))
    dtd = repacked(data, {SHEET: lambda t: '<!DOCTYPE x [<!ENTITY a "b">]>' + t})
    assert read(dtd).unreadable == "the file is damaged"
    broken = repacked(data, {SHEET: lambda t: t[:-20]})
    assert read(broken).unreadable == "the file is damaged"
    assert read(workbook(S=[])).unreadable == "the document has no text"
    monkeypatch.setattr(excel, "MAX_UNPACKED", 500)
    with pytest.raises(Unreadable, match="too large"):
        excel.text(data, 100)


def test_an_attached_file_is_passed_whole_by_its_name() -> None:
    data = workbook(S=[["a", 1]])
    args = {"files": [{"name": "in.xlsx", "fromAttachment": "Sales 2026.xlsx"}]}
    assert attachments_asked(args) == ["Sales 2026.xlsx"]
    assert parse_files(args["files"], [], {"Sales 2026.xlsx": data}) == [("in.xlsx", data)]
    assert "No attached file is named" in str(parse_files(args["files"], [], {}))
    plain = tool_def()["schema"]["properties"]["files"]["items"]["properties"]
    assert "fromAttachment" not in plain
    assert "fromAttachment" in str(tool_def(attached=True))


class Sandbox(FakeKept):
    takes_files = True


async def _reader(env: Env, fake: Any) -> dict[str, str]:
    await grant(env)
    await _enable(env, fake)
    cur = (await env.client.get("/agent/v1/admin/agents", headers=_adm(env))).json()["items"]
    helper = next(a for a in cur if a["name"] == "helper")
    helper.pop("version")
    helper["attachments"] = {"enabled": True}
    r = await env.client.put("/agent/v1/admin/agents/helper", json=helper, headers=_adm(env))
    assert r.status_code == 200, r.text
    return _h((await env.token())["token"])


def _run(name: str, cid: str) -> list[Any]:
    source = [{"name": "in.xlsx", "fromAttachment": name}]
    return [Tool("code_run", {"code": "go()", "files": source}, cid)]


async def _say(env: Env, headers: dict[str, str], text: str, *items: tuple[str, bytes]) -> None:
    body = {"text": text, "attachments": files(*items)}
    r = await env.client.post("/agent/v1/session/chat", json=body, headers=headers)
    assert r.status_code == 200, r.text


async def test_a_workbook_reaches_the_model_and_the_code(env: Env) -> None:
    fake = Sandbox()
    headers = await _reader(env, fake)
    data = workbook(Orders=[["Code", "Amount"], ["A1", 1234.5]])
    env.script.add("function:primary", _run("Sales 2026.xlsx", "c1"), ["done"])
    await _say(env, headers, "Total?", ("Sales 2026.xlsx", data))
    text = _texts(_user_parts(env.script.seen[0][1]))
    assert "# Sheet «Orders» (rows: 2, columns: 2)" in text and "| A1 | 1234.5 |" in text
    assert fake.calls[0]["files"] == [("in.xlsx", data)]
    # A later turn of the conversation finds it again; a name nobody attached does not run.
    env.script.add(
        "function:primary", _run("Sales 2026.xlsx", "c2"), _run("other.xlsx", "c3"), ["done"]
    )
    await _say(env, headers, "Again")
    assert [c["files"] for c in fake.calls] == [[("in.xlsx", data)]] * 2
    assert "No attached file is named other.xlsx" in str(env.script.seen[-1][1][-1])


async def test_another_persons_file_cannot_be_named(env: Env) -> None:
    fake = Sandbox()
    headers = await _reader(env, fake)
    await _say(env, headers, "Keep", ("mine.xlsx", workbook(S=[["secret", 1]])))
    env.script.add("function:primary", _run("mine.xlsx", "c1"), ["done"])
    other = _h((await env.token("u2"))["token"])
    await _say(env, other, "Read it")
    assert not fake.calls


async def test_a_sandbox_of_text_files_is_not_offered_attachments(env: Env) -> None:
    fake = FakeKept()
    headers = await _reader(env, fake)
    env.script.add("function:primary", _run("a.xlsx", "c1"), ["done"])
    await _say(env, headers, "Total?", ("a.xlsx", workbook(S=[["a", 1]])))
    assert not fake.calls
