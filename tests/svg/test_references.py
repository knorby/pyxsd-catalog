"""SVG local ``use`` reference analysis, duplicate IDs, and XML helper usage."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

from pyxsd import xlink
from pyxsd.locations import PathStep
from pyxsd.schemaless import parse_xml
from pyxsd_catalog import svg
from pyxsd_catalog.svg import references

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_HREF = "{http://www.w3.org/1999/xlink}href"
USE_PATH = PathStep(f"{{{SVG_NS}}}use", 1)
G_PATH = f"{{{SVG_NS}}}g"


def _parse(body: str):
    return parse_xml(
        f'<svg xmlns="{SVG_NS}" xmlns:xlink="http://www.w3.org/1999/xlink" '
        f'width="100" height="100">{body}</svg>'.encode()
    )


def test_reference_classification_and_local_fragments():
    cases = (
        (None, "absent"),
        ("", "malformed"),
        ("   ", "malformed"),
        ("https://example.invalid/a.svg#x", "external"),
        ("other.svg", "external"),
        ("#", "malformed"),
        ("##a", "malformed"),
        ("#a b", "malformed"),
        ("#a\tb", "malformed"),
        (" #ok ", "local"),
        ("#ok", "local"),
    )
    for href, expected in cases:
        assert references.classify_reference(href) == expected
    assert references.local_fragment("#ok") == "ok"
    assert references.local_fragment(" #ok ") == "ok"
    assert references.local_fragment(None) is None
    assert references.local_fragment("https://x.test") is None
    assert references.local_fragment("#a b") is None


def test_rootless_and_non_use_references_are_ignored():
    assert references.analyze_use_references(None) == references.ReferenceAnalysis((), ())
    assert references.analyze_use_references(SimpleNamespace()) == references.ReferenceAnalysis(
        (), ()
    )
    empty_analysis = references.analyze_use_references(SimpleNamespace(root=None))
    assert empty_analysis.cycles == () and empty_analysis.unresolved == ()

    sdoc = parse_xml(
        b'<svg xmlns="http://www.w3.org/2000/svg"><g id="g"><use/></g><use id="u"/></svg>'
    )
    analysis = references.analyze_use_references(sdoc)
    assert analysis.cycles == () and analysis.unresolved == ()


def test_duplicate_ids_preserve_document_order_and_are_ambiguous():
    document = _parse(
        '<g id="dup"><rect width="1" height="1"/></g>'
        '<g id="dup"><rect width="2" height="2"/></g>'
        '<use id="ua" xlink:href="#dup"/>'
    )
    analysis = references.analyze_use_references(document)
    assert analysis.cycles == ()
    (unresolved,) = analysis.unresolved
    assert unresolved.kind == "ambiguous"
    assert unresolved.fragment == "dup"
    assert unresolved.location.attribute == XLINK_HREF
    assert unresolved.location.path[-1] == PathStep(f"{{{SVG_NS}}}use", 1)
    assert [location.path[-1].name for location in unresolved.related_locations] == [
        G_PATH,
        G_PATH,
    ]
    assert [location.path[-1].index for location in unresolved.related_locations] == [1, 2]
    assert unresolved.sequence == 6
    located = document.locate(unresolved.location)
    assert located.status == "attribute" and located.bound == "#dup"
    assert all(
        document.locate(location).status == "bound" for location in unresolved.related_locations
    )


def test_malformed_and_external_use_references_keep_locations_and_order():
    document = _parse(
        '<use xlink:href="#"/>'
        '<use xlink:href="#a b"/>'
        '<use xlink:href="##a"/>'
        '<use xlink:href=""/>'
        '<use xlink:href="https://example.invalid/a.svg#x"/>'
        '<use xlink:href="other.svg#g"/>'
    )
    analysis = references.analyze_use_references(document)
    assert analysis.cycles == ()
    assert [item.kind for item in analysis.unresolved] == [
        "malformed",
        "malformed",
        "malformed",
        "malformed",
        "external",
        "external",
    ]
    assert [item.fragment for item in analysis.unresolved] == [
        "#",
        "#a b",
        "##a",
        "",
        "https://example.invalid/a.svg#x",
        "other.svg#g",
    ]
    for index, item in enumerate(analysis.unresolved, start=1):
        assert item.location.attribute == XLINK_HREF
        assert item.location.path[-1] == PathStep(f"{{{SVG_NS}}}use", index)
        assert item.related_locations == ()
        assert item.sequence == index + 1
        located = document.locate(item.location)
        assert located.status == "attribute"
    assert analysis.unresolved[0].location.path == (PathStep(f"{{{SVG_NS}}}svg", 1), USE_PATH)


def test_local_use_cycles_enclosing_scopes_and_self_reference():
    document = _parse(
        '<g id="a"><g id="inner-a"><use id="u1" xlink:href="#b"/></g></g>'
        '<g id="b"><use id="u2" xlink:href="#a"/></g>'
        '<use xlink:href="#a"/><use xlink:href="#a"/>'
    )
    analysis = references.analyze_use_references(document)
    assert analysis.unresolved == ()
    assert len(analysis.cycles) == 1
    cycle = analysis.cycles[0]
    assert cycle.chain == ("#a", "#b", "#a")
    assert cycle.primary_location.attribute == XLINK_HREF
    assert cycle.primary_location.path == (
        PathStep(f"{{{SVG_NS}}}svg", 1),
        PathStep(G_PATH, 2),
        PathStep(f"{{{SVG_NS}}}use", 1),
    )
    assert len(cycle.related_locations) == 1
    assert cycle.related_locations[0].path == (
        PathStep(f"{{{SVG_NS}}}svg", 1),
        PathStep(G_PATH, 1),
        PathStep(G_PATH, 1),
        PathStep(f"{{{SVG_NS}}}use", 1),
    )
    assert document.locate(cycle.primary_location).bound == "#a"
    assert document.locate(cycle.related_locations[0]).bound == "#b"
    assert cycle.sequence == 4

    self_doc = _parse('<use id="u" xlink:href="#u"/>')
    self_analysis = references.analyze_use_references(self_doc)
    assert len(self_analysis.cycles) == 1
    self_cycle = self_analysis.cycles[0]
    assert self_cycle.chain == ("#u", "#u")
    assert self_cycle.primary_location.attribute == XLINK_HREF
    assert self_cycle.related_locations == ()
    assert self_cycle.sequence == 2


def test_references_delegate_to_public_xlink(monkeypatch):
    assert references.UseCycle is xlink.ReferenceCycle
    assert references.ReferenceAnalysis is xlink.ReferenceAnalysis
    assert references.UnresolvedReference is xlink.UnresolvedReference
    assert references.classify_reference is xlink.classify_reference
    assert references.local_fragment is xlink.local_fragment
    assert references.XLINK_NAMESPACE == xlink.XLINK_NS
    assert references.XLINK_HREF == xlink.XLINK_HREF

    document = _parse('<use id="u" xlink:href="#u"/>')
    analyze = xlink.analyze_expansions
    observed = []

    def record(doc, **options):
        result = analyze(doc, **options)
        observed.append((doc, options, result))
        return result

    monkeypatch.setattr(xlink, "analyze_expansions", record)
    result = references.analyze_use_references(document)
    ((doc, options, analysis),) = observed
    assert doc is document and result is analysis
    assert options == {
        "element_names": (f"{{{SVG_NS}}}use",),
        "href_attributes": (XLINK_HREF,),
        "ids": ("id",),
    }
    assert result.cycles[0].chain == ("#u", "#u")


def test_svg_sources_do_not_read_private_names_or_wrap_archive_policy():
    svg_root = Path(svg.__file__).resolve().parent
    for path in sorted(svg_root.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        assert "_name_" not in text, path.name
        assert "_ArchiveMemberPolicy" not in text, path.name
        assert "_archive_member_policy" not in text, path.name
        assert "_schemas" not in text, path.name
    assert importlib.util.find_spec("pyxsd_catalog._schemas") is None
