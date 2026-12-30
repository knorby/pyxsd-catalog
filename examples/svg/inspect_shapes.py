"""Offline SVG Tiny 1.2 geometry, operation, and additive-rule tour.

Compiles the pinned W3C SVG Tiny 1.2 grammar through ``Catalog.schema_source``
from an already verified local cache (``compile()`` is offline by default),
never downloads a grammar, and never imports or invokes a renderer. The family
extension collection is selected explicitly with ``extensions="declared"``
under a host grant; the grammar-only tour (``--extension-validation off
--operations off``) binds no mixin and no rule and needs no grant. Prints one
ASCII-safe JSON summary on stdout.
"""

from __future__ import annotations

import argparse
import json
import sys
from io import BytesIO, StringIO
from pathlib import Path
from typing import Any

from pyxsd import ExtensionPolicy, Extensions, Schema, operation
from pyxsd.catalog import Catalog, ExtensionGrant
from pyxsd.nodes import expanded_name
from pyxsd.operation_service import call_operation, describe_operations
from pyxsd.relaxng import compile as compile_relaxng
from pyxsd.schemaless import parse_xml
from pyxsd.xlink import XLINK_NS
from pyxsd_catalog import svg
from pyxsd_catalog.svg import geometry
from pyxsd_catalog.svg.references import SVG_NAMESPACE

__all__ = ["main"]

SCHEMA_ID = "catalog:pyxsd-catalog/schema/svg-tiny-1.2@1"
RESOURCE_ID = "catalog:pyxsd-catalog/resource/svg-tiny-1.2@2008-12-22"
COLLECTION_KEY = "pyxsd-catalog:svg@1"
ENTRY_VALUE = "pyxsd_catalog.svg.extensions:svg_extensions"
POINT_OP_ID = f"{COLLECTION_KEY}#operation:direct:contains_point"
DIRECT_AREA_OP_ID = f"{COLLECTION_KEY}#operation:direct:area"
INNER_RECTS_PATH = (
    f"/{{{SVG_NAMESPACE}}}svg/{{{SVG_NAMESPACE}}}g/{{{SVG_NAMESPACE}}}g/{{{SVG_NAMESPACE}}}rect"
)

CYCLE_XML = (
    f'<svg xmlns="{SVG_NAMESPACE}" xmlns:xlink="{XLINK_NS}" width="120" height="80" '
    'viewBox="0 0 120 80"><g id="a"><rect x="4" y="4" width="12" height="12"/>'
    '<use xlink:href="#b"/></g>'
    '<g id="b"><circle cx="40" cy="40" r="6"/>'
    '<use xlink:href="#a"/></g></svg>'
).encode("ascii")

# An ambiguous synthetic grammar: `rect` occurs under two element definitions,
# so no stable direct route class exists and the family methods answer on the
# generic `XmlView` receiver only (`fallback="view"`).
AMBIGUOUS_RNG = f"""<grammar xmlns="http://relaxng.org/ns/structure/1.0" ns="{SVG_NAMESPACE}">
  <start><element name="doc">
    <element name="left"><element name="rect"><ref name="ra"/><empty/></element></element>
    <element name="right">
      <element name="rect">
        <ref name="ra"/>
        <choice><data datatypeLibrary="http://www.w3.org/2001/XMLSchema-datatypes" type="integer"/>
        <element name="nested"><empty/></element></choice>
      </element>
    </element>
  </element></start>
  <define name="ra">
    <attribute name="x"><text/></attribute><attribute name="y"><text/></attribute>
    <attribute name="width"><text/></attribute><attribute name="height"><text/></attribute>
  </define>
</grammar>"""

XSD_NS = "urn:example:svg-shapes"
TEST_XSD = f"""<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:tns="{XSD_NS}" targetNamespace="{XSD_NS}" elementFormDefault="qualified">
  <xs:complexType name="RectType">
    <xs:attribute name="x" type="xs:string"/><xs:attribute name="y" type="xs:string"/>
    <xs:attribute name="width" type="xs:string"/><xs:attribute name="height" type="xs:string"/>
    <xs:attribute name="rx" type="xs:string"/><xs:attribute name="ry" type="xs:string"/>
  </xs:complexType>
  <xs:element name="shapes"><xs:complexType><xs:choice minOccurs="0" maxOccurs="unbounded">
    <xs:element name="rect" type="tns:RectType"/><xs:element name="box" type="tns:RectType"/>
  </xs:choice></xs:complexType></xs:element>
</xs:schema>"""
SHAPES_XML = (
    f'<shapes xmlns="{XSD_NS}"><rect x="2" y="3" width="12" height="5"/>'
    '<box x="2" y="3" width="12" height="5"/></shapes>'
)


