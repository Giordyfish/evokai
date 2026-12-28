"""The ``code_run`` tool: Python for analysis in an isolated sandbox, on data the agent has.

The model sends the code and, optionally, files (CSV, JSON, text it read from the conversation or
from tools); they appear under ``input/``. What the code prints comes back as the tool result,
with the text files it saved under ``output/``; the PNG and JPEG images it saved there reach the
person as ``chart`` events of type ``image`` (browser turns). Every call is a fresh sandbox.

A file may also come from a tool: ``{"name": "agencies.json", "fromTool": "<tool>"}`` writes the
result an application tool returned in this turn (the last one, or the ``call``-th), as it
returned it, so figures reach the code without the model retyping them. In a conversation the
sandbox session is kept for the conversation (Azure sessions): later calls find the earlier
calls' files. With ``code.files`` on, the documents the code saved under ``output/`` (Excel, Word,
PowerPoint, PDF, CSV, PNG) become files of the conversation the person downloads
(``evokai.sandbox.files``). A file the person attached to the conversation goes there whole with
``{"name": "sales.xlsx", "fromAttachment": "<its name>"}`` (sandboxes that take binary files):
the model reads only the start of a long one, the code reads every row. A figure an application tool
returned in this turn may not be typed into the code (four significant digits or more): it is
refused and the model is told to pass the tool's result with ``fromTool``.

On the way back, the output passes the guard like any tool output: secrets are removed (as
``output.secrets`` says), instruction-like text is handled by ``untrusted.injection``, and personal
data is tokenised or masked for the model by ``pii.model`` like every tool result. Images cannot be
scanned; they are shown as the code drew them.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from evokai.guard import pii, secrets
from evokai.sandbox.interpreter import (
    IMAGE_TYPES,
    Execution,
    Interpreter,
    OutputFile,
    PoolFull,
    eu_region,
)

if TYPE_CHECKING:
    from evokai.guard.engine import TurnGuard

TOOL_NAME = "code_run"
USAGE_KIND = "code"
USAGE_MODEL = "agentcore:code-interpreter"
MAX_CODE_CHARS = 20_000
MAX_FILES = 5
MAX_FILE_CHARS = 1_000_000
MAX_INPUT_CHARS = 2_000_000
MAX_STREAM_CHARS = 6_000
"""Characters of stdout (and of stderr) the model gets back."""
MAX_FILE_RESULT_CHARS = 4_000
"""Characters of each text file of ``output/`` the model gets back."""
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
_LITERAL = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")
_END = r"(?!\d|[.,]\d)"
_SHOWN = re.compile(
    r"(?<![\w.,])-?(?:"
    rf"\d{{1,3}}(?:\.\d{{3}})+,\d+{_END}"  # 28.299,65
    rf"|\d{{1,3}}(?:,\d{{3}})+\.\d+{_END}"  # 28,299.65
    rf"|\d{{1,3}}(?:\.\d{{3}}){{2,}}{_END}"  # 1.234.567
    rf"|\d{{1,3}}(?:,\d{{3}}){{2,}}{_END}"  # 1,234,567
    rf"|\d{{1,3}}\.\d{{3}}{_END}"  # 1.234 (or the literal 1.234)
    rf"|\d+,\d+{_END}"  # 1234,5 or 28,299
    ")"
)
"""A number written for a reader: grouped thousands or a decimal comma, Italian or English."""
MAX_JOINED_CALLS = 20
"""Calls of one tool a ``fromTool`` file may join (``calls``): the pages of a list."""
MIN_SIGNIFICANT = 4
"""Digits a typed number needs before it is checked against the tools' figures (a 12 or a
0.25 in code is layout, a 1234.56 is data)."""

NOTE = (
    "Code: code_run runs Python 3 in an isolated sandbox with no internet access, for analysis "
    "of data you already have. Pass the data as files; never invent data. Print the numbers you "
    "need, save charts as PNG files under output/ (the person sees them) and tables as CSV under "
    "output/. Each call starts from an empty sandbox."
)
"""Added to the stable part of the system prompt when the agent has the tool."""
FILES_NOTE = (
    "Code: code_run runs Python 3 in an isolated sandbox with no internet access, kept for this "
    "conversation. Pass data from a tool with files: [{name, fromTool}] (the tool's result as it "
    "returned it, written under input/): never type figures a tool returned into code or "
    "arguments. A list in pages: call the tool for every page, then pass them in one file with "
    "calls: [1, 2, ...]. Files you save under output/ (xlsx, docx, pptx, pdf, csv, png) are "
    "given to the person to download; output/ starts empty at every call (earlier outputs are "
    "in delivered/). Keep working files elsewhere. For documents, load the skill of the format "
    "first."
)
"""The note instead of ``NOTE`` when the agent gives files to the person."""


FILES_SCHEMA: dict[str, Any] = {
    "type": "array",
    "maxItems": MAX_FILES,
    "description": (
        "Files to put under input/ first: a text you have (content), or the result an "
        "application tool returned in this turn (fromTool, its name; call, which of its calls, "
        "1 for the first, the last by default; calls, several of its calls joined in one file: "
        "the pages of a list, every page)"
    ),
    "items": {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "File name, like data.csv or agencies.json"},
            "content": {"type": "string", "description": "The file's text"},
            "fromTool": {"type": "string", "description": "A tool whose result to write"},
            "call": {"type": "integer", "minimum": 1, "description": "Which call of that tool"},
            "calls": {
                "type": "array",
                "items": {"type": "integer", "minimum": 1},
                "minItems": 1,
                "maxItems": MAX_JOINED_CALLS,
                "description": (
                    "Several calls of that tool, like [1, 2, 3] for the pages of a list: their "
                    "lists joined in order, the rows a page repeats from the one before kept once"
                ),
            },
        },
        "required": ["name"],
    },
}
"""The ``files`` argument of ``code_run`` and ``skill_run``."""

ATTACHED_NOTE = (
    "A file the person attached goes under input/ whole with files: [{name, fromAttachment}] "
    "(fromAttachment: its name). Use it for totals, counts, filters or anything over every row of "
    "an attached table: what you read of a long one is only its start."
)
"""Added to the tool's description when the turn can pass the person's files."""


def files_schema(*, attached: bool = False) -> dict[str, Any]:
    """The ``files`` argument, with the person's attachments when the turn can pass them.

    Returns:
        The JSON schema.
    """
    if not attached:
        return FILES_SCHEMA
    items = FILES_SCHEMA["items"]
    source = {"type": "string", "description": "The name of a file the person attached"}
    props = {**items["properties"], "fromAttachment": source}
    return {**FILES_SCHEMA, "items": {**items, "properties": props}}


def attachments_asked(args: dict[str, Any]) -> list[str]:
    """The attached files a call asks for (``fromAttachment``).

    Returns:
        Their names, as the model wrote them.
    """
    raw = args.get("files")
    asked = [
        f.get("fromAttachment")
        for f in (raw if isinstance(raw, list) else [])[:MAX_FILES]
        if isinstance(f, dict)
    ]
    return list(dict.fromkeys(a for a in asked if isinstance(a, str) and a))


def tool_def(*, kept: bool = False, files: bool = False, attached: bool = False) -> dict[str, Any]:
    """The tool's definition.

    Args:
        kept: The sandbox session is kept for the conversation.
        files: What the code saves under ``output/`` is given to the person.
        attached: The person's attachments can be passed (``fromAttachment``).

    Returns:
        name, description, schema.
    """
    life = "kept for this conversation" if kept else "nothing kept between calls"
    out = (
        "Save the files for the person under output/ (xlsx, docx, pptx, pdf, csv, png): they "
        "get them to download."
        if files
        else "Print results; save charts as PNG and tables as CSV under output/."
    )
    return {
        "name": TOOL_NAME,
        "description": (  # model-facing, English like every tool description
            f"Run Python 3 in an isolated sandbox (no internet, {life}) to analyse data from "
            "the conversation or from other tools: statistics, tables, charts, documents. Files "
            "you pass are under input/ (input/<name>); pass a tool's result with fromTool "
            "instead of copying its figures. pandas, numpy, matplotlib, openpyxl, python-docx, "
            f"python-pptx and reportlab are installed. {out}"
            + (f" {ATTACHED_NOTE}" if attached else "")
        ),
        "schema": {
            "type": "object",
            "properties": {
                "code": {"type": "string", "description": "The Python source to run"},
                "files": files_schema(attached=attached),
            },
            "required": ["code"],
        },
    }


@dataclass
class SandboxCall:
    """What a turn gives one sandbox call besides its arguments."""

    session: str | None = None
    """The conversation's kept session (None: a new session, deleted after the call)."""
    results: list[tuple[str, str]] = field(default_factory=list)
    """(tool, result text) of the application tools this turn called, in order, for
    ``fromTool``."""
    attached: dict[str, bytes] = field(default_factory=dict)
    """The person's files this call asks for, by the name it gave, for ``fromAttachment``."""
    figures: set[float] | None = None
    """The numbers those tools returned: a figure typed into code or arguments is refused (None:
    no check)."""
    deliver: Any = None
    """What the person may get from ``output/`` (``evokai.sandbox.files.FilePolicy``)."""
    release: Callable[[], Awaitable[bool]] | None = None
    """When the pool is full: end one of this person's own kept sessions to make room (True when
    one was ended), then the call is tried once more. None: not tried again."""


