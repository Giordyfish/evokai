"""Whether a PDF has pages that are only pictures: a scan, whole or behind a typed cover."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import io
import logging
from collections import OrderedDict
from typing import Any

log = logging.getLogger("evokai.guard")

LITTLE = 30
"""Characters under which a page with a picture is read as a scan (a page number, a stamp)."""
_DEEP = 3


def _pictures(node: Any, depth: int = _DEEP) -> bool:
    """Whether a page, or a form drawn in it, draws a picture.

    Returns:
        True when it does.
    """
    resources = node.get("/Resources")
    drawn = resources.get_object().get("/XObject") if resources is not None else None
    for ref in (drawn.get_object() if drawn is not None else {}).values():
        x = ref.get_object()
        kind = x.get("/Subtype")
        if kind == "/Image" or (kind == "/Form" and depth and _pictures(x, depth - 1)):
            return True
    return False


_known: OrderedDict[bytes, bool] = OrderedDict()
"""What was found for the last files, each by its digest: never the files themselves."""
MAX_KNOWN = 1_000


def _unread(data: bytes) -> bool:
    key = hashlib.sha256(data).digest()
    if (known := _known.get(key)) is not None:
        return known
    found = _known[key] = _look(data)
    while len(_known) > MAX_KNOWN:
        with contextlib.suppress(KeyError):  # another thread took it away
            _known.popitem(last=False)
    return found


def _look(data: bytes) -> bool:
    from pypdf import PdfReader

    from evokai.knowledge.extract import NoTextLayer, Unreadable, extract

    try:
        read = extract("file.pdf", "application/pdf", data)
    except NoTextLayer:
        return True
    except Unreadable:
        return True  # what this program cannot read, the model may
    chars: dict[int, int] = {}
    for b in read.blocks:
        chars[b.page or 0] = chars.get(b.page or 0, 0) + len("".join(b.text.split()))
    try:
        pages = PdfReader(io.BytesIO(data)).pages
        return any(chars.get(n, 0) < LITTLE and _pictures(page) for n, page in enumerate(pages, 1))
    except Exception as e:
        log.warning("pdf_pictures_not_read", extra={"error": type(e).__name__})
        return True


async def has_unread_pages(data: bytes) -> bool:
    """Whether a PDF holds pages whose text nobody could read.

    Returns:
        True for a scan, or for a file with a scanned page in it.
    """
    return await asyncio.to_thread(_unread, data)
