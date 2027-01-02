"""Installed MusicXML discovery and declarative OASIS schema-source proofs.

These tests run against the installed ``pyxsd-catalog`` wheel and exercise the
declarative MusicXML 4.0 schema record through the public
:class:`~pyxsd.catalog.SchemaSource` interface. After explicit
acquisition the default transport is replaced with an empty fake and archive
materialization is denied, so offline compilation proves that the absolute
XML/XLink imports resolve through the declared OASIS resolver with zero
requests.
"""

from __future__ import annotations

import importlib.resources
import importlib.util
import inspect
import socket
import sys
import tempfile
from dataclasses import replace
from hashlib import sha256
from io import BytesIO, StringIO
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

import pytest

import pyxsd_catalog
from pyxsd import HttpClientTransport, ParseModes
from pyxsd.catalog import (
    Catalog,
    FormatRecord,
    ManifestReader,
    PackageLocator,
    ResolvedArchive,
    ResourceCache,
    ResourceRecord,
    ResourceUnavailable,
    ResourceVerificationError,
    SchemaRecord,
    SchemaSource,
    VerifiedResourceStore,
    XmlCatalog,
    XmlCatalogResolver,
)
from pyxsd.formats.mxl import (
    MXL_FORMAT,
    MXL_PACKAGE_MEDIA_TYPE,
    MXL_SCORE_MEDIA_TYPE,
    MxlImportAdapter,
)
from pyxsd.pipeline import (
    AdapterContext,
    DocumentProvenance,
    FormatRef,
    Occurrence,
    PipelineDocument,
    SourceRef,
)
from pyxsd.pipeline.formats import FormatRegistry
from pyxsd.resource_policy import ResourceData
from pyxsd.xdm import XdmDocument, as_xdm

MANIFESTS = Path(pyxsd_catalog.__file__).resolve().parent / "musicxml" / "manifests"
NAMESPACE = "pyxsd-catalog"
ORIGINS = (
    "https://codeload.github.com",
    "https://release-assets.githubusercontent.com",
    "https://github.com",
)
SOURCE_BYTES = 80 * 1024 * 1024
MODE = ParseModes.LAX_NAMESPACED


ARCHIVE_URL = "https://github.com/w3c-cg/musicxml/releases/download/v4.0/musicxml-4.0.zip"
ARCHIVE_SHA = "4c815790c6cdcceef6b5c6a3c17b7229f52c2754eb31b61a63d30f60ef41acbc"
FILES = {
    "musicxml-4.0-xsd": (
        "schema/musicxml.xsd",
        "bfe37ed25a9ec00e6f2591d53df260b84efe12aed209ba3ac0a76f9287665a99",
    ),
    "musicxml-4.0-container-xsd": (
        "schema/container.xsd",
        "deddcc2f51e856de21397bbe25e2cf304ca9e3253b0d25dcc6349c390bc22fa6",
    ),
    "musicxml-4.0-xml-xsd": (
        "schema/xml.xsd",
        "616a3077df5cfc954ac74a75abe9697b95eef7a85dbe09367d995a483e840eb5",
    ),
    "musicxml-4.0-xlink-xsd": (
        "schema/xlink.xsd",
        "6e601f8eeb41618b50e4c7f944dff754e57ea43b602755470dda24c9c2f6df92",
    ),
}
CATALOG_SHA = "c6638aa0fcd67e52e995618560464b0af5944ba3b3dea2e686dc074f3198ad72"
CATALOG_URI = "https://www.musicxml.org/xsd/catalog.xml"


def cid(kind: str, name: str, revision: str = "1") -> str:
    return f"catalog:{NAMESPACE}/{kind}/{name}@{revision}"


@pytest.fixture(scope="module")
def catalog():
    return Catalog.discover()


