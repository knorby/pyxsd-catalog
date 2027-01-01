"""Evaluate and subdivide SVG segments and compute tight geometry bounds."""

from __future__ import annotations

import math
from itertools import pairwise

from pyxsd_catalog.svg.arcs import center_arc
from pyxsd_catalog.svg.paths import Arc, Cubic, Line, Path, Quadratic, Segment
from pyxsd_catalog.svg.primitives import Box, Point, Vector, _finite


def _parameter(t: float) -> None:
    _finite(t)
    if not 0 <= t <= 1:
        raise ValueError("segment parameter must lie in [0, 1]")


def _lerp(a: Point, b: Point, t: float) -> Point:
    return Point(a.x * (1 - t) + b.x * t, a.y * (1 - t) + b.y * t)


def _controls(segment: Line | Quadratic | Cubic) -> tuple[Point, ...]:
    if isinstance(segment, Line):
        return segment.start, segment.end
    if isinstance(segment, Quadratic):
        return segment.start, segment.control, segment.end
    return segment.start, segment.control1, segment.control2, segment.end


def _levels(controls: tuple[Point, ...], t: float) -> list[tuple[Point, ...]]:
    levels = [controls]
    while len(controls) > 1:
        controls = tuple(_lerp(a, b, t) for a, b in pairwise(controls))
        levels.append(controls)
    return levels


def point(segment: Segment, t: float) -> Point:
    _parameter(t)
    if t == 0:
        return segment.start
    if t == 1:
        return segment.end
    if isinstance(segment, Arc):
        arc = center_arc(segment)
        return arc.at_angle(arc.start_angle + t * arc.delta)
    return _levels(_controls(segment), t)[-1][0]


def _derivative_controls(controls: tuple[Point, ...]) -> tuple[Point, ...]:
    degree = len(controls) - 1
    return tuple(Point(degree * (b.x - a.x), degree * (b.y - a.y)) for a, b in pairwise(controls))


def _derivative(segment: Segment, t: float, order: int) -> Vector:
    if isinstance(segment, Arc):
        arc = center_arc(segment)
        theta = arc.start_angle + t * arc.delta + order * math.pi / 2
        c, s = math.cos(theta), math.sin(theta)
        scale = arc.delta**order
        return Vector(scale * (arc.u.x * c + arc.v.x * s), scale * (arc.u.y * c + arc.v.y * s))
    controls = _controls(segment)
    for _ in range(order):
        controls = _derivative_controls(controls)
    if not controls:
        return Vector(0.0, 0.0)
    result = _levels(controls, t)[-1][0]
    return Vector(result.x, result.y)


def derivative(segment: Segment, t: float) -> Vector:
    _parameter(t)
    return _derivative(segment, t, 1)


def _speed(direction: Vector) -> float:
    speed = math.hypot(direction.x, direction.y)
    if not speed:
        raise ValueError("stationary segment has no direction")
    return speed


def unit_tangent(segment: Segment, t: float) -> Vector:
    direction = derivative(segment, t)
    speed = _speed(direction)
    return Vector(direction.x / speed, direction.y / speed)


def normal(segment: Segment, t: float) -> Vector:
    tangent = unit_tangent(segment, t)
    return Vector(-tangent.y, tangent.x)


def curvature(segment: Segment, t: float) -> float:
    direction = derivative(segment, t)
    speed = _speed(direction)
    acceleration = _derivative(segment, t, 2)
    return (
        direction.x / speed * (acceleration.y / speed)
        - direction.y / speed * (acceleration.x / speed)
    ) / speed


def split(segment: Segment, t: float) -> tuple[Segment, Segment]:
    _parameter(t)
    if isinstance(segment, Arc):
        if t == 0:
            return Line(segment.start, segment.start), segment
        if t == 1:
            return segment, Line(segment.end, segment.end)
        arc = center_arc(segment)
        middle = arc.at_angle(arc.start_angle + t * arc.delta)
        rx, ry = math.hypot(arc.u.x, arc.u.y), math.hypot(arc.v.x, arc.v.y)
        return (
            Arc(
                segment.start,
                rx,
                ry,
                segment.rotation,
                abs(arc.delta * t) > math.pi,
                segment.sweep,
                middle,
            ),
            Arc(
                middle,
                rx,
                ry,
                segment.rotation,
                abs(arc.delta * (1 - t)) > math.pi,
                segment.sweep,
                segment.end,
            ),
        )
    levels = _levels(_controls(segment), t)
    left = tuple(level[0] for level in levels)
    right = tuple(level[-1] for level in reversed(levels))
    if isinstance(segment, Line):
        return Line(*left), Line(*right)
    if isinstance(segment, Quadratic):
        return Quadratic(*left), Quadratic(*right)
    return Cubic(*left), Cubic(*right)


def elevate(segment: Quadratic) -> Cubic:
    return Cubic(
        segment.start,
        _lerp(segment.start, segment.control, 2 / 3),
        _lerp(segment.end, segment.control, 2 / 3),
        segment.end,
    )


def _quadratic_roots(a: float, b: float, c: float) -> tuple[float, ...]:
    if not a:
        return (-c / b,) if b else ()
    scale = max(abs(a), abs(b), abs(c))
    a, b, c = a / scale, b / scale, c / scale
    discriminant = b * b - 4 * a * c
    if discriminant < 0:
        return ()
    if discriminant == 0:
        return (-b / (2 * a),)
    q = -0.5 * (b + math.copysign(math.sqrt(discriminant), b))
    return q / a, c / q


def _angle_parameter(angle: float, start: float, delta: float) -> float:
    return ((angle - start) % math.tau if delta > 0 else (start - angle) % math.tau) / abs(delta)


def _extrema(segment: Segment) -> tuple[float, ...]:
    if isinstance(segment, Arc):
        arc = center_arc(segment)
        x, y = math.atan2(arc.v.x, arc.u.x), math.atan2(arc.v.y, arc.u.y)
        return tuple(
            _angle_parameter(theta, arc.start_angle, arc.delta)
            for theta in (x, x + math.pi, y, y + math.pi)
        )
    controls = _controls(segment)
    roots = []
    for coordinate in ("x", "y"):
        values = tuple(getattr(control, coordinate) for control in controls)
        scale = max(map(abs, values))
        if not scale:
            continue
        values = tuple(value / scale for value in values)
        d = [b - a for a, b in pairwise(values)]
        if len(d) == 2:
            roots.extend(_quadratic_roots(0, d[1] - d[0], d[0]))
        elif len(d) == 3:
            roots.extend(_quadratic_roots(d[0] - 2 * d[1] + d[2], 2 * (d[1] - d[0]), d[0]))
    return tuple(roots)


def bounds(path: Path) -> Box | None:
    """Enclose drawn segments and explicit closing edges, excluding empty moves."""
    result = None
    for subpath in path.subpaths:
        for segment in subpath.edges():
            vertices = [segment.start, segment.end]
            vertices.extend(point(segment, t) for t in _extrema(segment) if 0 < t < 1)
            x = min(p.x for p in vertices)
            y = min(p.y for p in vertices)
            box = Box(x, y, max(p.x for p in vertices) - x, max(p.y for p in vertices) - y)
            result = box if result is None else result.union(box)
    return result
