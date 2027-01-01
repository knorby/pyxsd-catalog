"""Embedded XRechnung assets: artifact contents, verified lazy reads, containment.

The XSLT stylesheet embeds the print rules and ships as a catalog resource.
Its bytes are read through public catalog
resource interfaces only: ``importlib.resources`` under the installed package
anchor (wheel, sdist, and zip importer alike), verified against the record's
SHA-256 and byte size on every read, and consumed by the atomic UBL invoice to
XHTML edge by canonical resource ID. A damaged or missing asset fails closed
before any stylesheet compilation.
"""

from __future__ import annotations

import hashlib
import importlib.resources
import json
import os
import shutil
import subprocess
import sys
import tarfile
import textwrap
import zipfile
from pathlib import Path

import pytest

import pyxsd_catalog
from pyxsd.catalog import (
    Catalog,
    CatalogDefinitionError,
    CatalogResourcePolicy,
    FetchMode,
    FileCatalogSource,
    PackageLocator,
    ResourceCache,
    ResourceRecord,
    VerifiedResourceStore,
)
from pyxsd.remote import RemoteResourcePolicy
from pyxsd.xslt import SerializationParameters, encode_xdm
from source_inventory import root_manifests
from xrechnung.conftest import (
    NS,
    STORE_LIMITS,
    UBL_FORMAT,
    XHTML_FORMAT,
    XHTML_TRANSFORM,
    XSL_PATH,
    XSL_RESOURCE,
    XSL_SHA256,
    XSL_SIZE,
    invoice_document,
    make_pipeline,
)

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "src" / "pyxsd_catalog" / "xrechnung" / "assets"
PACKAGE = Path(pyxsd_catalog.__file__).resolve().parent
DIST_INFO = "pyxsd_catalog-0.1.0.dist-info"
SDIST_PREFIX = "pyxsd_catalog-0.1.0/"
ASSETS = {XSL_PATH: XSL_SHA256}
MINIMAL_INVOICE = b"""<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
 xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
 xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
 <cbc:ID>ZIP-1</cbc:ID>
 <cac:LegalMonetaryTotal><cbc:PayableAmount currencyID="EUR">336.9</cbc:PayableAmount>
 </cac:LegalMonetaryTotal>
</Invoice>
"""


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def serialize(document) -> bytes:
    return encode_xdm(document.xdm, SerializationParameters(method="xml", encoding="UTF-8"))


def test_retired_invoice_css_asset_and_records_are_absent(catalog, artifacts):
    for identity in (
        f"{NS}/resource/xrechnung-invoice-css@1",
        f"{NS}/transform/xrechnung-invoice-xhtml-package@1",
    ):
        with pytest.raises(KeyError):
            catalog.get(identity)
    assert not (SOURCE / "invoice.css").exists()
    wheel, sdist = artifacts
    with zipfile.ZipFile(wheel) as archive:
        assert "pyxsd_catalog/xrechnung/assets/invoice.css" not in archive.namelist()
    with tarfile.open(sdist) as archive:
        assert (
            f"{SDIST_PREFIX}src/pyxsd_catalog/xrechnung/assets/invoice.css"
            not in archive.getnames()
        )


