"""SVG additive validation rules: local use cycles and negative dimensions."""

from __future__ import annotations

import tempfile
from functools import cache
from io import StringIO
from pathlib import Path

import pytest

from pyxsd import ExtensionPolicy, Extensions, HttpClientTransport, Schema, ValidationError
from pyxsd.catalog import Catalog, CatalogId, ExtensionGrant
from pyxsd.locations import PathStep
from pyxsd.schemaless import parse_xml
from pyxsd.validation import IssueSeverity
from pyxsd_catalog import svg
from pyxsd_catalog.svg import geometry
from svg.conftest import PROFILE_ID, make_pipeline, svg_document

pytestmark = pytest.mark.ci_group_b

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_HREF = "{http://www.w3.org/1999/xlink}href"
USE_LINK = "https://www.w3.org/TR/2008/REC-SVGTiny12-20081222/struct.html#UseElement"
GUIDANCE = "Change one reference so it no longer points back to its containing group."
NAMESPACE = "pyxsd-catalog"
SCHEMA_ID = f"catalog:{NAMESPACE}/schema/svg-tiny-1.2@1"
COLLECTION_KEY = f"{NAMESPACE}:svg@1"
COLLECTION_NAME = f"{NAMESPACE}:svg"
ENTRY_VALUE = "pyxsd_catalog.svg.extensions:svg_extensions"

TEST_XSD = """<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:tns="urn:example:neg-shapes" targetNamespace="urn:example:neg-shapes">
  <xs:complexType name="RectType">
    <xs:attribute name="width" type="xs:positiveInteger" use="required"/>
    <xs:attribute name="height" type="xs:positiveInteger" use="required"/>
  </xs:complexType>
  <xs:element name="rect" type="tns:RectType"/>
</xs:schema>
"""


def _trusted_catalog() -> Catalog:
    base = Catalog.discover()
    grant = ExtensionGrant(base, COLLECTION_KEY, entry_point_value=ENTRY_VALUE)
    return Catalog.discover(extension_grants=(grant,))


def _schema_source(cache: Path):
    return _trusted_catalog().schema_source(SCHEMA_ID, cache_root=cache)


@pytest.fixture(scope="session")
def svg_cache() -> Path:
    cache = Path(tempfile.gettempdir()) / "pyxsd-catalog-svg-test-cache"
    _schema_source(cache).fetch()
    return cache


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch):
    calls: list[str] = []

    def deny_fetch(self: object, url: str, *, limits: object) -> object:
        calls.append(url)
        raise AssertionError(f"unexpected network fetch: {url}")

    def deny_dns(*args: object, **kwargs: object) -> object:
        calls.append("dns")
        raise AssertionError("unexpected DNS resolution")

    monkeypatch.setattr(HttpClientTransport, "fetch", deny_fetch)
    monkeypatch.setattr("socket.getaddrinfo", deny_dns)
    return calls


def _wrap(body: str) -> str:
    return (
        f'<svg xmlns="{SVG_NS}" xmlns:xlink="http://www.w3.org/1999/xlink" '
        f'width="200" height="200">{body}</svg>'
    )


@cache
def _compile_for_mode(svg_cache: Path, mode: str, *, operations: str = "auto"):
    policy = ExtensionPolicy(operations=operations, extension_validation=mode)
    return _schema_source(svg_cache).compile(extensions="declared", extension_policy=policy)


def _rule_issues(doc: object) -> list:
    return [
        issue
        for issue in doc.validation.report.issues
        if issue.details and issue.details.get("status") == "finding"
    ]


def _assert_clean_rule_run(doc: object) -> None:
    # Rule exceptions would surface as attributed extension-rule-error issues and
    # an incomplete stage; require genuine rule completion.
    assert doc.validation.complete, doc.validation.report.issues
    assert doc.validation.status == "complete"
    assert all(
        not issue.code.startswith("extension-rule-") for issue in doc.validation.report.issues
    )


