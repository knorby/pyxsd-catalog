"""Geometry functions and methods over real SVG Tiny 1.2 and test-only bindings.

All tests run offline after the session fixture verifies the pinned W3C
archive into the shared verified store. Expected values follow SVG Tiny 1.2
sections 9.2-9.4, before stroke, paint, transforms or layout.
"""

from __future__ import annotations

import math
import tempfile
from io import StringIO
from pathlib import Path

import pytest

from pyxsd import HttpClientTransport, Schema, lexical_attribute
from pyxsd.catalog import Catalog, ExtensionGrant
from pyxsd.relaxng import compile as compile_relaxng
from pyxsd.schemaless import parse_xml
from pyxsd_catalog import svg
from pyxsd_catalog.svg import geometry

SVG_NS = "http://www.w3.org/2000/svg"
NAMESPACE = "pyxsd-catalog"
SCHEMA_ID = f"catalog:{NAMESPACE}/schema/svg-tiny-1.2@1"
COLLECTION_KEY = f"{NAMESPACE}:svg@1"
ENTRY_VALUE = "pyxsd_catalog.svg.extensions:svg_extensions"
XSD_NS = "urn:example:svg-shapes"
TEST_XSD = f"""<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:tns="{XSD_NS}" targetNamespace="{XSD_NS}" elementFormDefault="qualified">
  <xs:complexType name="RectType">
    <xs:attribute name="id" type="xs:string"/>
    <xs:attribute name="x" type="xs:string"/>
    <xs:attribute name="y" type="xs:string"/>
    <xs:attribute name="width" type="xs:string"/>
    <xs:attribute name="height" type="xs:string"/>
    <xs:attribute name="rx" type="xs:string"/>
    <xs:attribute name="ry" type="xs:string"/>
  </xs:complexType>
  <xs:complexType name="CircleType">
    <xs:attribute name="id" type="xs:string"/>
    <xs:attribute name="cx" type="xs:string"/>
    <xs:attribute name="cy" type="xs:string"/>
    <xs:attribute name="r" type="xs:string"/>
  </xs:complexType>
  <xs:complexType name="EllipseType">
    <xs:attribute name="id" type="xs:string"/>
    <xs:attribute name="cx" type="xs:string"/>
    <xs:attribute name="cy" type="xs:string"/>
    <xs:attribute name="rx" type="xs:string"/>
    <xs:attribute name="ry" type="xs:string"/>
  </xs:complexType>
  <xs:element name="shapes">
    <xs:complexType>
      <xs:choice minOccurs="0" maxOccurs="unbounded">
        <xs:element name="rect" type="tns:RectType"/>
        <xs:element name="box" type="tns:RectType"/>
        <xs:element name="circle" type="tns:CircleType"/>
        <xs:element name="ellipse" type="tns:EllipseType"/>
      </xs:choice>
    </xs:complexType>
  </xs:element>
</xs:schema>
"""


def _trusted_catalog() -> Catalog:
    base = Catalog.discover()
    grant = ExtensionGrant(base, COLLECTION_KEY, entry_point_value=ENTRY_VALUE)
    return Catalog.discover(extension_grants=(grant,))


def _source(cache: Path):
    return _trusted_catalog().schema_source(SCHEMA_ID, cache_root=cache)


def _compile(cache: Path):
    return _source(cache).compile(extensions="declared")


@pytest.fixture(scope="session")
def svg_cache() -> Path:
    cache = Path(tempfile.gettempdir()) / "pyxsd-catalog-svg-test-cache"
    _source(cache).fetch()
    return cache


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch):
    def deny_fetch(self: object, url: str, *, limits: object) -> object:
        raise AssertionError(f"unexpected network fetch: {url}")

    def deny_dns(*args: object, **kwargs: object) -> object:
        raise AssertionError("unexpected DNS resolution")

    monkeypatch.setattr(HttpClientTransport, "fetch", deny_fetch)
    monkeypatch.setattr("socket.getaddrinfo", deny_dns)