def test_musicxml_manifest_publishes_archive_closure_and_rewrite_resources(catalog):
    assert "installed:pyxsd-catalog:pyxsd-catalog:musicxml/schema" in catalog.sources
    for name, (entry, entry_sha) in FILES.items():
        record = catalog.get(cid("resource", name, "4.0"))
        assert isinstance(record, ResourceRecord)
        assert record.revision == "4.0"
        assert record.url == ARCHIVE_URL
        assert record.path is None
        assert record.sha256 == ARCHIVE_SHA
        assert record.archive_entry == entry
        assert record.entry_sha256 == entry_sha
        assert record.media_type == "application/zip"
        assert "W3C Community Final Specification Agreement" in record.license
        assert record.role
        assert record.byte_size is None

    mapped = catalog.get(cid("resource", "musicxml-oasis-catalog"))
    assert isinstance(mapped, ResourceRecord)
    assert mapped.revision == "1"
    assert mapped.url is None
    assert mapped.path == "musicxml/assets/catalog.xml"
    assert mapped.sha256 == CATALOG_SHA
    assert mapped.media_type == "application/xml"
    assert mapped.license == "Apache-2.0"
    data = importlib.resources.files("pyxsd_catalog").joinpath(mapped.path).read_bytes()
    assert len(data) == mapped.byte_size
    assert sha256(data).hexdigest() == mapped.sha256

    data_sha = sha256(data).hexdigest()
    assert data_sha == mapped.sha256
    # The upstream archive is not committed; the catalog only carries the
    # mapping resource and pins exact member digests for the closure.
    assert (MANIFESTS / "schema.toml").is_file()
    manifest = ManifestReader.read(
        (MANIFESTS / "schema.toml").read_bytes(),
        source_id="package:pyxsd_catalog:musicxml/manifests/schema.toml",
    )
    assert manifest.manifest_id == "musicxml/schema"
    assert manifest.namespace == NAMESPACE
    assert manifest.manifest_revision == "2027-01-01"
    assert manifest.extension_data == {}
    assert manifest.aliases == {}


def test_packaged_musicxml_resolver_has_stable_base_uri(catalog):
    record = catalog.get(cid("resource", "musicxml-oasis-catalog"))
    schema = catalog.get(cid("schema", "musicxml-4.0"))
    assert record.url is None
    assert record.path == "musicxml/assets/catalog.xml"
    assert schema.resolver.base_uri == CATALOG_URI


def test_tampered_musicxml_mapping_never_uses_cached_remote_copy(catalog, tmp_path, monkeypatch):
    record = catalog.get(cid("resource", "musicxml-oasis-catalog"))
    original = importlib.resources.files("pyxsd_catalog").joinpath(record.path).read_bytes()
    store = VerifiedResourceStore(ResourceCache(tmp_path / "cache"))
    old_url = "https://example.invalid/catalog.xml"
    store.put(
        replace(record, path=None, url=old_url),
        ResourceData(old_url, original),
        provenance=record.provenance,
    )
    shadow = tmp_path / "shadow_musicxml"
    member = shadow / record.path
    member.parent.mkdir(parents=True)
    (shadow / "__init__.py").write_text("", encoding="utf-8")
    member.write_bytes(original + b"tampered")
    monkeypatch.syspath_prepend(str(tmp_path))
    provenance = replace(record.provenance, package=PackageLocator("shadow_musicxml"))
    with pytest.raises(ResourceVerificationError):
        store.read_local(record, provenance=provenance).read_bytes()


def test_musicxml_schema_and_format_records(catalog):
    xsd = catalog.get(cid("schema", "musicxml-4.0"))
    assert isinstance(xsd, SchemaRecord)
    assert xsd.language == "xsd"
    assert str(xsd.resource.to_id()) == cid("resource", "musicxml-4.0-xsd", "4.0")
    assert xsd.namespaces == ()
    assert [str(item.to_id()) for item in xsd.suggested_for] == [cid("format", "musicxml")]

    container = catalog.get(cid("schema", "musicxml-container-4.0"))
    assert isinstance(container, SchemaRecord)
    assert container.language == "xsd"
    assert str(container.resource.to_id()) == cid("resource", "musicxml-4.0-container-xsd", "4.0")
    assert container.namespaces == ()
    assert [str(item.to_id()) for item in container.suggested_for] == [cid("format", "mxl")]

    musicxml = catalog.get(cid("format", "musicxml"))
    assert isinstance(musicxml, FormatRecord)
    assert musicxml.representation == "xdm-document"
    assert musicxml.media_type == MXL_SCORE_MEDIA_TYPE
    assert musicxml.extensions == ("musicxml",)
    assert musicxml.root_namespaces == ()
    assert musicxml.root_local_names == ("score-partwise", "score-timewise", "opus")
    assert [str(item.to_id()) for item in musicxml.suggested_schemas] == [
        cid("schema", "musicxml-4.0")
    ]

    mxl = catalog.get(cid("format", "mxl"))
    assert isinstance(mxl, FormatRecord)
    assert mxl.representation == "binary"
    assert mxl.media_type == MXL_PACKAGE_MEDIA_TYPE
    assert mxl.extensions == ("mxl",)
    assert mxl.package_members == ("META-INF/container.xml",)
    assert mxl.root_namespaces == ()
    assert mxl.root_local_names == ()
    assert [str(item.to_id()) for item in mxl.suggested_schemas] == [
        cid("schema", "musicxml-container-4.0")
    ]