@pytest.fixture(scope="module")
def artifacts(tmp_path_factory) -> tuple[Path, Path]:
    out = tmp_path_factory.mktemp("xrechnung-artifacts")
    result = subprocess.run(
        ["uv", "build", "--out-dir", str(out)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    (wheel,) = out.glob("pyxsd_catalog-0.1.0-*.whl")
    (sdist,) = out.glob("pyxsd_catalog-0.1.0.tar.gz")
    return wheel, sdist


def test_source_assets_match_their_records(catalog: Catalog):
    data = (SOURCE / "invoice-xhtml.xsl").read_bytes()
    record = catalog.get(XSL_RESOURCE)
    assert record.sha256 == digest(data)
    assert record.byte_size == len(data)
    assert record.path == XSL_PATH


def test_installed_package_reads_assets_lazily_from_the_package_anchor(catalog: Catalog, tmp_path):
    root = tmp_path / "cache"
    store = VerifiedResourceStore(ResourceCache(root), STORE_LIMITS)
    anchor = importlib.resources.files("pyxsd_catalog")
    locator = PackageLocator("pyxsd_catalog", "")
    record = catalog.get(XSL_RESOURCE)
    view = store.read_local(record, provenance=record.provenance)
    assert view.record_id == record.id
    assert view.source == f"package:pyxsd_catalog:{XSL_PATH}"
    assert view.package == record.provenance.package == locator
    assert view.base_directory is None
    assert view.origins == ()
    assert view.final_url is None
    assert view.archive is None
    assert view.digest == record.sha256
    assert view.source_digest == record.sha256
    data = view.read_bytes()
    assert digest(data) == record.sha256
    assert len(data) == record.byte_size
    assert data == anchor.joinpath(*XSL_PATH.split("/")).read_bytes()
    assert view.read_bytes() == data
    assert not store.contains(record)
    # Package reads never write to the cache: the store only created its
    # empty directory skeleton.
    assert not [path for path in root.rglob("*") if path.is_file()]


def test_embedded_assets_need_no_cache_and_no_network(catalog: Catalog, tmp_path):
    root = tmp_path / "cache"
    store = VerifiedResourceStore(ResourceCache(root), STORE_LIMITS)
    policy = CatalogResourcePolicy(
        catalog, RemoteResourcePolicy(), store=store, fetch_mode=FetchMode.OFFLINE
    )
    stylesheet = policy.read(XSL_RESOURCE, base=None, purpose="schema")
    assert stylesheet.content == (SOURCE / "invoice-xhtml.xsl").read_bytes()
    assert stylesheet.source_id == f"package:pyxsd_catalog:{XSL_PATH}"
    (view,) = catalog.fetch([XSL_RESOURCE], store, RemoteResourcePolicy())
    assert view.source == f"package:pyxsd_catalog:{XSL_PATH}"
    assert view.origins == ()
    assert not [path for path in root.rglob("*") if path.is_file()]
    assert not store.contains(catalog.get(XSL_RESOURCE))


def test_wheel_and_sdist_carry_exactly_the_declared_assets(artifacts):
    wheel, sdist = artifacts
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
        embedded = sorted(name for name in names if "/assets/" in name)
        # The other embedded assets are the shared XHTML stylesheet and the
        # CommonMark grammar, each declared by its owning family.
        assert embedded == sorted(
            f"pyxsd_catalog/{path}"
            for path in (
                *ASSETS,
                "commonmark/assets/commonmark-gfm.rnc",
                "xhtml/assets/package.css",
            )
        )
        for path, expected in ASSETS.items():
            assert digest(archive.read(f"pyxsd_catalog/{path}")) == expected
        for member in (
            "pyxsd_catalog/xrechnung/manifests/validation.toml",
            "pyxsd_catalog/xrechnung/manifests/publication.toml",
            "pyxsd_catalog/xrechnung/presentation.py",
            "pyxsd_catalog/xrechnung/adapters/reportlab.py",
            "pyxsd_catalog/xrechnung/runners/reportlab.py",
            "pyxsd_catalog/xhtml/manifests/format.toml",
            "pyxsd_catalog/xhtml/manifests/publication.toml",
        ):
            assert member in names
        assert not {name for name in names if name.startswith("components/")}
        expected_root = {
            f"pyxsd_catalog/{path}" for path in root_manifests(ROOT / "src" / "pyxsd_catalog")
        }
        assert expected_root
        assert {
            name
            for name in names
            if name.startswith("pyxsd_catalog/manifests/") and name.endswith(".toml")
        } == expected_root
        assert "pyxsd_catalog/manifests/__init__.py" not in names
        assert not {name for name in names if "xrechnung_reportlab" in name}
        metadata = archive.read(f"{DIST_INFO}/METADATA").decode("utf-8")
        assert "Provides-Extra: xrechnung" not in metadata
    with tarfile.open(sdist, "r:gz") as archive:
        files = {member.name.removeprefix(SDIST_PREFIX) for member in archive.getmembers()}
        assert sorted(name for name in files if "xrechnung/assets/" in name) == sorted(
            f"src/pyxsd_catalog/{path}" for path in ASSETS
        )
        for member in (
            "components/xrechnung",
            "src/pyxsd_catalog/manifests/xrechnung.toml",
            "src/pyxsd_catalog/manifests/profiles.toml",
            "src/pyxsd_catalog/xrechnung/schemas.py",
            "src/pyxsd_catalog/xrechnung/reportlab.py",
            "src/pyxsd_catalog/adapters/xrechnung_reportlab",
            "src/pyxsd_catalog/runners/reportlab.py",
        ):
            assert not any(name == member or name.startswith(member + "/") for name in files)


def test_xslt_is_read_from_a_zip_imported_wheel_and_transforms(artifacts, tmp_path):
    wheel, _ = artifacts
    code = textwrap.dedent(
        f"""
        import hashlib, json, sys
        from pathlib import Path
        import pyxsd_catalog
        from pyxsd.catalog import (
            CatalogResourcePolicy, Catalog, FetchMode, PackageCatalogSource, ResourceCache,
            ResourceLimits, VerifiedResourceStore, core_catalog_source,
        )
        from pyxsd.pipeline import (
            AdapterContext, DocumentProvenance, FormatRef, PipelineDocument, SourceRef, TransformInput,
        )
        from pyxsd.pipeline.providers import ProviderExecutionContext
        from pyxsd.pipeline.xslt import XsltProvider
        from pyxsd.remote import RemoteResourcePolicy
        from pyxsd.xdm.nodes import XdmDocument
        from pyxsd.xslt import SerializationParameters, encode_xdm

        NS = {NS!r}
        assert pyxsd_catalog.__file__.endswith(".whl/pyxsd_catalog/__init__.py"), pyxsd_catalog.__file__
        catalog = Catalog.load([core_catalog_source(), PackageCatalogSource("pyxsd_catalog", recursive=True)])
        store = VerifiedResourceStore(ResourceCache(Path(sys.argv[1])), ResourceLimits())
        policy = CatalogResourcePolicy(catalog, RemoteResourcePolicy(), store=store, fetch_mode=FetchMode.OFFLINE)
        record = catalog.get(NS + "/resource/ubl-invoice-xhtml-xsl@1")
        view = store.read_local(record, provenance=record.provenance)
        data = view.read_bytes()
        transform = XsltProvider().transform(
            catalog.get(NS + "/transform/ubl-invoice-xhtml@1"),
            resources={{"stylesheet": view}},
            context=ProviderExecutionContext(
                resource_policy=policy,
                output_format=FormatRef(
                    "application/xhtml+xml", catalog_id=NS + "/format/xhtml@1",
                    representation="xdm-document",
                ),
            ),
        )
        document = PipelineDocument(
            (XdmDocument.parse({MINIMAL_INVOICE!r}),),
            FormatRef("application/xml", catalog_id=NS + "/format/ubl-invoice@1", representation="xdm-document"),
            provenance=DocumentProvenance(SourceRef("zip-invoice.xml")),
        )
        result = transform.transform(TransformInput(document, {{}}, {{}}), AdapterContext("zip-xslt"))
        xhtml = encode_xdm(result.xdm, SerializationParameters(method="xml", encoding="UTF-8"))
        print(json.dumps({{
            "sources": [s for s in catalog.sources if "xrechnung" in s],
            "source": view.source,
            "sha256": hashlib.sha256(data).hexdigest(),
            "bytes": len(data),
            "xhtml": xhtml.decode("utf-8"),
        }}))
        """
    )
    result = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path)],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(wheel)},
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    assert payload["sources"] == [
        "package:pyxsd_catalog:xrechnung/manifests/publication.toml",
        "package:pyxsd_catalog:xrechnung/manifests/validation.toml",
    ]
    assert payload["source"] == f"package:pyxsd_catalog:{XSL_PATH}"
    assert payload["sha256"] == XSL_SHA256
    assert payload["bytes"] == XSL_SIZE
    assert payload["xhtml"].startswith(
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<html xmlns="http://www.w3.org/1999/xhtml" lang="en">'
    )
    assert "<title>Invoice ZIP-1</title>" in payload["xhtml"]
    assert "<td>336.9</td>" in payload["xhtml"]
    assert "styles/invoice.css" not in payload["xhtml"]
    assert "<style" in payload["xhtml"] and "#b00020" in payload["xhtml"]


