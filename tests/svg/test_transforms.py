import pytest

from pyxsd_catalog.svg import curves, transforms
from pyxsd_catalog.svg.paths import parse_path
from pyxsd_catalog.svg.primitives import Box, Point, Vector


def test_transform_order():
    matrix = transforms.parse_transform("translate(10 0) scale(2)")
    assert matrix.point(Point(3, 0)) == Point(16, 0)
    assert matrix.vector(Vector(3, 0)) == Vector(6, 0)
    assert transforms.parse_transform(transforms.format_transform(matrix)) == matrix
    assert matrix.inverse().point(Point(16, 0)) == Point(3, 0)


def test_collapsed_arc():
    path = parse_path("M0 0A5 5 0 0 1 10 0")
    projected = transforms.transform_path(path, transforms.parse_transform("scale(0,1)"))
    assert curves.bounds(projected) == Box(0, -5, 0, 5)
    assert len(projected.subpaths[0].segments) == 2
    assert curves.bounds(
        transforms.transform_path(path, transforms.parse_transform("scale(0)"))
    ) == Box(0, 0, 0, 0)


def test_affine_decomposition_and_arc_reflection():
    matrix = transforms.parse_transform(
        "translate(1,2), rotate(30 2 0) skewX(20) skewY(10) scale(-2 1)"
    )
    translation, rotation, shear, scale = matrix.decompose()
    result = translation @ rotation @ shear @ scale
    assert tuple(getattr(result, n) for n in "abcdef") == pytest.approx(
        tuple(getattr(matrix, n) for n in "abcdef")
    )
    path = parse_path("M0 0A8 4 45 1 1 5 2Z")
    (source,) = path.subpaths[0].segments
    actual = transforms.transform_path(path, matrix).subpaths[0]
    assert actual.closed and not actual.segments[0].sweep
    for t in (0.1, 0.5, 0.9):
        want = matrix.point(curves.point(source, t))
        have = curves.point(actual.segments[0], t)
        assert (have.x, have.y) == pytest.approx((want.x, want.y))
    with pytest.raises(ValueError, match="singular"):
        transforms.parse_transform("scale(0)").inverse()


def test_singular_rank_and_curve_enclosure():
    with pytest.raises(ValueError, match="singular"):
        transforms.parse_transform("scale(1 0)").inverse()
    for text in ("scale(0)", "scale(1 0)"):
        with pytest.raises(ValueError, match="singular"):
            transforms.parse_transform(text).decompose()
    matrix = transforms.parse_transform("rotate(90)")
    box = matrix.enclosure(Box(0, 0, 2, 1))
    assert (box.x, box.y, box.width, box.height) == pytest.approx((-1, 0, 1, 2))
    curve = parse_path("M0 0L1 0Q2 4 4 0C5 1 6 1 7 0")
    moved = transforms.transform_path(curve, matrix)
    actual = curves.bounds(moved)
    assert (actual.x, actual.y, actual.width, actual.height) == pytest.approx((-2, 0, 2, 7))
    with pytest.raises(TypeError):
        transforms.parse_transform(None)


@pytest.mark.parametrize(
    "data",
    [
        "rotate(1 2)",
        "scale()",
        "matrix(1 2)",
        "translate(1,)",
        "bogus(2)",
        "scale(2),",
        "scale(2)rotate(2)",
        "scale(1-2)",
        "scale(1,,2)",
        "scale(2) junk",
    ],
)
def test_invalid_transform(data):
    with pytest.raises(ValueError):
        transforms.parse_transform(data)
