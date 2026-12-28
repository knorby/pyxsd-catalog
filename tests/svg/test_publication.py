"""Static SVG drawing boundary, RNG factory, and profile policy contract.

The static boundary serializes only the authoritative validated lexical tree of
a checked SVG Tiny 1.2 drawing and refuses scripts, events, animation, links,
external or ambiguous references, unsupported elements, CSS styles, and
oversized viewports before rendering.
"""

from __future__ import annotations

import tempfile
from io import BytesIO, StringIO
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from pyxsd import (
    ExtensionPolicy,
    ExtensionValidationIncompleteError,
    HttpClientTransport,
    ValidationError,
)
from pyxsd.catalog import (
    Catalog,
    CatalogResourcePolicy,
    ExtensionGrant,
    FetchMode,
    ResourceCache,
    ResourceLimits,
    VerifiedResourceStore,
)
from pyxsd.pipeline import PlanDefinitionError
from pyxsd.pipeline.native import RelaxNgValidator
from pyxsd.relaxng import RelaxNGDocument, RelaxNGElement, RelaxNGSchema
from pyxsd.remote import RemoteResourcePolicy
from pyxsd.resource_policy import ResourceData
from pyxsd_catalog.svg import publication

NAMESPACE = "pyxsd-catalog"
NS = f"catalog:{NAMESPACE}"
SCHEMA_ID = f"{NS}/schema/svg-tiny-1.2@1"
RESOURCE_ID = f"{NS}/resource/svg-tiny-1.2@2008-12-22"
PROFILE_ID = f"{NS}/profile/svg-tiny-1.2@1"
COLLECTION_KEY = f"{NAMESPACE}:svg@1"
ENTRY_VALUE = "pyxsd_catalog.svg.extensions:svg_extensions"
SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "svg"


@pytest.fixture(scope="module")
def svg_cache() -> Path:
    cache = Path(tempfile.gettempdir()) / "pyxsd-catalog-svg-test-cache"
    base = Catalog.discover()
    grant = ExtensionGrant(base, COLLECTION_KEY, entry_point_value=ENTRY_VALUE)
    catalog = Catalog.discover(extension_grants=(grant,))
    catalog.schema_source(SCHEMA_ID, cache_root=cache).fetch()
    return cache


@pytest.fixture(autouse=True)
def deny_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    def deny(*args: object, **kwargs: object) -> object:
        raise AssertionError("unexpected network access")

    monkeypatch.setattr(HttpClientTransport, "fetch", deny)
    monkeypatch.setattr("socket.getaddrinfo", deny)


@pytest.fixture(scope="module")
def bare_schema(svg_cache: Path):
    return (
        Catalog.discover()
        .schema_source(SCHEMA_ID, cache_root=svg_cache)
        .compile(extension_policy="off", fresh=True)
    )


@pytest.fixture(scope="module")
def enforce_schema(svg_cache: Path):
    base = Catalog.discover()
    grant = ExtensionGrant(base, COLLECTION_KEY, entry_point_value=ENTRY_VALUE)
    granted = Catalog.discover(extension_grants=(grant,))
    return granted.schema_source(SCHEMA_ID, cache_root=svg_cache).compile(
        extensions="declared",
        extension_policy=ExtensionPolicy(extension_validation="enforce"),
        fresh=True,
    )


def _store(svg_cache: Path) -> VerifiedResourceStore:
    return VerifiedResourceStore(
        ResourceCache(svg_cache), ResourceLimits(source_bytes=80 * 1024 * 1024)
    )


def _parse(schema: object, xml: str | bytes) -> RelaxNGDocument:
    stream = StringIO(xml) if isinstance(xml, str) else BytesIO(xml)
    return schema.parse(stream)


