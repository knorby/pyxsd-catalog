"""Installed SVG Tiny 1.2 discovery and declarative schema-source proofs.

These tests run against the installed ``pyxsd-catalog`` wheel and exercise the
declarative SVG schema record through the public
:class:`~pyxsd.catalog.SchemaSource` interface. After explicit acquisition the
default transport is replaced with an empty fake and archive materialization is
denied, so offline compilation proves that the complete 36-include relative
closure resolves inside the verified W3C archive with zero requests. The schema
record declares the SVG operation collection as its default extension
selection; callers opt in with ``extensions="declared"`` while plain
``compile()`` stays grammar-only.
"""

from __future__ import annotations

import hashlib
import importlib.util
import inspect
import shutil
import socket
import sys
import tempfile
import zipfile
from io import BytesIO, StringIO
from pathlib import Path
from types import SimpleNamespace

import pytest

import pyxsd_catalog
from pyxsd import ExtensionPolicy, HttpClientTransport
from pyxsd.catalog import (
    Catalog,
    CatalogDefinitionError,
    ExtensionGrant,
    FormatRecord,
    ManifestReader,
    ResolvedArchive,
    ResourceCache,
    ResourceLimits,
    ResourceRecord,
    ResourceUnavailable,
    ResourceVerificationError,
    SchemaRecord,
    SchemaSource,
    VerifiedResourceStore,
)
from pyxsd.resource_policy import ResourceData
from pyxsd_catalog import svg

NAMESPACE = "pyxsd-catalog"
SCHEMA_ID = f"catalog:{NAMESPACE}/schema/svg-tiny-1.2@1"
RESOURCE_ID = f"catalog:{NAMESPACE}/resource/svg-tiny-1.2@2008-12-22"
FORMAT_ID = f"catalog:{NAMESPACE}/format/svg@1"
COLLECTION_KEY = f"{NAMESPACE}:svg@1"
ENTRY_VALUE = "pyxsd_catalog.svg.extensions:svg_extensions"
ARCHIVE_URL = "https://www.w3.org/TR/2008/REC-SVGTiny12-20081222/REC-SVGTiny12-20081222.zip"
ARCHIVE_SHA256 = "658fc2ba70f56bc342276f229473944f2b0780e8cf0af41564b685261c22ae52"
ARCHIVE_BYTES = 6_331_910
ENTRY = "REC-SVGTiny12-20081222/relaxng/Tiny-1.2.rng"
ENTRY_SHA256 = "e9048dbaa193573d3244a3c652a9a13c2be551990577d28c08d53448115d10e7"
ENTRY_BYTES = 2_051
DIRECT_INCLUDES = 36
MEMBER_PREFIX = "https://www.w3.org/TR/2008/REC-SVGTiny12-20081222/"
SVG_NAMESPACE = "http://www.w3.org/2000/svg"
SOURCE_BYTES = 80 * 1024 * 1024
SHAPES = f"""\
<svg xmlns="{SVG_NAMESPACE}" width="100" height="80" viewBox="0 0 100 80">
  <title>Shapes</title>
  <g id="shapes">
    <rect id="plate" x="0" y="0" width="40" height="20"/>
    <circle id="dot" cx="50" cy="40" r="8"/>
    <ellipse id="ring" cx="70" cy="40" rx="9" ry="4"/>
  </g>
</svg>
"""
INVALID_ROOT = '<?xml version="1.0"?>\n<drawing xmlns="http://www.w3.org/2000/svg"/>'
UNNAMESPACED_ROOT = '<?xml version="1.0"?>\n<svg width="1" height="1"/>'


def _trusted_catalog() -> Catalog:
    base = Catalog.discover()
    grant = ExtensionGrant(base, COLLECTION_KEY, entry_point_value=ENTRY_VALUE)
    return Catalog.discover(extension_grants=(grant,))


def _source(catalog: Catalog, cache_root: Path) -> SchemaSource:
    return catalog.schema_source(SCHEMA_ID, cache_root=cache_root)