def test_musicxml_oasis_catalog_maps_absolute_urls_to_verified_resources(catalog, tmp_path):
    record = catalog.get(cid("resource", "musicxml-oasis-catalog"))
    store = VerifiedResourceStore(ResourceCache(tmp_path / "cache"))
    view = store.read_local(record, provenance=record.provenance)
    data = view.read_bytes()
    assert sha256(data).hexdigest() == CATALOG_SHA
    parsed = XmlCatalog.parse(data, uri=CATALOG_URI)
    resolver = XmlCatalogResolver(parsed)
    xml = cid("resource", "musicxml-4.0-xml-xsd", "4.0")
    xlink = cid("resource", "musicxml-4.0-xlink-xsd", "4.0")
    for scheme in ("http", "https"):
        xml_url = f"{scheme}://www.musicxml.org/xsd/xml.xsd"
        xlink_url = f"{scheme}://www.musicxml.org/xsd/xlink.xsd"
        assert resolver.resolve_uri(xml_url) == xml
        assert resolver.resolve_system(xml_url) == xml
        assert resolver.resolve_uri(xlink_url) == xlink
        assert resolver.resolve_system(xlink_url) == xlink
    assert resolver.resolve_uri("http://example.invalid/other.xsd") is None


def test_musicxml_records_compose_with_mxl_detection_and_import(catalog):
    mxl_record = catalog.get(cid("format", "mxl"))
    musicxml_record = catalog.get(cid("format", "musicxml"))
    stream = BytesIO()
    container = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b"<container><rootfiles>"
        b'<rootfile full-path="score.musicxml" media-type="application/vnd.recordare.musicxml+xml"/>'
        b"</rootfiles></container>"
    )
    score = b'<?xml version="1.0"?><score-partwise version="4.0"><part-list/></score-partwise>'
    with ZipFile(stream, "w") as archive:
        archive.writestr("mimetype", MXL_PACKAGE_MEDIA_TYPE, compress_type=ZIP_STORED)
        archive.writestr("META-INF/container.xml", container, compress_type=ZIP_DEFLATED)
        archive.writestr("score.musicxml", score, compress_type=ZIP_DEFLATED)
    data = stream.getvalue()

    package = PipelineDocument(
        as_xdm(data),
        FormatRef("application/octet-stream"),
        provenance=DocumentProvenance(SourceRef("score.mxl")),
    )
    inspection = FormatRegistry((mxl_record, musicxml_record)).inspect(package)
    candidate = next(
        item for item in inspection.formats.candidates if item.record_id == mxl_record.id
    )
    assert candidate.format == FormatRef(
        MXL_PACKAGE_MEDIA_TYPE, catalog_id=str(mxl_record.id), representation="binary"
    )
    assert [(item.code, item.value) for item in candidate.evidence] == [
        ("package-member", "META-INF/container.xml"),
        ("suffix", "mxl"),
    ]

    uncompressed = PipelineDocument(
        (XdmDocument.parse(score),),
        FormatRef("application/xml"),
        provenance=DocumentProvenance(SourceRef("score.musicxml")),
    )
    detected = FormatRegistry((mxl_record, musicxml_record)).inspect(uncompressed)
    score_candidate = next(
        item for item in detected.formats.candidates if item.record_id == musicxml_record.id
    )
    assert score_candidate.format == FormatRef(
        MXL_SCORE_MEDIA_TYPE, catalog_id=str(musicxml_record.id), representation="xdm-document"
    )
    assert [(item.code, item.value) for item in score_candidate.evidence] == [
        ("root-name", "score-partwise"),
        ("suffix", "musicxml"),
    ]

    occurrence = Occurrence(
        as_xdm(data)[0],
        "select",
        DocumentProvenance(SourceRef("fixture.mxl")),
        0,
        None,
        None,
    )
    imported = MxlImportAdapter().import_occurrence(occurrence, AdapterContext("import"))
    assert imported.document.format == MXL_FORMAT
    assert imported.document.tree.root_element.local_name == "score-partwise"
    assert imported.native.rootfile == "score.musicxml"
    assert imported.native.mimetype_issues == ()