def test_svg_rng_factory_uses_core_archive_policy_without_family_wrapper(svg_cache):
    assert not hasattr(publication, "_ArchiveMemberPolicy")
    catalog = Catalog.discover()
    policy = CatalogResourcePolicy(
        catalog,
        RemoteResourcePolicy(),
        store=_store(svg_cache),
        fetch_mode=FetchMode.OFFLINE,
    )
    resource = policy.read(RESOURCE_ID, base=None, purpose="schema")
    assert isinstance(resource, ResourceData)
    validator = publication.svg_rng_factory(
        resource=resource,
        options={},
        resource_policy=policy,
        document=None,
    )
    assert isinstance(validator, RelaxNgValidator)
    schema = validator.schema
    document = schema.parse(StringIO((FIXTURES / "shapes.svg").read_text(encoding="utf-8")))
    assert document.is_valid and document.report.error_count == 0


def test_static_drawing_accepts_gradient_paint_through_public_names(svg_cache):
    base = Catalog.discover()
    grant = ExtensionGrant(base, COLLECTION_KEY, entry_point_value=ENTRY_VALUE)
    catalog = Catalog.discover(extension_grants=(grant,))
    source = catalog.schema_source(SCHEMA_ID, cache_root=svg_cache)
    schema = source.compile(
        extensions="declared",
        extension_policy=ExtensionPolicy(extension_validation="report"),
    )
    xml = (
        f'<svg xmlns="{SVG_NS}" xmlns:xlink="http://www.w3.org/1999/xlink" '
        'width="120" height="80" viewBox="0 0 120 80">'
        '<defs><linearGradient id="grad">'
        '<stop offset="0" stop-color="#ff0000"/><stop offset="1" stop-color="#0000ff"/>'
        "</linearGradient></defs>"
        '<g id="unit"><rect width="6" height="4"/></g>'
        '<g fill="url(#grad)"><use xlink:href="#unit"/></g>'
        "</svg>"
    )
    document = schema.parse(StringIO(xml))
    assert document.is_valid
    data = publication.static_drawing(document)
    assert data.startswith(b"<svg")
    assert b"pyxsd" not in data.lower()
    assert publication.drawing_viewport(data) == (120.0, 80.0)


def test_static_drawing_preserves_features_and_never_reopens_input(bare_schema):
    xml = f"""<svg xmlns="{SVG_NS}" xmlns:xlink="http://www.w3.org/1999/xlink"
  width="120px" height="80px" viewBox="0 0 120 80" preserveAspectRatio="none">
  <defs>
    <linearGradient id="grad" gradientUnits="userSpaceOnUse">
      <stop offset="0" stop-color="#ff0000"/><stop offset="1" stop-color="#0000ff"/>
    </linearGradient>
    <g id="unit"><rect x="0" y="0" width="6" height="4"/></g>
  </defs>
  <g id="layer" transform="translate(3 4)" fill="url(#grad)" stroke="#123456" stroke-width="1">
    <use xlink:href="#unit" x="2" y="2"/>
    <path d="M0 0 L10 10" fill="none"/>
    <ellipse cx="40" cy="20" rx="6" ry="3"/>
    <line x1="1" y1="2" x2="3" y2="4"/>
    <polyline points="0,0 4,4 8,0"/>
    <polygon points="1,1 5,1 5,5"/>
  </g>
</svg>"""
    # Parse from an in-memory stream whose source identity names no openable path.
    doc = bare_schema.parse(BytesIO(xml.encode("utf-8")))
    assert doc.is_valid
    data = publication.static_drawing(doc)
    assert type(data) is bytes
    assert b"pyxsd" not in data.lower()
    root = ET.fromstring(data)
    assert root.tag == f"{{{SVG_NS}}}svg"
    assert root.attrib["viewBox"] == "0 0 120 80"
    assert root.attrib["preserveAspectRatio"] == "none"
    layer = root.find(f"{{{SVG_NS}}}g[@id='layer']")
    assert layer is not None
    assert layer.attrib["transform"] == "translate(3 4)"
    assert layer.attrib["fill"] == "url(#grad)"
    use = layer.find(f"{{{SVG_NS}}}use")
    assert use is not None and use.attrib[f"{{{XLINK_NS}}}href"] == "#unit"
    assert bare_schema.parse(BytesIO(data)).is_valid

    shapes_bytes = (FIXTURES / "shapes.svg").read_bytes()
    assert publication.static_drawing(
        bare_schema.parse(BytesIO(shapes_bytes))
    ) == publication.static_drawing(bare_schema.parse(BytesIO(shapes_bytes)))