def _install_empty_transport(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    fake = SimpleNamespace(requests=[])

    def deny_fetch(self, url: str, *, limits: object) -> object:
        fake.requests.append(url)
        raise AssertionError(f"network fetch attempted: {url}")

    def deny_resolution(*args: object, **kwargs: object) -> object:
        raise AssertionError("network address resolution attempted")

    monkeypatch.setattr(HttpClientTransport, "fetch", deny_fetch)
    monkeypatch.setattr(socket, "getaddrinfo", deny_resolution)
    return fake


def _deny_temporary_materialization(monkeypatch: pytest.MonkeyPatch) -> None:
    def deny_materialize(self: object) -> object:
        raise AssertionError("archive materialization attempted")

    def deny_tempdir(*args: object, **kwargs: object) -> object:
        raise AssertionError("temporary directory materialization attempted")

    monkeypatch.setattr(ResolvedArchive, "materialize", deny_materialize)
    monkeypatch.setattr(tempfile, "TemporaryDirectory", deny_tempdir)


def _verified_archive(cache: object) -> bytes:
    record = Catalog.discover().get(RESOURCE_ID)
    store = VerifiedResourceStore(ResourceCache(cache), ResourceLimits(source_bytes=SOURCE_BYTES))
    view = store.cached(record, provenance=record.provenance, authorize=lambda _r, _o: None)
    assert view is not None
    archive = view.archive
    assert archive is not None
    return archive.read_bytes()


def _assert_valid_schema(schema: object) -> None:
    schema.require_valid()
    assert schema.report.error_count == 0
    assert not schema.report.issues


def _assert_typing_plan(schema: object) -> None:
    """Record the projection's direct routes; none of the shapes fall back generic."""
    plan = schema.projection
    for local in ("svg", "rect", "circle", "ellipse"):
        (route,) = [
            item
            for item in plan.routes.values()
            if item.expanded_name == f"{{{SVG_NAMESPACE}}}{local}"
        ]
        assert route.generic_reason is None, local
        if local == "svg":
            assert route.route_id in plan.roots


def _assert_typed_parse(schema: object) -> None:
    document = schema.parse(StringIO(SHAPES))
    assert document.report.error_count == 0
    assert not document.report.issues
    plan = schema.projection
    root = document.root
    (group,) = root.g
    rect = group.rect[0]
    circle = group.circle[0]
    ellipse = group.ellipse[0]
    assert [type(item).__name__ for item in (rect, circle, ellipse)] == [
        "Rect",
        "Circle",
        "Ellipse",
    ]
    for element, local in (
        (root, "svg"),
        (group, "g"),
        (rect, "rect"),
        (circle, "circle"),
        (ellipse, "ellipse"),
    ):
        expected = plan.resolve_route(f"{{{SVG_NAMESPACE}}}{local}").route_id
        assert type(element)._relaxng_route_id_ == expected, local


def _assert_rejections(schema: object) -> None:
    invalid = schema.parse(StringIO(INVALID_ROOT))
    assert invalid.report.error_count > 0
    unnamespaced = schema.parse(StringIO(UNNAMESPACED_ROOT))
    assert unnamespaced.report.error_count > 0


def _sample_document(schema: object):
    return schema.parse(
        StringIO(
            f"""<svg xmlns="{SVG_NAMESPACE}" width="100" height="80">
              <g id="shapes"><rect x="2" y="3" width="12" height="5"/>
              <circle cx="50" cy="40" r="8"/><ellipse cx="70" cy="40" rx="9" ry="4"/></g>
            </svg>"""
        )
    )


@pytest.fixture(scope="module")
def discovered() -> Catalog:
    return Catalog.discover()


@pytest.fixture(scope="module")
def svg_cache() -> Path:
    """A shared verified cache holding the dated archive, fetched once."""
    cache = Path(tempfile.gettempdir()) / "pyxsd-catalog-svg-test-cache"
    _source(_trusted_catalog(), cache).fetch()
    return cache


def test_tests_run_against_the_installed_catalog_distribution():
    package = Path(pyxsd_catalog.__file__).resolve()
    assert package.is_relative_to(Path(sys.prefix).resolve())


def test_installed_catalog_discovers_svg_schema_and_operations_manifests(discovered):
    assert "installed:pyxsd-catalog:pyxsd-catalog:svg/schema" in discovered.sources
    assert "installed:pyxsd-catalog:pyxsd-catalog:svg/operations" in discovered.sources
    schema = discovered.get(SCHEMA_ID)
    assert isinstance(schema, SchemaRecord)
    assert schema.namespace == NAMESPACE
    assert schema.provenance is not None
    assert schema.provenance.manifest_id == "svg/schema"
    assert schema.provenance.manifest_path == "svg/manifests/schema.toml"
    assert schema.provenance.manifest_revision == "2026-12-28"
    assert schema.provenance.source_id == "installed:pyxsd-catalog:pyxsd-catalog:svg/schema"
    assert schema.language == "rng"
    assert str(schema.resource.to_id()) == RESOURCE_ID
    assert schema.namespaces == (SVG_NAMESPACE,)
    assert [str(item.to_id()) for item in schema.suggested_for] == [FORMAT_ID]
    assert [str(item.to_id()) for item in schema.closure] == [RESOURCE_ID]
    assert schema.binding is None and schema.resolver is None
    assert schema.extensions == "declared"
    assert schema.acquisition is not None
    assert schema.acquisition.origins == ("https://www.w3.org",)
    assert schema.acquisition.max_response_bytes == SOURCE_BYTES

    resource = discovered.get(RESOURCE_ID)
    assert isinstance(resource, ResourceRecord)
    assert resource.revision == "2008-12-22"
    assert resource.url == ARCHIVE_URL
    assert resource.path is None
    assert resource.sha256 == ARCHIVE_SHA256
    assert resource.byte_size == ARCHIVE_BYTES
    assert resource.archive_entry == ENTRY
    assert resource.entry_sha256 == ENTRY_SHA256
    assert resource.media_type == "application/zip"
    assert resource.license.startswith("W3C document use rules (Copyright (c) 2008 W3C")
    assert "copyright-software notice in style/W3C-WD.css" in resource.license
    assert "CC BY-SA 3.0 self-declaration in examples/metadata-license.svg" in resource.license
    assert resource.role

    svg_format = discovered.get(FORMAT_ID)
    assert isinstance(svg_format, FormatRecord)
    assert svg_format.representation == "xdm-document"
    assert svg_format.media_type == "image/svg+xml"
    assert svg_format.extensions == ("svg",)
    assert svg_format.root_namespaces == (SVG_NAMESPACE,)
    assert svg_format.root_local_names == ("svg",)
    assert [str(item.to_id()) for item in svg_format.suggested_schemas] == [SCHEMA_ID]

    collection = discovered.extension_index.collections[COLLECTION_KEY]
    assert str(collection.target) == SCHEMA_ID
    assert collection.binding == "rng"
    assert collection.entry_point == "svg"
    assert collection.supplier == "pyxsd-catalog"
    assert collection.provenance.manifest_id == "svg/operations"
    assert collection.provenance.manifest_path == "svg/manifests/operations.toml"
    assert collection.provenance.source_id == "installed:pyxsd-catalog:pyxsd-catalog:svg/operations"
    assert discovered.extension_index.defaults_for(SCHEMA_ID) == (COLLECTION_KEY,)

    manifests = Path(svg.__file__).resolve().parent / "manifests"
    schema_manifest = ManifestReader.read(
        (manifests / "schema.toml").read_bytes(),
        source_id="package:pyxsd_catalog:svg/manifests/schema.toml",
    )
    assert schema_manifest.manifest_id == "svg/schema"
    assert schema_manifest.namespace == NAMESPACE
    assert schema_manifest.manifest_revision == "2026-12-28"
    assert schema_manifest.extension_data == {}
    operations_manifest = ManifestReader.read(
        (manifests / "operations.toml").read_bytes(),
        source_id="package:pyxsd_catalog:svg/manifests/operations.toml",
    )
    assert operations_manifest.manifest_id == "svg/operations"
    assert operations_manifest.namespace == NAMESPACE
    assert operations_manifest.manifest_revision == "2026-12-25"
    assert "pyxsd.bindings.v1" in operations_manifest.extension_data
    assert operations_manifest.extension_bindings is not None
    draft, lexical = operations_manifest.extension_bindings.collections
    assert (draft.name, draft.revision, draft.binding) == ("svg", "1", "rng")
    assert (lexical.name, lexical.revision, lexical.binding) == ("svg2", "1", "xml")


def test_svg_schema_wrapper_and_shared_policy_module_are_absent():
    assert importlib.util.find_spec("pyxsd_catalog.svg.schemas") is None
    assert importlib.util.find_spec("pyxsd_catalog._schemas") is None
    assert not hasattr(svg, "compile_schema")
    assert not hasattr(svg, "fetch_schema")
    svg_root = Path(svg.__file__).resolve().parent
    assert not (svg_root / "schemas.py").exists()
    assert (svg_root / "manifests" / "schema.toml").is_file()
    assert (svg_root / "manifests" / "operations.toml").is_file()
    manifests_root = Path(pyxsd_catalog.__file__).resolve().parent / "manifests"
    assert not (manifests_root / "svg.toml").exists()
    assert not list(svg_root.rglob("*.zip"))
    assert not list(svg_root.rglob("*.rng"))
    assert "variant" not in inspect.signature(Catalog.schema_source).parameters
    for method in (SchemaSource.fetch, SchemaSource.compile):
        assert "variant" not in inspect.signature(method).parameters


def test_schema_source_declares_closure_acquisition_and_declared_extensions(discovered, tmp_path):
    cache = tmp_path / "cache"
    source = _source(discovered, cache)
    assert isinstance(source, SchemaSource)
    assert str(source.record.id) == SCHEMA_ID
    assert source.schema is source.record
    assert [str(item.id) for item in source.closure] == [RESOURCE_ID]
    assert source.acquisition is not None
    assert source.acquisition.origins == ("https://www.w3.org",)
    assert source.acquisition.max_response_bytes == SOURCE_BYTES
    assert source.resolver is None
    assert source.extensions == "declared"
    assert not cache.exists()


def test_dated_closure_round_trip(svg_cache, monkeypatch):
    catalog = _trusted_catalog()
    source = _source(catalog, svg_cache)
    fetched = source.fetch()
    assert [str(item.record_id) for item in fetched] == [RESOURCE_ID]
    assert [item.digest for item in fetched] == [ENTRY_SHA256]
    assert [item.source_digest for item in fetched] == [ARCHIVE_SHA256]
    assert [item.archive_entry for item in fetched] == [ENTRY]

    archive = _verified_archive(svg_cache)
    assert len(archive) == ARCHIVE_BYTES
    assert hashlib.sha256(archive).hexdigest() == ARCHIVE_SHA256
    with zipfile.ZipFile(BytesIO(archive)) as members:
        driver = members.read(ENTRY)
    assert len(driver) == ENTRY_BYTES
    assert hashlib.sha256(driver).hexdigest() == ENTRY_SHA256
    assert driver.count(b"<include") == DIRECT_INCLUDES

    fake = _install_empty_transport(monkeypatch)
    _deny_temporary_materialization(monkeypatch)

    schema = source.compile()
    _assert_valid_schema(schema)
    dependencies = schema.dependencies
    assert len(dependencies) == DIRECT_INCLUDES + 1
    identity = f"#{RESOURCE_ID}"
    for dependency in dependencies:
        assert dependency.canonical_id.startswith(MEMBER_PREFIX)
        assert dependency.canonical_id.endswith(identity)
    (driver_dependency,) = (
        item for item in dependencies if item.canonical_id.startswith(f"{MEMBER_PREFIX}{ENTRY}")
    )
    assert driver_dependency.content_sha256 == ENTRY_SHA256

    _assert_typing_plan(schema)
    _assert_typed_parse(schema)
    _assert_rejections(schema)
    grammar_doc = _sample_document(schema)
    assert not hasattr(grammar_doc.root.g[0].rect[0], "area")
    assert grammar_doc.validation.status == "disabled"

    assert source.compile() is schema
    fresh = source.compile(fresh=True)
    assert fresh is not schema
    _assert_valid_schema(fresh)
    _assert_typed_parse(fresh)
    assert [str(item.record_id) for item in source.fetch()] == [RESOURCE_ID]
    assert fake.requests == []


def test_default_declared_operations_and_grammar_only_off(svg_cache, tmp_path):
    catalog = _trusted_catalog()
    source = _source(catalog, svg_cache)

    grammar_only = source.compile()
    grammar_doc = _sample_document(grammar_only)
    assert not hasattr(grammar_doc.root.g[0].rect[0], "area")
    assert grammar_doc.validation.status == "disabled"
    assert grammar_doc.is_valid and grammar_doc.report.error_count == 0

    declared = source.compile(extensions="declared")
    assert declared is not grammar_only
    declared_doc = _sample_document(declared)
    assert declared_doc.root.g[0].rect[0].area() == 60.0
    assert declared_doc.validation.policy.operations == "auto"
    assert declared_doc.validation.policy.extension_validation == "report"
    assert declared_doc.validation.base_valid is True
    assert source.compile(extensions="declared") is declared

    declared_off = source.compile(extensions="declared", extension_policy="off")
    assert declared_off is not declared and declared_off is not grammar_only
    off_doc = _sample_document(declared_off)
    assert not hasattr(off_doc.root.g[0].rect[0], "area")
    assert off_doc.validation.status == "disabled"

    explicit_off = source.compile(extension_policy="off")
    assert explicit_off is not declared
    assert not hasattr(_sample_document(explicit_off).root.g[0].rect[0], "area")

    operations_off = ExtensionPolicy(operations="off", extension_validation="report")
    operations_off_schema = source.compile(extensions="declared", extension_policy=operations_off)
    operations_off_doc = _sample_document(operations_off_schema)
    assert operations_off_doc.root.g[0].rect[0].area() == 60.0
    assert operations_off_doc.validation.policy.operations == "off"

    with pytest.raises(TypeError, match="extension_policy"):
        source.compile(extension_policy="bogus")
    with pytest.raises(TypeError, match="extensions"):
        source.compile(extensions=object())


def test_declared_extensions_require_a_grant(svg_cache):
    catalog = Catalog.discover()
    source = _source(catalog, svg_cache)
    selection = catalog.extension_selection(SCHEMA_ID)
    assert selection.claims and selection.claims[0].blocked
    assert not selection.claims[0].effective
    blocked = source.compile(extensions="declared")
    assert not hasattr(_sample_document(blocked).root.g[0].rect[0], "area")
    with pytest.raises(CatalogDefinitionError, match=r"blocked|grant"):
        source.compile(
            extensions="declared",
            extension_policy=ExtensionPolicy(collections=(COLLECTION_KEY,)),
        )


def test_compile_cache_partitions_stale_selections_and_roots(svg_cache, tmp_path):
    catalog = _trusted_catalog()
    source = _source(catalog, svg_cache)
    declared = source.compile(extensions="declared")
    assert source.compile(extensions="declared") is declared
    grammar = source.compile()
    declared_off = source.compile(extensions="declared", extension_policy="off")
    assert len({id(declared), id(grammar), id(declared_off)}) == 3

    untrusted = _source(Catalog.discover(), svg_cache)
    untrusted_declared = untrusted.compile(extensions="declared")
    assert untrusted_declared is not declared
    assert not hasattr(_sample_document(untrusted_declared).root.g[0].rect[0], "area")

    enforce = ExtensionPolicy(extension_validation="enforce")
    enforced = source.compile(extensions="declared", extension_policy=enforce)
    assert enforced is not declared
    assert source.compile(extensions="declared", extension_policy=enforce) is enforced
    cycle_doc = _sample_document(enforced)
    assert cycle_doc.validation.policy.extension_validation == "enforce"

    fresh_one = source.compile(extensions="declared", fresh=True)
    fresh_two = source.compile(extensions="declared", fresh=True)
    assert fresh_one is not fresh_two and fresh_one is not declared
    assert _sample_document(fresh_one).root.g[0].rect[0].area() == 60.0
    current = source.compile(extensions="declared")
    assert current is fresh_two

    other_root = tmp_path / "other-cache"
    shutil.copytree(svg_cache, other_root)
    other = _source(catalog, other_root)
    other_declared = other.compile(extensions="declared")
    assert other_declared is not declared
    assert other.compile(extensions="declared") is other_declared

    private_builder = svg.svg_extensions()
    private_one = source.compile(extensions=private_builder)
    private_two = source.compile(extensions=private_builder)
    assert private_one is not private_two and private_one is not current
    assert _sample_document(private_one).root.g[0].rect[0].area() == 60.0
    assert source.compile(extensions="declared") is current


def test_compile_allows_network_only_when_explicitly_requested(tmp_path, monkeypatch):
    cache = tmp_path / "ondemand"
    catalog = _trusted_catalog()
    source = _source(catalog, cache)
    schema = source.compile(extensions="declared", allow_network=True)
    _assert_valid_schema(schema)
    _assert_typing_plan(schema)
    assert _sample_document(schema).root.g[0].rect[0].area() == 60.0
    assert source.compile(extensions="declared", allow_network=True) is schema

    fake = _install_empty_transport(monkeypatch)
    _deny_temporary_materialization(monkeypatch)

    offline = source.compile(extensions="declared", fresh=True)
    assert offline is not schema
    _assert_valid_schema(offline)
    _assert_rejections(offline)
    assert [str(item.record_id) for item in source.fetch()] == [RESOURCE_ID]
    assert fake.requests == []


def test_compile_without_network_never_fetches_missing_resources(tmp_path, monkeypatch):
    fake = _install_empty_transport(monkeypatch)
    catalog = _trusted_catalog()
    cache = tmp_path / "empty"
    source = _source(catalog, cache)
    with pytest.raises(ResourceUnavailable) as caught:
        source.compile()
    assert fake.requests == []
    assert caught.value.remediation is not None
    assert "Catalog.fetch" in caught.value.remediation.summary
    assert not cache.exists()


def test_wrong_digest_fails_closed_without_transport(tmp_path, svg_cache, monkeypatch):
    record = Catalog.discover().get(RESOURCE_ID)
    cache = tmp_path / "tampered"
    store = VerifiedResourceStore(ResourceCache(cache), ResourceLimits(source_bytes=SOURCE_BYTES))
    with pytest.raises(ResourceVerificationError):
        store.put(
            record,
            ResourceData(record.url, b"definitely not the pinned archive"),
            provenance=record.provenance,
        )
    store.put(
        record,
        ResourceData(record.url, _verified_archive(svg_cache)),
        provenance=record.provenance,
    )
    object_path = cache / "objects" / "sha256" / record.sha256
    corrupted = bytearray(object_path.read_bytes())
    corrupted[len(corrupted) // 2] ^= 0xFF
    object_path.write_bytes(bytes(corrupted))

    fake = _install_empty_transport(monkeypatch)
    source = _source(_trusted_catalog(), cache)
    with pytest.raises(ResourceVerificationError):
        source.compile()
    assert fake.requests == []
