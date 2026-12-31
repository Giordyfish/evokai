"""Read the text of a picture on the service's own processor, and say where each character is.

Two small neural networks of the PaddleOCR project (PP-OCR, Apache-2.0) run with ONNX Runtime: one
finds the lines, one reads them. The picture never leaves the deployment. It is optional: the
``ocr`` extra (ONNX Runtime, NumPy, Pillow) and a folder made by ``scripts/fetch-ocr-model.py`` (a
pinned revision, checked file by file).

Everything between the two networks is here, with NumPy and Pillow alone: the lines come out of a
map of probabilities as connected runs of points, each with its own slope, so that a photo taken at
an angle or sideways is read too. What this does not do is said in ``docs/security.md``: any text
recognition misses some text.
"""

from __future__ import annotations

import math
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

FILES = ("lines.onnx", "text.onnx", "text.yml")
DEPENDENCIES = ("onnxruntime", "numpy", "PIL")
TILE = 1_920
"""The longest side of what the first network sees at once."""
SHORT_SIDE = 1_440
"""A picture is made smaller until its short side is this, or its long one a ``TILE``: a long
screenshot is seen in several tiles, not squeezed into one."""
OVERLAP = 192
MAX_TILES = 12
SMALL = 1_100
"""A picture smaller than this is enlarged, up to twice: small letters are found better."""
STEP = 32
THRESHOLD = 0.2
LINE_SCORE = 0.45
GROW = 1.4
"""How much a line's core grows to hold its whole letters (as PP-OCR's ``unclip_ratio``)."""
MAX_LINES = 1_000
HEIGHT = 48
"""The height of a line as the reading network wants it."""
MAX_WIDTH = 3_200
BATCH = 8
UNSURE = 0.8
"""Below this a line is also tried upside down, and the better reading stays."""
LEAST = 0.4
"""Below this what was read is noise."""
MEAN, STD = (0.485, 0.456, 0.406), (0.229, 0.224, 0.225)

Point = tuple[float, float]


class NotRead(RuntimeError):
    """The picture was not read; the message is the reason, in one word."""


@dataclass(frozen=True)
class Line:
    """A line of text in a picture."""

    text: str
    score: float
    corner: Point
    """Where it begins, at the top."""
    along: Point
    """Its direction, one point long."""
    down: Point
    """From the top of its letters to their foot, one point long."""
    length: float
    height: float
    at: tuple[float, ...]
    """For each character, where its middle is along the line."""

    def area(self, start: int, end: int, more: float = 0.0) -> list[Point]:
        """The four corners around some of its characters.

        Args:
            start: The first character.
            end: After the last.
            more: How much wider and taller, as a share of the line's height.

        Returns:
            The corners, in order.
        """
        last = len(self.at) - 1
        a = 0.0 if start <= 0 else (self.at[start - 1] + self.at[start]) / 2
        b = self.length if end > last else (self.at[end - 1] + self.at[end]) / 2
        extra = self.height * more
        a, b, top, foot = a - extra, b + extra, -extra, self.height + extra
        return [self._point(x, y) for x, y in ((a, top), (b, top), (b, foot), (a, foot))]

    def _point(self, x: float, y: float) -> Point:
        return (
            self.corner[0] + self.along[0] * x + self.down[0] * y,
            self.corner[1] + self.along[1] * x + self.down[1] * y,
        )

    @property
    def middle(self) -> Point:
        """The point in its middle."""
        return self._point(self.length / 2, self.height / 2)


@dataclass(frozen=True)
class _Box:
    """Where a line is, before it is read: its middle, its slope, half its sides."""

    x: float
    y: float
    angle: float
    half: float
    half_height: float