@dataclass
class CodeOutcome:
    """What a call gives back: the text for the model, images for the person, span and usage."""

    ok: bool
    text: str
    charts: list[dict[str, Any]] = field(default_factory=list)
    attrs: dict[str, Any] = field(default_factory=dict)
    session_ms: int = 0
    code_chars: int = 0
    ran: bool = False
    """Whether a sandbox session was used (and is billed)."""
    files: list[OutputFile] = field(default_factory=list)
    """Files for the person (bytes checked by the caller against the policy before keeping)."""
    undelivered: list[str] = field(default_factory=list)
    """Files the person would get that were over the size or count."""
    pool_full: bool = False
    """The pool had no room for the session: nothing ran (``POOL_FULL``)."""


POOL_FULL = (
    "The service that creates files and runs code is busy at the moment (all its sessions are in "
    "use). Tell the person it is temporarily busy and to try again in a few minutes. Do not try "
    "again with code_run or skill_run in this turn."
)
"""The tool result when the pool has no room for a new session, even after freeing one."""

POOL_STILL_FULL = (
    "Not run: the sandbox is still busy in this turn (code_run and skill_run alike). Tell the "
    "person to try again in a few minutes."
)
"""The result of a later sandbox call in a turn that already found the pool full: not tried."""


async def execute(
    interpreter: Interpreter,
    code: str,
    files: Sequence[tuple[str, str | bytes]],
    *,
    timeout: float,
    call: SandboxCall,
) -> Execution:
    """Run a call; on a full pool, free one of the person's own sessions and try once more.

    Returns:
        The execution.

    Raises:
        PoolFull: Still no room (or nothing of the person's to free).
    """
    opts = run_options(interpreter, call)
    try:
        return await interpreter.run(code, files, timeout=timeout, **opts)
    except PoolFull:
        if call.release is None or not await call.release():
            raise
    return await interpreter.run(code, files, timeout=timeout, **opts)