def test_xhtml_edge_consumes_the_embedded_stylesheet_by_resource_id(catalog, store, sample_xml):
    pipeline = make_pipeline(catalog, store)
    document = invoice_document(sample_xml)
    routes = pipeline.routes(document, XHTML_FORMAT, source=UBL_FORMAT)
    assert [(candidate.status, candidate.formula_id) for candidate in routes.available] == [
        ("available", None)
    ]
    assert [str(step.transform_id) for step in routes.available[0].steps] == [XHTML_TRANSFORM]
    assert routes.available[0].step_transports == ("in-process",)
    assert routes.blocked == ()

    result = pipeline.run_route(routes.available[0], document)
    final = result.final_document
    assert final.format == XHTML_FORMAT
    assert result.provenance.adapter_ids == (XHTML_TRANSFORM,)
    assert result.original_document.xdm is document.xdm
    xhtml = serialize(final)
    assert b'<html xmlns="http://www.w3.org/1999/xhtml" lang="en">' in xhtml
    assert b"styles/invoice.css" not in xhtml
    assert b"<style" in xhtml and b"#b00020" in xhtml
    for token in (b"336.9", b"123456XX", b"[Seller trading name]", b"[Buyer name]"):
        assert token in xhtml, token
    assert b"336.90" not in xhtml
    assert b"format-number" not in xhtml
    assert not store.contains(catalog.get(XSL_RESOURCE))