def _parse_shapes(schema: object, body: str, *, typed: bool = True):
    xml = f'<svg xmlns="{SVG_NS}" xmlns:xlink="http://www.w3.org/1999/xlink" width="120" height="80">{body}</svg>'
    return schema.parse(StringIO(xml), typed=typed)


def test_geometry_from_actual_grammar(svg_cache: Path):
    schema = _compile(svg_cache)
    schema.require_valid()
    assert schema.projection.routes[schema.projection.roots[0]].route_id

    body = (
        '<g id="shapes">'
        '<rect id="plate" x="2" y="3" width="12" height="5"/>'
        '<circle id="dot" cx="50" cy="40" r="8"/>'
        '<ellipse id="ring" cx="70" cy="40" rx="9" ry="4"/>'
        "</g>"
    )
    document = _parse_shapes(schema, body)
    assert document.is_valid
    assert document.report.error_count == 0

    rect = document.root.g[0].rect[0]
    circle = document.root.g[0].circle[0]
    ellipse = document.root.g[0].ellipse[0]

    # Actual T01 stable routes, never generic fallbacks on this document.
    plan = schema.projection
    for element, local in ((rect, "rect"), (circle, "circle"), (ellipse, "ellipse")):
        route = plan.resolve_route(f"{{{SVG_NS}}}{local}")
        assert route.generic_reason is None
        assert type(element)._relaxng_route_id_ == route.route_id

    # Spec acceptance example: (2,3,12,5) -> bounds (2,3,12,5), area 60, (14,8) yes, (15,8) no.
    assert rect.local_bounds() == (2, 3, 12, 5)
    assert rect.area() == 60.0
    assert rect.contains_point(14, 8) is True
    assert rect.contains_point(15, 8) is False
    assert rect.contains_point(2, 3) is True
    assert rect.contains_point(1.999, 5) is False

    # Free functions and class methods give identical answers to instance calls.
    assert svg.rectangle_local_bounds(rect) == rect.local_bounds()
    assert svg.rectangle_area(rect) == rect.area()
    assert svg.rectangle_contains_point(rect, 14, 8) is True
    assert svg.rectangle_contains_point(rect, 15, 8) is False
    assert geometry.RectangleMixin.area(rect) == 60.0
    assert geometry.RectangleMixin.local_bounds(rect) == (2.0, 3.0, 12.0, 5.0)
    assert geometry.RectangleMixin.contains_point(rect, 14, 8) is True

    # View access on stable occurrences uses view.node for direct methods.
    view = document.view_at(f"/{{{SVG_NS}}}svg[1]/{{{SVG_NS}}}g[1]/{{{SVG_NS}}}rect[1]")
    assert view.node.area() == 60.0
    assert not hasattr(view, "area")

    # Document method metadata describes the published winners and signatures.
    methods = document.methods_at(f"/{{{SVG_NS}}}svg[1]/{{{SVG_NS}}}g[1]/{{{SVG_NS}}}rect[1]")
    assert [(spec.name, spec.selector.receiver) for spec in methods.operations] == [
        ("area", "direct"),
        ("contains_point", "direct"),
        ("local_bounds", "direct"),
    ]
    area_spec = next(spec for spec in methods.operations if spec.name == "area")
    assert area_spec.validate_arguments({}) == {}
    assert area_spec.validate_result(60.0) == 60.0
    point_spec = next(spec for spec in methods.operations if spec.name == "contains_point")
    assert point_spec.validate_arguments({"x": 14, "y": 8}) == {"x": 14.0, "y": 8.0}
    assert point_spec.validate_result(True) is True

    # Circle: radii, center, bounds, area and closed-boundary containment.
    assert circle.local_bounds() == (42, 32, 16, 16)
    assert circle.area() == math.pi * 64
    assert circle.contains_point(50, 40) is True
    assert circle.contains_point(58, 40) is True
    assert circle.contains_point(58.001, 40) is False
    assert circle.contains_point(50, 48) is True
    assert svg.circle_local_bounds(circle) == circle.local_bounds()
    assert svg.circle_area(circle) == circle.area()
    assert svg.circle_contains_point(circle, 58, 40) is True
    assert geometry.CircleMixin.contains_point(circle, 50, 48) is True

    # Ellipse: rx and ry radii, bounds and closed-boundary containment.
    assert ellipse.local_bounds() == (61, 36, 18, 8)
    assert ellipse.area() == math.pi * 36
    assert ellipse.contains_point(79, 40) is True
    assert ellipse.contains_point(70, 44) is True
    assert ellipse.contains_point(61, 40) is True
    assert ellipse.contains_point(79, 44) is False
    assert ellipse.contains_point(79.001, 40) is False
    assert svg.ellipse_local_bounds(ellipse) == ellipse.local_bounds()
    assert svg.ellipse_area(ellipse) == ellipse.area()
    assert svg.ellipse_contains_point(ellipse, 70, 44) is True
    assert geometry.EllipseMixin.area(ellipse) == math.pi * 36

    # Omitted defaults, rounded rectangles and empty shapes in one grammar parse.
    batch_doc = _parse_shapes(
        schema,
        '<circle id="c" r="2"/><ellipse id="e" rx="3" ry="1"/><rect id="r" width="4" height="2"/>'
        '<rect x="0" y="0" width="20" height="10" rx="4"/>'
        '<rect width="20" height="10" ry="3"/>'
        '<rect width="10" height="40" rx="8" ry="30"/>'
        '<rect width="20" height="20" rx="4" ry="4"/>'
        '<rect width="10" height="6" rx="0" ry="4"/><rect width="10" height="6" rx="4" ry="0"/>'
        '<rect x="3" y="4" width="0" height="5"/><rect x="3" y="4" width="5" height="0"/>'
        '<circle cx="3" cy="4" r="0"/><ellipse cx="3" cy="4" rx="0" ry="4"/>'
        '<ellipse cx="3" cy="4" rx="5" ry="0"/>'
        '<rect x="-5" y="-6" width="2" height="3"/><circle cx="-4" cy="-1" r="2"/>',
    )
    (
        dc,
        de,
        dr,
        lone_rx,
        lone_ry,
        clamped,
        square_round,
        sharp_a,
        sharp_b,
        empty_rect_w,
        empty_rect_h,
        empty_circle,
        empty_ellipse_a,
        empty_ellipse_b,
        neg_pos_rect,
        neg_pos_circle,
    ) = batch_doc.root.children
    assert batch_doc.is_valid

    assert dc.local_bounds() == (-2.0, -2.0, 4.0, 4.0)
    assert de.local_bounds() == (-3.0, -1.0, 6.0, 2.0)
    assert dr.local_bounds() == (0.0, 0.0, 4.0, 2.0)

    assert lone_rx.local_bounds() == (0.0, 0.0, 20.0, 10.0)
    assert lone_rx.area() == pytest.approx(200.0 - (4.0 - math.pi) * 16.0)
    assert lone_rx.contains_point(0, 0) is False
    assert lone_rx.contains_point(0.2, 0.2) is False
    assert lone_rx.contains_point(2, 2) is True
    assert lone_rx.contains_point(4, 0) is True

    assert lone_ry.area() == pytest.approx(200.0 - (4.0 - math.pi) * 9.0)
    assert lone_ry.contains_point(0, 0) is False

    assert clamped.area() == pytest.approx(400.0 - (4.0 - math.pi) * 100.0)
    assert clamped.contains_point(0.5, 0.5) is False
    assert clamped.contains_point(5, 0) is True

    for qx, qy, expected in (
        (0.2, 0.2, False),
        (19.8, 0.2, False),
        (0.2, 19.8, False),
        (19.8, 19.8, False),
        (4, 4, True),
        (16, 4, True),
        (4, 16, True),
        (16, 16, True),
        (0, 4, True),
        (20, 4, True),
        (4, 20, True),
        (20, 10, True),
        (-0.001, 10, False),
        (20.001, 10, False),
        (10, -0.001, False),
        (10, 20.001, False),
    ):
        assert square_round.contains_point(qx, qy) is expected, (qx, qy)

    for sharp in (sharp_a, sharp_b):
        assert sharp.area() == 60.0
        assert sharp.contains_point(0, 0) is True

    assert empty_rect_w.local_bounds() == (3.0, 4.0, 0.0, 5.0)
    assert empty_rect_w.area() == 0.0
    assert empty_rect_w.contains_point(3, 4) is False
    assert empty_rect_h.area() == 0.0
    assert empty_rect_h.contains_point(4, 4) is False

    assert empty_circle.local_bounds() == (3.0, 4.0, 0.0, 0.0)
    assert empty_circle.area() == 0.0
    assert empty_circle.contains_point(3, 4) is False

    for empty_ellipse in (empty_ellipse_a, empty_ellipse_b):
        assert empty_ellipse.area() == 0.0
        assert empty_ellipse.contains_point(3, 4) is False

    assert neg_pos_rect.local_bounds() == (-5.0, -6.0, 2.0, 3.0)
    assert neg_pos_circle.local_bounds() == (-6.0, -3.0, 4.0, 4.0)

    negative_cases = (
        ("rect", 'width="-1" height="2"', "rectangle"),
        ("rect", 'width="2" height="-1"', "rectangle"),
        ("rect", 'width="2" height="2" rx="-0.5"', "rectangle"),
        ("rect", 'width="2" height="2" ry="-0.25"', "rectangle"),
        ("circle", 'r="-1"', "circle"),
        ("ellipse", 'rx="-1" ry="2"', "ellipse"),
        ("ellipse", 'rx="1" ry="-2"', "ellipse"),
    )
    neg_nodes = _parse_shapes(
        schema, "".join(f"<{tag} {attrs}/>" for tag, attrs, _ in negative_cases)
    ).root.children
    assert len(neg_nodes) == len(negative_cases)
    for node, (_, _, prefix) in zip(neg_nodes, negative_cases, strict=True):
        area_fn = getattr(svg, f"{prefix}_area")
        bounds_fn = getattr(svg, f"{prefix}_local_bounds")
        point_fn = getattr(svg, f"{prefix}_contains_point")
        with pytest.raises(ValueError):
            area_fn(node)
        with pytest.raises(ValueError):
            bounds_fn(node)
        with pytest.raises(ValueError):
            point_fn(node, 0, 0)
        with pytest.raises(ValueError):
            node.area()
        with pytest.raises(ValueError):
            node.local_bounds()
        with pytest.raises(ValueError):
            node.contains_point(0, 0)

    # Unit-bearing lengths are unsupported everywhere, including coordinates.
    unit_cases = (
        ("rect", 'width="12px" height="2"', "rectangle"),
        ("rect", 'width="12" height="2cm"', "rectangle"),
        ("rect", 'x="5mm" width="2" height="2"', "rectangle"),
        ("rect", 'width="2" height="2" ry="1pt"', "rectangle"),
        ("circle", 'r="2cm"', "circle"),
        ("circle", 'cx="1em" r="2"', "circle"),
        ("ellipse", 'rx="1%" ry="2"', "ellipse"),
        ("ellipse", 'rx="1" ry="2in"', "ellipse"),
    )
    unit_nodes = _parse_shapes(
        schema, "".join(f"<{tag} {attrs}/>" for tag, attrs, _ in unit_cases)
    ).root.children
    assert len(unit_nodes) == len(unit_cases)
    for node, (_, _, prefix) in zip(unit_nodes, unit_cases, strict=True):
        for fn in (
            getattr(svg, f"{prefix}_area"),
            getattr(svg, f"{prefix}_local_bounds"),
        ):
            with pytest.raises(ValueError):
                fn(node)
        with pytest.raises(ValueError):
            getattr(svg, f"{prefix}_contains_point")(node, 0, 0)

    # Nonfinite lexical inputs (overflow to inf or non-numeric spelling) rejected.
    nf_nodes = _parse_shapes(
        schema,
        '<rect width="1e400" height="2"/><rect x="-1e400" width="2" height="2"/><rect y="nan" width="2" height="2"/>',
    ).root.children
    for node in nf_nodes:
        with pytest.raises(ValueError):
            svg.rectangle_area(node)
        with pytest.raises(ValueError):
            svg.rectangle_local_bounds(node)

    # Nonfinite query points and non-numeric query types.
    plain_rect = _parse_shapes(schema, '<rect width="10" height="10"/>').root.children[0]
    for qx, qy in ((math.nan, 1.0), (1.0, math.nan), (math.inf, 0.0), (0.0, -math.inf)):
        with pytest.raises(ValueError):
            plain_rect.contains_point(qx, qy)
    with pytest.raises(TypeError):
        plain_rect.contains_point("bad", 1.0)

    # Overflowing intermediate/result extents and areas raise explicitly.
    overflow_doc = _parse_shapes(
        schema,
        '<rect width="1e308" height="1e308"/><rect x="1e308" width="1e308" height="1"/>'
        '<circle cx="1e308" r="1e308"/><circle r="1e200"/><ellipse rx="1e200" ry="1e200"/>'
        '<circle cx="0" cy="0" r="1e308"/><ellipse cx="0" cy="0" rx="1e308" ry="1e308"/>',
    )
    (
        huge_area,
        huge_x,
        huge_cx,
        huge_cr,
        huge_er,
        diam_circle,
        diam_ellipse,
    ) = overflow_doc.root.children
    with pytest.raises(ValueError):
        huge_area.area()
    with pytest.raises(ValueError):
        svg.rectangle_area(huge_area)
    with pytest.raises(ValueError):
        huge_x.local_bounds()
    with pytest.raises(ValueError):
        svg.rectangle_contains_point(huge_x, 1e308, 0)
    with pytest.raises(ValueError):
        huge_cx.local_bounds()
    with pytest.raises(ValueError):
        huge_cr.area()
    with pytest.raises(ValueError):
        huge_er.area()
    # 2*r (or 2*rx / 2*ry) overflow even when cx-r and cx+r stay finite.
    with pytest.raises(ValueError):
        svg.circle_local_bounds(diam_circle)
    with pytest.raises(ValueError):
        diam_circle.local_bounds()
    with pytest.raises(ValueError):
        svg.circle_area(diam_circle)
    with pytest.raises(ValueError):
        diam_circle.area()
    with pytest.raises(ValueError):
        diam_circle.contains_point(0.0, 0.0)
    with pytest.raises(ValueError):
        svg.ellipse_local_bounds(diam_ellipse)
    with pytest.raises(ValueError):
        diam_ellipse.local_bounds()
    with pytest.raises(ValueError):
        svg.ellipse_area(diam_ellipse)
    with pytest.raises(ValueError):
        diam_ellipse.area()
    with pytest.raises(ValueError):
        diam_ellipse.contains_point(0.0, 0.0)

    # Ellipse contains_point with huge query coordinate stays well-defined and finite.
    assert ellipse.contains_point(1e308, 40) is False