RESOURCE_IDS = (
    "catalog:pyxsd-catalog/resource/musicxml-4.0-xsd@4.0",
    "catalog:pyxsd-catalog/resource/musicxml-4.0-xml-xsd@4.0",
    "catalog:pyxsd-catalog/resource/musicxml-4.0-xlink-xsd@4.0",
    "catalog:pyxsd-catalog/resource/musicxml-oasis-catalog@1",
)
DIGESTS = (
    "bfe37ed25a9ec00e6f2591d53df260b84efe12aed209ba3ac0a76f9287665a99",
    "616a3077df5cfc954ac74a75abe9697b95eef7a85dbe09367d995a483e840eb5",
    "6e601f8eeb41618b50e4c7f944dff754e57ea43b602755470dda24c9c2f6df92",
    "c6638aa0fcd67e52e995618560464b0af5944ba3b3dea2e686dc074f3198ad72",
)
SAMPLE = """\
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Voice</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes>
        <divisions>1</divisions>
        <time><beats>4</beats><beat-type>4</beat-type></time>
        <clef><sign>G</sign><line>2</line></clef>
      </attributes>
      <note>
        <pitch><step>C</step><octave>4</octave></pitch>
        <duration>4</duration>
        <type>whole</type>
      </note>
    </measure>
  </part>
</score-partwise>
"""


SCHEMA_ID = cid("schema", "musicxml-4.0")
CONTAINER_SCHEMA_ID = cid("schema", "musicxml-container-4.0")
OASIS_RESOURCE_ID = cid("resource", "musicxml-oasis-catalog")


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


def _assert_schema_parses(schema) -> None:
    assert schema.mode == ParseModes.LAX_NAMESPACED
    assert schema.report.error_count == 0
    assert not schema.report.issues
    document = schema.parse(StringIO(SAMPLE))
    assert document.report.error_count == 0
    assert not document.report.issues


def test_tests_run_against_the_installed_catalog_distribution():
    package = Path(pyxsd_catalog.__file__).resolve()
    assert package.is_relative_to(Path(sys.prefix).resolve())


def test_installed_catalog_discovers_musicxml_through_recursive_source():
    catalog = Catalog.discover()
    assert "installed:pyxsd-catalog:pyxsd-catalog:musicxml/schema" in catalog.sources
    schema = catalog.get(SCHEMA_ID)
    assert isinstance(schema, SchemaRecord)
    assert schema.namespace == NAMESPACE
    assert schema.provenance is not None
    assert schema.provenance.manifest_id == "musicxml/schema"
    assert schema.provenance.manifest_path == "musicxml/manifests/schema.toml"
    assert schema.provenance.manifest_revision == "2027-01-01"
    assert schema.provenance.source_id == "installed:pyxsd-catalog:pyxsd-catalog:musicxml/schema"
    assert schema.language == "xsd"
    assert str(schema.resource.to_id()) == cid("resource", "musicxml-4.0-xsd", "4.0")
    assert schema.namespaces == ()
    assert [str(item.to_id()) for item in schema.suggested_for] == [cid("format", "musicxml")]
    assert [str(item.to_id()) for item in schema.closure] == list(RESOURCE_IDS)
    assert schema.binding is not None
    assert schema.binding.preset == "lax-namespaced"
    assert dict(schema.binding.overrides) == {}
    assert schema.acquisition is not None
    assert schema.acquisition.origins == ORIGINS
    assert schema.acquisition.max_response_bytes == SOURCE_BYTES
    assert schema.resolver is not None
    assert schema.resolver.kind == "oasis-xml-catalog"
    assert str(schema.resolver.resource.to_id()) == OASIS_RESOURCE_ID
    assert schema.resolver.base_uri == CATALOG_URI
    assert schema.extensions is None


def test_musicxml_schema_wrapper_and_flat_manifest_are_absent():
    musicxml_root = Path(pyxsd_catalog.__file__).resolve().parent / "musicxml"
    assert not (musicxml_root / "schemas.py").exists()
    assert (
        importlib.resources.files("pyxsd_catalog")
        .joinpath("musicxml", "manifests", "schema.toml")
        .is_file()
    )
    manifests_root = Path(pyxsd_catalog.__file__).resolve().parent / "manifests"
    assert not (manifests_root / "musicxml.toml").exists()
    assert "variant" not in inspect.signature(Catalog.schema_source).parameters
    for method in (SchemaSource.fetch, SchemaSource.compile):
        assert "variant" not in inspect.signature(method).parameters


