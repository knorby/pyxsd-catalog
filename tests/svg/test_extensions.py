"""SVG extension registration, catalog activation, policy and receiver IDs."""

from __future__ import annotations

import shutil
import tempfile
from io import StringIO
from pathlib import Path

import pytest

from pyxsd import ExtensionPolicy, Extensions, HttpClientTransport, operation
from pyxsd.catalog import Catalog, CatalogDefinitionError, ExtensionGrant
from pyxsd.operation_service import call_operation, describe_operations
from pyxsd.relaxng import RelaxNGElement
from pyxsd.relaxng import compile as compile_relaxng
from pyxsd_catalog import svg
from pyxsd_catalog.svg import geometry

SVG_NS = "http://www.w3.org/2000/svg"
NAMESPACE = "pyxsd-catalog"
SCHEMA_REF = f"catalog:{NAMESPACE}/schema/svg-tiny-1.2@1"
COLLECTION_KEY = f"{NAMESPACE}:svg@1"
COLLECTION_NAME = f"{NAMESPACE}:svg"
ENTRY_VALUE = "pyxsd_catalog.svg.extensions:svg_extensions"
RECT_PATH = f"/{{{SVG_NS}}}svg[1]/{{{SVG_NS}}}g[1]/{{{SVG_NS}}}rect[1]"

# Two rect contexts: left/rect is a unique route; right/rect has a semantic
# fallback choice of scalar or element content, so it is a generic occurrence.
AMBIGUOUS_GRAMMAR = """<grammar xmlns="http://relaxng.org/ns/structure/1.0" ns="http://www.w3.org/2000/svg">
  <start>
    <element name="doc">
      <element name="left"><element name="rect"><ref name="rattrs"/><empty/></element></element>
      <element name="right">
        <element name="rect">
          <ref name="rattrs"/>
          <choice>
            <data datatypeLibrary="http://www.w3.org/2001/XMLSchema-datatypes" type="integer"/>
            <element name="nested"><empty/></element>
          </choice>
        </element>
      </element>
    </element>
  </start>
  <define name="rattrs">
    <attribute name="x"><text/></attribute>
    <attribute name="y"><text/></attribute>
    <attribute name="width"><text/></attribute>
    <attribute name="height"><text/></attribute>
  </define>
</grammar>
"""


def _trusted_catalog() -> Catalog:
    base = Catalog.discover()
    grant = ExtensionGrant(base, COLLECTION_KEY, entry_point_value=ENTRY_VALUE)
    return Catalog.discover(extension_grants=(grant,))


def _source(cache: Path):
    return _trusted_catalog().schema_source(SCHEMA_REF, cache_root=cache)


def _compile(
    cache: Path,
    *,
    extensions: object = "declared",
    extension_policy: object = None,
    fresh: bool = False,
):
    return _source(cache).compile(
        extensions=extensions,
        extension_policy=extension_policy,
        fresh=fresh,
    )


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


def _sample_doc(schema: object):
    xml = f"""<svg xmlns="{SVG_NS}" width="100" height="80">
      <g id="shapes"><rect x="2" y="3" width="12" height="5"/><circle cx="50" cy="40" r="8"/><ellipse cx="70" cy="40" rx="9" ry="4"/></g>
    </svg>"""
    return schema.parse(StringIO(xml))


def test_svg_extensions_returns_fresh_layout_neutral_builder():
    first = svg.svg_extensions()
    second = svg.svg_extensions()
    assert type(first) is Extensions
    assert first is not second
    snapshot = first.snapshot("rng")
    assert all(origin == (COLLECTION_NAME, "1") for origin in snapshot._origins)
    fallback_args = {
        entry.selector.arguments
        for entry in snapshot.registrations
        if entry.selector.kind == "for_element"
    }
    assert fallback_args == {
        (f"{{{SVG_NS}}}rect", "view"),
        (f"{{{SVG_NS}}}circle", "view"),
        (f"{{{SVG_NS}}}ellipse", "view"),
        (f"{{{SVG_NS}}}line", "view"),
        (f"{{{SVG_NS}}}path", "view"),
        (f"{{{SVG_NS}}}polygon", "view"),
        (f"{{{SVG_NS}}}polyline", "view"),
    }
    for mixin in (geometry.TinyAreaMixin, geometry.TinyGeometryMixin):
        assert mixin.__dict__["__slots__"] == ()
        assert "__init__" not in mixin.__dict__
        assert "__pyxsd_validate__" not in mixin.__dict__

    described = first.describe()
    assert {rule.local_id for rule in described.rules} == {"negative-dimensions", "circular-use"}
    assert len(described.rules) == 4
    local_rules = [r for r in described.rules if r.local_id == "negative-dimensions"]
    assert len(local_rules) == 3
    assert all(r.requires == "lexical" and r.selector is not None for r in local_rules)
    assert len({r.selector for r in local_rules}) == 3
    assert {r.selector.arguments[0] for r in local_rules if r.selector is not None} == {
        f"{{{SVG_NS}}}rect",
        f"{{{SVG_NS}}}circle",
        f"{{{SVG_NS}}}ellipse",
    }
    rule_cycle = next(r for r in described.rules if r.local_id == "circular-use")
    assert rule_cycle.requires == "typed"
    assert rule_cycle.selector is None
    assert {spec.name for spec in described.operations} == {
        "area",
        "contains_point",
        "local_bounds",
        "path_data",
        "point_at_length",
        "total_length",
    }
    assert len(described.operations) == 38
    # Authored receiver spelling is direct; fallback="view" is an argument flag.
    assert all(spec.selector.receiver == "direct" for spec in described.operations)
    assert all(member.selector.receiver == "direct" for member in described.members)

    # Mutating one builder never changes a later fresh builder.
    extra = Extensions()
    extra.for_element("other", mixin=geometry.TinyAreaMixin)
    first.include(extra)
    assert len(svg.svg_extensions().describe().selectors) == len(second.describe().selectors)