def test_nested_groups_repeated_rectangles_and_circle_ellipse(svg_cache: Path):
    schema = _compile(svg_cache)
    xml = f"""<svg xmlns="{SVG_NS}" width="120" height="80">
      <g id="outer">
        <g id="inner">
          <rect x="2" y="3" width="12" height="5"/>
          <rect x="20" y="3" width="4" height="4"/>
        </g>
      </g>
      <circle cx="50" cy="40" r="8"/>
      <ellipse cx="70" cy="40" rx="9" ry="4"/>
    </svg>"""
    document = schema.parse(StringIO(xml))
    assert document.is_valid
    outer, circle, ellipse = document.root.children
    inner = outer.g[0]
    rects = inner.rect
    assert len(rects) == 2
    assert [rect.area() for rect in rects] == [60.0, 16.0]
    assert [rect.local_bounds() for rect in rects] == [
        (2.0, 3.0, 12.0, 5.0),
        (20.0, 3.0, 4.0, 4.0),
    ]
    assert circle.area() == math.pi * 64
    assert ellipse.area() == math.pi * 36


def test_geometry_on_lexical_xml_and_test_only_xsd(svg_cache: Path):
    xml = (
        f'<shapes xmlns="{XSD_NS}">'
        '<rect id="a" x="2" y="3" width="12" height="5"/>'
        '<box id="b" x="2" y="3" width="12" height="5"/>'
        '<circle id="c" cx="1" cy="2" r="3"/>'
        '<ellipse id="d" cx="5" cy="6" rx="4" ry="2"/>'
        "</shapes>"
    )
    # Schemaless lexical XML: same free functions and mixin methods via svg_extensions().
    lexical_plain = parse_xml(xml.encode("utf-8"))
    lrect = lexical_plain.root.children[0]
    assert svg.rectangle_area(lrect) == 60.0
    assert svg.rectangle_local_bounds(lrect) == (2, 3, 12, 5)
    assert svg.rectangle_contains_point(lrect, 14, 8) is True
    assert svg.rectangle_contains_point(lrect, 15, 8) is False

    lexical_ext = parse_xml(xml.encode("utf-8"), extensions=svg.svg_extensions())
    # Element names here are in XSD_NS; free functions are namespace-agnostic on attributes.
    lrect2 = lexical_ext.root.children[0]
    assert svg.rectangle_area(lrect2) == 60.0
    assert lexical_attribute(lrect2, "width") == "12"

    # Schemaless SVG-namespace shapes with for_element bindings from svg_extensions().
    sxml = '<svg xmlns="http://www.w3.org/2000/svg"><rect x="2" y="3" width="12" height="5"/><circle cx="50" cy="40" r="8"/><ellipse cx="70" cy="40" rx="9" ry="4"/></svg>'
    sdoc = parse_xml(sxml.encode("utf-8"), extensions=svg.svg_extensions())
    srect, scircle, sellipse = sdoc.root.children
    assert srect.area() == 60.0 and srect.local_bounds() == (2, 3, 12, 5)
    assert srect.contains_point(14, 8) is True and srect.contains_point(15, 8) is False
    assert scircle.area() == math.pi * 64 and scircle.contains_point(58, 40) is True
    assert sellipse.area() == math.pi * 36 and sellipse.contains_point(79, 44) is False

    # Test-only XSD: for_type shares methods with a sibling sharing the XSD type;
    # for_occurrence scopes view methods to the selected element only.
    from pyxsd import Extensions

    type_ext = Extensions()
    type_ext.for_type("RectType", mixin=geometry.RectangleMixin)
    type_ext.for_type("CircleType", mixin=geometry.CircleMixin)
    type_ext.for_type("EllipseType", mixin=geometry.EllipseMixin)
    xschema = Schema.compile(StringIO(TEST_XSD), extensions=type_ext)
    xdoc = xschema.parse(StringIO(xml))
    assert xdoc.report.error_count == 0
    xrect = xdoc.view_at(f"/{{{XSD_NS}}}shapes[1]/{{{XSD_NS}}}rect[1]").node
    xbox = xdoc.view_at(f"/{{{XSD_NS}}}shapes[1]/{{{XSD_NS}}}box[1]").node
    xcircle = xdoc.view_at(f"/{{{XSD_NS}}}shapes[1]/{{{XSD_NS}}}circle[1]").node
    xellipse = xdoc.view_at(f"/{{{XSD_NS}}}shapes[1]/{{{XSD_NS}}}ellipse[1]").node
    assert xrect.area() == 60.0 and xbox.area() == 60.0
    assert xrect.local_bounds() == (2, 3, 12, 5)
    assert xrect.contains_point(14, 8) is True and xrect.contains_point(15, 8) is False
    assert xcircle.area() == math.pi * 9 and xcircle.contains_point(4, 2) is True
    assert xellipse.area() == math.pi * 8 and xellipse.local_bounds() == (1.0, 4.0, 8.0, 4.0)

    # Cross-binding equality: lexical, XSD, and RNG answers all agree.
    rng_schema = _compile(svg_cache)
    rdoc = _parse_shapes(rng_schema, '<rect x="2" y="3" width="12" height="5"/>')
    rrect = rdoc.root.children[0]
    assert (rrect.area(), xrect.area(), srect.area(), svg.rectangle_area(lrect)) == (
        60.0,
        60.0,
        60.0,
        60.0,
    )
    assert rrect.local_bounds() == xrect.local_bounds() == srect.local_bounds() == (2, 3, 12, 5)

    # Occurrence-only XSD selection leaves the XSD-type-sharing sibling without methods.
    occ_ext = Extensions()
    occ_ext.for_occurrence(f"/{{{XSD_NS}}}shapes/{{{XSD_NS}}}rect", mixin=geometry.RectangleMixin)
    xschema_occ = Schema.compile(StringIO(TEST_XSD), extensions=occ_ext)
    xdoc_occ = xschema_occ.parse(StringIO(xml))
    rect_view = xdoc_occ.view_at(f"/{{{XSD_NS}}}shapes[1]/{{{XSD_NS}}}rect[1]")
    box_view = xdoc_occ.view_at(f"/{{{XSD_NS}}}shapes[1]/{{{XSD_NS}}}box[1]")
    assert rect_view.area() == 60.0
    assert rect_view.contains_point(14, 8) is True
    assert not hasattr(box_view, "area")
    assert not hasattr(xdoc_occ.view_at(f"/{{{XSD_NS}}}shapes[1]/{{{XSD_NS}}}rect[1]").node, "area")

    # Omitted defaults on lexical XML (no schema defaults applied).
    for xml_piece, prefix in (
        ("<rect/>", "rectangle"),
        ("<circle/>", "circle"),
        ("<ellipse/>", "ellipse"),
    ):
        node = parse_xml(xml_piece.encode("ascii")).root
        assert getattr(svg, f"{prefix}_local_bounds")(node) == (0.0, 0.0, 0.0, 0.0)
        assert getattr(svg, f"{prefix}_area")(node) == 0.0
        assert getattr(svg, f"{prefix}_contains_point")(node, 0, 0) is False

    # Edit and revalidate lifecycle on the family RELAX NG schema.
    edit_doc = _parse_shapes(rng_schema, '<rect x="2" y="3" width="12" height="5"/>')
    er = edit_doc.root.children[0]
    assert er.area() == 60.0
    er.set_attribute("width", "24")
    assert svg.rectangle_area(er) == 120.0
    assert edit_doc.validation.current is False
    refreshed = edit_doc.revalidate()
    assert refreshed.is_valid
    assert refreshed.root.children[0].area() == 120.0
    assert svg.rectangle_area(refreshed.root.children[0]) == 120.0

    # Family extension builder also works through public pyxsd.relaxng.compile.
    local_grammar_ns = f"""<grammar xmlns="http://relaxng.org/ns/structure/1.0">
      <start><element name="rect" ns="{SVG_NS}">
        <attribute name="x"><text/></attribute>
        <attribute name="y"><text/></attribute>
        <attribute name="width"><text/></attribute>
        <attribute name="height"><text/></attribute>
        <empty/>
      </element></start>
    </grammar>"""
    local_schema = compile_relaxng(StringIO(local_grammar_ns), extensions=svg.svg_extensions())
    assert not local_schema.report.has_errors
    ldoc = local_schema.parse(
        StringIO('<rect xmlns="http://www.w3.org/2000/svg" x="2" y="3" width="12" height="5"/>')
    )
    assert ldoc.is_valid
    assert ldoc.root.area() == 60.0