def test_declared_enforcement_compiles_the_same_pinned_closure(svg_cache: Path):
    catalog = _trusted_catalog()
    source = catalog.schema_source(SCHEMA_ID, cache_root=svg_cache)
    grammar = source.compile()
    enforced = _compile_for_mode(svg_cache, "enforce")
    closure = {(item.canonical_id, item.content_sha256) for item in grammar.dependencies}
    assert len(closure) == 37
    assert all(
        identity.endswith("#catalog:pyxsd-catalog/resource/svg-tiny-1.2@2008-12-22")
        for identity, _ in closure
    )
    assert {(item.canonical_id, item.content_sha256) for item in enforced.dependencies} == closure

    drawing = _wrap('<rect width="4" height="3"/><g id="loop"><use xlink:href="#loop"/></g>')
    bare_doc = grammar.parse(StringIO(drawing))
    checked_doc = enforced.parse(StringIO(drawing))
    assert bare_doc.is_valid and checked_doc.is_valid
    assert not hasattr(bare_doc.root.rect[0], "area")
    assert checked_doc.root.rect[0].area() == 12.0
    assert bare_doc.validation.status == "disabled"
    _assert_clean_rule_run(checked_doc)
    assert [issue.code for issue in _rule_issues(checked_doc)] == ["circular-use"]
    with pytest.raises(ValidationError):
        checked_doc.validation.require_valid()

    pipeline = make_pipeline(catalog, svg_cache)
    document = svg_document(drawing.encode())
    report = ExtensionPolicy(extension_validation="report")
    plan = pipeline.compile(CatalogId.parse(PROFILE_ID), document=document, extension_policy=report)
    result = pipeline.run(plan, document, extension_policy=report)
    bound_doc = result.bindings["svg"].bound_document
    assert {(item.canonical_id, item.content_sha256) for item in bound_doc.schema.dependencies} == (
        closure
    )
    assert bound_doc.root.rect[0].area() == 12.0
    assert bound_doc.validation.effective_valid
    assert bound_doc.validation.policy.extension_validation == "report"
    assert [issue.code for issue in _rule_issues(bound_doc)] == ["circular-use"]


