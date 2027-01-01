import pytest

from pyxsd_catalog.svg import paths
from pyxsd_catalog.svg.primitives import Point


def test_resume_after_close():
    first, resumed = paths.parse_path("M2 3l4 0z t5 0").subpaths
    assert first.edges()[-1] == paths.Line(Point(6, 3), Point(2, 3))
    assert resumed.segments == (paths.Quadratic(Point(2, 3), Point(2, 3), Point(7, 3)),)


def test_compact_flags():
    data = "M0 0A5 5 0 0110 0"
    arc = paths.parse_path(data).subpaths[0].segments[0]
    assert (arc.end, arc.large, arc.sweep) == (Point(10, 0), False, True)
    with pytest.raises(ValueError, match=r"A.*offset"):
        paths.parse_path(data, profile="tiny")


def test_normalizes_command_families():
    path = paths.parse_path(
        "m1e0.5 2-1h3V4C6 4 7 5 8 5s1 1 2 0q1 2 3 2T16 5a0 4 0 0 1 1 0A2 2 0 1 1 17 5z"
    )
    (subpath,) = path.subpaths
    assert subpath.start == Point(1, 0.5)
    assert tuple(edge.end for edge in subpath.edges()) == (
        Point(3, -0.5),
        Point(6, -0.5),
        Point(6, 4),
        Point(8, 5),
        Point(10, 5),
        Point(13, 7),
        Point(16, 5),
        Point(17, 5),
        Point(1, 0.5),
    )
    assert subpath.segments[4].control1 == Point(9, 5)
    assert subpath.segments[6].control == Point(15, 7)


@pytest.mark.parametrize(
    "text",
    ["", "M1 2M3 4L5 6L3 4M7 8z", "M0 0A5 5 0 0110 0Z", "M0 0Q1 2 3 4C5 6 7 8 9 0"],
)
def test_path_round_trip(text):
    path = paths.parse_path(text)
    assert paths.parse_path(paths.path_data(path)) == path


def test_edges_follow_explicit_closure():
    open_path, closed_path = paths.parse_path("M0 0H1M2 3ZZ").subpaths
    assert open_path.edges() == (paths.Line(Point(0, 0), Point(1, 0)),)
    assert closed_path.edges() == (paths.Line(Point(2, 3), Point(2, 3)),)


@pytest.mark.parametrize(
    "text",
    [
        "L0 0",
        "M,0 0",
        "M0,,0",
        "M0 0,",
        "M0",
        "M0 0Z1",
        "M0 0X1 2",
        "M0 0A5 5 0 0210 0",
        "M0 0L1e400 2",
        "M0 0Z, M1 1",
    ],
)
def test_invalid_path_reports_offset(text):
    with pytest.raises(ValueError, match="offset"):
        paths.parse_path(text)


def test_non_string_and_profile():
    with pytest.raises(TypeError):
        paths.parse_path(None)
    with pytest.raises(ValueError, match="profile"):
        paths.parse_path("", profile="other")
