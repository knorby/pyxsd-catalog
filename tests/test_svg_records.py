"""Official SVG catalog records: the dated archive resource, schema, and format."""

from __future__ import annotations

from pathlib import Path

from pyxsd.catalog import (
    FormatRecord,
    ManifestReader,
    ResourceRecord,
    SchemaRecord,
)

PACKAGE_ROOT = Path(__file__).resolve().parents[1] / "src" / "pyxsd_catalog"
MANIFESTS = PACKAGE_ROOT / "manifests"
NAMESPACE = "pyxsd.official"
ARCHIVE_URL = "https://www.w3.org/TR/2008/REC-SVGTiny12-20081222/REC-SVGTiny12-20081222.zip"
ARCHIVE_SHA256 = "658fc2ba70f56bc342276f229473944f2b0780e8cf0af41564b685261c22ae52"
ARCHIVE_BYTES = 6_331_910
ENTRY = "REC-SVGTiny12-20081222/relaxng/Tiny-1.2.rng"
ENTRY_SHA256 = "e9048dbaa193573d3244a3c652a9a13c2be551990577d28c08d53448115d10e7"
SVG_NAMESPACE = "http://www.w3.org/2000/svg"


def cid(kind: str, name: str, revision: str) -> str:
    return f"catalog:{NAMESPACE}/{kind}/{name}@{revision}"


def test_svg_manifest_publishes_the_dated_archive_resource(catalog):
    assert "installed:pyxsd-catalog:official:svg.toml" in catalog.sources
    record = catalog.get(cid("resource", "svg-tiny-1.2", "2008-12-22"))
    assert isinstance(record, ResourceRecord)
    assert record.revision == "2008-12-22"
    assert record.url == ARCHIVE_URL
    assert record.path is None
    assert record.sha256 == ARCHIVE_SHA256
    assert record.byte_size == ARCHIVE_BYTES
    assert record.archive_entry == ENTRY
    assert record.entry_sha256 == ENTRY_SHA256
    assert record.media_type == "application/zip"
    assert record.license.startswith("W3C document use rules (Copyright (c) 2008 W3C")
    # The license string records the whole-archive audit, not just the notice
    # document: the stylesheet's software-rules notice and the metadata
    # example's CC BY-SA self-declaration are enumerated with it.
    assert "copyright-software notice in style/W3C-WD.css" in record.license
    assert "CC BY-SA 3.0 self-declaration in examples/metadata-license.svg" in record.license
    assert record.role

    manifest = ManifestReader.read(
        (MANIFESTS / "svg.toml").read_bytes(), source_id="official:svg.toml"
    )
    assert manifest.namespace == NAMESPACE
    assert manifest.manifest_revision == "2026-12-22"
    assert set(manifest.extension_data) == {"pyxsd.bindings.v1"}
    assert manifest.extension_bindings is not None
    (draft,) = manifest.extension_bindings.collections
    assert (draft.name, draft.revision, draft.binding) == ("svg", "1", "rng")
    assert manifest.aliases == {}

    # The upstream archive is not committed anywhere in the package; the
    # manifest only pins its URL, digest, size, and member digest.
    assert not list(PACKAGE_ROOT.rglob("*.zip"))
    assert not list(PACKAGE_ROOT.rglob("*.rng"))


def test_svg_schema_and_format_records(catalog):
    schema = catalog.get(cid("schema", "svg-tiny-1.2", "1"))
    assert isinstance(schema, SchemaRecord)
    assert schema.language == "rng"
    assert str(schema.resource.to_id()) == cid("resource", "svg-tiny-1.2", "2008-12-22")
    assert schema.namespaces == (SVG_NAMESPACE,)
    assert [str(item.to_id()) for item in schema.suggested_for] == [cid("format", "svg", "1")]

    svg = catalog.get(cid("format", "svg", "1"))
    assert isinstance(svg, FormatRecord)
    assert svg.representation == "xdm-document"
    assert svg.media_type == "image/svg+xml"
    assert svg.extensions == ("svg",)
    assert svg.root_namespaces == (SVG_NAMESPACE,)
    assert svg.root_local_names == ("svg",)
    assert [str(item.to_id()) for item in svg.suggested_schemas] == [
        cid("schema", "svg-tiny-1.2", "1")
    ]