def parse_files(
    raw: Any,
    results: list[tuple[str, str]] | None = None,
    attached: dict[str, bytes] | None = None,
) -> list[tuple[str, str | bytes]] | str:
    """Check the ``files`` argument and fill the ones that come from a tool.

    Args:
        raw: The argument.
        results: (tool, result text) of this turn's application tool calls.
        attached: The person's files, by the name the call gave.

    Returns:
        (name, text or bytes) of each, or the problem to tell the model.
    """
    raw = raw or []
    if not isinstance(raw, list) or len(raw) > MAX_FILES:
        return f"files must be a list of at most {MAX_FILES} files."
    files: list[tuple[str, str | bytes]] = []
    total = 0
    for f in raw:
        if not isinstance(f, dict):
            return "Each file needs a name and a content or a fromTool."
        name, content, tool = f.get("name"), f.get("content"), f.get("fromTool")
        if not isinstance(name, str) or not _NAME.match(name) or ".." in name:
            return "A file name has letters, digits, dots, - and _ only (like data.csv)."
        if name in {n for n, _ in files}:
            return f"Two files are named {name}."
        source = f.get("fromAttachment")
        if source is not None:
            data = (attached or {}).get(source) if isinstance(source, str) else None
            if data is None:
                return (
                    f"No attached file is named {source}: use the name as the conversation shows "
                    "it, or ask the person to attach the file."
                )
            files.append((name, data))
            continue
        if tool is not None:
            if f.get("calls") is not None and f.get("call") is not None:
                return "Give call (one call of the tool) or calls (several), not both."
            if f.get("calls") is not None:
                joined = _joined(tool, f.get("calls"), results or [])
                if joined[1] is not None:
                    return joined[1]
                content = joined[0]
            else:
                content = _from_tool(tool, f.get("call"), results or [])
            if content is None:
                return (
                    f"No result of the tool {tool} in this turn (call {f.get('call') or 'last'}): "
                    "call the tool first, then pass its result with fromTool in your next step."
                )
        if not isinstance(content, str) or len(content) > MAX_FILE_CHARS:
            return f"A file's content is text of at most {MAX_FILE_CHARS} characters."
        total += len(content)
        files.append((name, content))
    if total > MAX_INPUT_CHARS:
        return f"The files are too large together (at most {MAX_INPUT_CHARS} characters)."
    return files


def _from_tool(tool: Any, call: Any, results: list[tuple[str, str]]) -> str | None:
    if not isinstance(tool, str):
        return None
    mine = [text for name, text in results if name == tool]
    if not mine:
        return None
    if call is None:
        return mine[-1]
    if isinstance(call, bool) or not isinstance(call, int) or not 1 <= call <= len(mine):
        return None
    return mine[call - 1]


