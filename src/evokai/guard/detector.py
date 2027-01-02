"""The local model of the ``strong`` level of ``pii.model``: personal data in free text.

`bardsai/eu-pii-anonimization-multilang-v3 <https://huggingface.co/bardsai/eu-pii-anonimization-multilang-v3>`_
(Apache-2.0) labels the words of a text in the 24 official languages of the European Union: names,
addresses, documents, health and other sensitive data. Evokai runs its quantised ONNX export on the
service's CPU with ONNX Runtime: no text leaves the deployment and nothing is billed.

It is optional: install the ``pii`` extra and point ``EVOKAI_PII_MODEL`` at a folder made by
``scripts/fetch-pii-model.py`` (a pinned revision, checked file by file).

A text is cut at sentences into pieces of about 1,200 characters that run one at a time on a
dedicated thread, never on the event loop. What was found in a piece is kept in memory (positions
and types only, under a keyed hash of the text), so a conversation is read once however many times
it is sent. A call stops starting pieces at its deadline (``EVOKAI_PII_TIMEOUT_MS``): the pieces
done count and are kept, so the next call goes on from there.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import importlib.util
import json
import logging
import os
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from evokai.guard.classifiers.base import Status
from evokai.guard.lanes import Lanes

log = logging.getLogger("evokai.security")

ID = "pii_model"
MOST_TOKENS = 1_024
"""Tokens read at once: a longer piece is read in two."""
PIECE_CHARS = 1_200
CACHE_PIECES = 8_192
"""Pieces remembered by the process (a few hundred bytes each, no text)."""

Hit = tuple[int, int, str]
"""(start, end, type) in a piece."""

LABELS: dict[str, str] = {
    "PERSON_NAME": "person_name",
    "POSTAL_ADDRESS": "address",
    "DATE_OF_BIRTH": "birth_date",
    "DOCUMENT_IDENTIFIER": "identity_document",
    "PERSON_IDENTIFIER": "identity_document",
    "VEHICLE_IDENTIFIER": "vehicle_plate",
    "BANK_ACCOUNT_IDENTIFIER": "bank_account",
    "PAYMENT_CARD": "card",
    "PAYMENT_CARD_SECURITY": "card_detail",
    "AUTH_SECRET": "credential",
    "DEVICE_IDENTIFIER": "device",
    "IP_ADDRESS": "device",
    "GEO_LOCATION": "location",
    "PERSON_ALIAS": "username",
    "CONTACT_HANDLE": "username",
    "IDENTIFYING_LINK": "username",
    "ACCOUNT_IDENTIFIER": "customer_code",
    "ORGANIZATION_IDENTIFIER": "customer_code",
    "EMAIL_ADDRESS": "email",
    "PHONE_NUMBER": "phone",
    "LOCATION": "place",
    "PERSON_ATTRIBUTE": "attribute",
    "ORGANIZATION_NAME": "organization",
    "BIOMETRIC_DATA": "sensitive",
    "CRIMINAL_OFFENCE_DATA": "sensitive",
    "ETHNIC_ORIGIN": "sensitive",
    "HEALTH_DATA": "sensitive",
    "POLITICAL_OPINION": "sensitive",
    "RELIGION_OR_BELIEF": "sensitive",
    "SEXUAL_ORIENTATION": "sensitive",
    "TRADE_UNION_MEMBERSHIP": "sensitive",
}
"""The model's labels as Evokai's types. Left out: amounts, dates, roles, web addresses,
references and other proper names, which say nothing about a person by themselves."""

LEAST = 0.7
"""How sure the model must be of a value. Below, it is as likely an ordinary word («the», «PR») or a
version number: on the texts of scripts/pii_benchmark this halves the false alarms and loses two
values of 276."""

_WORD = re.compile(r"[^\s,;|\"<>()\[\]{}*^]+")
_EDGES = ".:!?'’`«»_-"


class Backend(Protocol):
    """A loaded model: a piece of text in, what it found out."""

    def find(self, text: str) -> list[Hit]:
        """Find personal data in a piece of text.

        Returns:
            (start, end, type) in text order.
        """
        ...


def model_file(folder: Path) -> Path | None:
    """The ONNX file of a model folder (Evokai's layout or the repository's).

    Returns:
        The file, or None.
    """
    for name in ("model.onnx", "onnx/model_quantized.onnx", "onnx/model.onnx"):
        if (folder / name).is_file():
            return folder / name
    return None


class OnnxBackend:
    """The model's ONNX export with ONNX Runtime and ``tokenizers``."""

    def __init__(self, folder: Path, threads: int) -> None:
        """Load the tokenizer and the session.

        Args:
            folder: Holds the ONNX file, ``tokenizer.json`` and ``config.json``.
            threads: ONNX Runtime intra-op threads.
        """
        import numpy as np
        import onnxruntime as ort

        from evokai.guard.tokens import Tokens

        self._np = np
        ort.disable_telemetry_events()
        self.tokens = Tokens(folder / "tokenizer.json")
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, threads)
        opts.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            str(model_file(folder)), opts, providers=["CPUExecutionProvider"]
        )
        config = json.loads((folder / "config.json").read_text(encoding="utf-8"))
        id2label = config["id2label"]
        labels = [str(id2label[str(i)]).split("-", 1)[-1] for i in range(len(id2label))]
        self.kinds = sorted(set(labels))
        # B- and I- of a label are one class here: their probabilities are added.
        self.pool = np.array([[a == k for k in self.kinds] for a in labels], dtype=np.float32)

    def find(self, text: str) -> list[Hit]:
        """Label each word with its most probable class (the mean over its tokens).

        A value counts when the model is sure enough of one of its words at least (``LEAST``).

        Returns:
            (start, end, type) in text order, words of one class joined.
        """
        np = self._np
        found, offsets = self.tokens.encode(text)
        if len(found) > MOST_TOKENS and len(text) > 1:
            # Letters the vocabulary does not have are one token for each byte: the work grows with
            # the square of the tokens, so the text is read in two.
            half = len(text) // 2
            space = text.rfind(" ", half // 2, half)
            half = space + 1 if space > 0 else half
            after = [(a + half, b + half, kind) for a, b, kind in self.find(text[half:])]
            return [*self.find(text[:half]), *after]
        ids = np.array([found], dtype=np.int64)
        feed = {"input_ids": ids, "attention_mask": np.ones_like(ids)}
        logits = np.asarray(self.session.run(["logits"], feed)[0], dtype=np.float32)[0]
        probs = np.exp(logits - logits.max(-1, keepdims=True))
        probs = (probs / probs.sum(-1, keepdims=True)) @ self.pool
        out: list[tuple[int, int, str, float]] = []
        first = 0
        for m in _WORD.finditer(text):
            start, end = m.span()
            while first < len(offsets) and offsets[first][1] <= start:
                first += 1
            rows = []
            n = first
            while n < len(offsets) and offsets[n][0] < end:
                if offsets[n][1] > max(start, offsets[n][0]):
                    rows.append(n)
                n += 1
            if not rows:
                continue
            mean = probs[rows].mean(0)
            best = int(mean.argmax())
            label, sure = self.kinds[best], float(mean[best])
            if label == "O":
                continue
            if out and out[-1][2] == label and not text[out[-1][1] : start].strip(" ,"):
                out[-1] = (out[-1][0], end, label, max(out[-1][3], sure))
            else:
                out.append((start, end, label, sure))
        return [
            hit
            for a, b, label, sure in out
            if (hit := _hit(text, a, b, label)) is not None and sure >= LEAST
        ]


def _hit(text: str, start: int, end: int, label: str) -> Hit | None:
    kind = LABELS.get(label)
    if kind is None:
        return None
    while start < end and text[start] in _EDGES:
        start += 1
    while end > start and text[end - 1] in _EDGES:
        end -= 1
    return (start, end, kind) if start < end else None


def pieces(text: str, size: int = PIECE_CHARS) -> list[tuple[int, str]]:
    """Cut a text at line ends and sentences, near a size.

    Returns:
        (position, piece); together the pieces are the whole text.
    """
    out: list[tuple[int, str]] = []
    at = 0
    while len(text) - at > size + size // 3:
        window = text[at : at + size]
        least = size // 2
        cut = max(window.rfind("\n", least), *(window.rfind(e, least) for e in (". ", "? ", "! ")))
        if cut < 0:
            cut = window.rfind(" ", least)
        cut = at + (cut + 1 if cut >= 0 else size)
        out.append((at, text[at:cut]))
        at = cut
    if at < len(text):
        out.append((at, text[at:]))
    return out


@dataclass
class Reading:
    """What came out of reading some texts."""

    found: list[list[Hit] | None]
    """Per text, in order: what was found, or None when it was not read to its end."""
    error: str | None = None
    """Why some were not (``timeout``, or the reason the model is not usable)."""
    latency_ms: int = 0
    pieces: int = 0
    """Pieces that went through the model (the others were remembered)."""


class PiiDetector:
    """The local personal data model of a deployment."""

    def __init__(
        self,
        model: str | None,
        *,
        threads: int = 2,
        timeout: float = 10.0,
        loader: Callable[[], Backend] | None = None,
    ) -> None:
        """Configure the detector (the model loads at warm-up or on first use).

        Args:
            model: The model's folder (``EVOKAI_PII_MODEL``).
            threads: Inference threads (``EVOKAI_PII_THREADS``).
            timeout: Seconds the texts of one model call may take (``EVOKAI_PII_TIMEOUT_MS``).
            loader: Builds the backend (tests pass a fake model).
        """
        self.model = model
        self.threads = threads
        self.timeout = timeout
        self._loader = loader
        self._backend: Backend | None = None
        self._error: str | None = None
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pii-model")
        self._lanes = Lanes()
        self._key = os.urandom(32)
        self._cache: OrderedDict[bytes, tuple[Hit, ...]] = OrderedDict()

    @classmethod
    def from_settings(cls, settings: Any) -> PiiDetector:
        """From the deployment settings.

        Returns:
            The detector.
        """
        return cls(
            getattr(settings, "pii_model", None),
            threads=getattr(settings, "pii_threads", 2),
            timeout=getattr(settings, "pii_timeout_ms", 10_000) / 1000,
        )

    def use(self, loader: Callable[[], Backend]) -> None:
        """Replace the model (tests, embedders)."""
        self._loader, self._backend, self._error = loader, None, None
        self._cache.clear()

    def point_at(self, model: str | None) -> None:
        """Use another model's folder from now on, or none (its memory is freed)."""
        with self._lock:
            self.model, self._backend, self._error = model, None, None
        self._cache.clear()

    def _problem(self) -> str | None:
        if self._loader is not None:
            return None
        if not self.model:
            return "EVOKAI_PII_MODEL is not set"
        folder = Path(self.model).expanduser()
        if not folder.is_dir():
            return f"{self.model} is not a folder"
        if model_file(folder) is None:
            return f"{folder} holds no model.onnx (scripts/fetch-pii-model.py)"
        for name in ("tokenizer.json", "config.json"):
            if not (folder / name).is_file():
                return f"{folder} has no {name} (scripts/fetch-pii-model.py)"
        missing = [
            m for m in ("onnxruntime", "tokenizers", "numpy") if importlib.util.find_spec(m) is None
        ]
        if missing:
            return (
                f"the pii extra is not installed (missing {', '.join(missing)}): "
                "install evokai[pii]"
            )
        return None

    def status(self) -> Status:
        """Available when the model is loaded, or looks loadable and has not failed.

        Returns:
            The status, with the reason it cannot be used.
        """
        if self._backend is not None:
            return Status(ID, True)
        if self._error:
            return Status(ID, False, self._error)
        problem = self._problem()
        return Status(ID, problem is None, problem)

    def _load(self) -> Backend:
        with self._lock:
            if self._backend is not None:
                return self._backend
            if self._error:
                raise RuntimeError(self._error)
            if problem := self._problem():
                raise RuntimeError(problem)
            t0 = time.perf_counter()
            try:
                if self._loader is not None:
                    backend = self._loader()
                else:
                    backend = OnnxBackend(Path(str(self.model)).expanduser(), self.threads)
            except Exception as e:
                self._error = f"the model could not be loaded: {type(e).__name__}: {str(e)[:160]}"
                log.warning("pii_model_not_loaded", extra={"error": type(e).__name__})
                raise RuntimeError(self._error) from e
            self._backend = backend
            log.info("pii_model_loaded", extra={"ms": round((time.perf_counter() - t0) * 1000)})
            return backend

    def _digest(self, piece: str) -> bytes:
        return hmac.new(self._key, piece.encode("utf-8", "replace"), hashlib.sha256).digest()

    def _run(self, piece: str, deadline: float) -> list[Hit] | None:
        if time.monotonic() >= deadline:
            return None  # waited in the queue past its time: no work
        return self._load().find(piece)

    async def read(self, texts: Sequence[str]) -> Reading:
        """Find personal data in texts, within the detector's time.

        Never raises for a missing, failing or slow model: the texts it did not read come back
        as None, with the reason.

        Returns:
            What was found, by text.
        """
        out = Reading(found=[])
        t0 = time.perf_counter()
        deadline = time.monotonic() + self.timeout
        loop = asyncio.get_running_loop()
        for text in texts:
            hits: list[Hit] | None = []
            for at, piece in pieces(text):
                key = self._digest(piece)
                known = self._cache.get(key)
                if known is not None:
                    self._cache.move_to_end(key)
                elif out.error != "timeout":
                    known = await self._read_piece(loop, key, piece, deadline, out)
                if known is None:
                    hits = None
                elif hits is not None:
                    hits += [(at + a, at + b, kind) for a, b, kind in known]
            out.found.append(hits)
        out.latency_ms = round((time.perf_counter() - t0) * 1000)
        return out

    async def _read_piece(
        self,
        loop: asyncio.AbstractEventLoop,
        key: bytes,
        piece: str,
        deadline: float,
        out: Reading,
    ) -> tuple[Hit, ...] | None:
        """Read a piece when the person's turn comes (one at a time for each).

        Returns:
            What was found, or None when it was not read.
        """
        try:
            async with self._lanes.turn(deadline - time.monotonic()):
                return await self._read_now(loop, key, piece, deadline, out)
        except TimeoutError:
            out.error = "timeout"
            return None

    async def _read_now(
        self,
        loop: asyncio.AbstractEventLoop,
        key: bytes,
        piece: str,
        deadline: float,
        out: Reading,
    ) -> tuple[Hit, ...] | None:
        left = deadline - time.monotonic()
        if left <= 0:
            out.error = "timeout"
            return None
        try:
            # The deadline is checked before each piece; this bounds one already running.
            found = await asyncio.wait_for(
                loop.run_in_executor(self._pool, self._run, piece, deadline), left + 1.0
            )
        except TimeoutError:
            out.error = "timeout"
            return None
        except Exception as e:
            out.error = str(e)[:200] if isinstance(e, RuntimeError) else type(e).__name__
            return None
        if found is None:
            out.error = "timeout"
            return None
        out.pieces += 1
        hits = tuple(found)
        self._cache[key] = hits
        while len(self._cache) > CACHE_PIECES:
            self._cache.popitem(last=False)
        return hits

    async def warm_up(self) -> None:
        """Load the model and run it once, when one is configured (at the service's start).

        A failed load raises ``RuntimeError``; the status then says why.
        """
        if self._loader is None and not self.model:
            return
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(self._pool, self._run, "warm up", float("inf"))

    def close(self) -> None:
        """Stop the inference thread."""
        self._pool.shutdown(wait=False, cancel_futures=True)