class _PrivateRectArea(geometry.RectangleMixin):
    __slots__ = ()

    @operation
    def area(self) -> float:
        """Return doubled enclosed area for one private selection.

        :example: area()
        """
        return 2.0 * svg.rectangle_area(self)


def _walk_at(node: Any, current: str, rows: list[tuple[str, Any]]) -> None:
    """Collect ``(path, node)`` rows in document order through public names."""
    rows.append((current, node))
    counts: dict[str, int] = {}
    for child in node.children:
        child_name = expanded_name(child)
        counts[child_name] = counts.get(child_name, 0) + 1
        _walk_at(child, f"{current}/{child_name}[{counts[child_name]}]", rows)


def _walk(doc: Any) -> list[tuple[str, Any]]:
    root = doc.root
    rows: list[tuple[str, Any]] = []
    _walk_at(root, f"/{expanded_name(root)}[1]", rows)
    return rows


def _local_name(node: Any) -> str:
    name = expanded_name(node)
    namespace, local = name[1:].rsplit("}", 1) if name.startswith("{") else ("", name)
    return local if namespace == SVG_NAMESPACE else ""


def _shape_values(
    node: Any, local: str
) -> tuple[tuple[float, ...], float, bool, bool, list[float]]:
    if local == "rect":
        bounds = svg.rectangle_local_bounds(node)
        area = svg.rectangle_area(node)
        point_fn = svg.rectangle_contains_point
    elif local == "circle":
        bounds = svg.circle_local_bounds(node)
        area = svg.circle_area(node)
        point_fn = svg.circle_contains_point
    else:
        bounds = svg.ellipse_local_bounds(node)
        area = svg.ellipse_area(node)
        point_fn = svg.ellipse_contains_point
    inside = [bounds[0] + bounds[2] / 2.0, bounds[1] + bounds[3] / 2.0]
    outside = [bounds[0] + bounds[2] + 1.0, bounds[1] + bounds[3] + 1.0]
    has_method = hasattr(node, "area")
    computed_area = node.area() if has_method else area
    inside_hit = node.contains_point(*inside) if has_method else point_fn(node, *inside)
    outside_hit = point_fn(node, *outside)
    return tuple(bounds), computed_area, inside_hit, outside_hit, inside


def _finding_dict(issue: Any) -> dict[str, Any]:
    loc = issue.location
    return {
        "code": issue.code,
        "message": issue.message,
        "details": dict(issue.details or {}),
        "location": (
            {
                "path": [{"name": s.name, "index": s.index} for s in (loc.path or ())],
                "attribute": loc.attribute,
            }
            if loc is not None
            else None
        ),
        "location_precision": issue.location_precision,
    }


def _cycle_summary(doc: Any) -> dict[str, Any]:
    validation = doc.validation
    annotations = [
        _finding_dict(i)
        for i in validation.report
        if i.phase == "extension" and i.details and i.details.get("status") == "finding"
    ]
    return {
        "base_valid": validation.base_valid,
        "rules_valid": validation.rules_valid,
        "effective_valid": validation.effective_valid,
        "status": validation.status,
        "annotations": annotations,
    }


def _location(location: Any) -> dict[str, Any]:
    return {
        "path": [{"name": s.name, "index": s.index} for s in (location.path or ())],
        "attribute": location.attribute,
    }


def _batch_rects(
    doc: Any, inner_nodes: list[Any], inner_paths: list[str], operations_off: bool
) -> dict[str, Any]:
    values: list[Any] = []
    errors: list[str | None] = []
    locations: list[dict[str, Any]] = []
    if not operations_off and inner_nodes:
        batch = call_operation(
            doc, POINT_OP_ID, {"x": 10, "y": 50}, selection=INNER_RECTS_PATH, many=True
        )
        for item in batch.items:
            values.append(item.value)
            errors.append(item.error.code if item.error else None)
            locations.append(_location(item.location))
    else:
        for node, path in zip(inner_nodes, inner_paths, strict=True):
            values.append(svg.rectangle_contains_point(node, 10, 50))
            errors.append(None)
            locations.append(_location(doc.view_at(path).location))
    return {"values": values, "errors": errors, "locations": locations}