def test_local_use_cycle(svg_cache: Path):
    grouped_xml = _wrap(
        '<g id="a"><g id="inner-a"><use id="u1" xlink:href="#b"/></g></g>'
        '<g id="b"><use id="u2" xlink:href="#a"/></g>'
        '<use xlink:href="#a"/><use xlink:href="#a"/>'
    )

    findings_by_mode = {}
    for mode in ("report", "enforce"):
        schema = _compile_for_mode(svg_cache, mode)
        doc = schema.parse(StringIO(grouped_xml))
        assert doc.is_valid and doc.report.error_count == 0 and not doc.report.issues
        _assert_clean_rule_run(doc)

        result = doc.validation
        assert result.base_valid is True
        assert result.rules_valid is False
        assert result.violation_count == 1
        assert result.matched_count >= 1
        assert result.effective_valid is (mode == "report")
        assert result.policy.extension_validation == mode

        # Grammar verdict gate never fails a grammar-valid cycle in either mode.
        doc.require_valid()
        if mode == "report":
            result.require_valid()
        else:
            with pytest.raises(ValidationError) as caught:
                result.require_valid()
            assert caught.value.report is result.report

        (issue,) = _rule_issues(doc)
        assert issue.severity is IssueSeverity.ERROR
        assert issue.code == "circular-use"
        assert issue.phase == "extension"
        assert issue.location_precision == "exact"
        # Primary location is the second referencing use's xlink:href closing the loop.
        assert issue.location is not None and issue.location.attribute == XLINK_HREF
        assert issue.location.path == (
            PathStep(f"{{{SVG_NS}}}svg", 1),
            PathStep(f"{{{SVG_NS}}}g", 2),
            PathStep(f"{{{SVG_NS}}}use", 1),
        )
        located = doc.locate(issue.location)
        assert located.status == "attribute" and located.bound == "#a"

        # Related edge is the first referencing use's xlink:href.
        assert len(issue.related_locations) == 1
        rel = issue.related_locations[0]
        assert rel.attribute == XLINK_HREF
        assert doc.locate(rel).status == "attribute" and doc.locate(rel).bound == "#b"

        details = issue.details
        assert details["chain"] == ["#a", "#b", "#a"]
        assert details["observed"] == "#a → #b → #a"
        assert details["link"] == USE_LINK
        assert details["section"] == "5.6"
        assert "5.6" in issue.message or "UseElement" in issue.message
        assert details["guidance"] == GUIDANCE
        assert details["remediation"] == GUIDANCE
        assert details["rule"] == "circular-use"
        assert details["collection"] == COLLECTION_NAME
        assert details["revision"] == "1"
        assert details["policy"] == mode
        assert details["status"] == "finding"
        findings_by_mode[mode] = issue

    # Rule and occurrence evidence are identical across report and enforce; only policy differs.
    rep_issue = findings_by_mode["report"]
    enf_issue = findings_by_mode["enforce"]
    assert rep_issue.location == enf_issue.location
    assert rep_issue.related_locations == enf_issue.related_locations
    assert rep_issue.message == enf_issue.message
    assert {k: v for k, v in rep_issue.details.items() if k != "policy"} == {
        k: v for k, v in enf_issue.details.items() if k != "policy"
    }

    # Revalidation computes a fresh equivalent report without mutating doc.report.
    rep_doc = _compile_for_mode(svg_cache, "report").parse(StringIO(grouped_xml))
    refreshed = rep_doc.revalidate()
    assert refreshed.validation is not rep_doc.validation
    assert len(_rule_issues(refreshed)) == 1
    assert _rule_issues(refreshed)[0].location == rep_issue.location
    assert rep_doc.report.error_count == 0

    # Direct self-cycles: self-referencing use id and self-referencing group.
    for body, expected_chain, expected_href_target in (
        ('<use id="u" xlink:href="#u"/>', ["#u", "#u"], "#u"),
        ('<g id="self"><use xlink:href="#self"/></g>', ["#self", "#self"], "#self"),
    ):
        for mode in ("report", "enforce"):
            doc = _compile_for_mode(svg_cache, mode).parse(StringIO(_wrap(body)))
            _assert_clean_rule_run(doc)
            assert doc.validation.base_valid is True
            assert doc.validation.rules_valid is False
            assert doc.validation.violation_count == 1
            assert doc.validation.effective_valid is (mode == "report")
            (issue,) = _rule_issues(doc)
            assert issue.details["chain"] == expected_chain
            assert issue.location.attribute == XLINK_HREF
            assert doc.locate(issue.location).bound == expected_href_target

    # Repeated acyclic target, diamond shared target, and completed cross edge: no cycle.
    acyclic_bodies = (
        '<g id="t"><rect width="4" height="4"/></g><use xlink:href="#t"/><use xlink:href="#t"/>',
        '<g id="leaf"><rect width="2" height="2"/></g>'
        '<g id="l"><use xlink:href="#leaf"/></g><g id="r"><use xlink:href="#leaf"/></g>'
        '<use xlink:href="#l"/><use xlink:href="#r"/>',
        '<g id="c0"><rect width="1" height="1"/></g>'
        '<g id="c1"><use xlink:href="#c0"/></g>'
        '<g id="c2"><use xlink:href="#c1"/><use xlink:href="#c0"/></g>',
    )
    for body in acyclic_bodies:
        for mode in ("report", "enforce"):
            doc = _compile_for_mode(svg_cache, mode).parse(StringIO(_wrap(body)))
            _assert_clean_rule_run(doc)
            assert _rule_issues(doc) == []
            assert not doc.validation.report.issues
            assert doc.validation.rules_valid is True
            assert doc.validation.violation_count == 0
            assert doc.validation.effective_valid is True
            doc.validation.require_valid()

    # Ambiguous IDs: honest warning, never a proven cycle, never fails even enforce.
    ambiguous_xml = _wrap(
        '<g id="dup"><rect width="1" height="1"/></g>'
        '<g id="dup"><rect width="2" height="2"/></g>'
        '<use id="ua" xlink:href="#dup"/>'
    )
    for mode in ("report", "enforce"):
        doc = _compile_for_mode(svg_cache, mode).parse(StringIO(ambiguous_xml))
        _assert_clean_rule_run(doc)
        (issue,) = _rule_issues(doc)
        assert issue.severity is IssueSeverity.WARNING
        assert issue.code == "circular-use-ambiguous"
        assert issue.details["resolution"] == "ambiguous"
        assert issue.location.attribute == XLINK_HREF
        assert len(issue.related_locations) == 2
        assert {loc.path[-1].index for loc in issue.related_locations} == {1, 2}
        assert all(doc.locate(loc).status == "bound" for loc in issue.related_locations)
        assert doc.validation.rules_valid is True
        assert doc.validation.violation_count == 0
        assert doc.validation.effective_valid is True
        doc.validation.require_valid()

    # External URI references: never fetched, never followed, distinct from cycles.
    external_xml = _wrap(
        '<use xlink:href="https://example.invalid/remote.svg#g"/><use xlink:href="other.svg#g"/>'
    )
    for mode in ("report", "enforce"):
        doc = _compile_for_mode(svg_cache, mode).parse(StringIO(external_xml))
        _assert_clean_rule_run(doc)
        issues = _rule_issues(doc)
        assert len(issues) == 2
        assert all(
            i.code == "circular-use-external" and i.severity is IssueSeverity.WARNING
            for i in issues
        )
        assert all(i.details["resolution"] == "external" for i in issues)
        assert doc.validation.rules_valid is True
        assert doc.validation.effective_valid is True
        doc.validation.require_valid()

    # Malformed local fragment references: warning, no crash, no cycle verdict.
    malformed_xml = _wrap('<use xlink:href="#"/><use xlink:href="#a b"/><use xlink:href="##a"/>')
    for mode in ("report", "enforce"):
        doc = _compile_for_mode(svg_cache, mode).parse(StringIO(malformed_xml))
        _assert_clean_rule_run(doc)
        issues = _rule_issues(doc)
        assert len(issues) == 3
        assert all(i.code == "circular-use-malformed" for i in issues)
        assert all(i.details["resolution"] == "malformed" for i in issues)
        assert doc.validation.rules_valid is True
        assert doc.validation.effective_valid is True

    # Unresolved local target (missing id): distinguished from ambiguous and cycle.
    for mode in ("report", "enforce"):
        doc = _compile_for_mode(svg_cache, mode).parse(
            StringIO(_wrap('<use xlink:href="#absent"/>'))
        )
        _assert_clean_rule_run(doc)
        (issue,) = _rule_issues(doc)
        assert issue.code == "circular-use-unresolved"
        assert issue.details["resolution"] == "unresolved"
        assert doc.validation.rules_valid is True
        assert doc.validation.effective_valid is True

    # Ordered occurrence evidence: multiple independent cycles in deterministic order.
    multi_xml = _wrap(
        '<use id="s" xlink:href="#s"/>'
        '<g id="a"><use xlink:href="#b"/></g><g id="b"><use xlink:href="#a"/></g>'
    )
    doc1 = _compile_for_mode(svg_cache, "report").parse(StringIO(multi_xml))
    doc2 = _compile_for_mode(svg_cache, "report").parse(StringIO(multi_xml))
    chains1 = [i.details["chain"] for i in _rule_issues(doc1)]
    chains2 = [i.details["chain"] for i in _rule_issues(doc2)]
    assert chains1 == [["#s", "#s"], ["#a", "#b", "#a"]]
    assert chains1 == chains2
    assert doc1.validation.violation_count == 2

    # Rules do not execute with operations=off? No: rules are independent of operations.
    # Explicitly verify rules still run when external operations are off.
    ops_off_doc = _compile_for_mode(svg_cache, "enforce", operations="off").parse(
        StringIO(grouped_xml)
    )
    assert ops_off_doc.root.g is not None
    assert ops_off_doc.validation.policy.operations == "off"
    assert ops_off_doc.validation.rules_valid is False
    assert ops_off_doc.validation.effective_valid is False
    assert len(_rule_issues(ops_off_doc)) == 1


