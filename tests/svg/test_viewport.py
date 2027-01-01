import pytest

from pyxsd.schemaless import parse_xml
from pyxsd_catalog.svg import viewport
from pyxsd_catalog.svg.primitives import Box, Point
from pyxsd_catalog.svg.units import LengthContext

NS = "http://www.w3.org/2000/svg"


def test_nested_viewport():
    source = f"""<svg xmlns="{NS}" width="400" height="200" viewBox="0 0 200 100">
      <svg x="10" y="5" width="200" height="100" viewBox="0 0 100 100">
        <g transform="translate(2 3)"><path d="M0 0L1 1"/></g>
      </svg>
    </svg>"""
    document = parse_xml(source.encode())
    root = document.view_at(f"/{{{NS}}}svg")
    selected = root.children[0].children[0].children[0]
    coords = viewport.coordinates(document, selected)
    assert coords.to_root.point(Point(0, 0)) == Point(62, 8)
    assert coords.to_viewport.point(Point(0, 0)) == Point(124, 16)
    assert coords.lengths == LengthContext(100, 100)
    with pytest.raises(ValueError, match="document"):
        viewport.coordinates(parse_xml(source.encode()), selected)


def test_aspect_none_and_slice():
    vb, area = Box(10, 20, 100, 100), Box(0, 0, 200, 100)
    assert viewport.viewport_map(vb, area, "none").point(Point(20, 30)) == Point(20, 10)
    assert viewport.viewport_map(vb, area, "xMaxYMax slice").point(Point(10, 20)) == Point(0, -100)
    with pytest.raises(ValueError, match="viewBox"):
        viewport.viewport_map(Box(0, 0, 0, 2), area)
    with pytest.raises(ValueError, match="preserveAspectRatio"):
        viewport.viewport_map(vb, area, "xMaxY")
    with pytest.raises(ValueError, match="preserveAspectRatio"):
        viewport.viewport_map(vb, area, "xMinYMin center")


def test_outer_and_percentage_context():
    doc = parse_xml(
        f'<svg xmlns="{NS}" width="auto" height="50%"><svg x="10%" y="20%"/></svg>'.encode()
    )
    root = doc.view_at(f"/{{{NS}}}svg")
    coords = viewport.coordinates(doc, root.children[0], outer=LengthContext(200, 100, 12, 6))
    assert coords.lengths == LengthContext(200, 50, 12, 6)
    assert coords.to_root.point(Point(0, 0)) == Point(20, 10)


@pytest.mark.parametrize(
    ("attributes", "message"),
    [
        ('width="-1"', "nonnegative"),
        ('viewBox="0 0 0 1"', "positive dimensions"),
        ('viewBox="0 0 1 1" width="1"', "resolved viewport"),
    ],
)
def test_bad_viewport(attributes, message):
    doc = parse_xml(f'<svg xmlns="{NS}" {attributes}/>'.encode())
    with pytest.raises(ValueError, match=message):
        viewport.coordinates(doc, doc.view_at(f"/{{{NS}}}svg"))


def test_foreign_root():
    doc = parse_xml(b"<foreign/>")
    with pytest.raises(ValueError, match="SVG document root"):
        viewport.coordinates(doc, doc.view_at("/foreign"))