def _overlap(before: list[str], page: list[str]) -> int:
    """The longest start of ``page`` that ends ``before`` (a prefix function, linear).

    Returns:
        Its length.
    """
    n = min(len(before), len(page))
    if not n:
        return 0
    seq: list[str | None] = [*page[:n], None, *before[-n:]]
    pi = [0] * len(seq)
    for i in range(1, len(seq)):
        k = pi[i - 1]
        while k and seq[i] != seq[k]:
            k = pi[k - 1]
        if seq[i] == seq[k]:
            k += 1
        pi[i] = k
    return pi[-1]


def _join_lists(pages: list[list[Any]]) -> list[Any]:
    """Lists one after the other, without the rows a page repeats from the end of the one before.

    Pages that overlap (a list that moved while it was read, or a page read twice) start with
    the last rows of the page before: those are kept once. Rows that repeat anywhere else are the
    data's own and stay.

    Returns:
        The list.
    """
    out: list[Any] = []
    keys: list[str] = []
    before: list[str] = []
    for page in pages:
        mine = [json.dumps(x, sort_keys=True, ensure_ascii=False) for x in page]
        overlap = _overlap(before, mine)
        out += page[overlap:]
        keys += mine[overlap:]
        before = mine
    return out


def _joined(tool: Any, calls: Any, results: list[tuple[str, str]]) -> tuple[str | None, str | None]:
    """Several calls of one application tool as one result: the pages of a list, joined.

    Each result is a JSON list, or a JSON object whose lists are joined key by key (the other
    keys as the last call returned them). The rows a page repeats from the end of the page before
    are kept once (``_join_lists``). Only the turn's own results of that tool are read, so the
    provenance is the same as for one call.

    Returns:
        (the joined result as JSON text, None), or (None, the problem to tell the model).
    """
    if not isinstance(tool, str):
        return None, "fromTool is the name of a tool."
    if (
        not isinstance(calls, list)
        or not 1 <= len(calls) <= MAX_JOINED_CALLS
        or any(isinstance(c, bool) or not isinstance(c, int) for c in calls)
        or len(set(calls)) != len(calls)
    ):
        return None, (
            f"calls lists up to {MAX_JOINED_CALLS} different calls of the tool, by number "
            "(1 for the first), like [1, 2]. A list of more pages than that is too long for one "
            "document: narrow it with the tool's filters."
        )
    mine = [text for name, text in results if name == tool]
    missing = [c for c in calls if not 1 <= c <= len(mine)]
    if missing:
        return None, (
            f"The tool {tool} was called {len(mine)} time(s) in this turn, so there is no call "
            f"{missing[0]}: call it for every page first, then pass the pages with calls."
        )
    if len(calls) == 1:
        return mine[calls[0] - 1], None
    if sum(len(mine[c - 1]) for c in calls) > MAX_FILE_CHARS:
        return None, (
            f"Those calls of {tool} are too large for one file (at most {MAX_FILE_CHARS} "
            "characters): ask the tool for less (its filters), or tell the person the list is too "
            "long for one document."
        )
    try:
        pages = [json.loads(mine[c - 1]) for c in calls]
    except json.JSONDecodeError:
        return None, f"A result of {tool} is not JSON: pass its calls as separate files."
    if all(isinstance(p, list) for p in pages):
        return json.dumps(_join_lists(pages), ensure_ascii=False), None
    if not all(isinstance(p, dict) for p in pages):
        return None, f"The results of {tool} are not all lists or all objects: pass them apart."
    keys = [k for k, v in pages[0].items() if isinstance(v, list)]
    keys = [k for k in keys if all(isinstance(p.get(k), list) for p in pages)]
    if not keys:
        return None, f"The results of {tool} have no list in common to join: pass them apart."
    # The other keys as the last call returned them: a next-page marker says there is none.
    out = dict(pages[-1])
    for k in keys:
        out[k] = _join_lists([p[k] for p in pages])
    return json.dumps(out, ensure_ascii=False), None


def parse_args(
    args: dict[str, Any],
    results: list[tuple[str, str]] | None = None,
    attached: dict[str, bytes] | None = None,
) -> tuple[str, list[tuple[str, str | bytes]]] | str:
    """Check a call's arguments.

    Returns:
        (code, files), or the problem to tell the model.
    """
    code = args.get("code")
    if not isinstance(code, str) or not code.strip():
        return "Give the Python code to run."
    if len(code) > MAX_CODE_CHARS:
        return f"The code is too long (at most {MAX_CODE_CHARS} characters)."
    files = parse_files(args.get("files"), results, attached)
    if isinstance(files, str):
        return files
    return code, files


def _significant(token: str) -> bool:
    digits = re.sub(r"\D", "", token.split("e")[0].split("E")[0]).lstrip("0")
    if "." in token or "," in token:
        digits = digits.rstrip("0") or digits
    return len(digits) >= MIN_SIGNIFICANT