def test_negative_dimensions_rule_helper_units(svg_cache: Path):
    from pyxsd_catalog.svg import validation

    # Negative dimensions rule helper handles all shape kinds and clean/edge values.
    sdoc2 = parse_xml(
        b'<root><circle r="-2"/><ellipse rx="-1" ry="2"/><ellipse rx="1" ry="-2"/>'
        b'<g width="-5"/><rect width="5" height="4" rx="0"/>'
        b'<rect width="-2px" height="4"/><rect width="abc" height="4"/></root>'
    )
    kids = sdoc2.root.children
    assert len(validation.negative_dimensions_rule(kids[0])) == 1  # circle r
    assert len(validation.negative_dimensions_rule(kids[1])) == 1  # ellipse rx
    assert len(validation.negative_dimensions_rule(kids[2])) == 1  # ellipse ry
    assert validation.negative_dimensions_rule(kids[3]) == []  # non-shape g
    assert validation.negative_dimensions_rule(kids[4]) == []  # non-negative rect
    unit_neg = validation.negative_dimensions_rule(kids[5])
    assert len(unit_neg) == 1 and unit_neg[0].details["observed"] == {"width": "-2px"}
    assert validation.negative_dimensions_rule(kids[6]) == []  # unparseable value

    # Negative-dimensions rule works on an XmlView receiver too.
    svg_doc = parse_xml(
        b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="-4" height="2"/></svg>',
        extensions=svg.svg_extensions(),
    )
    view_findings = validation.negative_dimensions_rule(
        svg_doc.view_at("/{http://www.w3.org/2000/svg}svg[1]/{http://www.w3.org/2000/svg}rect[1]")
    )
    assert len(view_findings) == 1


