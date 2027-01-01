"""Signed moments, fill rules, and finite-line intersections."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from itertools import pairwise
from typing import Literal

from pyxsd_catalog.svg.arcs import center_arc
from pyxsd_catalog.svg.curves import (
    _angle_parameter,
    _controls,
    _quadratic_roots,
    derivative,
    point,
)
from pyxsd_catalog.svg.paths import Arc, Line, Path, Segment, Subpath
from pyxsd_catalog.svg.primitives import Point, _finite

FillRule = Literal["nonzero", "evenodd"]
_EPS = 16 * math.ulp(1.0)


def _closed_edges(contour: Subpath) -> tuple[Segment, ...]:
    if contour.closed or not contour.segments:
        return contour.edges()
    return (*contour.segments, Line(contour.segments[-1].end, contour.start))


def _power(values: tuple[float, ...]) -> tuple[float, ...]:
    differences = values
    coefficients = []
    degree = len(values) - 1
    for order in range(degree + 1):
        coefficients.append(math.comb(degree, order) * differences[0])
        differences = tuple(b - a for a, b in pairwise(differences))
    return tuple(coefficients)


def _product(a: dict[int, complex], b: dict[int, complex]) -> dict[int, complex]:
    result: dict[int, complex] = defaultdict(complex)
    for i, x in a.items():
        for j, y in b.items():
            result[i + j] += x * y
    return dict(result)


def _moments(segment: Segment, origin: Point) -> tuple[float, float, float]:
    if isinstance(segment, Arc):
        arc = center_arc(segment)
        x = {0: complex(arc.center.x - origin.x), 1: complex(arc.u.x, -arc.v.x) / 2}
        y = {0: complex(arc.center.y - origin.y), 1: complex(arc.u.y, -arc.v.y) / 2}
        x[-1], y[-1] = x[1].conjugate(), y[1].conjugate()
        dx = {n: 1j * n * coefficient for n, coefficient in x.items()}
        dy = {n: 1j * n * coefficient for n, coefficient in y.items()}
        middle = arc.start_angle + arc.delta / 2

        def integral(poly: dict[int, complex]) -> float:
            terms = [poly.get(0, 0j).real * arc.delta]
            for n, coefficient in poly.items():
                if n:
                    angle = n * middle
                    wave = complex(math.cos(angle), math.sin(angle))
                    terms.append((coefficient * wave).real * 2 * math.sin(n * arc.delta / 2) / n)
            return math.fsum(terms)
    else:
        controls = _controls(segment)
        x = dict(enumerate(_power(tuple(p.x - origin.x for p in controls))))
        y = dict(enumerate(_power(tuple(p.y - origin.y for p in controls))))
        dx = {n - 1: n * coefficient for n, coefficient in x.items() if n}
        dy = {n - 1: n * coefficient for n, coefficient in y.items() if n}

        def integral(poly: dict[int, complex]) -> float:
            return math.fsum(coefficient.real / (n + 1) for n, coefficient in poly.items())

    area = (integral(_product(x, dy)) - integral(_product(y, dx))) / 2
    mx = integral(_product(_product(x, x), dy)) / 2
    my = -integral(_product(_product(y, y), dx)) / 2
    return area, mx, my


def _sums(path: Path) -> tuple[float, float, float, Point]:
    origin = path.subpaths[0].start if path.subpaths else Point(0, 0)
    terms = [
        _moments(segment, origin) for contour in path.subpaths for segment in _closed_edges(contour)
    ]
    area, mx, my = (math.fsum(value[i] for value in terms) for i in range(3))
    _finite(area, mx, my)
    return area, mx, my, origin


def signed_area(path: Path) -> float:
    """Compute oriented area, implicitly closing open contours for fill geometry."""
    return _sums(path)[0]


def centroid(path: Path) -> Point:
    """Compute the centroid of the signed moments, including open fill contours."""
    area, mx, my, origin = _sums(path)
    if not area:
        raise ValueError("zero signed area has no centroid")
    return Point(origin.x + mx / area, origin.y + my / area)


@dataclass(frozen=True, slots=True)
class _Projection:
    origin: Point
    x: float
    y: float

    def at(self, p: Point) -> float:
        return (p.x - self.origin.x) * self.x + (p.y - self.origin.y) * self.y

    def coefficients(self, segment: Segment) -> tuple[float, ...]:
        if isinstance(segment, Arc):
            arc = center_arc(segment)
            return (
                self.at(arc.center),
                self.x * arc.u.x + self.y * arc.u.y,
                self.x * arc.v.x + self.y * arc.v.y,
            )
        return tuple(self.at(p) for p in _controls(segment))

    def breaks(self, segment: Segment, values: tuple[float, ...]) -> tuple[float, ...]:
        if isinstance(segment, Arc):
            arc = center_arc(segment)
            theta = math.atan2(values[2], values[1])
            roots = tuple(
                _angle_parameter(a, arc.start_angle, arc.delta) for a in (theta, theta + math.pi)
            )
        else:
            coefficients = [i * c for i, c in enumerate(_power(values)) if i]
            coefficients.extend([0.0] * (3 - len(coefficients)))
            roots = _quadratic_roots(*reversed(coefficients))
        return (0.0, *sorted({t for t in roots if _EPS < t < 1 - _EPS}), 1.0)


def _zeroes(segment: Segment, projection: _Projection) -> tuple[tuple[float, ...], bool]:
    values = projection.coefficients(segment)
    if not any(values):
        return (), True
    breaks = projection.breaks(segment, values)
    nodes = [(t, projection.at(point(segment, t))) for t in breaks]
    error = _EPS * max(map(abs, values))
    roots = [t for t, val in nodes if abs(val) <= error]
    for (a, fa), (b, fb) in pairwise(nodes):
        if (fa < -error and fb > error) or (fb < -error and fa > error):
            roots.append(_bisect(segment, projection, a, b, fa < 0))
    return tuple(sorted(roots)), False


def _bisect(
    segment: Segment, projection: _Projection, a: float, b: float, increasing: bool
) -> float:
    for _ in range(55):
        t = (a + b) / 2
        value = projection.at(point(segment, t))
        if value == 0:
            return t
        if (value < 0) == increasing:
            a = t
        else:
            b = t
    return (a + b) / 2


def _encloses_region(edges: tuple[Segment, ...]) -> bool:
    if any(isinstance(s, Arc) for s in edges):
        return True
    vertices = [p for s in edges for p in _controls(s)]
    if not vertices:
        return False
    a = vertices[0]
    for b in vertices[1:]:
        if b != a:
            dx, dy = b.x - a.x, b.y - a.y
            scale = math.hypot(dx, dy)
            n = _Projection(a, -dy / scale, dx / scale)
            return any(abs(n.at(p)) > _EPS * math.hypot(p.x - a.x, p.y - a.y) for p in vertices)
    return False


def contains(path: Path, point: Point, *, rule: FillRule = "nonzero") -> bool:
    """Test implicit fill, including boundary points of non-collinear contours."""
    if rule not in ("nonzero", "evenodd"):
        raise ValueError(f"invalid fill rule: {rule!r}")
    query = point
    across, along = _Projection(query, 0, 1), _Projection(query, 1, 0)
    winding = 0
    for contour in path.subpaths:
        edges = _closed_edges(contour)
        if not _encloses_region(edges):
            continue
        for segment in edges:
            roots, horizontal = _zeroes(segment, across)
            if horizontal:
                xs = [
                    along.at(_at(segment, t))
                    for t in along.breaks(segment, along.coefficients(segment))
                ]
                if min(xs) <= 0 <= max(xs):
                    return True
            else:
                scale = max(map(abs, along.coefficients(segment)))
                if any(abs(along.at(_at(segment, t))) <= _EPS * scale for t in roots):
                    return True
            ys = across.breaks(segment, across.coefficients(segment))
            for a, b in pairwise(ys):
                fa, fb = across.at(_at(segment, a)), across.at(_at(segment, b))
                if (fa <= 0 < fb) or (fb <= 0 < fa):
                    t = a if fa == 0 else b if fb == 0 else _bisect(segment, across, a, b, fa < fb)
                    if along.at(_at(segment, t)) > 0:
                        winding += 1 if fa < fb else -1
    return bool(winding) if rule == "nonzero" else bool(winding % 2)


_at = point


@dataclass(frozen=True, slots=True)
class Hit:
    contour: int
    edge: int
    edge_parameter: tuple[float, float]
    line_parameter: tuple[float, float]
    kind: Literal["crossing", "tangent", "overlap"]


def _overlaps(segment: Segment, along: _Projection, length: float) -> Iterator[tuple[float, float]]:
    shifted = _Projection(
        Point(along.origin.x + along.x * length, along.origin.y + along.y * length),
        along.x,
        along.y,
    )
    enter, _ = _zeroes(segment, along)
    leave, _ = _zeroes(segment, shifted)
    breaks = sorted({0.0, *enter, *leave, 1.0})
    intervals = [(t, t) for t in (*enter, *leave)]
    for a, b in pairwise(breaks):
        if 0 <= along.at(point(segment, (a + b) / 2)) <= length:
            intervals.append((a, b))
    merged: list[tuple[float, float]] = []
    for a, b in sorted(intervals):
        if merged and a <= merged[-1][1]:
            start, end = merged[-1]
            merged[-1] = (start, max(end, b))
        else:
            merged.append((a, b))
    yield from merged


def _line_parameter(along: _Projection, p: Point, length: float) -> float:
    return min(1.0, max(0.0, along.at(p) / length))


def _endpoint_side(edge: Segment, across: _Projection, *, end: bool) -> float:
    roots, _ = _zeroes(edge, across)
    interior = [t for t in roots if 0 < t < 1]
    t = (1 + max(interior, default=0.0)) / 2 if end else min(interior, default=1.0) / 2
    return across.at(point(edge, t))


def _join_kind(
    before: Segment, after: Segment, across: _Projection
) -> Literal["crossing", "tangent"]:
    left = _endpoint_side(before, across, end=True)
    right = _endpoint_side(after, across, end=False)
    return "crossing" if (left < 0 < right) or (right < 0 < left) else "tangent"


def _edge_hits(
    edges: Iterable[Segment], contour: int, across: _Projection, along: _Projection, length: float
) -> Iterator[Hit]:
    for index, edge in enumerate(edges):
        roots, coincident = _zeroes(edge, across)
        if coincident:
            for a, b in _overlaps(edge, along, length):
                ts = along.breaks(edge, along.coefficients(edge))
                projections = [
                    _line_parameter(along, point(edge, t), length)
                    for t in (a, *[p for p in ts if a < p < b], b)
                ]
                u, v = min(projections), max(projections)
                yield Hit(contour, index, (a, b), (u, v), "overlap" if u != v else "tangent")
        for t in roots:
            p = point(edge, t)
            position = along.at(p) / length
            if -_EPS <= position <= 1 + _EPS:
                u = _line_parameter(along, p, length)
                d = derivative(edge, t)
                slope = across.x * d.x + across.y * d.y
                kind = "tangent" if abs(slope) <= _EPS * math.hypot(d.x, d.y) else "crossing"
                yield Hit(contour, index, (t, t), (u, u), kind)


def intersections(path: Path, line: Line) -> tuple[Hit, ...]:
    """Intersect drawn edges with a finite query segment in traversal order."""
    dx, dy = line.end.x - line.start.x, line.end.y - line.start.y
    length = math.hypot(dx, dy)
    _finite(length)
    if not length:
        raise ValueError("query line has zero length")
    along = _Projection(line.start, dx / length, dy / length)
    across = _Projection(line.start, -along.y, along.x)
    result = []
    for i, contour in enumerate(path.subpaths):
        edges = contour.edges()
        hits: list[Hit] = []
        for hit in _edge_hits(edges, i, across, along, length):
            if (
                hits
                and hits[-1].edge + 1 == hit.edge
                and hits[-1].edge_parameter == (1.0, 1.0)
                and hit.edge_parameter == (0.0, 0.0)
            ):
                prev = hits[-1]
                hits[-1] = replace(prev, kind=_join_kind(edges[prev.edge], edges[hit.edge], across))
            else:
                hits.append(hit)
        if (
            contour.closed
            and len(hits) > 1
            and hits[0].edge == 0
            and hits[-1].edge == len(edges) - 1
            and hits[0].edge_parameter == (0.0, 0.0)
            and hits[-1].edge_parameter == (1.0, 1.0)
        ):
            hits.pop()
            hits[0] = replace(hits[0], kind=_join_kind(edges[-1], edges[0], across))
        result.extend(hits)
    return tuple(result)