_ESCAPE = re.compile(r"\\(?:u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2}|[nrtbfav\"'\\/])")
"""An escape in JSON or in a Python string (``\\n``, ``\\u20ac``): blanked before a scan, so the
letter it ends with does not hide the figure after it."""
_FOR_A_READER = re.compile(r"[ \u00a0]?[€$£%]|[ \u00a0][^\W\d_]")
"""What follows a number in a sentence: a unit or a word, never a delimiter."""
_CLAUSE_END = re.compile(r"[.:!?)](?:\s|\Z)|\Z")
"""The end of a clause or of the text, after a number grouped beyond doubt."""
_GROUPED = re.compile(
    r"-?\d{1,3}(?:(?:\.\d{3})+,\d+|(?:,\d{3})+\.\d+|(?:\.\d{3}){2,}|(?:,\d{3}){2,})"
)
"""A number whose grouping cannot be read another way (``1.234.567,89``; ``7,1234`` and
``1.234`` can)."""
_UNDERSCORED = re.compile(r"(?<![\w.])-?\d{1,3}(?:_\d{3})+(?:\.\d+)?(?![\w.])")
"""A Python literal with underscores (``28_299.65``)."""


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [t for v in value.values() for t in _strings(v)]
    if isinstance(value, list):
        return [t for v in value for t in _strings(v)]
    return []


def shown_by_tools(results: list[tuple[str, str]]) -> set[str]:
    """The numbers the tools wrote for a reader in their own text (``"172.928 €"``).

    Only in the strings of a JSON result (a number of the JSON itself is data, not text), or in a
    result that is not JSON; and only a number a sentence goes on after (a unit or a word, or the
    end of a clause for a number grouped beyond doubt), so the cells of a CSV are not text for a
    reader.

    Returns:
        The numbers, as written.
    """
    out: set[str] = set()
    for _, text in results:
        try:
            texts = _strings(json.loads(text))
        except (json.JSONDecodeError, RecursionError):
            texts = [text]
        for t in texts:
            out.update(
                m.group()
                for m in _SHOWN.finditer(t)
                if _FOR_A_READER.match(t, m.end())
                or (_GROUPED.fullmatch(m.group()) and _CLAUSE_END.match(t, m.end()))
            )
    return out


def typed_figures(
    text: str, figures: set[float], shown: set[str] | frozenset[str] = frozenset()
) -> list[str]:
    """Figures the tools returned that are typed into code or arguments as bare literals.

    A bare literal (``28299.65``, ``28_299.65``) is data typed again: it is refused, and the
    figure is read from the tool's result (``fromTool``) or a placeholder. A figure written for a
    reader, with grouped thousands or a decimal comma (``28.299,65``, ``28,299.65``), is not a
    literal: it is accepted, though the pieces inside it (``28.299``) are still checked on their
    own, as literals. A number the tools wrote that way in their own text (``shown``) is accepted
    whole when it is quoted as they wrote it. A number the tools did not return is never a match.

    Args:
        text: The code, or the arguments as JSON.
        figures: The numbers this turn's application tools returned.
        shown: The numbers the tools wrote for a reader (``shown_by_tools``).

    Returns:
        The typed figures, as written (at most ten).
    """
    if not figures or not text:
        return []
    text = _ESCAPE.sub(lambda m: " " * len(m.group()), text)
    quoted: list[tuple[int, int]] = []
    for m in _SHOWN.finditer(text):
        tok = m.group()
        if tok in shown:
            quoted.append(m.span())
    found: list[str] = []
    for m in _UNDERSCORED.finditer(text):
        tok = m.group()
        if _significant(tok.replace("_", "")) and float(tok.replace("_", "")) in figures:
            found.append(tok)
    for m in _LITERAL.finditer(text):
        start, end = m.span()
        if any(a <= start and end <= b for a, b in quoted):
            continue
        tok = m.group()
        try:
            v = float(tok)
        except ValueError:
            continue
        if v.is_integer() and 1900 <= v <= 2100:
            continue  # a year
        if _significant(tok) and v in figures:
            found.append(tok)
    return list(dict.fromkeys(found))[:10]


TYPED = (
    "Refused: {shown} came from a tool in this turn and is typed into the {what}. Pass the "
    "tool's result as a file (files: [{{name, fromTool}}]) and read the figures from it in the "
    "code, or use the skill's placeholders, so the document carries exactly what the tool "
    "returned."
)


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else f"{text[:limit]}\n[... {len(text) - limit} more]"


_KERNEL_EXIT = re.compile(
    r"An exception has occurred, use %tb to see the full traceback\.\s*SystemExit: ?([^\n]*)\n?"
)
_KERNEL_WARNING = re.compile(
    r"[^\n]*UserWarning: To exit: use 'exit', 'quit', or Ctrl-D\.\n?"
    r"|[ \t]*warn\(\"To exit: use 'exit', 'quit', or Ctrl-D\.\"[^\n]*\n?"
)


