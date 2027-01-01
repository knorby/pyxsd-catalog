import pytest

from pyxsd_catalog.svg import curves
from pyxsd_catalog.svg.paths import Line, Quadratic, parse_path
from pyxsd_catalog.svg.primitives import Box, Point, Vector


def test_cubic_extrema():
    assert curves.bounds(parse_path("M0 0C0 10 10 10 10 0")) == Box(0, 0, 10, 7.5)


def test_quadratic_elevation_and_directions():
    q = Quadratic(Point(0, 0), Point(3, 6), Point(6, 0))
    c = curves.elevate(q)
    assert c.control1 == Point(2, 4)
    assert c.control2 == Point(4, 4)
    assert curves.point(c, 0.5) == Point(3, 3)
    assert curves.derivative(q, 0.5) == Vector(6, 0)
    assert curves.unit_tangent(q, 0.5) == Vector(1, 0)
    assert curves.normal(q, 0.5) == Vector(0, 1)
    assert curves.curvature(q, 0.5) == pytest.approx(-2 / 3)


def test_line_and_empty_geometry():
    line = Line(Point(1, 2), Point(5, 2))
    assert curves.split(line, 0.25) == (
        Line(Point(1, 2), Point(2, 2)),
        Line(Point(2, 2), Point(5, 2)),
    )
    assert curves.curvature(line, 0.5) == 0
    assert curves.bounds(parse_path("M0 0M3 4")) is None
    with pytest.raises(ValueError, match="stationary"):
        curves.normal(Line(line.start, line.start), 0.5)
    with pytest.raises(ValueError, match="parameter"):
        curves.point(line, -1)


def test_bernstein_extrema_and_splits():
    qpath = parse_path("M0 0Q2 4 4 0")
    (q,) = qpath.subpaths[0].segments
    assert curves.bounds(qpath) == Box(0, 0, 4, 2)
    left, right = curves.split(q, 0.5)
    assert left.end == right.start == Point(2, 2)
    assert curves.point(left, 0.5) == Point(1, 1.5)
    path = parse_path("M0 0C3 0 0 0 3 0M0 0C1 1 1 2 2 3M0 0C30 0 -30 0 1 0")
    first, second, third = (p.segments[0] for p in path.subpaths)
    assert curves.bounds(parse_path("M0 0C3 0 0 0 3 0")) == Box(0, 0, 3, 0)
    assert curves.bounds(parse_path("M0 0C1 1 1 2 2 3")) == Box(0, 0, 2, 3)
    assert curves.bounds(path).x < -7
    for segment in (first, second, third):
        left, right = curves.split(segment, 0.5)
        assert left.end == right.start == curves.point(segment, 0.5)