def test_static_drawing_never_opens_document_source(bare_schema, tmp_path, monkeypatch):
    path = tmp_path / "input.svg"
    path.write_bytes((FIXTURES / "shapes.svg").read_bytes())
    doc = bare_schema.parse(str(path))
    assert doc.is_valid
    expected = publication.static_drawing(doc)
    path.unlink()

    import builtins

    def no_open(*args: object, **kwargs: object) -> object:
        raise AssertionError("static_drawing attempted to open a file")

    monkeypatch.setattr(builtins, "open", no_open)
    assert publication.static_drawing(doc) == expected


def test_static_drawing_rejects_unsupported_grammar_valid_inputs(bare_schema, enforce_schema):
    def wrap(body: str) -> str:
        return (
            f'<svg xmlns="{SVG_NS}" xmlns:xlink="http://www.w3.org/1999/xlink" '
            f'width="120" height="80" viewBox="0 0 120 80">{body}</svg>'
        )

    cases = {
        "animate": wrap(
            '<rect width="5" height="5"><animate attributeName="x" from="1" to="5" dur="1s"/></rect>'
        ),
        "set": wrap(
            '<rect width="5" height="5"><set attributeName="fill" to="blue" begin="1s"/></rect>'
        ),
        "external-image": wrap(
            '<image xlink:href="https://evil.invalid/a.png" width="10" height="10"/>'
        ),
        "link": wrap('<a xlink:href="https://evil.invalid"><rect width="5" height="5"/></a>'),
        "use-absolute": wrap('<use xlink:href="https://evil.invalid/a.svg#x"/>'),
        "use-relative": wrap('<use xlink:href="other.svg#x"/>'),
        "use-scheme-relative": wrap('<use xlink:href="//evil.invalid/a.svg#x"/>'),
        "use-script-scheme": wrap('<use xlink:href="javascript:alert(1)"/>'),
        "use-malformed-frag": wrap('<use xlink:href="#bad id"/>'),
        "use-empty-frag": wrap('<use xlink:href="#"/>'),
        "use-unresolved": wrap('<use xlink:href="#missing"/>'),
        "use-ambiguous": wrap(
            '<g id="dup"><rect width="1" height="1"/></g>'
            '<g id="dup"><rect width="2" height="2"/></g><use xlink:href="#dup"/>'
        ),
        "paint-url-external": wrap(
            '<rect width="5" height="5" fill="url(https://evil.invalid/g)"/>'
        ),
        "paint-url-quoted-external": wrap(
            '<rect width="5" height="5" fill="url(\'https://evil.invalid/g\')"/>'
        ),
        "paint-url-dquoted-missing": wrap('<rect width="5" height="5" fill=\'url("#missing")\'/>'),
        "paint-url-missing": wrap('<rect width="5" height="5" fill="url(#missing)"/>'),
        "paint-url-nongradient": wrap(
            '<rect id="target" width="5" height="5"/><rect width="5" height="5" fill="url(#target)"/>'
        ),
        "paint-url-malformed": wrap(
            '<rect width="5" height="5" fill="url(http://evil.invalid/a(b)"/>'
        ),
        "root-percent-viewport": f'<svg xmlns="{SVG_NS}" width="100%" height="80"><rect width="5" height="5"/></svg>',
        "root-huge-viewport": f'<svg xmlns="{SVG_NS}" width="1e20" height="80"><rect width="5" height="5"/></svg>',
        "viewbox-huge": f'<svg xmlns="{SVG_NS}" width="120" height="80" viewBox="0 0 1e20 80"><rect width="5" height="5"/></svg>',
        "use-cycle": (FIXTURES / "cycle.svg").read_text(encoding="utf-8"),
    }
    for label, xml in cases.items():
        doc = _parse(bare_schema, xml)
        assert doc.is_valid, (
            f"{label} should pass pinned grammar: {[i.message for i in doc.report.issues]}"
        )
        with pytest.raises(ValueError):
            publication.static_drawing(doc)

    # Enforced checks alone pass warnings and non-rule geometry; static rendering refuses.
    for label in ("paint-url-external", "use-ambiguous", "animate", "root-percent-viewport"):
        edoc = _parse(enforce_schema, cases[label])
        assert edoc.is_valid
        edoc.validation.require_valid()
        with pytest.raises(ValueError):
            publication.static_drawing(edoc)

    # Quoted local gradient URLs and named/hex/rgb/currentColor paints succeed.
    good_paint = wrap(
        '<defs><linearGradient id="lg"><stop offset="0" stop-color="red"/>'
        '<stop offset="1" stop-color="rgb(0, 0, 255)"/></linearGradient></defs>'
        '<rect width="5" height="5" fill="url(\'#lg\')"/>'
        '<rect x="10" width="5" height="5" fill=\'url("#lg")\'/>'
        '<rect x="20" width="5" height="5" fill="#abc"/>'
        '<rect x="30" width="5" height="5" fill="rgb(10%, 20%, 30%)" color="blue"/>'
        '<rect x="40" width="5" height="5" fill="currentColor"/>'
        '<rect x="50" width="5" height="5" fill="none" stroke="#aabbcc"/>'
    )
    gdoc = _parse(bare_schema, good_paint)
    assert gdoc.is_valid, [i.message for i in gdoc.report.issues]
    out = publication.static_drawing(gdoc)
    assert b"url(" in out and b"#lg" in out

    # Numeric and viewport edge arms.
    with pytest.raises(ValueError):
        publication._viewport_length("9" * 400, "width")
    with pytest.raises(ValueError):
        publication._viewport_length("999999", "width")
    with pytest.raises(ValueError):
        publication._viewport_length("0", "width")
    with pytest.raises(ValueError):
        publication._viewport_length(None, "width")
    with pytest.raises(ValueError):
        publication._check_shape_number("9" * 400)
    with pytest.raises(ValueError):
        publication._check_shape_number("99999999")
    with pytest.raises(ValueError):
        publication._check_shape_number("not-a-number")
    vb_root = RelaxNGElement.from_etree(
        ET.fromstring(f'<svg xmlns="{SVG_NS}" width="10" height="10" viewBox="0 0 10"/>')
    )
    with pytest.raises(ValueError):
        publication._check_viewport(vb_root)
    for bad_vb in ("0 0 -5 10", "0 0 10 0", "0 0 10 1e999", "1e20 0 10 10"):
        bad_root = RelaxNGElement.from_etree(
            ET.fromstring(f'<svg xmlns="{SVG_NS}" width="10" height="10" viewBox="{bad_vb}"/>')
        )
        with pytest.raises(ValueError):
            publication._check_viewport(bad_root)
    no_vb_root = RelaxNGElement.from_etree(
        ET.fromstring(f'<svg xmlns="{SVG_NS}" width="10px" height="10px"/>')
    )
    publication._check_viewport(no_vb_root)
    publication._check_shape_number("12px")
    publication._check_shape_number("50%")


