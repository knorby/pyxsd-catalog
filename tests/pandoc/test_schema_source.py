"""Installed Pandoc XML AST schema, operations, and extension inventory.

The Pandoc family declares its compact RELAX NG schema, pinned resources,
default extension selection, and embedded operations in version-1 manifests.
These tests exercise those records through public catalog interfaces only.
Acquisition is explicit and verified; compilation and operation calls run
offline without a Pandoc executable on PATH.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import importlib.util
import json
import shutil
import socket
import subprocess
import sys
import tempfile
import tomllib
import urllib.request
import zipfile
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest

import pyxsd_catalog
from pandoc.fixtures import (
    PANDOC_COMPONENT_ENV,
    PANDOC_COMPONENT_SHA256,
    PANDOC_COMPONENT_SIZE,
    PANDOC_COMPONENT_URL,
    PANDOC_GRAMMAR_ENTRY,
    PANDOC_GRAMMAR_SHA256,
    PANDOC_GRAMMAR_SIZE,
    cached_pandoc_grammar,
    local_component_archive,
    seed_pandoc_component,
)
from pyxsd import ExtensionPolicy, Extensions, HttpClientTransport, operation
from pyxsd.catalog import (
    Catalog,
    CatalogResourcePolicy,
    ExtensionGrant,
    FetchMode,
    FormatRecord,
    ManifestReader,
    ProviderRecord,
    RequirementRecord,
    ResourceCache,
    ResourceRecord,
    ResourceUnavailable,
    SchemaRecord,
    SchemaSource,
    TransformRecord,
    VerifiedResourceStore,
)
from pyxsd.locations import IssueLocation, PathStep
from pyxsd.operation_service import call_operation, describe_operations
from pyxsd.relaxng import RelaxNGSchema
from pyxsd.relaxng import compile as compile_relaxng
from pyxsd.remote import RemoteLimits, RemoteResourcePolicy, RemoteResponse
from pyxsd.xdm import XdmDocument
from pyxsd_catalog import pandoc
from pyxsd_catalog.pandoc import ast as pandoc_ast

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = Path(pyxsd_catalog.__file__).resolve().parent
SCRIPT_PATH = ROOT / "scripts" / "generate_extension_inventory.py"

NAMESPACE = "pyxsd-catalog"
NS = f"catalog:{NAMESPACE}"
SCHEMA_ID = f"{NS}/schema/pandoc-xml@1"
RESOURCE_ID = f"{NS}/resource/pandoc-xml-validation-rnc@2"
UPSTREAM_ID = f"{NS}/resource/pandoc-xml-rnc@3.8"
XML_FORMAT_ID = f"{NS}/format/pandoc-ast@1"
JSON_FORMAT_ID = f"{NS}/format/pandoc-json@1"
PROVIDER_ID = f"{NS}/provider/pandoc@1"
COLLECTION_KEY = f"{NAMESPACE}:pandoc@1"
ENTRY_NAME = "pandoc"
ENTRY_VALUE = "pyxsd_catalog.pandoc.extensions:pandoc_extensions"
OPERATION_ID = f"{COLLECTION_KEY}#operation:direct:api_version"
ROOT_PATH = "/Pandoc[1]"

XML_AST = b'<Pandoc api-version="1,23"><meta/><blocks><Para>Hello</Para></blocks></Pandoc>'
SYNTH_OPTIONAL_GRAMMAR = (
    b"start = element Pandoc { attribute api-version { text }?, "
    b"(element meta { empty }?), (element blocks { empty }?) }"
)
SYNTH_WRONG_ROOT_GRAMMAR = b"start = element Wrong { attribute api-version { text }? }"


class _Transport:
    def __init__(self, responses):
        self.responses = dict(responses)
        self.requests = []

    def fetch(self, url, *, limits):
        self.requests.append(url)
        return RemoteResponse(url, 200, {}, self.responses[url])


def _resolver(_host, _port):
    return ["93.184.216.34"]


@pytest.fixture(scope="module")
def archive_bytes() -> bytes:
    """Read the pinned local component archive once, before network denial."""
    return local_component_archive()


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch):
    def deny_fetch(self: object, url: str, *, limits: object) -> object:
        raise AssertionError(f"unexpected network fetch: {url}")

    def deny_dns(*args: object, **kwargs: object) -> object:
        raise AssertionError("unexpected DNS resolution")

    monkeypatch.setattr(HttpClientTransport, "fetch", deny_fetch)
    monkeypatch.setattr(socket, "getaddrinfo", deny_dns)


def _source(catalog: Catalog, cache_root: Path) -> SchemaSource:
    return catalog.schema_source(SCHEMA_ID, cache_root=cache_root)


def _trusted_catalog(factory: object = None) -> Catalog:
    base = Catalog.discover()
    if factory is None:
        grant = ExtensionGrant(base, COLLECTION_KEY, entry_point_value=ENTRY_VALUE)
    else:
        grant = ExtensionGrant(base, COLLECTION_KEY, factory=factory)
    return Catalog.discover(extension_grants=(grant,))


def _xml_tree(payload: bytes = XML_AST) -> XdmDocument:
    return XdmDocument.parse(payload, source_name="source.xml")


def _error_detail(error: pytest.ExceptionInfo[pandoc.PandocAstError]) -> str:
    return str(error.value).split(": ", 1)[1]


def test_tests_run_against_the_installed_catalog_distribution():
    package = Path(pyxsd_catalog.__file__).resolve()
    assert package.is_relative_to(Path(sys.prefix).resolve())


def test_component_archive_requires_the_local_hook(monkeypatch):
    monkeypatch.delenv(PANDOC_COMPONENT_ENV, raising=False)

    def fail_network(*args: object, **kwargs: object) -> object:
        raise AssertionError("unpublished component URL must not be fetched")

    monkeypatch.setattr(urllib.request, "urlopen", fail_network)
    with pytest.raises(AssertionError, match=PANDOC_COMPONENT_ENV):
        local_component_archive()


def test_installed_catalog_discovers_pandoc_xml_manifest_and_schema(archive_bytes):
    catalog = Catalog.discover()
    for manifest_id in ("pandoc/xml", "pandoc/conversion", "pandoc/operations"):
        assert f"installed:pyxsd-catalog:pyxsd-catalog:{manifest_id}" in catalog.sources

    schema = catalog.get(SCHEMA_ID)
    assert isinstance(schema, SchemaRecord)
    assert schema.namespace == NAMESPACE
    assert schema.language == "rnc"
    assert str(schema.resource.to_id()) == RESOURCE_ID
    assert schema.namespaces == ()
    assert [str(item.to_id()) for item in schema.suggested_for] == [XML_FORMAT_ID]
    assert [str(item.to_id()) for item in schema.closure] == [RESOURCE_ID]
    assert schema.binding is None and schema.resolver is None
    assert schema.extensions == "declared"
    assert schema.acquisition is not None
    assert schema.acquisition.origins == (
        "https://github.com",
        "https://release-assets.githubusercontent.com",
    )
    assert schema.acquisition.max_response_bytes == 16 * 1024 * 1024
    assert schema.provenance is not None
    assert schema.provenance.manifest_id == "pandoc/xml"
    assert schema.provenance.manifest_path == "pandoc/manifests/xml.toml"
    assert schema.provenance.manifest_revision == "2026-12-26"
    assert schema.provenance.source_id == "installed:pyxsd-catalog:pyxsd-catalog:pandoc/xml"

    upstream = catalog.get(UPSTREAM_ID)
    assert isinstance(upstream, ResourceRecord)
    assert upstream.revision == "3.8"
    assert upstream.url == "https://raw.githubusercontent.com/jgm/pandoc/3.8/tools/pandoc-xml.rnc"
    assert upstream.path is None
    assert upstream.sha256 == "294e5160e2f2eed05f5bbab53b872ccb8509137522df1fc43b6c4c333af697ae"
    assert upstream.byte_size == 8586
    assert upstream.media_type == "application/relax-ng-compact-syntax"
    assert upstream.license == "GPL-2.0-or-later"
    assert upstream.archive_entry is None and upstream.entry_sha256 is None

    validation = catalog.get(RESOURCE_ID)
    assert isinstance(validation, ResourceRecord)
    assert validation.revision == "2"
    assert validation.url == PANDOC_COMPONENT_URL
    assert validation.path is None
    assert (
        validation.sha256,
        validation.byte_size,
        validation.archive_entry,
        validation.entry_sha256,
    ) == (
        PANDOC_COMPONENT_SHA256,
        PANDOC_COMPONENT_SIZE,
        PANDOC_GRAMMAR_ENTRY,
        PANDOC_GRAMMAR_SHA256,
    )
    assert validation.media_type == "application/zip"
    assert validation.license == "GPL-2.0-or-later"

    archive = archive_bytes
    with zipfile.ZipFile(BytesIO(archive)) as zip_file:
        assert zip_file.namelist() == ["COPYING", "NOTICE", "pandoc-xml-validation.rnc"]
        assert hashlib.sha256(zip_file.read(PANDOC_GRAMMAR_ENTRY)).hexdigest() == (
            PANDOC_GRAMMAR_SHA256
        )
        assert b"GNU GENERAL PUBLIC LICENSE" in zip_file.read("COPYING")
        notice = zip_file.read("NOTICE")
        assert b"Massimiliano Farinella" in notice
        assert b"Modifications" in notice
        assert PANDOC_GRAMMAR_SHA256.encode() in notice
    assert len(archive) == PANDOC_COMPONENT_SIZE
    assert hashlib.sha256(archive).hexdigest() == PANDOC_COMPONENT_SHA256

    xml_format = catalog.get(XML_FORMAT_ID)
    assert isinstance(xml_format, FormatRecord)
    assert xml_format.representation == "xdm-document"
    assert xml_format.media_type == "application/vnd.pandoc.ast+xml"
    assert xml_format.root_local_names == ("Pandoc",)
    assert xml_format.root_namespaces == ()
    assert [str(item.to_id()) for item in xml_format.suggested_schemas] == [SCHEMA_ID]

    json_format = catalog.get(JSON_FORMAT_ID)
    assert isinstance(json_format, FormatRecord)
    assert json_format.representation == "xdm-map"
    assert json_format.media_type == "application/vnd.pandoc.ast+json"
    assert json_format.suggested_schemas == ()
    assert XML_FORMAT_ID != JSON_FORMAT_ID

    for relative, identity, tables in (
        (
            "pandoc/manifests/xml.toml",
            "pandoc/xml",
            {"formats", "resources", "schemas"},
        ),
        (
            "pandoc/manifests/conversion.toml",
            "pandoc/conversion",
            {"formats", "formulas", "providers", "requirements", "transforms"},
        ),
        (
            "pandoc/manifests/operations.toml",
            "pandoc/operations",
            {"extensions"},
        ),
    ):
        raw = tomllib.loads((PACKAGE / relative).read_text(encoding="utf-8"))
        assert raw["catalog_version"] == 1
        assert raw["manifest_id"] == identity
        assert raw["namespace"] == NAMESPACE
        expected_revision = "2026-12-27" if identity == "pandoc/conversion" else "2026-12-26"
        assert raw["manifest_revision"] == expected_revision
        assert set(raw) == {
            "catalog_version",
            "manifest_id",
            "namespace",
            "manifest_revision",
            *tables,
        }
        assert not set(raw) & {"aliases", "implementations", "required_extensions"}
        manifest = ManifestReader.read(
            (PACKAGE / relative).read_bytes(),
            source_id=f"package:pyxsd_catalog:{relative}",
        )
        assert manifest.manifest_id == identity
        assert manifest.namespace == NAMESPACE
        assert manifest.required_extensions == ()
        assert manifest.aliases == {}
        if tables == {"extensions"}:
            assert manifest.extension_bindings is not None
            assert manifest.records == {}
        else:
            assert manifest.records
            assert {record.id.kind.plural for record in manifest.records.values()} == tables


def test_installed_catalog_declares_atomic_pandoc_edges_and_setup():
    catalog = Catalog.discover()
    provider = catalog.get(PROVIDER_ID)
    assert isinstance(provider, ProviderRecord)
    assert provider.kind == "python"
    assert provider.distribution == "pyxsd-catalog"
    assert provider.entry_point == "pandoc"
    assert provider.capabilities == ("transform.pandoc",)
    assert provider.revision == "1"

    pandoc_requirement = catalog.get(f"{NS}/requirement/pandoc@1")
    assert isinstance(pandoc_requirement, RequirementRecord)
    assert pandoc_requirement.layer == "non-python"
    assert pandoc_requirement.kind == "executable"
    assert pandoc_requirement.requires == {"executable": "pandoc", "version": ">=3"}
    assert "Install Pandoc 3" in pandoc_requirement.setup["summary"]
    assert dict(pandoc_requirement.setup["channels"]) == {
        "brew": "brew install pandoc",
        "apt": "apt-get install pandoc",
        "manual": "https://pandoc.org/installing.html",
    }
    assert "uvx" not in pandoc_requirement.setup

    xml_requirement = catalog.get(f"{NS}/requirement/pandoc-xml@1")
    assert isinstance(xml_requirement, RequirementRecord)
    assert xml_requirement.requires == {"executable": "pandoc", "version": ">=3.8"}
    summary = xml_requirement.setup["summary"]
    assert "Pandoc 3.8" in summary and "xml" in summary and "reader and writer" in summary
    assert dict(xml_requirement.setup["channels"]) == {
        "brew": "brew install pandoc",
        "apt": "apt-get install pandoc",
        "manual": "https://pandoc.org/installing.html",
    }

    pdf_requirement = catalog.get(f"{NS}/requirement/pandoc-pdf-engine@1")
    assert isinstance(pdf_requirement, RequirementRecord)
    assert pdf_requirement.layer == "non-python"
    assert pdf_requirement.kind == "executable"
    assert pdf_requirement.requires["executable"] == "tectonic"
    assert "PDF engine" in pdf_requirement.setup["summary"]
    assert dict(pdf_requirement.setup["channels"])["brew"] == "brew install tectonic"
    # The requirement remains display-only setup data; no production Pandoc
    # transform advertises a PDF writer route that the bounded CLI cannot run.
    with pytest.raises(KeyError):
        catalog.get(f"{NS}/transform/pandoc-ast-pdf@1")
    assert not any(
        isinstance(record, TransformRecord)
        and str(record.output.to_id()) == f"{NS}/format/pdf@1"
        and str(record.provider.to_id()) == PROVIDER_ID
        for record in catalog.records.values()
    )

    # Reader edges converge on the one XML AST node; writer edges diverge from it.
    expected_edges = {
        "xhtml-pandoc-ast": (
            "format/xhtml@1",
            "format/pandoc-ast@1",
            {"from": "html", "to": "xml", "schema": "resource/pandoc-xml-validation-rnc@2"},
        ),
        "docbook-pandoc-ast": (
            "format/docbook@1",
            "format/pandoc-ast@1",
            {"from": "docbook", "to": "xml", "schema": "resource/pandoc-xml-validation-rnc@2"},
        ),
        "docx-pandoc-ast": (
            "format/docx@1",
            "format/pandoc-ast@1",
            {"from": "docx", "to": "xml", "schema": "resource/pandoc-xml-validation-rnc@2"},
        ),
        "pandoc-ast-docbook": (
            "format/pandoc-ast@1",
            "format/docbook@1",
            {"from": "xml", "to": "docbook", "schema": "resource/pandoc-xml-validation-rnc@2"},
        ),
        "pandoc-ast-docx": (
            "format/pandoc-ast@1",
            "format/docx@1",
            {"from": "xml", "to": "docx", "schema": "resource/pandoc-xml-validation-rnc@2"},
        ),
        "pandoc-ast-xhtml": (
            "format/pandoc-ast@1",
            "format/xhtml@1",
            {
                "from": "xml",
                "to": "html",
                "standalone": True,
                "schema": "resource/pandoc-xml-validation-rnc@2",
            },
        ),
        "pandoc-ast-latex": (
            "format/pandoc-ast@1",
            "format/latex@1",
            {"from": "xml", "to": "latex", "schema": "resource/pandoc-xml-validation-rnc@2"},
        ),
        "pandoc-ast-pandoc-json": (
            "format/pandoc-ast@1",
            "format/pandoc-json@1",
            {"from": "xml", "to": "json", "schema": "resource/pandoc-xml-validation-rnc@2"},
        ),
        "pandoc-json-pandoc-ast": (
            "format/pandoc-json@1",
            "format/pandoc-ast@1",
            {"from": "json", "to": "xml", "schema": "resource/pandoc-xml-validation-rnc@2"},
        ),
        "markdown-pandoc-json": (
            "format/markdown@1",
            "format/pandoc-json@1",
            {"from": "markdown", "to": "json"},
        ),
        "pandoc-json-xhtml": (
            "format/pandoc-json@1",
            "format/xhtml@1",
            {"from": "json", "to": "html", "standalone": True},
        ),
    }
    for name, (source, target, settings) in expected_edges.items():
        transform = catalog.get(f"{NS}/transform/{name}@1")
        assert isinstance(transform, TransformRecord)
        assert str(transform.input.to_id()) == f"{NS}/{source}"
        assert str(transform.output.to_id()) == f"{NS}/{target}"
        assert str(transform.provider.to_id()) == PROVIDER_ID
        assert transform.capability == "transform.pandoc"
        assert dict(transform.settings) == settings
        assert len(transform.modes) == 1
        mode = transform.modes[0]
        assert mode.transport == "cli"
        if name in {"markdown-pandoc-json", "pandoc-json-xhtml"}:
            assert [str(ref.to_id()) for ref in mode.requirements] == [f"{NS}/requirement/pandoc@1"]
            assert dict(transform.resources) == {}
        else:
            assert [str(ref.to_id()) for ref in mode.requirements] == [
                f"{NS}/requirement/pandoc-xml@1"
            ]
            assert [str(ref.to_id()) for ref in transform.resources.values()] == [RESOURCE_ID]

    for name, source, target in (
        ("docx", "format/docx@1", "binary"),
        ("docbook", "format/docbook@1", "xdm-document"),
        ("latex", "format/latex@1", "xdm-sequence"),
        ("markdown", "format/markdown@1", "xdm-sequence"),
    ):
        record = catalog.get(f"{NS}/{source}")
        assert isinstance(record, FormatRecord)
        assert record.representation == target, name

    formula = catalog.get(f"{NS}/formula/xhtml-docx@1")
    assert str(formula.input.to_id()) == f"{NS}/format/xhtml@1"
    assert str(formula.output.to_id()) == f"{NS}/format/docx@1"
    assert formula.profile is None
    assert dict(formula.resources) == {}
    assert formula.requirements == ()
    assert formula.guarantees == ()


def test_pandoc_schema_wrappers_and_old_flat_manifests_are_absent():
    assert importlib.util.find_spec("pyxsd_catalog.pandoc.schemas") is None
    assert importlib.util.find_spec("pyxsd_catalog.adapters") is None
    assert not hasattr(pandoc, "compile_schema")
    assert not hasattr(pandoc, "fetch_schema")
    root = PACKAGE / "pandoc"
    assert not (root / "schemas.py").exists()
    manifests_root = PACKAGE / "manifests"
    for old in ("pandoc.toml", "pandoc-xml.toml", "pandoc-extensions.toml"):
        assert not (manifests_root / old).exists(), old
    assert importlib.util.find_spec("pyxsd_catalog.pandoc.adapters") is not None


def test_schema_source_declares_closure_acquisition_and_fetch(archive_bytes, tmp_path):
    catalog = Catalog.discover()
    cache = tmp_path / "cache"
    source = _source(catalog, cache)
    assert isinstance(source, SchemaSource)
    assert str(source.record.id) == SCHEMA_ID
    assert source.schema is source.record
    assert [str(item.id) for item in source.closure] == [RESOURCE_ID]
    assert source.extensions == "declared"
    assert source.binding.preset == "namespaced"
    assert source.resolver is None
    assert source.acquisition is not None
    assert source.acquisition.origins == (
        "https://github.com",
        "https://release-assets.githubusercontent.com",
    )
    assert source.acquisition.max_response_bytes == 16 * 1024 * 1024
    assert not cache.exists()

    # Explicit fetch through an authorized transport populates the verified store.
    record = catalog.get(RESOURCE_ID)
    transport = _Transport({PANDOC_COMPONENT_URL: archive_bytes})
    remote = RemoteResourcePolicy(
        transport=transport,
        resolver=_resolver,
        allowed_origins=(
            "https://github.com",
            "https://release-assets.githubusercontent.com",
        ),
        limits=RemoteLimits(response_bytes=16 * 1024 * 1024, closure_bytes=32 * 1024 * 1024),
    )
    store = VerifiedResourceStore(ResourceCache(tmp_path / "fetch-cache"))
    policy = CatalogResourcePolicy(catalog, remote, store=store, fetch_mode=FetchMode.ON_DEMAND)
    fetched = catalog.schema_source(SCHEMA_ID, resource_policy=policy).fetch()
    assert transport.requests == [PANDOC_COMPONENT_URL]
    assert [str(item.record_id) for item in fetched] == [RESOURCE_ID]
    assert fetched[0].digest == PANDOC_GRAMMAR_SHA256
    assert fetched[0].source_digest == PANDOC_COMPONENT_SHA256
    assert fetched[0].archive_entry == PANDOC_GRAMMAR_ENTRY
    assert (hashlib.sha256(fetched[0].read_bytes()).hexdigest(), len(fetched[0].read_bytes())) == (
        PANDOC_GRAMMAR_SHA256,
        PANDOC_GRAMMAR_SIZE,
    )
    assert catalog.get(RESOURCE_ID).id == record.id


def test_offline_compile_operations_and_default_extensions(archive_bytes, tmp_path, monkeypatch):
    catalog = Catalog.discover()
    cache = tmp_path / "cache"
    store = VerifiedResourceStore(ResourceCache(cache))
    seed_pandoc_component(catalog, store)

    source = _source(catalog, cache)
    schema = source.compile()
    assert isinstance(schema, RelaxNGSchema)
    schema.require_valid()
    grammar_doc = schema.parse(BytesIO(XML_AST))
    assert grammar_doc.is_valid and grammar_doc.report.error_count == 0
    assert grammar_doc.validation.status == "disabled"
    assert not hasattr(grammar_doc.root, "api_version")
    assert source.compile() is schema
    fresh = source.compile(fresh=True)
    assert fresh is not schema and fresh.parse(BytesIO(XML_AST)).is_valid

    # No sandbox/network operation occurs while compiling or calling operations.
    def deny_materialize(*args, **kwargs):
        raise AssertionError("archive materialization attempted")

    monkeypatch.setattr(tempfile, "TemporaryDirectory", deny_materialize)
    operations_off = ExtensionPolicy(operations="off", extension_validation="off")
    off = source.compile(extension_policy=operations_off)
    off_doc = off.parse(BytesIO(XML_AST))
    assert off_doc.validation.status == "disabled"
    assert describe_operations(off_doc).operations == ()
    with pytest.raises(ValueError):
        call_operation(off_doc, OPERATION_ID, {}, selection=ROOT_PATH)

    ungranted = _source(Catalog.discover(), cache)
    blocked = ungranted.compile(extensions="declared")
    assert blocked is not source.compile()
    blocked_doc = blocked.parse(BytesIO(XML_AST))
    assert not hasattr(blocked_doc.root, "api_version")

    granted = _trusted_catalog()
    declared = _source(granted, cache).compile(extensions="declared")
    declared_doc = declared.parse(BytesIO(XML_AST))
    assert declared_doc.root.api_version() == "1.23"
    assert [spec.operation_id for spec in describe_operations(declared_doc).operations] == [
        OPERATION_ID
    ]
    ok = call_operation(declared_doc, OPERATION_ID, {}, selection=ROOT_PATH).items[0]
    assert (ok.value, ok.error) == ("1.23", None)
    matched = call_operation(
        declared_doc, OPERATION_ID, {"expected": "1.23"}, selection=ROOT_PATH
    ).items[0]
    assert (matched.value, matched.error) == ("1.23", None)
    failed = call_operation(
        declared_doc, OPERATION_ID, {"expected": "9.9"}, selection=ROOT_PATH
    ).items[0]
    assert failed.value is None and failed.error is not None

    declared_off = _source(granted, cache).compile(extensions="declared", extension_policy="off")
    off_doc = declared_off.parse(BytesIO(XML_AST))
    assert off_doc.validation.status == "disabled"
    assert not hasattr(off_doc.root, "api_version")
    assert _source(granted, cache).compile(extensions="declared") is declared

    with pytest.raises(TypeError, match="extensions"):
        source.compile(extensions="bogus")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="extension_policy"):
        source.compile(extension_policy="bogus")  # type: ignore[arg-type]

    fetched = _source(catalog, cache).fetch()
    assert [str(item.record_id) for item in fetched] == [RESOURCE_ID]
    grammar = cached_pandoc_grammar(catalog, store)
    assert hashlib.sha256(grammar).hexdigest() == PANDOC_GRAMMAR_SHA256


def test_compile_without_network_never_fetches_missing_resources(tmp_path):
    catalog = Catalog.discover()
    cache = tmp_path / "empty"
    source = _source(catalog, cache)
    with pytest.raises(ResourceUnavailable) as caught:
        source.compile()
    assert caught.value.remediation is not None
    assert not cache.exists()


def test_api_version_operations_preserve_lexical_rules_and_private_overrides(
    archive_bytes, tmp_path
):
    catalog = Catalog.discover()
    cache = tmp_path / "cache"
    seed_pandoc_component(catalog, VerifiedResourceStore(ResourceCache(cache)))
    source = _source(_trusted_catalog(), cache)
    schema = source.compile(extensions="declared")
    schema.require_valid()
    doc = schema.parse(BytesIO(XML_AST))
    assert doc.is_valid and doc.report.error_count == 0
    root = doc.root
    assert root.attribute_lexical("api-version") == "1,23"
    assert root.api_version() == "1.23"
    assert root.api_version("1.23") == "1.23"
    assert root.attribute_lexical("api-version") == "1,23"
    with pytest.raises(pandoc.PandocAstError, match=r"1\.23.*2\.0"):
        root.api_version("2.0")

    validator = pandoc.PandocXmlValidator.from_bytes(
        cached_pandoc_grammar(catalog, VerifiedResourceStore(ResourceCache(cache))),
        schema_id=RESOURCE_ID,
    )
    assert validator.validate(_xml_tree()) == ("1,23", "1.23")
    assert validator.validate(_xml_tree(), "1.23") == ("1,23", "1.23")
    with pytest.raises(pandoc.PandocAstError) as method_mismatch:
        root.api_version("2.0")
    with pytest.raises(pandoc.PandocAstError) as validator_mismatch:
        validator.validate(_xml_tree(), "2.0")
    assert _error_detail(method_mismatch) == _error_detail(validator_mismatch)

    for malformed in ("invalid", "1,,23", "01,23", "1.23", "1,", ""):
        payload = XML_AST.replace(b"1,23", malformed.encode())
        bad_doc = schema.parse(BytesIO(payload))
        assert bad_doc.is_valid
        with pytest.raises(pandoc.PandocAstError, match="invalid api-version"):
            bad_doc.root.api_version()
        with pytest.raises(pandoc.PandocAstError, match="invalid api-version"):
            validator.validate(_xml_tree(payload))

    missing_payload = b"<Pandoc><meta/><blocks/></Pandoc>"
    assert not schema.parse(BytesIO(missing_payload)).is_valid
    with pytest.raises(pandoc.PandocAstError, match="expected attribute api-version"):
        validator.validate(_xml_tree(missing_payload))

    optional_schema = compile_relaxng(
        BytesIO(SYNTH_OPTIONAL_GRAMMAR), syntax="compact", extensions=pandoc.pandoc_extensions()
    )
    optional_missing = optional_schema.parse(BytesIO(missing_payload))
    assert optional_missing.is_valid
    with pytest.raises(pandoc.PandocAstError, match="is missing its required api-version"):
        optional_missing.root.api_version()

    for wrong in (
        b'<Wrong api-version="1,23"><meta/><blocks/></Wrong>',
        b'<Pandoc xmlns="urn:wrong" api-version="1,23"><meta/><blocks/></Pandoc>',
    ):
        with pytest.raises(pandoc.PandocAstError, match="unnamespaced Pandoc root"):
            validator.validate(_xml_tree(wrong))
        assert not schema.parse(BytesIO(wrong)).is_valid

    wrong_builder = Extensions()
    wrong_builder.for_element("Wrong", mixin=pandoc.PandocMixin)
    wrong_schema = compile_relaxng(
        BytesIO(SYNTH_WRONG_ROOT_GRAMMAR), syntax="compact", extensions=wrong_builder
    )
    wrong_bound = wrong_schema.parse(BytesIO(b'<Wrong api-version="1,23"/>'))
    with pytest.raises(pandoc.PandocAstError, match="unnamespaced Pandoc root"):
        wrong_bound.root.api_version()

    class _PrivateRoot(pandoc.PandocMixin):
        __slots__ = ()

        @operation
        def api_version(self, expected: str | None = None) -> str:
            """Return private prefixed version.

            :param expected: Optional expected version.
            :returns: Private prefixed version.
            :example: api_version()
            """
            return "private-" + super().api_version(expected)

    private = pandoc.pandoc_extensions()
    private.for_element("Pandoc", mixin=_PrivateRoot)
    private_schema = source.compile(extensions=private)
    assert private_schema.parse(BytesIO(XML_AST)).root.api_version() == "private-1.23"
    assert schema.parse(BytesIO(XML_AST)).root.api_version() == "1.23"

    class _PlainOverride(pandoc.PandocMixin):
        __slots__ = ()

        def api_version(self, expected: str | None = None) -> str:
            return "plain"

    hiding = pandoc.pandoc_extensions()
    hiding.for_element("Pandoc", mixin=_PlainOverride)
    hiding_schema = source.compile(extensions=hiding)
    hidden_doc = hiding_schema.parse(BytesIO(XML_AST))
    assert hidden_doc.root.api_version() == "plain"
    assert describe_operations(hidden_doc).operations == ()
    assert pandoc.PandocMixin.__dict__["__slots__"] == ()
    assert "__init__" not in pandoc.PandocMixin.__dict__


def test_api_version_location_fallback_and_root_branches():
    class _Dummy(pandoc.PandocMixin):
        def __init__(self, location, raw):
            self._location = location
            self._raw = raw

        @property
        def source_location(self):
            return self._location

        def attribute_lexical(self, name):
            assert name == "api-version"
            return self._raw

    assert _Dummy(None, "1,2").api_version() == "1.2"
    empty_path = IssueLocation(source="doc.xml", path=(), attribute=None, span=None)
    assert _Dummy(empty_path, "1,2").api_version() == "1.2"

    span_loc = SimpleNamespace(
        source="doc.xml",
        path=(PathStep(name="Pandoc", index=1),),
        span=SimpleNamespace(start=7),
    )
    with pytest.raises(
        pandoc.PandocAstError, match=r"doc\.xml/Pandoc\[1\]/@api-version \(byte 7\)"
    ):
        _Dummy(span_loc, "bad").api_version()
    with pytest.raises(pandoc.PandocAstError, match="missing its required api-version"):
        _Dummy(None, None).api_version()

    xdm_doc = XdmDocument.parse(XML_AST, source_name="doc.xml")
    root_node_loc = xdm_doc.root_element.source_location()
    assert root_node_loc is not None
    stub_tree = SimpleNamespace(
        source_index=SimpleNamespace(source="doc.xml", span=lambda path: None)
    )
    assert pandoc_ast._xml_location(stub_tree, root_node_loc) == "doc.xml/Pandoc[1]"
    attr_loc = root_node_loc.__class__(
        source=root_node_loc.source,
        path=root_node_loc.path,
        attribute="api-version",
        span=root_node_loc.span,
    )
    assert pandoc_ast._xml_location(xdm_doc, attr_loc).endswith("/@api-version (byte 0)")
    assert pandoc_ast._lexical_xml_location(None, attribute="api-version") == "/@api-version"
    sourced = root_node_loc.__class__(
        source="named.xml",
        path=root_node_loc.path,
        attribute=None,
        span=root_node_loc.span,
    )
    assert pandoc_ast._lexical_xml_location(sourced) == "named.xml/Pandoc[1]"


def test_extension_builder_inventory_script_and_entry_point_trust(archive_bytes, tmp_path):
    first = pandoc.pandoc_extensions()
    second = pandoc.pandoc_extensions()
    assert type(first) is Extensions and first is not second
    snapshot = first.snapshot("rng")
    assert all(origin == (COLLECTION_KEY.rsplit("@", 1)[0], "1") for origin in snapshot._origins)
    described = first.describe()
    assert [spec.name for spec in described.operations] == ["api_version"]
    assert described.rules == ()
    assert described.operations[0].selector.kind == "for_element"
    assert described.operations[0].selector.arguments == ("Pandoc", None)
    assert manifest_inventory(PACKAGE) == tomllib.loads(described.to_manifest())

    raw_manifest = tomllib.loads(
        (PACKAGE / "pandoc" / "manifests" / "operations.toml").read_text(encoding="utf-8")
    )
    bindings = raw_manifest["extensions"]["pyxsd.bindings.v1"]
    (collection,) = bindings["collections"]
    assert collection["name"] == "pandoc"
    assert collection["revision"] == "1"
    assert collection["target"] == "schema/pandoc-xml@1"
    assert collection["binding"] == "rng"
    assert collection["supplier"] == "pyxsd-catalog"
    assert collection["entry_point"] == ENTRY_NAME
    assert collection["implementation_revision"] == "1"
    assert bindings["defaults"] == [{"target": "schema/pandoc-xml@1", "keys": [COLLECTION_KEY]}]

    catalog = Catalog.discover()
    assert catalog.extension_index.defaults_for(catalog.get(SCHEMA_ID).id) == (COLLECTION_KEY,)

    check = subprocess.run(
        [sys.executable, str(SCRIPT_PATH), "--family", "pandoc", "--check"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert check.returncode == 0, check.stderr + check.stdout

    manifest = PACKAGE / "pandoc" / "manifests" / "operations.toml"
    text = manifest.read_text(encoding="utf-8")
    assert "# BEGIN GENERATED PANDOC EXTENSION INVENTORY" in text
    assert "# END GENERATED PANDOC EXTENSION INVENTORY" in text
    perturbed = tmp_path / "operations.toml"
    perturbed.write_text(
        text.replace(
            "# BEGIN GENERATED PANDOC EXTENSION INVENTORY\n",
            '# BEGIN GENERATED PANDOC EXTENSION INVENTORY\nname = "tampered"\n',
            1,
        ),
        encoding="utf-8",
    )
    before = perturbed.read_bytes()
    drift = subprocess.run(
        [
            sys.executable,
            str(SCRIPT_PATH),
            "--family",
            "pandoc",
            "--check",
            "--manifest",
            str(perturbed),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert drift.returncode == 1
    assert perturbed.read_bytes() == before
    repair = subprocess.run(
        [
            sys.executable,
            str(SCRIPT_PATH),
            "--family",
            "pandoc",
            "--manifest",
            str(perturbed),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert repair.returncode == 0, repair.stderr
    assert perturbed.read_text(encoding="utf-8") == text

    points = [
        point
        for point in importlib.metadata.entry_points(group="pyxsd.bindings")
        if point.dist is not None and point.dist.name == "pyxsd-catalog"
    ]
    by_name = {point.name: point for point in points}
    assert by_name[ENTRY_NAME].value == ENTRY_VALUE
    assert by_name[ENTRY_NAME].load() is pandoc.pandoc_extensions

    providers = [
        point
        for point in importlib.metadata.entry_points(group="pyxsd.providers")
        if point.dist is not None and point.dist.name == "pyxsd-catalog"
    ]
    provider_points = {point.name: point for point in providers}
    assert provider_points["pandoc"].value == "pyxsd_catalog.pandoc.adapters:provider"
    assert provider_points["pandoc"].load() is pandoc_provider()

    ungranted = Catalog.discover()
    methods = ungranted.methods_for(SCHEMA_ID)
    assert [spec.name for spec in methods.operations] == ["api_version"]
    assert ungranted.methods_for(SCHEMA_ID, extension_policy="off").operations == ()
    claims = ungranted.extension_selection(SCHEMA_ID)
    assert claims.claims and all(
        claim.advertised and not claim.authorized for claim in claims.claims
    )
    granted = _trusted_catalog(pandoc.pandoc_extensions)
    builder = granted.extensions_for(SCHEMA_ID)
    assert builder.describe().to_manifest() == pandoc.pandoc_extensions().describe().to_manifest()
    assert granted.extension_index.defaults_for(SCHEMA_ID) == (COLLECTION_KEY,)

    cache = tmp_path / "cache"
    seed_pandoc_component(catalog, VerifiedResourceStore(ResourceCache(cache)))
    schema = _source(granted, cache).compile(extensions="declared")
    assert schema.parse(BytesIO(XML_AST)).root.api_version() == "1.23"


def manifest_inventory(package: Path) -> dict[str, object]:
    raw = tomllib.loads((package / "pandoc" / "manifests" / "operations.toml").read_text("utf-8"))
    return raw["extensions"]["pyxsd.bindings.v1"]["collections"][0]["inventory"]


def pandoc_provider():
    from pyxsd_catalog.pandoc.adapters import provider

    return provider


def test_metadata_discovery_never_imports_pandoc_modules(tmp_path):
    code = r"""
