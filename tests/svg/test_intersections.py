import pytest

from pyxsd_catalog.svg import regions
from pyxsd_catalog.svg.paths import Line, parse_path
from pyxsd_catalog.svg.primitives import Point


def line(a, b):
    return Line(Point(*a), Point(*b))


def test_tangent():
    hits = regions.intersections(parse_path("M0 0Q1 2 2 0"), line((0, 1), (2, 1)))
    (hit,) = hits
    assert hit.kind == "tangent"
    assert hit.edge_parameter == hit.line_parameter == (0.5, 0.5)


def test_no_implicit_close_for_intersection():
    query = line((-1, 1), (1, 1))
    assert regions.intersections(parse_path("M0 0L6 0 0 3"), query) == ()
    (hit,) = regions.intersections(parse_path("M0 0L6 0 0 3Z"), query)
    assert hit.kind == "crossing" and hit.edge == 2


def test_overlap_and_separate_revisits():
    (hit,) = regions.intersections(parse_path("M0 0H6"), line((2, 0), (4, 0)))
    assert hit.kind == "overlap"
    assert hit.edge_parameter == pytest.approx((1 / 3, 2 / 3))
    assert hit.line_parameter == pytest.approx((0, 1))
    path = parse_path("M0 -1L1 0 2 1 M0 -1L1 0 2 1")
    hits = regions.intersections(path, line((0, 0), (2, 0)))
    assert [(hit.contour, hit.edge, hit.kind) for hit in hits] == [
        (0, 0, "crossing"),
        (1, 0, "crossing"),
    ]


def test_arc_and_bad_query():
    path = parse_path("M0 0A5 5 0 0 1 10 0")
    (hit,) = regions.intersections(path, line((5, -8), (5, 1)))
    assert hit.edge_parameter == pytest.approx((0.5, 0.5))
    assert hit.kind == "crossing"
    with pytest.raises(ValueError, match="zero"):
        regions.intersections(path, line((0, 0), (0, 0)))


def test_closure_join_and_coincident_point():
    (hit,) = regions.intersections(parse_path("M0 0L1 1 2 1Z"), line((-1, 0), (1, 0)))
    assert hit.kind == "tangent"
    (stationary,) = regions.intersections(parse_path("M0 0h0"), line((-1, 0), (1, 0)))
    assert stationary.kind == "tangent"
    assert stationary.line_parameter == (0.5, 0.5)
    assert regions.intersections(parse_path("M3 -1L3 1"), line((-1, 0), (1, 0))) == ()
    hits = regions.intersections(parse_path("M0 -2C1 5 2 -5 3 2L4 2Z"), line((-1, 0), (5, 0)))
    assert len(hits) == 4


@pytest.mark.parametrize(("data", "parameter"), [("M0 0H2", 1), ("M0 0Q4 0 0 0", 0.5)])
def test_collinear_contact_with_finite_query_endpoint(data, parameter):
    (hit,) = regions.intersections(parse_path(data), line((2, 0), (4, 0)))
    assert hit.kind == "tangent"
    assert hit.edge_parameter == (parameter, parameter)
    assert hit.line_parameter == (0, 0)


def test_collinear_curve_continues_through_internal_touch():
    (hit,) = regions.intersections(parse_path("M0 0Q4 0 0 0"), line((0, 0), (2, 0)))
    assert hit.kind == "overlap"
    assert hit.edge_parameter == hit.line_parameter == (0, 1)