def test_static_drawing_rejects_nonallowlisted_and_event_content(monkeypatch):
    def tree(xml: str) -> RelaxNGElement:
        return RelaxNGElement.from_etree(ET.fromstring(xml))

    bad_trees = [
        f'<svg xmlns="{SVG_NS}" width="10" height="10"><script/></svg>',
        f'<svg xmlns="{SVG_NS}" width="10" height="10"><style/></svg>',
        f'<svg xmlns="{SVG_NS}" width="10" height="10"><foreignObject/></svg>',
        f'<svg xmlns="{SVG_NS}" width="10" height="10"><metadata/></svg>',
        f'<svg xmlns="{SVG_NS}" width="10" height="10"><rect width="2" height="2" onload="x()"/></svg>',
        f'<svg xmlns="{SVG_NS}" width="10" height="10"><rect width="2" height="2" style="fill:red"/></svg>',
        f'<svg xmlns="{SVG_NS}" width="10" height="10" xmlns:h="http://evil.invalid"><h:div/></svg>',
        f'<svg xmlns="{SVG_NS}" width="10" height="10" xmlns:h="http://evil.invalid" h:a="1"/>',
        f'<svg xmlns="{SVG_NS}" width="10" height="10" xml:lang="en"/>',
        f'<svg xmlns="{SVG_NS}" width="10" height="10" xmlns:xlink="{XLINK_NS}"><rect width="2" height="2" xlink:href="#r"/></svg>',
        f'<svg xmlns="{SVG_NS}" width="10" height="10" xmlns:xlink="{XLINK_NS}" xlink:title="t"/>',
        f'<svg xmlns="{SVG_NS}" width="10" height="10"><use href="#a"/></svg>',
        f'<svg xmlns="{SVG_NS}" width="10" height="10"><rect width="2" height="2" fill="expression(alert(1))"/></svg>',
        f'<svg xmlns="{SVG_NS}" width="10" height="10"><rect width="2" height="2" fill="u\\72l(http://evil)"/></svg>',
        f'<svg xmlns="{SVG_NS}" width="10" height="10"><stop stop-color="url(http://evil)"/></svg>',
        f'<svg xmlns="{SVG_NS}" width="10" height="10"><rect width="2" height="2" fill="url( #bad id )"/></svg>',
        '<svg width="10" height="10"/>',
        f'<svg xmlns="{SVG_NS}" width="10" height="10" xmlns:xlink="{XLINK_NS}"><use xlink:href=" #bad"/></svg>',
        f'<svg xmlns="{SVG_NS}" width="10" height="10" xmlns:xlink="{XLINK_NS}"><use xlink:href="#unknown:colon"/></svg>',
    ]
    for xml in bad_trees:
        with pytest.raises(ValueError):
            publication._check_tree(tree(xml))

    ok = tree(
        f'<svg xmlns="{SVG_NS}" width="10" height="10" xml:space="preserve" display="inline">'
        f'<rect width="2" height="2" visibility="visible" fill="none" stroke="none"/></svg>'
    )
    publication._check_tree(ok)

    assert publication._local_fragment("#abc") == "abc"
    with pytest.raises(ValueError):
        publication._local_fragment(" #abc")
    with pytest.raises(ValueError):
        publication._local_fragment("?q=#abc")

    # Reference expansion budget guard covers blowup on a small tree.
    small = tree(
        f'<svg xmlns="{SVG_NS}" width="10" height="10"><g><rect width="1" height="1"/></g></svg>'
    )
    monkeypatch.setattr(publication, "_MAX_EXPANSIONS", 2)
    with pytest.raises(ValueError):
        publication._check_tree(small)