def _exited(m: re.Match[str]) -> str:
    status = m.group(1).strip()
    return "" if status in ("", "0", "None") else f"Exited: {status}\n"


def quiet_exit(text: str) -> str:
    """The notebook kernel's own lines about ``sys.exit``, as one line: ``Exited: <status>``.

    A clean exit (0, None) leaves nothing; a status or a message (``sys.exit("no data")``) stays.

    Returns:
        The text.
    """
    if "SystemExit" not in text and "To exit:" not in text:
        return text
    return _KERNEL_WARNING.sub("", _KERNEL_EXIT.sub(_exited, text))


def _scrub(text: str, guard: TurnGuard | None, hits: list[str]) -> str:
    """Remove secrets from an output, as ``output.secrets`` says.

    Returns:
        The text.
    """
    if not text or (guard is not None and not guard.policy.on("output.secrets")):
        return text
    known = guard.guard.known_secrets if guard is not None else ()
    found = secrets.find(text, known)
    if not found:
        return text
    hits.extend(f.rule for f in found)
    if guard is None or guard.policy.enforced("output.secrets"):
        return secrets.redact(text, found)
    return text


def compose(ex: Execution, guard: TurnGuard | None, tool: str = TOOL_NAME) -> CodeOutcome:
    """Turn an execution into the tool result, the image charts and the span's attributes.

    Args:
        ex: The execution.
        guard: The turn's guard (secrets in the output).
        tool: The tool that ran (``code_run`` or ``skill_run``), for the security event.

    Returns:
        The outcome.
    """
    hits: list[str] = []
    parts: list[str] = []
    if ex.timed_out:
        parts.append("The code did not finish in time and was stopped. Make it faster or smaller.")
    stdout = _scrub(quiet_exit(ex.stdout), guard, hits)
    stderr = _scrub(quiet_exit(ex.stderr), guard, hits)
    if stdout.strip():
        parts.append(f"stdout:\n{_clip(stdout, MAX_STREAM_CHARS)}")
    if stderr.strip():
        parts.append(f"stderr:\n{_clip(stderr, MAX_STREAM_CHARS)}")
    charts: list[dict[str, Any]] = []
    texts = 0
    for f in ex.files:
        if f.media_type in IMAGE_TYPES and f.data is not None:
            charts.append({
                "type": "image",
                "title": f.name.rsplit(".", 1)[0].replace("_", " ").replace("-", " ")[:80],
                "subtitle": "",
                "mediaType": f.media_type,
                "data": base64.b64encode(f.data).decode("ascii"),
            })
        elif f.text is not None:
            texts += 1
            body = _clip(_scrub(f.text, guard, hits), MAX_FILE_RESULT_CHARS)
            parts.append(f"output/{f.name}:\n{body}")
    if charts:
        names = ", ".join(c["title"] for c in charts)
        parts.append(f"Charts shown to the person: {names}. Do not describe them as missing.")
    if ex.skipped:
        parts.append(f"Not returned (type or size): {', '.join(ex.skipped[:10])}.")
    if ex.undelivered:
        parts.append(
            "Too large or too many to give the person: "
            f"{', '.join(ex.undelivered[:10])}. Make them smaller or fewer."
        )
    if not parts:
        parts.append("The code ran and printed nothing.")
    if hits and guard is not None:
        action = "redacted" if guard.policy.enforced("output.secrets") else "logged"
        guard.record(
            "output.secrets",
            hits[0],
            action,
            details={"count": len(hits), "source": tool},
            tool=tool,
            direction="output",
        )
    text = "\n\n".join(parts)
    personal = pii.counts(pii.find(text))
    ok = not ex.error and not ex.timed_out and (ex.exit_code in (None, 0))
    attrs = {
        "type": "code",
        "outcome": "ok" if ok else "error",
        "exitCode": ex.exit_code,
        "timedOut": ex.timed_out,
        "sessionMs": ex.session_ms,
        "executionMs": ex.execution_ms,
        "filesOut": len(ex.files),
        "images": len(charts),
        "textFiles": texts,
        "outputChars": len(text),
        "secretsFound": len(hits),
        "personalDataFound": sum(personal.values()),
    }
    return CodeOutcome(
        ok=ok,
        text=text,
        charts=charts,
        attrs=attrs,
        session_ms=ex.session_ms,
        files=list(ex.delivered),
        undelivered=list(ex.undelivered),
    )


SESSION_PURPOSES = ("code", "skill")
"""A conversation keeps one sandbox session for ``code_run`` and another for ``skill_run``: code
the model writes keeps its Python state in its session, so it never shares one with the skills'
fixed scripts (it could change what they run)."""