def test_family_defaults_off_and_policy_matrix(svg_cache: Path):
    default_schema = _compile(svg_cache)
    doc = _sample_doc(default_schema)
    rect = doc.root.g[0].rect[0]
    assert rect.area() == 60.0
    assert doc.is_valid and doc.report.error_count == 0
    assert doc.validation.policy.operations == "auto"
    assert doc.validation.policy.extension_validation == "report"
    assert doc.validation.base_valid is True

    grammar_only = _source(svg_cache).compile()
    assert grammar_only is not default_schema
    grammar_doc = _sample_doc(grammar_only)
    assert not hasattr(grammar_doc.root.g[0].rect[0], "area")
    assert grammar_doc.validation.status == "disabled"

    off_schema = _compile(svg_cache, extension_policy="off")
    assert off_schema is not default_schema
    off_doc = _sample_doc(off_schema)
    assert not hasattr(off_doc.root.g[0].rect[0], "area")
    assert not hasattr(off_doc.view_at(RECT_PATH), "area")
    assert off_doc.validation.status == "disabled"
    assert off_doc.report.error_count == 0

    # Policy-level operations=off keeps explicit Python methods callable, but no external calls.
    ops_off_policy = ExtensionPolicy(operations="off", extension_validation="report")
    ops_off_schema = _compile(svg_cache, extension_policy=ops_off_policy)
    ops_doc = _sample_doc(ops_off_schema)
    assert ops_doc.root.g[0].rect[0].area() == 60.0
    assert describe_operations(ops_doc).operations == ()
    assert ops_doc.validation.policy.operations == "off"
    with pytest.raises(ValueError):
        call_operation(
            ops_doc,
            f"{COLLECTION_KEY}#operation:direct:area",
            {},
            selection=RECT_PATH,
        )

    # extension_validation=off keeps methods and disables rule execution.
    rules_off_schema = _compile(
        svg_cache,
        extension_policy=ExtensionPolicy(operations="auto", extension_validation="off"),
    )
    cycle_doc = rules_off_schema.parse(
        StringIO(
            f'<svg xmlns="{SVG_NS}" xmlns:xlink="http://www.w3.org/1999/xlink" width="10" height="10">'
            '<g id="a"><use xlink:href="#b"/></g><g id="b"><use xlink:href="#a"/></g></svg>'
        )
    )
    assert cycle_doc.report.error_count == 0
    assert cycle_doc.validation.status == "disabled"
    assert cycle_doc.validation.rules_valid is None
    assert not cycle_doc.validation.report.issues
    assert cycle_doc.validation.matched_count == 0

    with pytest.raises(TypeError):
        _source(svg_cache).compile(extension_policy="bogus")
    with pytest.raises(TypeError):
        _source(svg_cache).compile(extension_policy=123)
    with pytest.raises(TypeError):
        _source(svg_cache).compile(extensions=object())