class Reader:
    """The two networks, loaded once."""

    def __init__(self, folder: Path, threads: int = 2) -> None:
        """Load the networks.

        Args:
            folder: Holds ``FILES``.
            threads: Threads of one run.
        """
        import onnxruntime as ort
        import yaml

        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        options.enable_cpu_mem_arena = False  # a large picture must not keep its memory
        options.log_severity_level = 3
        ort.disable_telemetry_events()
        cpu = ["CPUExecutionProvider"]
        self._lines = ort.InferenceSession(str(folder / FILES[0]), options, providers=cpu)
        self._text = ort.InferenceSession(str(folder / FILES[1]), options, providers=cpu)
        # Every entry as the text it is: ``~`` and ``=`` mean something else to YAML.
        said = yaml.load((folder / FILES[2]).read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
        letters = said["PostProcess"]["character_dict"]
        self._letters = ["", *letters, " "]

    def read(self, picture: Any, until: float) -> list[Line]:
        """The lines of a picture.

        Args:
            picture: A Pillow image in ``RGB``.
            until: When to give up (``time.monotonic``).

        Returns:
            The lines with some text, from the top to the foot.
        """
        lines = self._read(picture, self._find(picture, until), until)
        return in_order([x for x in lines if x.text.strip() and x.score >= LEAST])

    # Where the lines are

    def _find(self, picture: Any, until: float) -> list[_Box]:
        import numpy as np
        from PIL import Image

        w, h = picture.size
        long, short = max(w, h), min(w, h)
        scale = min(max(TILE / long, SHORT_SIDE / short), max(1.0, min(2.0, SMALL / long)))
        wide, tall = (max(STEP, round(side * scale / STEP) * STEP) for side in (w, h))
        across, along = tiles(wide), tiles(tall)
        if len(across) * len(along) > MAX_TILES:
            raise NotRead("too_large")
        small = picture.resize((wide, tall), Image.Resampling.BILINEAR)
        found = np.zeros((tall, wide), np.float32)
        for top, foot in along:
            for left, right in across:
                _check(until)
                piece = np.asarray(small.crop((left, top, right, foot)), dtype=np.float32)
                x = (piece[:, :, ::-1] / 255.0 - np.array(MEAN, np.float32)) / np.array(
                    STD, np.float32
                )
                feed = {self._lines.get_inputs()[0].name: x.transpose(2, 0, 1)[None]}
                said = np.asarray(self._lines.run(None, feed)[0])[0, 0]
                seen = found[top:foot, left:right]
                np.maximum(seen, said, out=seen)
        _check(until)
        return boxes(found, w / wide, h / tall)

    # What they say

    def _read(self, picture: Any, found: Sequence[_Box], until: float) -> list[Line]:
        first = self._try(picture, [(b, 0.0) for b in found], until)
        self._turn(picture, found, first, [x.score < UNSURE for x in first], 0.05, until)
        # A short word may read as another one upside down: it follows the rest of the page.
        x, y = (sum(line.along[i] * line.length * line.score for line in first) for i in (0, 1))
        against = [line.along[0] * x + line.along[1] * y < 0 for line in first]
        self._turn(picture, found, first, against, -0.4, until)
        return first

    def _turn(
        self,
        picture: Any,
        found: Sequence[_Box],
        read: list[Line],
        which: list[bool],
        better: float,
        until: float,
    ) -> None:
        """Read some lines the other way round, and keep the readings surer by ``better``."""
        again = [i for i, x in enumerate(which) if x]
        ways = [(found[i], 0.0 if _turned(found[i], read[i]) else math.pi) for i in again]
        for i, other in zip(again, self._try(picture, ways, until), strict=True):
            if other.text.strip() and other.score > read[i].score + better:
                read[i] = other

    def _try(self, picture: Any, wanted: list[tuple[_Box, float]], until: float) -> list[Line]:
        import numpy as np

        out: list[Line | None] = [None] * len(wanted)
        strips = {}
        order = sorted(
            range(len(wanted)), key=lambda i: wanted[i][0].half / wanted[i][0].half_height
        )
        for start in range(0, len(order), BATCH):
            _check(until)
            batch = order[start : start + BATCH]
            strips = {i: _strip(picture, *wanted[i]) for i in batch}
            wide = max(s.shape[1] for s, _ in strips.values())
            x = np.zeros((len(batch), 3, HEIGHT, wide), np.float32)
            for row, i in enumerate(batch):
                pixels = strips[i][0]
                strip = pixels[:, :, ::-1].astype(np.float32) / 127.5 - 1.0
                x[row, :, :, : pixels.shape[1]] = strip.transpose(2, 0, 1)
            said = np.asarray(self._text.run(None, {self._text.get_inputs()[0].name: x})[0])
            for row, i in enumerate(batch):
                out[i] = self._line(said[row], wide, strips[i])
        return [x for x in out if x is not None]

    def _line(self, said: Any, wide: int, strip: tuple[Any, Line]) -> Line:
        pixels, line = strip
        best, sure = said.argmax(axis=1), said.max(axis=1)
        letters, at, scores = [], [], []
        before = 0
        for step, n in enumerate(best.tolist()):
            if n and n != before and n < len(self._letters):
                place = (step + 0.5) / len(best) * wide / pixels.shape[1]
                letters.append(self._letters[n])
                at.append(min(place, 1.0) * line.length)
                scores.append(float(sure[step]))
            before = n
        # A few entries of the list are more than one character long.
        text = "".join(letters)
        places = [p for c, p in zip(letters, at, strict=True) for _ in c]
        score = sum(scores) / len(scores) if scores else 0.0
        return Line(
            text, score, line.corner, line.along, line.down, line.length, line.height, tuple(places)
        )


def _turned(box: _Box, line: Line) -> bool:
    """Whether a line was read against the direction its box was found in.

    Returns:
        True when it was.
    """
    return math.cos(box.angle) * line.along[0] + math.sin(box.angle) * line.along[1] < 0


def _check(until: float) -> None:
    if time.monotonic() > until:
        raise NotRead("timeout")


def tiles(side: int) -> list[tuple[int, int]]:
    """Cut a side longer than a ``TILE`` into parts that overlap.

    Args:
        side: Its length, a multiple of ``STEP``.

    Returns:
        (start, end) of each part.
    """
    if side <= TILE:
        return [(0, side)]
    count = math.ceil((side - OVERLAP) / (TILE - OVERLAP))
    starts = [round(i * (side - TILE) / (count - 1) / STEP) * STEP for i in range(count)]
    return [(x, x + TILE) for x in starts]


def _strip(picture: Any, box: _Box, turn: float) -> tuple[Any, Line]:
    """A line cut out of the picture and laid flat.

    Returns:
        Its pixels (``HEIGHT`` tall), and the line with no text yet.
    """
    import numpy as np
    from PIL import Image

    angle = box.angle + turn
    along = (math.cos(angle), math.sin(angle))
    down = (-along[1], along[0])
    length, height = box.half * 2, box.half_height * 2
    corner = (
        box.x - along[0] * box.half - down[0] * box.half_height,
        box.y - along[1] * box.half - down[1] * box.half_height,
    )
    line = Line("", 0.0, corner, along, down, length, height, ())
    a, b, c, d = line.area(0, 0)[0], *line.area(0, 1)[1:]
    left, top = (math.floor(min(p[i] for p in (a, b, c, d))) - 2 for i in (0, 1))
    right, foot = (math.ceil(max(p[i] for p in (a, b, c, d))) + 2 for i in (0, 1))
    piece = picture.crop((left, top, right, foot))
    small = max(1, int(height / HEIGHT / 1.5))
    if small > 1:  # large letters: made smaller first, or points would be skipped
        piece = piece.reduce(small)
    quad = [((x - left) / small, (y - top) / small) for x, y in (a, d, c, b)]
    wide = max(8, min(MAX_WIDTH, round(length / height * HEIGHT)))
    flat = piece.transform(
        (wide, HEIGHT),
        Image.Transform.QUAD,
        [v for p in quad for v in p],
        Image.Resampling.BICUBIC,
    )
    return np.asarray(flat), line


# From the map of probabilities to the lines


def boxes(found: Any, x_scale: float, y_scale: float) -> list[_Box]:
    """The lines in the first network's answer.

    Args:
        found: How likely each point is to be in the core of a line (rows, columns).
        x_scale: Points of the picture for a column.
        y_scale: Points of the picture for a row.

    Returns:
        Where they are in the picture, the longest first.

    Raises:
        NotRead: More than ``MAX_LINES``: some would not be read.
    """
    import numpy as np

    label, row, first, last = runs(found > THRESHOLD)
    if not len(label):
        return []
    count = int(label.max()) + 1
    long = last - first
    total = np.cumsum(np.pad(found.astype(np.float64), ((0, 0), (1, 0))), axis=1)
    inside = total[row, last] - total[row, first]
    # The points of the picture, so that a slope is the picture's own.
    a, b, y = first * x_scale, last * x_scale, (row + 0.5) * y_scale
    middle = (a + b) / 2
    n = np.bincount(label, long, count)
    mx, my = (np.bincount(label, v * long, count) / n for v in (middle, y))
    dx, dy = middle - mx[label], y - my[label]
    xx = np.bincount(label, (dx**2 + (b - a) ** 2 / 12) * long, count) / n
    yy = np.bincount(label, (dy**2 + y_scale**2 / 12) * long, count) / n
    xy = np.bincount(label, dx * dy * long, count) / n
    score = np.bincount(label, inside, count) / n
    slope = 0.5 * np.arctan2(2 * xy, xx - yy)
    spread = np.sqrt((xx - yy) ** 2 + 4 * xy**2)
    stretched = (xx + yy + spread) / np.maximum(xx + yy - spread, 1e-6) > 25  # 5 times as long
    common = _common(slope[stretched], n[stretched])
    out = []
    keep = np.flatnonzero((score >= LINE_SCORE) & (n >= 6))
    if len(keep) > MAX_LINES:
        raise NotRead("too_large")
    keep = keep[np.argsort(-n[keep])]
    order = np.argsort(label, kind="stable")
    starts = np.searchsorted(label[order], np.arange(count + 1))
    for i in keep.tolist():
        mine = order[starts[i] : starts[i + 1]]
        angle = float(slope[i]) if stretched[i] else common
        if abs(angle) < 0.004:
            angle = 0.0
        x = np.concatenate([a[mine], b[mine], a[mine], b[mine]])
        up, foot = y[mine] - y_scale / 2, y[mine] + y_scale / 2
        yy_ = np.concatenate([up, up, foot, foot])
        box = _around(x, yy_, angle)
        if not stretched[i] and box.half_height > box.half * 2.2:  # a short line, written upwards
            box = _around(x, yy_, angle + math.pi / 2)
        w, h = box.half * 2, box.half_height * 2
        more = w * h * GROW / (2 * (w + h))
        out.append(_Box(box.x, box.y, box.angle, box.half + more, box.half_height + more))
    return out


def _around(x: Any, y: Any, angle: float) -> _Box:
    c, s = math.cos(angle), math.sin(angle)
    along, down = x * c + y * s, y * c - x * s
    a, b, top, foot = (float(v) for v in (along.min(), along.max(), down.min(), down.max()))
    u, v = (a + b) / 2, (top + foot) / 2
    return _Box(u * c - v * s, u * s + v * c, angle, (b - a) / 2, max((foot - top) / 2, 0.5))


def _common(angles: Any, weights: Any) -> float:
    """The slope of most of the text, for the words too short to have one of their own.

    Returns:
        The angle nearest to flat that says the same.
    """
    if not len(angles):
        return 0.0
    # Four times the angle: a sideways line says the same slope as a flat one.
    x = float((weights * _cos(angles * 4)).sum())
    y = float((weights * _sin(angles * 4)).sum())
    return math.atan2(y, x) / 4


def _cos(v: Any) -> Any:
    import numpy as np

    return np.cos(v)


def _sin(v: Any) -> Any:
    import numpy as np

    return np.sin(v)


def runs(mask: Any) -> tuple[Any, Any, Any, Any]:
    """The connected parts of a mask (sides and corners), as runs of points in a row.

    Args:
        mask: Rows and columns, true where there is something.

    Returns:
        For each run: its part (0, 1, ...), its row, its first column and the one after its last.
    """
    import numpy as np

    edges = np.diff(np.pad(mask.astype(np.int8), ((0, 0), (1, 1))), axis=1)
    row, first = np.nonzero(edges == 1)
    last = np.nonzero(edges == -1)[1]
    parent = list(range(len(row)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    rows, a, b = row.tolist(), first.tolist(), last.tolist()
    j = 0
    for i, r in enumerate(rows):
        while j < i and (rows[j] < r - 1 or (rows[j] == r - 1 and b[j] < a[i])):
            j += 1
        k = j
        while k < i and rows[k] == r - 1 and a[k] <= b[i]:
            x, y = root(i), root(k)
            if x != y:
                parent[max(x, y)] = min(x, y)
            k += 1
    roots = np.array([root(i) for i in range(len(rows))], dtype=np.int64)
    label = np.unique(roots, return_inverse=True)[1] if len(roots) else roots
    return label, row, first, last


def in_order(lines: list[Line]) -> list[Line]:
    """Lines as a person reads them: the rows from the top, each from the left.

    Returns:
        Them, in order.
    """
    return [line for row in rows_of(lines) for line in row]


def rows_of(lines: list[Line]) -> list[list[Line]]:
    """The rows of a page: what is written at the same height, from the left.

    Returns:
        The rows, from the top.
    """
    if not lines:
        return []
    x = sum(line.along[0] * line.length for line in lines)
    y = sum(line.along[1] * line.length for line in lines)
    size = math.hypot(x, y) or 1.0
    c, s = (x / size, y / size) if size > 1.0 else (1.0, 0.0)
    placed = sorted(
        ((-line.middle[0] * s + line.middle[1] * c, line) for line in lines), key=lambda p: p[0]
    )
    out: list[list[Line]] = []
    at = 0.0
    for down, line in placed:
        if out and down - at < min(line.height, out[-1][-1].height) * 0.4:
            out[-1].append(line)
        else:
            out.append([line])
            at = down
    for row in out:
        row.sort(key=lambda line: line.middle[0] * c + line.middle[1] * s)
    return out