def _direct_vs_view(doc: Any, plate_node: Any, plate_path: str) -> dict[str, Any]:
    generic_schema = compile_relaxng(StringIO(AMBIGUOUS_RNG), extensions=svg.svg_extensions())
    generic_doc = generic_schema.parse(
        StringIO(
            f'<doc xmlns="{SVG_NAMESPACE}"><left><rect x="2" y="3" width="12" height="5"/></left>'
            '<right><rect x="2" y="3" width="12" height="5">1</rect></right></doc>'
        )
    )
    right_path = (
        f"/{{{SVG_NAMESPACE}}}doc[1]/{{{SVG_NAMESPACE}}}right[1]/{{{SVG_NAMESPACE}}}rect[1]"
    )
    generic_node = generic_doc.view_at(right_path).node
    generic_view = generic_doc.view_at(right_path)
    right_ops = describe_operations(generic_doc, selection=right_path).operations
    view_area_id = next(
        op.operation_id for op in right_ops if op.name == "area" and op.selector.receiver == "view"
    )
    direct_on_generic = call_operation(generic_doc, DIRECT_AREA_OP_ID, {}, selection=right_path)
    view_call = call_operation(generic_doc, view_area_id, {}, selection=right_path)

    occ_ext = Extensions()
    occ_ext.for_occurrence(f"/{{{XSD_NS}}}shapes/{{{XSD_NS}}}rect", mixin=geometry.RectangleMixin)
    occ_doc = Schema.compile(StringIO(TEST_XSD), extensions=occ_ext).parse(StringIO(SHAPES_XML))
    rect_view = occ_doc.view_at(f"/{{{XSD_NS}}}shapes[1]/{{{XSD_NS}}}rect[1]")
    box_view = occ_doc.view_at(f"/{{{XSD_NS}}}shapes[1]/{{{XSD_NS}}}box[1]")
    return {
        "direct_node_has_area": hasattr(plate_node, "area"),
        "direct_view_wrapper_has_area": hasattr(doc.view_at(plate_path), "area"),
        "generic_node_has_area": hasattr(generic_node, "area"),
        "generic_view_area": generic_view.area(),
        "generic_direct_error_code": (
            direct_on_generic.items[0].error.code if direct_on_generic.items[0].error else None
        ),
        "generic_view_id_value": view_call.items[0].value,
        "occurrence_xsd_view_area": rect_view.area(),
        "occurrence_xsd_sibling_has_area": hasattr(box_view, "area"),
    }


def _other_models() -> dict[str, Any]:
    """The family functions are ordinary Python over any bound document model."""
    sxml = '<svg xmlns="http://www.w3.org/2000/svg"><rect x="2" y="3" width="12" height="5"/></svg>'
    sdoc = parse_xml(sxml.encode("ascii"), extensions=svg.svg_extensions())
    srect = sdoc.root.children[0]
    type_ext = Extensions()
    type_ext.for_type("RectType", mixin=geometry.RectangleMixin)
    xdoc = Schema.compile(StringIO(TEST_XSD), extensions=type_ext).parse(StringIO(SHAPES_XML))
    xrect = xdoc.view_at(f"/{{{XSD_NS}}}shapes[1]/{{{XSD_NS}}}rect[1]").node
    xbox = xdoc.view_at(f"/{{{XSD_NS}}}shapes[1]/{{{XSD_NS}}}box[1]").node
    return {
        "schemaless_area": svg.rectangle_area(srect),
        "schemaless_direct_area": srect.area(),
        "xsd_sibling_areas": [xrect.area(), xbox.area()],
    }


def _geometry_only(args: argparse.Namespace) -> bool:
    """Return whether the grammar-only policy is selected."""
    return args.extension_validation == "off" and args.operations == "off"


def _compile_selection(
    args: argparse.Namespace, extensions: Any = None
) -> tuple[Any, ExtensionPolicy | str]:
    """Return the ``(extensions, extension_policy)`` pair for one request.

    The grammar-only policy compiles with no extension selection at all; every
    other policy selects the catalog's declared default (``"declared"``) or the
    caller-supplied private builder.
    """
    if _geometry_only(args):
        return None, "off"
    policy = ExtensionPolicy(
        operations=args.operations, extension_validation=args.extension_validation
    )
    return ("declared" if extensions is None else extensions), policy


def _compile(args: argparse.Namespace, *, extensions: Any = None, fresh: bool = True) -> Any:
    """Compile the declared schema offline under the selected extension policy."""
    base = Catalog.discover()
    grants = (
        ()
        if not args.trust_svg
        else (ExtensionGrant(base, COLLECTION_KEY, entry_point_value=ENTRY_VALUE),)
    )
    catalog = Catalog.discover(extension_grants=grants)
    selected, policy = _compile_selection(args, extensions)
    source = catalog.schema_source(SCHEMA_ID, cache_root=args.cache_root)
    return source.compile(extensions=selected, extension_policy=policy, fresh=fresh)