def test_negative_dimensions_rule_and_policy(svg_cache: Path):
    neg_xml = _wrap('<rect x="2" y="3" width="-5" height="4" rx="-1"/><rect width="5" height="5"/>')
    for mode in ("report", "enforce"):
        schema = _compile_for_mode(svg_cache, mode)
        doc = schema.parse(StringIO(neg_xml))
        assert doc.report.error_count == 0
        result = doc.validation
        assert result.base_valid is True
        assert result.rules_valid is False
        assert result.violation_count == 1
        assert result.effective_valid is (mode == "report")
        (issue,) = _rule_issues(doc)
        assert issue.code == "negative-dimensions"
        assert issue.details["rule"] == "negative-dimensions"
        assert issue.details["policy"] == mode
        assert issue.location is not None and issue.location.attribute is None
        assert issue.location.path[-1].name == f"{{{SVG_NS}}}rect"
        assert issue.location.path[-1].index == 1
        assert issue.details["observed"] == {"width": "-5", "rx": "-1"}
        assert issue.details["status"] == "finding"
        assert issue.details["link"] and issue.details["guidance"]
        doc.require_valid()
        if mode == "report":
            result.require_valid()
        else:
            with pytest.raises(ValidationError):
                result.require_valid()

    # Lexical negative dimensions with no grammar at all: base verdict stays None.
    lexical_xml = b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="-3" height="4"/></svg>'
    for mode, expected_eff in (("report", None), ("enforce", False)):
        sdoc = parse_xml(
            lexical_xml,
            extensions=svg.svg_extensions(),
            extension_policy=ExtensionPolicy(extension_validation=mode),
        )
        assert sdoc.validation.base_valid is None
        assert sdoc.validation.rules_valid is False
        assert sdoc.validation.effective_valid is expected_eff
        assert len(_rule_issues(sdoc)) == 1
        assert _rule_issues(sdoc)[0].code == "negative-dimensions"

    # Independent of grammar failure: XSD grammar rejects negative positiveInteger
    # values, yet the lexical rule still runs and reports alongside base failure.
    xs = Extensions()
    xs.for_type("RectType", mixin=geometry.RectangleMixin)
    xschema = Schema.compile(
        StringIO(TEST_XSD),
        extensions=xs,
        extension_policy=ExtensionPolicy(extension_validation="enforce"),
    )
    xdoc = xschema.parse(
        StringIO('<rect xmlns="urn:example:neg-shapes" width="-5" height="2"/>'),
    )
    assert xdoc.validation.base_valid is False
    assert xdoc.report.error_count > 0
    assert xdoc.validation.rules_valid is False
    assert xdoc.validation.effective_valid is False
    (rule_issue,) = _rule_issues(xdoc)
    assert rule_issue.code == "negative-dimensions"
    assert rule_issue.details["status"] == "finding"
    assert rule_issue.details["observed"] == {"width": "-5"}
    with pytest.raises(ValidationError) as caught:
        xdoc.validation.require_valid()
    assert caught.value.report is xdoc.report


