"""Official MusicXML catalog records, OASIS mappings, formats, and MXL evidence."""

from __future__ import annotations

from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from conftest import COMPONENT_ROOT, component_url, seed_components
from pyxsd.catalog import (
    FormatRecord,
    ManifestReader,
    ResourceCache,
    ResourceRecord,
    SchemaRecord,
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
from pyxsd.xdm import XdmDocument, as_xdm

MANIFESTS = Path(__file__).resolve().parents[1] / "src" / "pyxsd_catalog" / "manifests"
NAMESPACE = "pyxsd.official"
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
CATALOG_SHA = "4b27c759b1de17415148c0c65293092a74f1bad8576ca5f4fb59305526143937"
CATALOG_URI = "https://www.musicxml.org/xsd/catalog.xml"


def cid(kind: str, name: str, revision: str = "1") -> str:
    return f"catalog:{NAMESPACE}/{kind}/{name}@{revision}"


def test_musicxml_manifest_publishes_archive_closure_and_rewrite_resources(catalog):
    assert "installed:pyxsd-catalog:official:musicxml.toml" in catalog.sources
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
    assert mapped.url == component_url("musicxml/catalog.xml")
    assert mapped.path is None
    assert mapped.sha256 == CATALOG_SHA
    assert mapped.media_type == "application/xml"
    assert mapped.license == "Apache-2.0"
    data = (COMPONENT_ROOT / "musicxml" / "catalog.xml").read_bytes()
    assert len(data) == mapped.byte_size
    assert sha256(data).hexdigest() == mapped.sha256

    data_sha = sha256(data).hexdigest()
    assert data_sha == mapped.sha256
    # The upstream archive is not committed; the catalog only carries the
    # mapping resource and pins exact member digests for the closure.
    assert (MANIFESTS / "musicxml.toml").is_file()
    manifest = ManifestReader.read(
        (MANIFESTS / "musicxml.toml").read_bytes(), source_id="official:musicxml.toml"
    )
    assert manifest.namespace == NAMESPACE
    assert manifest.manifest_revision == "2026-12-13"
    assert manifest.extension_data == {}
    assert manifest.aliases == {}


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
    seed_components(catalog, store)
    view = store.cached(record, provenance=record.provenance, authorize=lambda _r, _o: None)
    assert view is not None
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
