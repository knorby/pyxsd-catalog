import pytest

from pyxsd.schemaless import parse_xml
from pyxsd_catalog.svg import shapes
from pyxsd_catalog.svg.curves import bounds
from pyxsd_catalog.svg.measure import measure
from pyxsd_catalog.svg.paths import Path, parse_path
from pyxsd_catalog.svg.primitives import Box
from pyxsd_catalog.svg.regions import signed_area
from pyxsd_catalog.svg.units import LengthContext

NS = "http://www.w3.org/2000/svg"


def view(element):
    document = parse_xml(f'<svg xmlns="{NS}">{element}</svg>'.encode())
    return document.view_at(f"/{{{NS}}}svg").children[0]


@pytest.mark.parametrize(
    ("element", "data"),
    [
        ('<path d="M0 0 L3 4"/>', "M0 0L3 4"),
        ('<line x2="3" y2="4"/>', "M0 0L3 4"),
        ('<polyline points="0,0 2,0 2,2"/>', "M0 0L2 0 2 2"),
        ('<polygon points="0,0 2,0 2,2"/>', "M0 0L2 0 2 2Z"),
        ('<rect width="3" height="4"/>', "M0 0H3V4H0Z"),
        ('<circle r="2"/>', "M2 0A2 2 0 1 1 -2 0A2 2 0 1 1 2 0Z"),
        ('<ellipse rx="3" ry="2"/>', "M3 0A3 2 0 1 1 -3 0A3 2 0 1 1 3 0Z"),
    ],
)
def test_equivalent_shapes(element, data):
    selected = view(element)
    actual = shapes.as_path(selected)
    expected = parse_path(data)
    assert shapes.as_path(selected.node) == actual
    assert bounds(actual) == bounds(expected)
    assert measure(actual).length == pytest.approx(measure(expected).length)
    assert signed_area(actual) == pytest.approx(signed_area(expected))
    assert actual.subpaths[0].closed == expected.subpaths[0].closed


def test_radius_resolution():
    path = shapes.as_path(view('<rect width="8" height="4" rx="9"/>'))
    arcs = path.subpaths[0].segments[1::2]
    assert [(arc.rx, arc.ry) for arc in arcs] == [(4, 2)] * 4
    assert shapes.as_path(view('<ellipse rx="auto" ry="2"/>')) == shapes.as_path(
        view('<circle r="2"/>')
    )
    assert shapes.as_path(view('<ellipse ry="2"/>'), profile="tiny") == Path(())
    assert shapes.as_path(view('<rect width="8" height="4" ry="2"/>')) == shapes.as_path(
        view('<rect width="8" height="4" rx="2"/>')
    )


def test_no_context():
    selected = view('<rect width="10%" height="1in"/>')
    with pytest.raises(ValueError, match="percentage basis"):
        shapes.as_path(selected)
    assert bounds(shapes.as_path(selected, context=LengthContext(200, 100))) == Box(0, 0, 20, 96)
    assert bounds(shapes.as_path(selected, overrides={"width": "4"})) == Box(0, 0, 4, 96)
    with pytest.raises(ValueError, match="unitless"):
        shapes.as_path(selected, profile="tiny")
    assert shapes.as_path(selected, overrides={"width": "auto"}) == Path(())


@pytest.mark.parametrize(
    "element", ["<path/>", "<rect/>", "<circle/>", "<ellipse/>", "<polyline/>"]
)
def test_empty_shapes(element):
    assert shapes.as_path(view(element)) == Path(())


@pytest.mark.parametrize(
    ("element", "error"),
    [
        ('<rect width="-1"/>', "non-negative"),
        ('<polyline points="1,2,3"/>', "points"),
        ('<polyline points="1,2,"/>', "points"),
        ('<polyline points="1,,2"/>', "points"),
        ('<polyline points="1,2z"/>', "points"),
        ('<rect xmlns="urn:alien"/>', "SVG"),
        ("<g/>", "SVG"),
    ],
)
def test_bad_geometry(element, error):
    with pytest.raises(ValueError, match=error):
        shapes.as_path(view(element))


def test_lexical_snapshot_and_profile():
    from pyxsd import lexical_attribute

    selected = view('<path d="M0,0 A2 2 0 0 1 4,0"/>')
    assert measure(shapes.as_path(selected)).length == pytest.approx(6.28318530718)
    assert lexical_attribute(selected, "d") == "M0,0 A2 2 0 0 1 4,0"
    with pytest.raises(ValueError, match="Tiny"):
        shapes.as_path(selected, profile="tiny")
    with pytest.raises(ValueError, match="profile"):
        shapes.as_path(selected, profile="other")