def test_schema_source_declares_closure_binding_acquisition_and_resolver(tmp_path):
    catalog = Catalog.discover()
    cache = tmp_path / "cache"
    source = catalog.schema_source(SCHEMA_ID, cache_root=cache)
    assert isinstance(source, SchemaSource)
    assert str(source.record.id) == SCHEMA_ID
    assert source.schema is source.record
    assert [str(item.id) for item in source.closure] == list(RESOURCE_IDS)
    assert source.binding.preset == "lax-namespaced"
    assert dict(source.binding.overrides) == {}
    assert source.acquisition is not None
    assert source.acquisition.origins == ORIGINS
    assert source.acquisition.max_response_bytes == SOURCE_BYTES
    assert source.resolver is not None
    assert source.resolver.kind == "oasis-xml-catalog"
    assert str(source.resolver.resource.to_id()) == OASIS_RESOURCE_ID
    assert source.resolver.base_uri == CATALOG_URI
    assert source.extensions is None
    assert not cache.exists()


def test_musicxml_container_schema_keeps_declarative_defaults(tmp_path):
    catalog = Catalog.discover()
    container = catalog.get(CONTAINER_SCHEMA_ID)
    assert isinstance(container, SchemaRecord)
    assert str(container.resource.to_id()) == cid("resource", "musicxml-4.0-container-xsd", "4.0")
    assert container.closure == (container.resource,)
    assert container.binding is None and container.acquisition is None
    assert container.resolver is None and container.extensions is None
    source = catalog.schema_source(CONTAINER_SCHEMA_ID, cache_root=tmp_path / "cache")
    assert source.binding.preset == "namespaced"
    assert not (tmp_path / "cache").exists()


def test_fetch_schema_then_compile_offline_with_oasis_mappings(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    catalog = Catalog.discover()
    source = catalog.schema_source(SCHEMA_ID, cache_root=cache)
    fetched = source.fetch()
    assert [str(item.record_id) for item in fetched] == list(RESOURCE_IDS)
    assert [item.digest for item in fetched] == list(DIGESTS)
    assert [item.archive_entry for item in fetched] == [
        "schema/musicxml.xsd",
        "schema/xml.xsd",
        "schema/xlink.xsd",
        None,
    ]

    fake = _install_empty_transport(monkeypatch)
    _deny_temporary_materialization(monkeypatch)

    schema = source.compile()
    _assert_schema_parses(schema)
    assert fake.requests == []

    assert source.compile() is schema
    assert catalog.schema_source(SCHEMA_ID, cache_root=str(cache)).compile() is schema
    fresh = source.compile(fresh=True)
    assert fresh is not schema
    _assert_schema_parses(fresh)
    assert fake.requests == []

    assert [str(item.record_id) for item in source.fetch()] == list(RESOURCE_IDS)
    assert fake.requests == []


def test_compile_schema_allows_network_from_empty_cache(tmp_path, monkeypatch):
    cache = tmp_path / "ondemand"
    catalog = Catalog.discover()
    source = catalog.schema_source(SCHEMA_ID, cache_root=cache)
    schema = source.compile(allow_network=True)
    _assert_schema_parses(schema)
    assert source.compile(allow_network=True) is schema

    fake = _install_empty_transport(monkeypatch)
    _deny_temporary_materialization(monkeypatch)

    offline = source.compile(fresh=True)
    assert offline is not schema
    _assert_schema_parses(offline)
    assert fake.requests == []

    assert [str(item.record_id) for item in source.fetch()] == list(RESOURCE_IDS)
    assert fake.requests == []


def test_compile_schema_without_network_never_fetches_missing_resources(tmp_path, monkeypatch):
    fake = _install_empty_transport(monkeypatch)
    catalog = Catalog.discover()
    cache = tmp_path / "empty"
    source = catalog.schema_source(SCHEMA_ID, cache_root=cache)
    with pytest.raises(ResourceUnavailable) as caught:
        source.compile()
    assert fake.requests == []
    assert caught.value.remediation is not None
    assert not cache.exists()


def test_musicxml_resolver_mismatch_fails_at_catalog_load(tmp_path):
    manifest = (MANIFESTS / "schema.toml").read_text(encoding="utf-8")
    mismatched = manifest.replace(
        'resource = "resource/musicxml-oasis-catalog@1"',
        'resource = "resource/musicxml-oasis-catalog@missing"',
    )
    path = tmp_path / "mismatch.toml"
    path.write_text(mismatched, encoding="utf-8")
    from pyxsd.catalog import CatalogDefinitionError, FileCatalogSource

    with pytest.raises(CatalogDefinitionError, match="resolver"):
        Catalog.load([FileCatalogSource(path)])
