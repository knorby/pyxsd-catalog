import math

import pytest

from pyxsd import ExtensionPolicy
from pyxsd.catalog import Catalog, ExtensionGrant
from pyxsd.operation_service import call_operation, describe_operations
from pyxsd.schemaless import parse_xml
from pyxsd_catalog import svg

NS = "http://www.w3.org/2000/svg"


def test_svg2_lexical_methods():
    document = parse_xml(
        f'<svg xmlns="{NS}"><path d="M0 0A5 5 0 0 1 10 0" pathLength="1"/></svg>'.encode(),
        extensions=svg.svg2_extensions(),
    )
    node = document.view_at(f"/{{{NS}}}svg").children[0].node
    assert node.total_length() == pytest.approx(5 * math.pi)
    assert node.point_at_length(100) == (10, 0)
    assert node.as_path() == svg.as_path(node)
    assert not hasattr(node, "area")
    with pytest.raises(ValueError, match="rect, circle or ellipse"):
        svg.area(node)


def test_explicit_grant_and_point_operation():
    target = "catalog:pyxsd-catalog/format/svg@1"
    key = "pyxsd-catalog:svg2@1"
    policy = ExtensionPolicy(collections=(key,))
    base = Catalog.discover()
    assert not base.extension_index.defaults_for(target)
    grant = ExtensionGrant(
        base, key, entry_point_value="pyxsd_catalog.svg.extensions:svg2_extensions"
    )
    catalog = Catalog.discover(extension_grants=(grant,))
    builder = catalog.extensions_for(target, binding="xml", extension_policy=policy)
    document = parse_xml(
        f'<svg xmlns="{NS}"><path d="M0 0 H10 M100 0 H110"/></svg>'.encode(),
        extensions=builder,
    )
    selection = f"/{{{NS}}}svg[1]/{{{NS}}}path[1]"
    node = document.view_at(selection).node
    assert node.path_data() == "M0.0 0.0 L10.0 0.0 M100.0 0.0 L110.0 0.0"
    descriptor = next(
        operation
        for operation in describe_operations(document, selection=selection).operations
        if operation.name == "point_at_length"
    )
    result = call_operation(
        document, descriptor.operation_id, {"distance": 11}, selection=selection
    )
    assert result.items[0].value == [101, 0]
    assert node.point_at_length(10) == (10, 0)


def test_svg_collection_matrix():
    for supplier, has_rules in ((svg.svg_extensions, True), (svg.svg2_extensions, False)):
        description = supplier().describe()
        assert bool(description.rules) is has_rules
        assert {operation.selector.arguments[0] for operation in description.operations} == {
            f"{{{NS}}}{name}"
            for name in ("circle", "ellipse", "line", "path", "polygon", "polyline", "rect")
        }
        assert {operation.name for operation in description.operations} >= {
            "area",
            "contains_point",
            "local_bounds",
            "path_data",
            "point_at_length",
            "total_length",
        }
