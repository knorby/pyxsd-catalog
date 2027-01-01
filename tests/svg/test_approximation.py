import math

import pytest

from pyxsd_catalog.svg import curves
from pyxsd_catalog.svg.paths import Line, Path, Subpath, parse_path


def test_collinear_backtracking():
    flat = curves.flatten(parse_path("M0 0C30 0 -30 0 1 0"), tolerance=0.01)
    xs = [edge.end.x for edge in flat.subpaths[0].segments]
    assert max(xs) > 8
    assert min(xs) < -7


def test_separate_contours():
    original = parse_path("M1 2 M0 0A5 5 0 0 1 10 0Z")
    result = curves.flatten(original, tolerance=0.05)
    empty, drawn = result.subpaths
    assert empty == original.subpaths[0]
    assert drawn.closed
    assert all(isinstance(edge, Line) for edge in drawn.segments)
    assert drawn.segments[-1].end == original.subpaths[1].segments[0].end
    for edge in drawn.segments:
        p = curves.point(edge, 0.5)
        assert abs(math.hypot(p.x - 5, p.y) - 5) <= 0.05


def test_cubic_approximation_against_original():
    (arc,) = parse_path("M0 0A5 5 0 0 1 10 0").subpaths[0].segments
    pieces = curves.arc_cubics(arc, tolerance=0.001)
    assert pieces[0].start == arc.start
    assert pieces[-1].end == arc.end
    assert len(pieces) > len(curves.arc_cubics(arc, tolerance=0.1))
    for index, piece in enumerate(pieces):
        for t in (0.2, 0.5, 0.8):
            a = curves.point(piece, t)
            b = curves.point(arc, (index + t) / len(pieces))
            assert math.hypot(a.x - b.x, a.y - b.y) <= 0.001


def test_reject_invalid_and_unreachable_tolerances():
    path = parse_path("M0 0A5 5 0 0 1 10 0")
    (arc,) = path.subpaths[0].segments
    with pytest.raises(ValueError, match="tolerance"):
        curves.flatten(path, tolerance=0)
    with pytest.raises(ValueError, match="finite"):
        curves.arc_cubics(arc, tolerance=math.inf)
    with pytest.raises(ValueError, match="limit"):
        curves.arc_cubics(arc, tolerance=1e-100)
    with pytest.raises(ValueError, match="limit"):
        curves.flatten(path, tolerance=1e-100)
    with pytest.raises(ValueError, match="subdivision limit"):
        curves.flatten(parse_path("M0 0Q0 4 4 4"), tolerance=1e-100)


def test_closed_chord_with_excursion():
    flat = curves.flatten(parse_path("M0 0Q10 0 0 0"), tolerance=0.1)
    assert max(line.end.x for line in flat.subpaths[0].segments) == 5


def test_whole_path_piece_limit():
    contour = parse_path("M0 0H1").subpaths[0]
    repeated = Subpath(contour.start, contour.segments * 65537)
    with pytest.raises(ValueError, match="path flattening exceeds"):
        curves.flatten(Path((repeated,)), tolerance=1)
