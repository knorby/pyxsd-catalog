"""Arc-length measurements for SVG paths, independent of rendering."""

from __future__ import annotations

import math
from bisect import bisect_left
from collections.abc import Callable
from dataclasses import dataclass
from typing import NamedTuple

from pyxsd_catalog.svg.arcs import center_arc
from pyxsd_catalog.svg.curves import derivative, point, split
from pyxsd_catalog.svg.paths import Arc, Cubic, Line, Path, Quadratic, Segment, Subpath
from pyxsd_catalog.svg.primitives import Point, _finite


def _speed(segment: Segment, t: float) -> float:
    direction = derivative(segment, t)
    return math.hypot(direction.x, direction.y)


def _simpson(a: float, b: float, fa: float, fm: float, fb: float) -> float:
    return (b - a) * (fa / 6 + fm * (2 / 3) + fb / 6)


def _length(segment: Segment, t: float, abs_tol: float, rel_tol: float) -> float:
    if isinstance(segment, Line):
        return math.hypot(segment.end.x - segment.start.x, segment.end.y - segment.start.y) * t
    if isinstance(segment, Arc) and abs(segment.rx) == abs(segment.ry):
        arc = center_arc(segment)
        return (abs(arc.delta) * t) * math.hypot(arc.u.x, arc.u.y)
    fa, fm, fb = _speed(segment, 0), _speed(segment, t / 2), _speed(segment, t)
    initial = _simpson(0, t, fa, fm, fb)
    stack = [(0.0, t, fa, fm, fb, initial, max(abs_tol, rel_tol * initial), 0)]
    accepted = []
    while stack:
        a, b, fa, fm, fb, estimate, budget, depth = stack.pop()
        m = (a + b) / 2
        fl, fr = _speed(segment, (a + m) / 2), _speed(segment, (m + b) / 2)
        left, right = _simpson(a, m, fa, fl, fm), _simpson(m, b, fm, fr, fb)
        error = left + right - estimate
        if abs(error) <= 15 * budget:
            accepted.append(left + right + error / 15)
        else:
            if depth == 24 or len(accepted) + len(stack) >= 65536:
                raise ValueError("arc-length quadrature exceeds the subdivision limit")
            stack.extend(
                (
                    (m, b, fm, fr, fb, right, budget / 2, depth + 1),
                    (a, m, fa, fl, fm, left, budget / 2, depth + 1),
                )
            )
    return math.fsum(accepted)


class _Edge(NamedTuple):
    contour: int
    index: int
    segment: Segment
    length: float


@dataclass(frozen=True, slots=True)
class Measurement:
    """A reusable path-length index, with pen lifts excluded from distance."""

    length: float
    _path: Path
    _edges: tuple[_Edge, ...]
    _ends: tuple[float, ...]
    _abs_tol: float
    _rel_tol: float

    def _locate(
        self,
        distance: float,
        *,
        invert: Callable[[Segment, float, float, float], float] | None = None,
    ) -> tuple[_Edge, float]:
        _finite(distance)
        if not self._edges:
            raise ValueError("path has no drawable segment")
        target = min(self.length, max(0.0, distance))
        index = bisect_left(self._ends, target)
        edge = self._edges[index]
        previous = self._ends[index - 1] if index else 0.0
        local = target - previous
        if local <= 0:
            return edge, 0.0
        if target == self._ends[index]:
            return edge, 1.0
        if isinstance(edge.segment, Line):
            return edge, local / edge.length
        if isinstance(edge.segment, Arc) and abs(edge.segment.rx) == abs(edge.segment.ry):
            return edge, local / edge.length
        if invert is not None:
            return edge, invert(edge.segment, local, self._abs_tol, self._rel_tol)
        low, high = 0.0, 1.0
        tolerance = max(self._abs_tol, self._rel_tol * local)
        for _ in range(64):
            mid = (low + high) / 2
            actual = _length(edge.segment, mid, self._abs_tol / 4, self._rel_tol / 4)
            if abs(actual - local) <= tolerance:
                return edge, mid
            if actual < local:
                low = mid
            else:
                high = mid
        raise ValueError("arc-length inversion exceeds the iteration limit")

    def point_at_length(self, distance: float) -> Point:
        edge, t = self._locate(distance)
        return point(edge.segment, t)

    def split_at_length(self, distance: float) -> tuple[Path, Path]:
        _finite(distance)
        if distance <= 0:
            return Path(), self._path
        if distance >= self.length:
            return self._path, Path()
        edge, t = self._locate(distance)
        contour = self._path.subpaths[edge.contour]
        segments = contour.edges()
        left, right = segments[: edge.index], segments[edge.index + 1 :]
        if t == 1:
            left = (*left, edge.segment)
            middle = edge.segment.end
        else:
            a, b = split(edge.segment, t)
            left, right, middle = (*left, a), (b, *right), a.end
        before = self._path.subpaths[: edge.contour]
        after = self._path.subpaths[edge.contour + 1 :]
        if t == 1 and all(isinstance(piece, Line) and piece.start == piece.end for piece in right):
            return Path((*before, contour)), Path(after)
        return Path((*before, Subpath(contour.start, left))), Path((Subpath(middle, right), *after))

    def crop(self, start: float, end: float) -> Path:
        _finite(start, end)
        if start > end:
            raise ValueError("crop range must be in traversal order")
        begin = min(self.length, max(0.0, start))
        finish = min(self.length, max(0.0, end))
        if begin == finish:
            return Path()
        prefix, _ = self.split_at_length(finish)
        if begin == 0:
            return prefix
        return measure(prefix, abs_tol=self._abs_tol, rel_tol=self._rel_tol).split_at_length(begin)[
            1
        ]


def measure(path: Path, *, abs_tol: float = 1e-9, rel_tol: float = 1e-9) -> Measurement:
    _finite(abs_tol, rel_tol)
    if min(abs_tol, rel_tol) <= 0:
        raise ValueError("length tolerances must be positive")
    segments = [
        (i, j, segment)
        for i, contour in enumerate(path.subpaths)
        for j, segment in enumerate(contour.edges())
    ]
    budget = abs_tol / max(1, len(segments))
    edges, ends = [], []
    total = residual = 0.0
    for contour, index, segment in segments:
        length = _length(segment, 1, budget, rel_tol)
        _finite(length)
        edges.append(_Edge(contour, index, segment, length))
        # Neumaier compensation preserves small increments following long edges.
        combined = total + length
        if total >= length:
            residual += (total - combined) + length
        else:
            residual += (length - combined) + total
        total = combined
        ends.append(total + residual)
    _finite(total)
    return Measurement(total + residual, path, tuple(edges), tuple(ends), budget, rel_tol)


def _reverse(segment: Segment) -> Segment:
    if isinstance(segment, Line):
        return Line(segment.end, segment.start)
    if isinstance(segment, Quadratic):
        return Quadratic(segment.end, segment.control, segment.start)
    if isinstance(segment, Cubic):
        return Cubic(segment.end, segment.control2, segment.control1, segment.start)
    return Arc(
        segment.end,
        segment.rx,
        segment.ry,
        segment.rotation,
        segment.large,
        not segment.sweep,
        segment.start,
    )


def reverse(path: Path) -> Path:
    """Reverse each contour in place in the sequence, retaining explicit closure."""
    contours = []
    for contour in path.subpaths:
        segments = tuple(_reverse(edge) for edge in reversed(contour.segments))
        contours.append(
            Subpath(segments[0].start if segments else contour.start, segments, contour.closed)
        )
    return Path(tuple(contours))