def sandbox_session_id(
    keyring: Any, application_id: str, subject: str, conversation: str, purpose: str = "code"
) -> str:
    """A sandbox session of a conversation, that nobody can name for another's.

    A keyed hash of its application, person and conversation (``EVOKAI_HASH_KEY``, stable across
    signing key rotations), so it cannot be guessed or named for another person's conversation;
    ``purpose`` (``SESSION_PURPOSES``) keeps ``code_run`` and ``skill_run`` apart.

    Returns:
        ``evokai-`` and 48 hex characters.
    """
    msg = f"{application_id}\x00{subject}\x00{conversation}".encode()
    key = f"evokai-{purpose}-session:{keyring.hash_key}".encode()
    return "evokai-" + hmac.new(key, msg, hashlib.sha256).hexdigest()[:48]


DAY_COUNTER = ("sandbox", "calls")
"""The capability record (capability, scope) that counts a person's sandbox calls of a day."""


async def take_call_of_the_day(store: Any, who: Any, per_day: int) -> str | None:
    """Count one sandbox call against the person's day (``max_calls_per_day``), atomically.

    Turns and server runs of the same person running at once never pass the limit together: the
    count is one statement on one row per person and UTC day.

    Args:
        store: The repositories.
        who: The person (``application_id``, ``subject``).
        per_day: The limit.

    Returns:
        The day counted (for ``give_back_call``) when the call may run, else None.
    """
    from datetime import timedelta

    from evokai.core.util import utcnow

    day = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    capability, scope = DAY_COUNTER
    key = day.date().isoformat()
    took = await store.capabilities.take(
        who.application_id,
        who.subject,
        capability,
        scope,
        key,
        per_day,
        expires_at=day + timedelta(days=2),
    )
    return key if took else None


async def give_back_call(store: Any, who: Any, day: str) -> None:
    """Give back a call counted by ``take_call_of_the_day`` that never ran.

    Refused before it ran, or the sandbox unavailable: only calls that ran use up the day.
    """
    capability, scope = DAY_COUNTER
    await store.capabilities.give_back(who.application_id, who.subject, capability, scope, day)


def run_options(interpreter: Interpreter, call: SandboxCall | None) -> dict[str, Any]:
    """The keyword arguments of ``Interpreter.run`` an interpreter takes for this call.

    Returns:
        ``session`` and ``deliver`` when the interpreter keeps sessions or delivers files.
    """
    if call is None:
        return {}
    out: dict[str, Any] = {}
    if call.session and getattr(interpreter, "keeps_sessions", False):
        out["session"] = call.session
    if call.deliver is not None and getattr(interpreter, "delivers_files", False):
        out["deliver"] = call.deliver
    return out


async def run_code(
    interpreter: Interpreter,
    args: dict[str, Any],
    guard: TurnGuard | None,
    *,
    timeout: float,
    call: SandboxCall | None = None,
) -> CodeOutcome:
    """Run one ``code_run`` call.

    Returns:
        The outcome (a failure is an outcome, never raised).
    """
    call = call or SandboxCall()
    parsed = parse_args(args, call.results, call.attached)
    base = {
        "sandbox": interpreter.kind,
        "region": interpreter.region,
        "interpreter": interpreter.identifier,
        "network": "none",
    }
    if isinstance(parsed, str):
        return CodeOutcome(
            ok=False, text=parsed, attrs={**base, "type": "code", "outcome": "error"}
        )
    code, files = parsed
    typed = typed_figures(code, call.figures or set(), shown_by_tools(call.results))
    if typed:
        return CodeOutcome(
            ok=False,
            text=TYPED.format(shown=", ".join(typed), what="code"),
            attrs={**base, "type": "code", "outcome": "error", "typedFigures": len(typed)},
        )
    opts = run_options(interpreter, call)
    try:
        ex = await execute(interpreter, code, files, timeout=timeout, call=call)
    except PoolFull:
        return CodeOutcome(
            ok=False,
            text=POOL_FULL,
            attrs={**base, "type": "code", "outcome": "error", "poolFull": True},
            code_chars=len(code),
            pool_full=True,
        )
    except Exception as e:
        return CodeOutcome(
            ok=False,
            text="The sandbox is not available right now. Answer without running code.",
            attrs={**base, "type": "code", "outcome": "error", "errorType": type(e).__name__},
            code_chars=len(code),
        )
    out = compose(ex, guard)
    out.attrs = {
        **base,
        **out.attrs,
        "filesIn": len(files),
        "filesFromTools": sum(
            1 for f in args.get("files") or [] if isinstance(f, dict) and f.get("fromTool")
        ),
        "filesAttached": sum(1 for _, data in files if isinstance(data, bytes)),
        "codeChars": len(code),
        "keptSession": "session" in opts,
        "newSession": ex.new_session,
    }
    out.code_chars = len(code)
    out.ran = True
    return out