def build_summary(args: argparse.Namespace) -> dict[str, Any]:
    """Compile offline from the verified cache and compute the JSON summary."""
    if args.write_cycle is not None:
        cycle_target = Path(args.write_cycle)
        cycle_target.parent.mkdir(parents=True, exist_ok=True)
        cycle_target.write_bytes(CYCLE_XML)

    schema = _compile(args)
    data = Path(args.input).read_bytes()
    doc = schema.parse(BytesIO(data))

    rows = _walk(doc)
    inner_prefix = f"/{{{SVG_NAMESPACE}}}svg[1]/{{{SVG_NAMESPACE}}}g[1]/{{{SVG_NAMESPACE}}}g[1]/"
    shapes: list[dict[str, Any]] = []
    inner_nodes: list[Any] = []
    inner_paths: list[str] = []
    for path, node in rows:
        local = _local_name(node)
        if local not in ("rect", "circle", "ellipse"):
            continue
        bounds, area, inside, outside, probe = _shape_values(node, local)
        shapes.append(
            {
                "id": node.attributes.get("id"),
                "kind": local,
                "path": path,
                "bounds": list(bounds),
                "area": area,
                "contains_point": inside,
                "contains_outside": outside,
                "probe_point": probe,
            }
        )
        if path.startswith(inner_prefix) and local == "rect":
            inner_nodes.append(node)
            inner_paths.append(path)

    first_rect_path, plate_node = next((p, n) for p, n in rows if _local_name(n) == "rect")

    edit_doc = schema.parse(BytesIO(data))
    edit_plate = next(n for _p, n in _walk(edit_doc) if _local_name(n) == "rect")
    area_before = svg.rectangle_area(edit_plate)
    edit_plate.set_attribute("width", "50")
    current_after_edit = bool(edit_doc.interpretations_current)
    revalidated = edit_doc.revalidate()
    revalidated_plate = next(n for _p, n in _walk(revalidated) if _local_name(n) == "rect")

    validation = doc.validation
    policy = validation.policy
    geometry_only = _geometry_only(args)
    if geometry_only:
        override = {"default_area": None, "private_area": None, "default_after_private_area": None}
    else:
        # A private builder passed to the generic source compiles only that
        # selection; it is never registered globally and bypasses the shared cache.
        private_ext = svg.svg_extensions()
        private_ext.for_element(f"{{{SVG_NAMESPACE}}}rect", fallback="view", mixin=_PrivateRectArea)
        private_doc = _compile(args, extensions=private_ext).parse(BytesIO(data))
        private_area = private_doc.view_at(first_rect_path).node.area()
        default_area = (
            _compile(args, fresh=False).parse(BytesIO(data)).view_at(first_rect_path).node.area()
        )
        after_private_default = (
            _compile(args, fresh=False).parse(BytesIO(data)).view_at(first_rect_path).node.area()
        )
        override = {
            "default_area": default_area,
            "private_area": private_area,
            "default_after_private_area": after_private_default,
        }

    cycle_doc = schema.parse(BytesIO(CYCLE_XML))
    return {
        "schema_id": SCHEMA_ID,
        "resource_id": RESOURCE_ID,
        "methods_bound": hasattr(plate_node, "area"),
        "base_valid": validation.base_valid,
        "rules_valid": validation.rules_valid,
        "effective_valid": validation.effective_valid,
        "status": validation.status,
        "policy": {
            "operations": policy.operations,
            "extension_validation": policy.extension_validation,
        },
        "shapes": shapes,
        "rect_batch": _batch_rects(doc, inner_nodes, inner_paths, geometry_only),
        "direct_vs_view": _direct_vs_view(doc, plate_node, first_rect_path),
        "models": _other_models(),
        "edit_revalidate": {
            "area_before": area_before,
            "area_after": svg.rectangle_area(revalidated_plate),
            "interpretations_current_after_edit": current_after_edit,
            "revalidated_valid": revalidated.is_valid,
        },
        "private_override": override,
        "cycle": _cycle_summary(cycle_doc),
    }


def main(argv: list[str] | None = None) -> int:
    """Run the offline geometry inspection and print one JSON document."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", default=str(Path(__file__).resolve().with_name("drawing.svg")))
    parser.add_argument("--cache-root", default=".cache")
    parser.add_argument(
        "--extension-validation", choices=("off", "report", "enforce"), default="report"
    )
    parser.add_argument("--operations", choices=("off", "auto"), default="auto")
    parser.add_argument(
        "--trust-svg",
        action="store_true",
        help="grant the declared SVG collection for this process (required with report/enforce)",
    )
    parser.add_argument(
        "--write-cycle", default=None, metavar="PATH", help="also write the demo cycle SVG to PATH"
    )
    args = parser.parse_args(argv)
    if args.extension_validation != "off" and not args.trust_svg:
        print(
            "report/enforce selects the declared SVG collection and needs --trust-svg "
            "(the host grant is never implied by a manifest)",
            file=sys.stderr,
        )
        return 2
    summary = build_summary(args)
    print(json.dumps(summary, sort_keys=True, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
