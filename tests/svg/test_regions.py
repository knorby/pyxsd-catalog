import math

import pytest

from pyxsd_catalog.svg import regions
from pyxsd_catalog.svg.measure import reverse
from pyxsd_catalog.svg.paths import parse_path
from pyxsd_catalog.svg.primitives import Point
from pyxsd_catalog.svg.transforms import Affine, transform_path


def test_open_triangle():
    shape = parse_path("M0 0 L6 0 0 3")
    assert regions.signed_area(shape) == 9
    assert regions.centroid(shape) == Point(2, 1)
    assert regions.contains(shape, Point(0, 1))
    assert not regions.contains(shape, Point(-1, 1))


def test_nested_winding():
    shape = parse_path("M0 0H10V10H0Z M2 2H8V8H2Z")
    assert regions.contains(shape, Point(5, 5))
    assert not regions.contains(shape, Point(5, 5), rule="evenodd")
    assert regions.signed_area(shape) == 136
    assert regions.signed_area(reverse(shape)) == -136
    assert regions.signed_area(transform_path(shape, Affine(a=-2, d=3))) == -816


def test_ellipse_and_zero_area_lobes():
    shape = parse_path("M7 3 A4 2 0 0 1 -1 3 A4 2 0 0 1 7 3Z")
    assert regions.signed_area(shape) == pytest.approx(8 * math.pi)
    center = regions.centroid(shape)
    assert (center.x, center.y) == pytest.approx((3, 3))
    assert regions.contains(shape, Point(7, 3))
    assert not regions.contains(shape, Point(7.01, 3))
    bow = parse_path("M0 0L4 4 0 4 4 0Z")
    assert regions.signed_area(bow) == 0
    with pytest.raises(ValueError, match="zero"):
        regions.centroid(bow)
    assert regions.contains(bow, Point(2, 3))
    assert not regions.contains(parse_path("M0 0H4Z"), Point(2, 0))


def test_horizontal_boundary_and_empty_paths():
    triangle = parse_path("M0 0L6 0 0 3")
    assert regions.contains(triangle, Point(2, 0))
    assert not regions.contains(triangle, Point(10, 0))
    assert not regions.contains(parse_path("M1 1"), Point(1, 1))
    assert not regions.contains(parse_path("M1 1h0"), Point(1, 1))
    assert regions.signed_area(parse_path("")) == 0
    with pytest.raises(ValueError, match="fill rule"):
        regions.contains(triangle, Point(2, 0), rule="other")