import json
import sys
from pyxsd import HttpClientTransport
from pyxsd.catalog import Catalog, ExtensionGrant

forbidden = ("pyxsd_catalog.pandoc",)

class Blocker:
    def find_spec(self, fullname, path=None, target=None):
        if any(fullname == p or fullname.startswith(p + ".") for p in forbidden):
            raise AssertionError(f"forbidden import during metadata: {fullname}")
        return None

sys.meta_path.insert(0, Blocker())
HttpClientTransport.fetch = lambda *a, **k: (_ for _ in ()).throw(AssertionError("network"))
import socket
socket.getaddrinfo = lambda *a, **k: (_ for _ in ()).throw(AssertionError("dns"))
socket.socket.connect = lambda *a, **k: (_ for _ in ()).throw(AssertionError("connect"))

ref = "catalog:pyxsd-catalog/schema/pandoc-xml@1"
catalog = Catalog.discover()
methods = catalog.methods_for(ref)
off = catalog.methods_for(ref, extension_policy="off")
assert len(methods.operations) == 1 and not methods.rules
assert off.operations == () and off.rules == ()
grant = ExtensionGrant(
    catalog,
    "pyxsd-catalog:pandoc@1",
    entry_point_value="pyxsd_catalog.pandoc.extensions:pandoc_extensions",
)
granted = Catalog.discover(extension_grants=(grant,))
selection = granted.extension_selection(ref)
assert selection.collections and "pyxsd_catalog.pandoc" not in sys.modules
print(json.dumps({"ok": True}))
"""
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(tmp_path / "home"),
        "XDG_CACHE_HOME": str(tmp_path / "cache"),
        "TMPDIR": str(tmp_path),
    }
    result = subprocess.run(
        [sys.executable, "-I", "-c", code],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr + result.stdout
    assert json.loads(result.stdout.strip().splitlines()[-1]) == {"ok": True}


def test_helper_and_method_run_with_pandoc_executable_absent(archive_bytes, tmp_path, monkeypatch):
    catalog = Catalog.discover()
    cache = tmp_path / "cache"
    seed_pandoc_component(catalog, VerifiedResourceStore(ResourceCache(cache)))
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    monkeypatch.setenv("PATH", str(empty_bin))
    assert shutil.which("pandoc") is None

    def deny_process(*args: object, **kwargs: object) -> object:
        raise AssertionError("subprocess spawned while calling api_version")

    monkeypatch.setattr(subprocess, "Popen", deny_process)
    schema = _source(_trusted_catalog(), cache).compile(extensions="declared", fresh=True)
    doc = schema.parse(BytesIO(XML_AST))
    assert doc.root.api_version() == "1.23"
    assert doc.root.attribute_lexical("api-version") == "1,23"
