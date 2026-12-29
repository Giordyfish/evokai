"""The published releases: read, checked and turned into plain text.

The list comes from GitHub (or a mirror, ``EVOKAI_UPDATE_RELEASES_URL``) and is remote text: only
the version, the date and the notes are read, bounded in number and length. The address of a
release is built here from its version, never taken from the answer.

The request says nothing about the install: no version, no id, a fixed ``User-Agent``.
"""

from __future__ import annotations

import json
import re
import time
import unicodedata
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
from packaging.version import InvalidVersion, Version

REPOSITORY = "Giordyfish/evokai"
PAGE = f"https://github.com/{REPOSITORY}/releases/tag/v"
GUIDE = f"https://github.com/{REPOSITORY}/blob/main/docs/deployment.md#new-versions"
USER_AGENT = "evokai-update-check"
ANSWER_WITHIN = 15.0
"""Seconds the whole answer may take."""
MAX_BYTES = 3_000_000
MAX_RELEASES = 30
MAX_NOTES = 6_000

_TAG = re.compile(r"v?(\d{1,6}\.\d{1,6}\.\d{1,6})\Z", re.ASCII)
_LINK = re.compile(r"\[([^\]\n]{1,300})\]\([^)\n]{0,500}\)")


@dataclass(frozen=True)
class Release:
    """A published release."""

    version: str
    """``X.Y.Z``."""
    published_at: str | None
    notes: str
    """What is new, as plain text."""

    @property
    def url(self) -> str:
        """Its page, built from the version.

        Returns:
            The address on github.com.
        """
        return PAGE + self.version

    def stored(self) -> dict[str, Any]:
        """The release as the deployment settings keep it.

        Returns:
            Its fields.
        """
        return asdict(self)


def number(text: object) -> str | None:
    """A release number, from a tag or a request.

    Returns:
        ``X.Y.Z``, or None for anything else (a pre-release among them).
    """
    m = _TAG.match(text) if isinstance(text, str) else None
    return str(Version(m.group(1))) if m else None


def running(text: str) -> Version | None:
    """The version of this process, to compare with the releases.

    Returns:
        The version, or None when it is not known (a source tree that was never installed).
    """
    try:
        version = Version(text)
    except InvalidVersion:
        return None
    return version if any(version.release) else None


def newer(releases: list[Release], current: str) -> list[Release]:
    """The releases after a version, newest first.

    Args:
        releases: Published releases, in any order.
        current: The version running now.

    Returns:
        Those with a higher version (none when the running version is not known).
    """
    mine = running(current)
    if mine is None:
        return []
    after = [r for r in releases if Version(r.version) > mine]
    return sorted(after, key=lambda r: Version(r.version), reverse=True)


def plain(notes: object) -> str:
    """Release notes as plain text: no markup, no control characters, bounded.

    Returns:
        The text, with the lines of a paragraph or of a list item joined.
    """
    if not isinstance(notes, str):
        return ""
    text = notes[: MAX_NOTES * 4].replace("\r\n", "\n").replace("\t", " ")
    text = "".join(c for c in text if c == "\n" or unicodedata.category(c) not in {"Cc", "Cf"})
    text = _LINK.sub(r"\1", text).replace("**", "").replace("`", "")
    out: list[str] = []
    joins = False
    for raw in text.split("\n"):
        line = raw.strip()
        if line.startswith("#"):
            out += ["", line.lstrip("#").strip()]
            joins = False
        elif not line or not joins or line.startswith(("- ", "* ")):
            out.append(line)
            joins = bool(line)
        else:
            out[-1] += f" {line}"
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()
    return text if len(text) <= MAX_NOTES else text[:MAX_NOTES].rsplit(" ", 1)[0] + " ..."


def _date(value: object) -> str | None:
    try:
        at = datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None
    return at.astimezone(UTC).isoformat() if at and at.tzinfo else None


def parse(payload: object) -> list[Release]:
    """The releases in an answer of the release list: published, final, one per version.

    Drafts, pre-releases and tags that are not ``vX.Y.Z`` are left out, whatever they claim.

    Returns:
        The releases, newest version first.
    """
    found: dict[str, Release] = {}
    for item in payload if isinstance(payload, list) else []:
        if not isinstance(item, dict) or item.get("draft") or item.get("prerelease"):
            continue
        version = number(item.get("tag_name"))
        if version and version not in found:
            found[version] = Release(
                version, _date(item.get("published_at")), plain(item.get("body"))
            )
    return sorted(found.values(), key=lambda r: Version(r.version), reverse=True)[:MAX_RELEASES]


def restore(items: object) -> list[Release]:
    """The releases kept in the deployment settings.

    Returns:
        The releases (what does not read as one is left out).
    """
    out = []
    for item in items if isinstance(items, list) else []:
        version = number(item.get("version")) if isinstance(item, dict) else None
        if version:
            notes = item.get("notes")
            out.append(
                Release(
                    version,
                    _date(item.get("published_at")),
                    notes if isinstance(notes, str) else "",
                )
            )
    return out


def fetch(url: str, client: httpx.Client | None = None) -> list[Release] | None:
    """Read the published releases (blocking: the service calls it in a thread).

    Args:
        url: The release list.
        client: The HTTP client (tests).

    Returns:
        The releases, or None when the list cannot be read: no network, a refusal, an answer that
        is not one.
    """
    end = time.monotonic() + ANSWER_WITHIN
    http = client or httpx.Client(timeout=10.0, follow_redirects=True, max_redirects=3)
    http.headers["User-Agent"] = USER_AGENT
    try:
        with http.stream(
            "GET",
            url,
            params={"per_page": str(MAX_RELEASES)},
            headers={"Accept": "application/vnd.github+json"},
        ) as r:
            if r.status_code != 200:
                return None
            body = bytearray()
            for chunk in r.iter_bytes():
                body += chunk
                if len(body) > MAX_BYTES or time.monotonic() > end:
                    return None
        payload = json.loads(bytes(body))
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, RecursionError):
        return None
    finally:
        if client is None:
            http.close()
    return parse(payload) if isinstance(payload, list) else None
