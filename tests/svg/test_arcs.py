import math

import pytest

from pyxsd_catalog.svg import arcs, curves
from pyxsd_catalog.svg.paths import Arc, Line, parse_path
from pyxsd_catalog.svg.primitives import Point


def test_arc_radius_correction():
    arc = parse_path("M0 0A1 1 0 0 1 10 0").subpaths[0].segments[0]
    center = arcs.center_arc(arc)
    assert (center.center.x, center.center.y, center.u.x) == pytest.approx((5, 0, 5))
    midpoint = curves.point(arc, 0.5)
    assert (midpoint.x, midpoint.y) == pytest.approx((5, -5))
    assert curves.point(arc, 0) == arc.start
    assert curves.point(arc, 1) == arc.end
    assert curves.split(arc, 0) == (Line(arc.start, arc.start), arc)
    assert curves.split(arc, 1) == (arc, Line(arc.end, arc.end))
    assert curves.derivative(arc, 0.5).x == pytest.approx(5 * math.pi)
    assert curves.curvature(arc, 0.5) == pytest.approx(0.2)
    box = curves.bounds(parse_path("M0 0A1 1 0 0 1 10 0L12 3"))
    assert (box.x, box.y, box.width, box.height) == pytest.approx((0, -5, 12, 8))


def test_unrepresentable_center():
    with pytest.raises(ValueError, match="nondegenerate"):
        arcs.center_arc(Arc(Point(0, 0), 0, 1, 0, False, True, Point(1, 0)))
    with pytest.raises(ValueError, match="coordinate scale"):
        arcs.center_arc(Arc(Point(0, 0), 1e-300, 1, 0, False, True, Point(1e300, 0)))


def test_large_negative_radii():
    arc = Arc(Point(0, 0), -1e155, -1e155, 360, False, True, Point(2e155, 0))
    center = arcs.center_arc(arc)
    assert center.center.x == pytest.approx(1e155)
    assert center.u.x == pytest.approx(1e155)


@pytest.mark.parametrize("large", [0, 1])
@pytest.mark.parametrize("sweep", [0, 1])
def test_rotated_arc_split(large, sweep):
    arc = parse_path(f"M0 0A8 4 45 {large} {sweep} 5 2").subpaths[0].segments[0]
    left, right = curves.split(arc, 0.4)
    assert left.end == right.start
    for part, expected in [(left, 0.2), (right, 0.7)]:
        result = curves.point(part, 0.5)
        reference = curves.point(arc, expected)
        assert (result.x, result.y) == pytest.approx((reference.x, reference.y))