def test_cache_partition_fresh_and_private_builder_bypass(svg_cache: Path, tmp_path: Path):
    base = _compile(svg_cache)
    assert _compile(svg_cache) is base
    off1 = _compile(svg_cache, extension_policy="off")
    off2 = _compile(svg_cache, extension_policy="off")
    assert off1 is off2 and off1 is not base

    enforce_policy = ExtensionPolicy(extension_validation="enforce")
    enf1 = _compile(svg_cache, extension_policy=enforce_policy)
    enf2 = _compile(svg_cache, extension_policy=enforce_policy)
    assert enf1 is enf2 and enf1 is not base and enf1 is not off1
    assert _compile(svg_cache) is base

    fresh1 = _compile(svg_cache, fresh=True)
    fresh2 = _compile(svg_cache, fresh=True)
    assert fresh1 is not fresh2 and fresh1 is not base
    assert _sample_doc(fresh1).root.g[0].rect[0].area() == 60.0
    assert _sample_doc(fresh2).root.g[0].rect[0].area() == 60.0
    assert _compile(svg_cache) is fresh2

    # Distinct cache roots partition the process cache too.
    other_root = tmp_path / "other-cache"
    shutil.copytree(svg_cache, other_root)
    other_schema = _compile(other_root)
    assert other_schema is not base
    assert _compile(other_root) is other_schema

    # Private builders always bypass the shared process cache.
    private_builder = svg.svg_extensions()
    p1 = _compile(svg_cache, extensions=private_builder)
    p2 = _compile(svg_cache, extensions=private_builder)
    assert p1 is not p2 and p1 is not fresh2
    assert _sample_doc(p1).root.g[0].rect[0].area() == 60.0
    assert _compile(svg_cache) is fresh2


class _PrivateRect(geometry.TinyAreaMixin):
    __slots__ = ()

    @operation
    def area(self) -> float:
        """Return doubled enclosed area for a private selection.

        :example: area()
        """
        return 2.0 * svg.area(self, profile="tiny")


class _PlainOverride(geometry.TinyAreaMixin):
    __slots__ = ()

    def area(self) -> float:
        return 999.0


def test_private_override_and_undecorated_hiding(svg_cache: Path):
    private = svg.svg_extensions()
    private.for_element(f"{{{SVG_NS}}}rect", fallback="view", mixin=_PrivateRect)
    private_schema = _compile(svg_cache, extensions=private)
    pdoc = _sample_doc(private_schema)
    assert pdoc.root.g[0].rect[0].area() == 120.0
    assert pdoc.root.g[0].circle[0].area() != 120.0
    default_doc = _sample_doc(_compile(svg_cache))
    assert default_doc.root.g[0].rect[0].area() == 60.0

    hiding = svg.svg_extensions()
    hiding.for_element(f"{{{SVG_NS}}}rect", mixin=_PlainOverride)
    hide_schema = _compile(svg_cache, extensions=hiding)
    hdoc = _sample_doc(hide_schema)
    hrect = hdoc.root.g[0].rect[0]
    assert hrect.area() == 999.0
    ops = describe_operations(hdoc, selection=RECT_PATH).operations
    assert {spec.name for spec in ops} == {
        "local_bounds",
        "contains_point",
        "path_data",
        "point_at_length",
        "total_length",
    }


def test_generic_catalog_defaults_off_ungranted_and_private_override(svg_cache: Path):
    catalog = _trusted_catalog()
    methods = catalog.methods_for(SCHEMA_REF)
    assert methods.operations
    assert all(
        spec.operation_id == f"{COLLECTION_KEY}#operation:direct:{spec.name}"
        for spec in methods.operations
    )

    builder = catalog.extensions_for(SCHEMA_REF)
    doc = _sample_doc(_compile(svg_cache, extensions=builder))
    assert doc.root.g[0].rect[0].area() == 60.0
    assert doc.validation.policy.extension_validation == "report"

    # Catalog "off" preset selects no family mixins or rules.
    off_builder = catalog.extensions_for(SCHEMA_REF, extension_policy="off")
    off_doc = _sample_doc(_compile(svg_cache, extensions=off_builder, extension_policy="off"))
    assert not hasattr(off_doc.root.g[0].rect[0], "area")
    assert off_doc.validation.status == "disabled"

    # Without host grant, metadata still inspects and never activates family code.
    ungranted = Catalog.discover()
    claims_only = ungranted.extension_selection(SCHEMA_REF)
    assert any(claim.advertised and not claim.authorized for claim in claims_only.claims)
    ungranted_methods = ungranted.methods_for(SCHEMA_REF)
    assert len(ungranted_methods.operations) == len(methods.operations)
    target_id = ungranted.get(SCHEMA_REF).id
    assert ungranted.extension_index.defaults_for(target_id) == (COLLECTION_KEY,)
    # Default report selection with ungranted defaults leaves family methods unbound.
    claims_builder = ungranted.extensions_for(SCHEMA_REF)
    blocked_doc = _sample_doc(_compile(svg_cache, extensions=claims_builder))
    assert not hasattr(blocked_doc.root.g[0].rect[0], "area")
    with pytest.raises(CatalogDefinitionError):
        ungranted.extensions_for(
            SCHEMA_REF, extension_policy=ExtensionPolicy(extension_validation="enforce")
        )

    # Private override layered through Catalog.extensions_for stays confined to its call.
    private = Extensions()
    private.for_element(f"{{{SVG_NS}}}rect", fallback="view", mixin=_PrivateRect)
    combined = catalog.extensions_for(SCHEMA_REF, extensions=private)
    combined_doc = _sample_doc(_compile(svg_cache, extensions=combined))
    assert combined_doc.root.g[0].rect[0].area() == 120.0
    assert _sample_doc(_compile(svg_cache)).root.g[0].rect[0].area() == 60.0
    builder_a = catalog.extensions_for(SCHEMA_REF)
    builder_b = catalog.extensions_for(SCHEMA_REF)
    assert builder_a is not builder_b