# ---------------------------------------------------------------------------
# Fail-closed verification and containment
# ---------------------------------------------------------------------------


def run_shadow(tmp_path: Path, mutate, script: str) -> dict:
    """Run *script* against a private copy of the installed package.

    The copy shadows the installed distribution on ``PYTHONPATH``; nothing in
    the real installation or the repository is modified.
    """
    shadow = tmp_path / "shadow"
    shutil.copytree(PACKAGE, shadow / "pyxsd_catalog", ignore=shutil.ignore_patterns("__pycache__"))
    mutate(shadow / "pyxsd_catalog")
    header = textwrap.dedent(
        f"""
        import json, sys
        from pathlib import Path
        from pyxsd.catalog import (
            CatalogDefinitionError, CatalogResourcePolicy, Catalog, FetchMode, PackageCatalogSource,
            ResourceCache, ResourceLimits, ResourceVerificationError, VerifiedResourceStore,
            core_catalog_source,
        )
        from pyxsd.pipeline import (
            AdapterContext, DocumentProvenance, FormatRef, Pipeline, PipelineDocument, SourceRef,
        )
        from pyxsd.pipeline.providers import ProviderExecutionContext
        from pyxsd.pipeline.routes import RoutePlanningError
        from pyxsd.pipeline.xslt import XsltProvider
        from pyxsd.remote import RemoteResourcePolicy
        from pyxsd.providers import ProviderRegistry
        from pyxsd.xdm.nodes import XdmDocument
        NS = {NS!r}
        XSL = NS + "/resource/ubl-invoice-xhtml-xsl@1"
        UBL_FORMAT = FormatRef("application/xml", catalog_id=NS + "/format/ubl-invoice@1", representation="xdm-document")
        XHTML_FORMAT = FormatRef("application/xhtml+xml", catalog_id=NS + "/format/xhtml@1", representation="xdm-document")
        MINIMAL_INVOICE = {MINIMAL_INVOICE!r}
        def catalog():
            return Catalog.load([core_catalog_source(), PackageCatalogSource("pyxsd_catalog", recursive=True)])
        def store():
            return VerifiedResourceStore(ResourceCache(Path(sys.argv[1])), ResourceLimits())
        def read(cat):
            record = cat.get(XSL)
            return store().read_local(record, provenance=record.provenance).read_bytes()
        """
    )
    result = subprocess.run(
        [sys.executable, "-c", header + textwrap.dedent(script), str(tmp_path / "cache")],
        cwd=tmp_path,
        env={"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(shadow)},
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


def replace_manifest(package: Path, old: str, new: str) -> None:
    manifest = package / "xrechnung" / "manifests" / "publication.toml"
    text = manifest.read_text(encoding="utf-8")
    assert old in text
    manifest.write_text(text.replace(old, new), encoding="utf-8")


READ_SCRIPT = """
out = {}
try:
    cat = catalog()
except CatalogDefinitionError as error:
    out["definition"] = error.message
    out["pointer"] = error.pointer
    print(json.dumps(out)); raise SystemExit(0)
try:
    data = read(cat)
except ResourceVerificationError as error:
    out["verification"] = str(error)
except OSError as error:
    out["os"] = str(error)
else:
    out["unexpected"] = len(data)
print(json.dumps(out))
"""


@pytest.mark.parametrize(
    ("case", "mutation", "fragment", "kind"),
    [
        (
            "same-size-tamper",
            lambda package: (package / XSL_PATH).write_bytes(
                (package / XSL_PATH)
                .read_bytes()
                .replace(b"XHTML presentation.", b"XHTML presentation;", 1)
            ),
            "has SHA-256",
            "verification",
        ),
        (
            "truncated-asset",
            lambda package: (package / XSL_PATH).write_bytes(
                (package / XSL_PATH).read_bytes()[:-1]
            ),
            f"has {XSL_SIZE - 1} bytes, expected byte_size={XSL_SIZE}",
            "verification",
        ),
        (
            "missing-asset",
            lambda package: (package / XSL_PATH).unlink(),
            "is not a file",
            "os",
        ),
        (
            "wrong-digest",
            lambda package: replace_manifest(package, XSL_SHA256, "0" * 64),
            "has SHA-256",
            "verification",
        ),
        (
            "wrong-size",
            lambda package: replace_manifest(
                package, f"byte_size = {XSL_SIZE}", f"byte_size = {XSL_SIZE - 1}"
            ),
            f"has {XSL_SIZE} bytes, expected byte_size={XSL_SIZE - 1}",
            "verification",
        ),
        (
            "parent-segment",
            lambda package: replace_manifest(
                package,
                f'path = "{XSL_PATH}"',
                'path = "xrechnung/assets/../assets/invoice-xhtml.xsl"',
            ),
            "path must be non-empty and contain no NUL or parent segment",
            "definition",
        ),
        (
            "empty-path",
            lambda package: replace_manifest(package, f'path = "{XSL_PATH}"', 'path = ""'),
            "path must be non-empty and contain no NUL or parent segment",
            "definition",
        ),
    ],
)
def test_asset_mismatch_fails_closed_before_any_read(tmp_path, case, mutation, fragment, kind):
    payload = run_shadow(tmp_path, mutation, READ_SCRIPT)
    message = payload.pop(kind)
    assert fragment in message, payload
    if kind == "verification":
        assert payload == {}
        assert XSL_RESOURCE in message
    elif kind == "definition":
        assert payload == {"pointer": "/resources/ubl-invoice-xhtml-xsl/path"}
    else:
        assert payload == {}


def test_damaged_embedded_stylesheet_blocks_execution_before_compilation(tmp_path):
    payload = run_shadow(
        tmp_path,
        lambda package: (package / XSL_PATH).write_bytes(b"<xsl:stylesheet/>"),
        """
        cat = catalog()
        verified = store()
        policy = CatalogResourcePolicy(cat, RemoteResourcePolicy(), store=verified, fetch_mode=FetchMode.OFFLINE)
        providers = ProviderRegistry(catalog=cat)
        providers.register(cat.get("catalog:pyxsd/provider/xslt@1"), XsltProvider)
        pipeline = Pipeline(catalog=cat, providers=providers, resource_policy=policy)
        document = PipelineDocument((XdmDocument.parse(MINIMAL_INVOICE),), UBL_FORMAT,
                                    provenance=DocumentProvenance(SourceRef("shadow-invoice.xml")))
        routes = pipeline.routes(document, XHTML_FORMAT, source=UBL_FORMAT)
        out = {"available": [c.status for c in routes.available], "blocked": len(routes.blocked)}
        try:
            pipeline.run_route(routes.available[0], document)
        except RoutePlanningError as error:
            out["code"] = error.code
            out["message"] = str(error)
        else:
            out["unexpected"] = "rendered"
        print(json.dumps(out))
        """,
    )
    assert payload["available"] == ["available"]
    assert payload["blocked"] == 0
    assert payload["code"] == "route-blocked"
    assert XSL_RESOURCE in payload["message"]
    assert f"has 17 bytes, expected byte_size={XSL_SIZE}" in payload["message"]
    assert "pyxsd catalog fetch" in payload["message"]
    assert "unexpected" not in payload


def test_asset_toml_outside_manifests_is_not_a_catalog_manifest(tmp_path, catalog):
    payload = run_shadow(
        tmp_path,
        lambda package: (package / "xrechnung" / "assets" / "notes.toml").write_text(
            'catalog_version = 1\nmanifest_id = "xrechnung/notes"\n'
            'namespace = "pyxsd-catalog"\nmanifest_revision = "1"\n',
            encoding="utf-8",
        ),
        """
        cat = catalog()
        print(json.dumps({"sources": cat.sources, "ids": sorted(str(r) for r in cat.records)}))
        """,
    )
    assert "package:pyxsd_catalog:xrechnung/manifests/publication.toml" in payload["sources"]
    assert "package:pyxsd_catalog:xrechnung/manifests/validation.toml" in payload["sources"]
    assert not [source for source in payload["sources"] if "assets" in source]
    assert payload["ids"] == sorted(str(record_id) for record_id in catalog.records)


def test_private_file_backed_path_resources_stay_inside_their_manifest_directory(tmp_path):
    base = tmp_path / "private"
    (base / "assets").mkdir(parents=True)
    (base / "assets" / "invoice.xsl").write_bytes((SOURCE / "invoice-xhtml.xsl").read_bytes())
    (base / "assets" / "link").symlink_to(tmp_path)
    header = textwrap.dedent(
        f"""
        catalog_version = 1
        manifest_id = "private/stylesheet"
namespace = "acme"
manifest_revision = "1"

[resources.invoice-xsl]
revision = "1"
path = "__PATH__"
sha256 = "{XSL_SHA256}"
byte_size = {XSL_SIZE}
media_type = "application/xslt+xml"
"""
    )
    contained = base / "contained.toml"
    contained.write_text(header.replace("__PATH__", "assets/invoice.xsl"), encoding="utf-8")
    escaping = base / "escaping.toml"
    escaping.write_text(
        header.replace("__PATH__", "assets/link/assets/invoice.xsl"), encoding="utf-8"
    )
    store = VerifiedResourceStore(ResourceCache(tmp_path / "unused"), STORE_LIMITS)

    catalog = Catalog.load([FileCatalogSource(str(contained))])
    record = catalog.get("catalog:acme/resource/invoice-xsl@1")
    assert isinstance(record, ResourceRecord)
    assert record.provenance.base_directory == str(base)
    assert record.provenance.package is None
    assert store.local_path(record, provenance=record.provenance) == str(
        (base / "assets" / "invoice.xsl").resolve()
    )
    view = store.read_local(record, provenance=record.provenance)
    assert view.base_directory == str(base)
    assert view.source == str((base / "assets" / "invoice.xsl").resolve())
    assert view.read_bytes() == (SOURCE / "invoice-xhtml.xsl").read_bytes()

    unanchored = ResourceRecord(
        "acme",
        "invoice-xsl",
        "1",
        path="assets/invoice.xsl",
        sha256=XSL_SHA256,
        byte_size=XSL_SIZE,
        media_type="application/xslt+xml",
    )
    with pytest.raises(
        CatalogDefinitionError, match="requires a manifest base directory or package"
    ):
        store.read_local(unanchored)
    escaping_record = Catalog.load([FileCatalogSource(str(escaping))]).get(
        "catalog:acme/resource/invoice-xsl@1"
    )
    assert escaping_record.path == "assets/link/assets/invoice.xsl"
    with pytest.raises(CatalogDefinitionError, match="escapes the manifest base directory"):
        store.read_local(escaping_record, provenance=escaping_record.provenance)

    absolute = ResourceRecord(
        "acme",
        "absolute",
        "1",
        path=str((base / "assets" / "invoice.xsl").resolve()),
        sha256=XSL_SHA256,
        byte_size=XSL_SIZE,
        media_type="application/xslt+xml",
    )
    assert store.read_local(absolute).read_bytes() == (SOURCE / "invoice-xhtml.xsl").read_bytes()
    for bad in ("", "../invoice.xsl", "assets/../invoice.xsl", "a\x00b"):
        with pytest.raises(CatalogDefinitionError, match="no NUL or parent segment"):
            ResourceRecord(
                "acme", "bad", "1", path=bad, sha256=XSL_SHA256, media_type="application/xslt+xml"
            )
    with pytest.raises(CatalogDefinitionError, match="exactly one of url or path"):
        ResourceRecord(
            "acme",
            "both",
            "1",
            path="assets/invoice.xsl",
            url="https://example.org/invoice.xsl",
            sha256=XSL_SHA256,
            media_type="application/xslt+xml",
        )
