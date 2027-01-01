import math

import pytest

from pyxsd_catalog.svg import measure
from pyxsd_catalog.svg.paths import parse_path
from pyxsd_catalog.svg.primitives import Point


def test_pen_lift():
    m = measure.measure(parse_path("M0 0 H10 h0 M100 0 H110"))
    assert m.length == 20
    assert m.point_at_length(10) == Point(10, 0)
    assert m.point_at_length(11) == Point(101, 0)
    assert m.point_at_length(-1) == Point(0, 0)
    assert m.point_at_length(21) == Point(110, 0)
    assert m.point_at_length(20) == Point(110, 0)


def test_nonuniform_parameter():
    m = measure.measure(parse_path("M0 0 Q0 0 100 0"))
    assert m.point_at_length(50).x == pytest.approx(50)
    cropped = m.crop(25, 75)
    piece = cropped.subpaths[0].segments[0]
    assert piece.start.x == pytest.approx(25)
    assert piece.end.x == pytest.approx(75)
    assert measure.measure(cropped).length == pytest.approx(50)


def test_degenerate_measure():
    move = measure.measure(parse_path("M4 5"))
    stationary = measure.measure(parse_path("M4 5h0"))
    assert move.length == stationary.length == 0
    with pytest.raises(ValueError, match="drawable"):
        move.point_at_length(0)
    assert stationary.point_at_length(0) == Point(4, 5)


def test_split_close_and_reverse():
    path = parse_path("M0 0 L3 0 3 4Z M10 0 A5 5 0 0 1 15 5")
    m = measure.measure(path)
    assert m.length == pytest.approx(12 + math.pi * 2.5)
    left, right = m.split_at_length(9.5)
    assert not left.subpaths[0].closed
    assert left.subpaths[0].segments[-1].end == Point(1.5, 2)
    assert right.subpaths[0].segments[-1].end == Point(0, 0)
    assert right.subpaths[1] == path.subpaths[1]
    assert measure.measure(left).length + measure.measure(right).length == pytest.approx(m.length)
    reversed_path = measure.reverse(path)
    assert reversed_path.subpaths[0].closed
    assert reversed_path.subpaths[1].start == Point(15, 5)
    assert reversed_path.subpaths[1].segments[0].sweep is False
    assert measure.reverse(reversed_path) == path


def test_invalid_distances_and_tolerances():
    path = parse_path("M0 0L1 0")
    with pytest.raises(ValueError, match="tolerance"):
        measure.measure(path, abs_tol=0)
    with pytest.raises(ValueError, match="finite"):
        measure.measure(path).point_at_length(math.nan)
    with pytest.raises(ValueError, match="range"):
        measure.measure(path).crop(1, 0)


def test_contour_boundaries_keep_complete_geometry():
    path = parse_path("M0 0L1 0L0 0ZM1 1L2 1L12 1")
    m = measure.measure(path)
    assert m.split_at_length(2)[0].subpaths == path.subpaths[:1]
    assert m.split_at_length(3)[1] == parse_path("M2 1L12 1")
    assert m.split_at_length(0)[1] == path
    assert m.split_at_length(13)[0] == path
    assert m.crop(0, 2).subpaths == path.subpaths[:1]
    assert not m.crop(4, 4).subpaths


def test_quadrature_and_circle_inverse():
    circle = measure.measure(parse_path("M0 0A5 5 0 0 1 10 0"))
    middle = circle.point_at_length(2.5 * math.pi)
    assert (middle.x, middle.y) == pytest.approx((5, -5))
    quad = parse_path("M0 0Q1 2 2 0")
    exact = math.sqrt(5) + math.asinh(2) / 2
    assert measure.measure(quad).length == pytest.approx(exact)
    assert measure.reverse(measure.reverse(quad)) == quad
    cubic = parse_path("M0 0C0 1 2 1 2 0 M1 1")
    assert measure.reverse(measure.reverse(cubic)) == cubic


def test_unattainable_accuracy_is_reported():
    with pytest.raises(ValueError, match="subdivision limit"):
        measure.measure(parse_path("M0 0Q1 2 2 0"), abs_tol=1e-30, rel_tol=1e-30)
    m = measure.measure(parse_path("M0 0Q0 0 100 0"), abs_tol=1e-70, rel_tol=1e-70)
    with pytest.raises(ValueError, match="iteration limit"):
        m.point_at_length(1e-50)