def test_static_drawing_budgets_and_document_contract(monkeypatch: pytest.MonkeyPatch, bare_schema):
    doc = _parse(bare_schema, (FIXTURES / "shapes.svg").read_bytes())
    path_doc = _parse(
        bare_schema, f'<svg xmlns="{SVG_NS}" width="10" height="10"><path d="M1 2 L3 4"/></svg>'
    )

    with monkeypatch.context() as m:
        m.setattr(publication, "_MAX_ELEMENTS", 1)
        with pytest.raises(ValueError):
            publication.static_drawing(doc)
    with monkeypatch.context() as m:
        m.setattr(publication, "_MAX_ATTR_TEXT", 2)
        with pytest.raises(ValueError):
            publication.static_drawing(path_doc)
    with monkeypatch.context() as m:
        m.setattr(publication, "_MAX_OUTPUT_BYTES", 8)
        with pytest.raises(ValueError):
            publication.static_drawing(doc)

    with pytest.raises(TypeError):
        publication.static_drawing(object())

    toy = (
        '<grammar xmlns="http://relaxng.org/ns/structure/1.0">'
        '<start><element name="other"><attribute name="width"/>'
        '<attribute name="height"/></element></start></grammar>'
    )
    toy_schema = RelaxNGSchema.compile(BytesIO(toy.encode("ascii")))
    toy_doc = toy_schema.parse(StringIO('<other width="10" height="10"/>'))
    assert toy_doc.is_valid
    with pytest.raises(ValueError, match="pinned"):
        publication.static_drawing(toy_doc)

    invalid_doc = _parse(bare_schema, f'<svg xmlns="{SVG_NS}" width="10" height="10"><nope/></svg>')
    with pytest.raises(ValidationError):
        publication.static_drawing(invalid_doc)
    stale_doc = _parse(bare_schema, (FIXTURES / "shapes.svg").read_bytes())
    stale_doc.root.set_attribute("width", "121")
    assert not stale_doc.interpretations_current
    with pytest.raises(ExtensionValidationIncompleteError):
        publication.static_drawing(stale_doc)