def test_receiver_spelling_on_direct_vs_generic_routes_and_catalog_ids():
    schema = compile_relaxng(
        StringIO(AMBIGUOUS_GRAMMAR), syntax="xml", extensions=svg.svg_extensions()
    )
    assert not schema.report.has_errors
    document = schema.parse(
        StringIO(
            f'<doc xmlns="{SVG_NS}"><left><rect x="2" y="3" width="12" height="5"/></left>'
            '<right><rect x="2" y="3" width="12" height="5">1</rect></right></doc>'
        )
    )
    assert document.is_valid
    left_path = f"/{{{SVG_NS}}}doc[1]/{{{SVG_NS}}}left[1]/{{{SVG_NS}}}rect[1]"
    right_path = f"/{{{SVG_NS}}}doc[1]/{{{SVG_NS}}}right[1]/{{{SVG_NS}}}rect[1]"
    stable = document.view_at(left_path).node
    generic = document.view_at(right_path).node
    assert type(generic) is RelaxNGElement
    assert not hasattr(generic, "area")
    assert stable.area() == 60.0
    assert stable.local_bounds() == (2, 3, 12, 5)

    generic_view = document.view_at(right_path)
    assert generic_view.area() == 60.0
    assert generic_view.local_bounds() == (2, 3, 12, 5)
    assert generic_view.contains_point(14, 8) is True
    assert generic_view.contains_point(15, 8) is False
    assert generic_view.node is generic
    assert not hasattr(document.view_at(left_path), "area")

    left_methods = document.methods_at(left_path)
    right_methods = document.methods_at(right_path)
    assert left_methods.operations and all(
        spec.selector.receiver == "direct" for spec in left_methods.operations
    )
    assert right_methods.operations and all(
        spec.selector.receiver == "view" for spec in right_methods.operations
    )
    assert all(member.selector.receiver == "view" for member in right_methods.members)
    assert all(spec.operation_id is None for spec in right_methods.operations)

    left_ops = describe_operations(document, selection=left_path).operations
    right_ops = describe_operations(document, selection=right_path).operations
    assert {spec.operation_id for spec in left_ops if spec.name == "area"} == {
        f"{COLLECTION_KEY}#operation:direct:area"
    }
    assert {spec.operation_id for spec in right_ops if spec.name == "area"} == {
        f"{COLLECTION_KEY}#operation:view:area"
    }

    # Registry inventory advertises only the authored direct receiver spelling;
    # schema/document declaration inventory adds the view spelling explicitly.
    assert all(
        spec.selector.receiver == "direct" for spec in svg.svg_extensions().describe().operations
    )
    declared_ids = {
        spec.operation_id for spec in describe_operations(schema).operations if spec.name == "area"
    }
    assert declared_ids == {
        f"{COLLECTION_KEY}#operation:direct:area",
        f"{COLLECTION_KEY}#operation:view:area",
    }
    record_area_ids = {
        spec.operation_id
        for spec in _trusted_catalog().methods_for(SCHEMA_REF).operations
        if spec.name == "area"
    }
    assert record_area_ids == {f"{COLLECTION_KEY}#operation:direct:area"}

    # Catalog-record direct ID works on direct route; on generic view it yields
    # an attributed operation-unavailable item rather than raising or misdispatching.
    direct_on_stable = call_operation(
        document, f"{COLLECTION_KEY}#operation:direct:area", {}, selection=left_path
    )
    assert direct_on_stable.items[0].error is None
    assert direct_on_stable.items[0].value == 60.0

    direct_on_generic = call_operation(
        document, f"{COLLECTION_KEY}#operation:direct:area", {}, selection=right_path
    )
    assert direct_on_generic.items[0].value is None
    assert direct_on_generic.items[0].error is not None
    assert direct_on_generic.items[0].error.code == "operation-unavailable"

    # Document-level view ID from describe_operations calls generic view members.
    view_area_id = next(spec.operation_id for spec in right_ops if spec.name == "area")
    view_area_call = call_operation(document, view_area_id, {}, selection=right_path)
    assert view_area_call.items[0].error is None
    assert view_area_call.items[0].value == 60.0

    view_point_id = next(spec.operation_id for spec in right_ops if spec.name == "contains_point")
    view_point_call = call_operation(
        document, view_point_id, {"x": 14, "y": 8}, selection=right_path
    )
    assert view_point_call.items[0].error is None
    assert view_point_call.items[0].value is True