def cost_micro_usd(session_ms: int, usd_per_second: float) -> int:
    """The estimated cost of a sandbox session, in millionths of a dollar (never shown).

    Returns:
        The cost, rounded up to a whole second.
    """
    seconds = max(1, -(-max(session_ms, 0) // 1000))
    return round(seconds * usd_per_second * 1_000_000)


class CodeService:
    """The deployment's code execution: whether it is on, and the interpreter."""

    def __init__(self, settings: Any, interpreter: Interpreter | None = None) -> None:
        """Configure from the deployment settings.

        Args:
            settings: ``EVOKAI_CODE_*`` settings.
            interpreter: The interpreter (tests pass a fake); else AgentCore in the region, or
                the Azure Container Apps session pool (``EVOKAI_CODE_SANDBOX=azure``).
        """
        self.settings = settings
        self.region = str(getattr(settings, "code_region", None) or settings.aws_region)
        self.timeout = float(settings.code_timeout_seconds)
        self.usd_per_second = float(settings.code_usd_per_second)
        self.problem: str | None = None
        self.interpreter: Interpreter | None = interpreter
        if interpreter is not None:
            return
        if not settings.code_enabled:
            self.problem = "EVOKAI_CODE_ENABLED is off"
        elif getattr(settings, "code_sandbox", "agentcore") == "azure":
            from evokai.sandbox.interpreter import ContainerAppsInterpreter

            endpoint = getattr(settings, "code_session_pool_endpoint", None)
            if not endpoint:
                self.problem = "EVOKAI_CODE_SESSION_POOL_ENDPOINT is not set"
            else:
                try:
                    self.interpreter = ContainerAppsInterpreter(endpoint)
                    self.region = self.interpreter.region
                except ValueError as e:
                    self.problem = str(e)
        elif not eu_region(self.region):
            self.problem = f"region {self.region} is outside the EU"
        else:
            from evokai.sandbox.interpreter import AgentCoreInterpreter

            self.interpreter = AgentCoreInterpreter(self.region, settings.code_interpreter_id)

    @property
    def processor(self) -> str:
        """The sandbox's entry in the provider catalog.

        Returns:
            ``agentcore-code-interpreter`` or ``azure-container-apps-sessions``.
        """
        default = (
            "azure-container-apps-sessions"
            if getattr(self.settings, "code_sandbox", "agentcore") == "azure"
            else "agentcore-code-interpreter"
        )
        return getattr(self.interpreter, "processor", default)

    @property
    def usage_model(self) -> str:
        """The model name a sandbox session's usage record carries.

        Returns:
            ``agentcore:code-interpreter`` or ``azure:container-apps-sessions``.
        """
        return getattr(self.interpreter, "usage_model", USAGE_MODEL)

    @property
    def available(self) -> bool:
        """Whether ``code_run`` can be offered at all.

        Returns:
            True with an interpreter.
        """
        return self.interpreter is not None

    async def forget(
        self, keyring: Any, application_id: str, subject: str, conversations: list[str]
    ) -> None:
        """End the kept sandbox sessions of deleted conversations.

        Best effort: the pool's cooldown ends them anyway.
        """
        end = getattr(self.interpreter, "end", None)
        if end is None or not getattr(self.interpreter, "keeps_sessions", False):
            return
        for c in conversations[:500]:
            for purpose in SESSION_PURPOSES:
                await end(sandbox_session_id(keyring, application_id, subject, c, purpose))

    def ender(self, keyring: Any) -> Any:
        """``end_sandboxes`` for the purges: ends the kept sessions of deleted conversations.

        Returns:
            ``async (rows of (application, subject, conversation)) -> None``, or None when the
            sandbox keeps no sessions.
        """
        if not getattr(self.interpreter, "keeps_sessions", False):
            return None

        async def end(rows: list[tuple[str, str, str]]) -> None:
            import asyncio

            gate = asyncio.Semaphore(8)

            async def one(app: str, subject: str, conversation: str) -> None:
                async with gate:
                    await self.forget(keyring, app, subject, [conversation])

            await asyncio.gather(*(one(*row) for row in dict.fromkeys(rows)))

        return end

    def status(self) -> dict[str, Any]:
        """What the console and the compliance pack say about it.

        Returns:
            enabled, sandbox, region, interpreter, network, timeoutSeconds, problem.
        """
        i = self.interpreter
        return {
            "enabled": i is not None,
            "sandbox": i.kind if i else None,
            "region": i.region if i else self.region,
            "interpreter": i.identifier if i else self.settings.code_interpreter_id,
            "network": "none",
            "timeoutSeconds": self.timeout,
            "problem": self.problem,
        }