def test_profile_policy_and_direct_resource_closure_target_svg_rng(catalog, svg_cache):
    assert publication.PROFILE_ID == PROFILE_ID
    assert not hasattr(publication, "REQUIREMENT_ID")
    assert "REQUIREMENT_ID" not in publication.__all__
    for name in ("drawing_from_input", "drawing_viewport", "static_drawing", "svg_rng_factory"):
        doc = getattr(publication, name).__doc__
        assert doc and ":param" in doc and ":returns:" in doc

    base = Catalog.discover()
    grant = ExtensionGrant(base, COLLECTION_KEY, entry_point_value=ENTRY_VALUE)
    granted = Catalog.discover(extension_grants=(grant,))
    report_policy = ExtensionPolicy(collections=(COLLECTION_KEY,), extension_validation="report")
    methods = granted.methods_for(SCHEMA_ID, extension_policy=report_policy)
    assert {spec.name for spec in methods.operations} == {
        "area",
        "contains_point",
        "local_bounds",
    }
    assert [claim.collection for claim in methods.claims] == [COLLECTION_KEY]
    assert methods.claims[0].selected is True
    off = granted.methods_for(SCHEMA_ID, extension_policy="off")
    assert off.operations == () and off.rules == ()
    assert [claim.collection for claim in off.claims] == [COLLECTION_KEY]
    assert off.claims[0].operations_enabled is False
    assert off.claims[0].validation_enabled is False

    # The pinned archive is reached directly through the schema closure, with
    # no synthetic data requirement record.
    with pytest.raises(KeyError):
        catalog.get(f"{NS}/requirement/svg-tiny-1.2@1")
    schema = catalog.get(SCHEMA_ID)
    assert [str(item.to_id()) for item in schema.closure] == [RESOURCE_ID]
    source = catalog.schema_source(SCHEMA_ID)
    assert [str(item.id) for item in source.closure] == [RESOURCE_ID]
    resource = catalog.get(RESOURCE_ID)
    assert resource.entry_sha256 == (
        "e9048dbaa193573d3244a3c652a9a13c2be551990577d28c08d53448115d10e7"
    )

    policy = CatalogResourcePolicy(
        base,
        RemoteResourcePolicy(),
        store=_store(svg_cache),
        fetch_mode=FetchMode.OFFLINE,
    )
    verified = policy.read(RESOURCE_ID, base=None, purpose="schema")
    assert isinstance(verified, ResourceData)
    with pytest.raises(TypeError):
        publication.svg_rng_factory(
            resource=verified,
            options={},
            resource_policy=RemoteResourcePolicy(),
            document=None,
        )
    with pytest.raises(PlanDefinitionError):
        publication.svg_rng_factory(
            resource=verified,
            options={"unsupported": True},
            resource_policy=policy,
            document=None,
        )
    wrong = ResourceData(verified.source_id, b"not the driver")
    with pytest.raises(PlanDefinitionError):
        publication.svg_rng_factory(
            resource=wrong,
            options={},
            resource_policy=policy,
            document=None,
        )