def test_negative_dimensions_on_circle_and_ellipse_receivers(svg_cache: Path):
    # Grammar-valid negative circle/ellipse radii in one mixed drawing with positive shapes.
    xml = _wrap(
        '<circle id="bad-c" cx="10" cy="10" r="-2"/>'
        '<ellipse id="bad-e1" cx="20" cy="10" rx="-3" ry="4"/>'
        '<ellipse id="bad-e2" cx="30" cy="10" rx="3" ry="-4"/>'
        '<circle id="ok-c" cx="40" cy="10" r="2"/>'
        '<ellipse id="ok-e" cx="50" cy="10" rx="3" ry="4"/>'
    )
    for mode in ("report", "enforce"):
        schema = _compile_for_mode(svg_cache, mode)
        doc = schema.parse(StringIO(xml))
        assert doc.is_valid and doc.report.error_count == 0
        result = doc.validation
        assert result.base_valid is True
        assert result.rules_valid is False
        assert result.violation_count == 3
        assert result.effective_valid is (mode == "report")
        assert result.complete and result.status == "complete"

        negative_issues = [
            issue for issue in _rule_issues(doc) if issue.code == "negative-dimensions"
        ]
        assert len(negative_issues) == 3
        assert all(issue.details["rule"] == "negative-dimensions" for issue in negative_issues)
        assert all(issue.location.attribute is None for issue in negative_issues)
        # Document order of shape occurrences and exact per-shape lexical observations.
        assert [issue.location.path[-1].name for issue in negative_issues] == [
            f"{{{SVG_NS}}}circle",
            f"{{{SVG_NS}}}ellipse",
            f"{{{SVG_NS}}}ellipse",
        ]
        assert [issue.location.path[-1].index for issue in negative_issues] == [1, 1, 2]
        assert [issue.details["observed"] for issue in negative_issues] == [
            {"r": "-2"},
            {"rx": "-3"},
            {"ry": "-4"},
        ]
        # Positive circle (index 2) and positive ellipse (index 3) are untouched.
        paths = [issue.location.path for issue in negative_issues]
        assert all(not (p[-1].name == f"{{{SVG_NS}}}circle" and p[-1].index == 2) for p in paths)
        assert all(not (p[-1].name == f"{{{SVG_NS}}}ellipse" and p[-1].index == 3) for p in paths)

        # Bare rule ID mandatory include works through builder policy without ambiguity.
        bare_policy_schema = _schema_source(svg_cache).compile(
            extensions="declared",
            extension_policy=ExtensionPolicy(
                operations="auto", extension_validation=mode, rule_ids=("negative-dimensions",)
            ),
        )
        bare_doc = bare_policy_schema.parse(StringIO(xml))
        assert bare_doc.validation.violation_count == 3
        assert bare_doc.validation.required_incomplete is False
        assert bare_doc.validation.rules_valid is False
        assert bare_doc.validation.effective_valid is (mode == "report")

        # Via catalog activation with host grant and bare collection rule identity.
        cat0 = Catalog.discover()
        grant = ExtensionGrant(
            cat0,
            COLLECTION_KEY,
            entry_point_value=ENTRY_VALUE,
        )
        cat = Catalog.discover(extension_grants=(grant,))
        builder = cat.extensions_for(
            SCHEMA_ID,
            extension_policy=ExtensionPolicy(
                operations="auto", extension_validation=mode, rule_ids=("negative-dimensions",)
            ),
        )
        assert builder.describe().operations  # describe available on returned builder
        # Selection policy is carried on the builder and resolves without ambiguity.
        cat_schema = cat.schema_source(SCHEMA_ID, cache_root=svg_cache).compile(extensions=builder)
        cat_doc = cat_schema.parse(StringIO(xml))
        assert cat_doc.validation.policy.rule_ids == (f"{COLLECTION_KEY}#negative-dimensions",)
        assert cat_doc.validation.violation_count == 3
        assert cat_doc.validation.rules_valid is False
        assert cat_doc.validation.required_incomplete is False

        # Positive-only document has no negative findings and rules pass.
        clean_doc = schema.parse(
            StringIO(_wrap('<circle r="2"/><ellipse rx="3" ry="4"/><rect width="2" height="2"/>'))
        )
        assert _rule_issues(clean_doc) == []
        assert clean_doc.validation.rules_valid is True
        assert clean_doc.validation.effective_valid is True

    # Lexical XML without a schema reports negative circle/ellipse radii too.
    for mode, expected_eff in (("report", None), ("enforce", False)):
        ldoc = parse_xml(
            b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">'
            b'<circle r="-2"/><ellipse rx="-3" ry="4"/><ellipse rx="3" ry="-4"/></svg>',
            extensions=svg.svg_extensions(),
            extension_policy=ExtensionPolicy(extension_validation=mode),
        )
        issues = _rule_issues(ldoc)
        assert [i.code for i in issues] == ["negative-dimensions"] * 3
        assert [i.details["observed"] for i in issues] == [
            {"r": "-2"},
            {"rx": "-3"},
            {"ry": "-4"},
        ]
        assert ldoc.validation.base_valid is None
        assert ldoc.validation.rules_valid is False
        assert ldoc.validation.effective_valid is expected_eff
