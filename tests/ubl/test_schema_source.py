"""Installed UBL 2.3 Invoice discovery and declarative schema-source proofs.

These tests run against the installed ``pyxsd-catalog`` wheel and exercise the
declarative UBL schema record through the public
:class:`~pyxsd.catalog.SchemaSource` interface. After explicit acquisition the
default transport is replaced with an empty fake and archive materialization is
denied, so offline compilation proves that the OASIS archive entry and its
relative imports read verified archive bytes with zero requests. The schema
record declares the UBL operation collection as its default extension
selection; callers opt in with ``extensions="declared"`` while plain
``compile()`` stays grammar-only.
"""

from __future__ import annotations

import importlib.util
import inspect
import shutil
import socket
import sys
import tempfile
from io import StringIO
from pathlib import Path
from types import SimpleNamespace

import pytest

import pyxsd_catalog
from pyxsd import ExtensionPolicy, HttpClientTransport, ParseModes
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
from pyxsd_catalog import ubl

NAMESPACE = "pyxsd-catalog"
SCHEMA_ID = f"catalog:{NAMESPACE}/schema/ubl-invoice-2.3@1"
RESOURCE_ID = f"catalog:{NAMESPACE}/resource/ubl-invoice-2.3-xsd@2021-06-15"
FORMAT_ID = f"catalog:{NAMESPACE}/format/ubl-invoice@1"
COLLECTION_KEY = f"{NAMESPACE}:ubl@1"
ENTRY_VALUE = "pyxsd_catalog.ubl.extensions:ubl_extensions"
ARCHIVE_URL = "https://docs.oasis-open.org/ubl/os-UBL-2.3/UBL-2.3.zip"
ARCHIVE_SHA256 = "623bef8310db4d979ff28000a96bcc56dbcdda4f6206cf094c0aa79b75817970"
ARCHIVE_BYTES = 69_739_001
ENTRY = "xsd/maindoc/UBL-Invoice-2.3.xsd"
ENTRY_SHA256 = "17be67538966292a3e8e7bd6404c9017b38919184cb7d4c8dc12f0937358e1a4"
SOURCE_BYTES = 80 * 1024 * 1024
ORIGINS = (
    "https://docs.oasis-open.org",
    "https://codeload.github.com",
    "https://release-assets.githubusercontent.com",
)
UBL_NS = "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
CBC = "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"
CAC = "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
SAMPLE_XML = f"""<?xml version="1.0" encoding="UTF-8"?>
<ubl:Invoice xmlns:ubl="{UBL_NS}" xmlns:cac="{CAC}" xmlns:cbc="{CBC}"
             xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
             xsi:schemaLocation="{UBL_NS} http://docs.oasis-open.org/ubl/os-UBL-2.3/xsd/maindoc/UBL-Invoice-2.3.xsd">
  <cbc:ID>INV-EXT-1</cbc:ID>
  <cbc:IssueDate>2026-01-01</cbc:IssueDate>
  <cbc:InvoiceTypeCode>380</cbc:InvoiceTypeCode>
  <cbc:DocumentCurrencyCode>EUR</cbc:DocumentCurrencyCode>
  <cac:AccountingSupplierParty>
    <cac:Party>
      <cac:PartyName><cbc:Name>Supplier Trading</cbc:Name></cac:PartyName>
      <cac:PostalAddress>
        <cbc:StreetName>Main 1</cbc:StreetName>
        <cbc:CityName>Berlin</cbc:CityName>
        <cac:AddressLine><cbc:Line>Floor 2</cbc:Line></cac:AddressLine>
        <cac:AddressLine><cbc:Line>Suite 3</cbc:Line></cac:AddressLine>
        <cac:Country><cbc:IdentificationCode>DE</cbc:IdentificationCode></cac:Country>
      </cac:PostalAddress>
      <cac:PartyLegalEntity><cbc:RegistrationName>Supplier Legal</cbc:RegistrationName></cac:PartyLegalEntity>
    </cac:Party>
  </cac:AccountingSupplierParty>
  <cac:AccountingCustomerParty>
    <cac:Party>
      <cac:PartyLegalEntity><cbc:RegistrationName>Customer Legal</cbc:RegistrationName></cac:PartyLegalEntity>
    </cac:Party>
  </cac:AccountingCustomerParty>
  <cac:LegalMonetaryTotal>
    <cbc:LineExtensionAmount currencyID="EUR">300.00</cbc:LineExtensionAmount>
    <cbc:TaxInclusiveAmount currencyID="EUR">336.90</cbc:TaxInclusiveAmount>
    <cbc:PayableAmount currencyID="EUR">336.9</cbc:PayableAmount>
  </cac:LegalMonetaryTotal>
  <cac:InvoiceLine>
    <cbc:ID>L1</cbc:ID>
    <cbc:InvoicedQuantity unitCode="EA">2</cbc:InvoicedQuantity>
    <cbc:LineExtensionAmount currencyID="EUR">100</cbc:LineExtensionAmount>
    <cac:Item><cbc:Description>First</cbc:Description><cbc:Name>N1</cbc:Name></cac:Item>
    <cac:Price><cbc:PriceAmount currencyID="EUR">50</cbc:PriceAmount></cac:Price>
  </cac:InvoiceLine>
  <cac:InvoiceLine>
    <cbc:ID>L2</cbc:ID>
    <cbc:InvoicedQuantity unitCode="EA">1</cbc:InvoicedQuantity>
    <cbc:LineExtensionAmount currencyID="EUR">200</cbc:LineExtensionAmount>
    <cac:Item><cbc:Description>Second</cbc:Description><cbc:Name>N2</cbc:Name></cac:Item>
    <cac:Price><cbc:PriceAmount currencyID="EUR">200</cbc:PriceAmount></cac:Price>
  </cac:InvoiceLine>
</ubl:Invoice>
"""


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


def _assert_valid_schema(schema: object) -> None:
    assert schema.mode == ParseModes.NAMESPACED
    assert schema.report.error_count == 0
    assert not schema.report.issues


def _assert_grammar_parse(schema: object):
    document = schema.parse(StringIO(SAMPLE_XML))
    assert document.report.error_count == 0
    assert not document.report.issues
    assert type(document.root).__name__ == "InvoiceType"
    assert not hasattr(document.root, "invoice_parties")
    total = ubl.monetary_total(document)
    payable = total[f"{{{CBC}}}PayableAmount"]
    inclusive = total[f"{{{CBC}}}TaxInclusiveAmount"]
    assert payable["@currencyID"] == "EUR"
    assert payable["$"] == "336.9"
    assert inclusive["$"] == "336.90"
    assert payable["$"] != inclusive["$"]
    assert len(ubl.invoice_lines(document)) == 2
    return document


@pytest.fixture(scope="session")
def ubl_cache() -> Path:
    """A shared verified cache holding the pinned archive, fetched once."""
    cache = Path(tempfile.gettempdir()) / "pyxsd-catalog-ubl-test-cache"
    _source(_trusted_catalog(), cache).fetch()
    return cache


def test_tests_run_against_the_installed_catalog_distribution():
    package = Path(pyxsd_catalog.__file__).resolve()
    assert package.is_relative_to(Path(sys.prefix).resolve())


def test_installed_catalog_discovers_ubl_schema_and_operations_manifests():
    discovered = Catalog.discover()
    assert "installed:pyxsd-catalog:pyxsd-catalog:ubl/schema" in discovered.sources
    assert "installed:pyxsd-catalog:pyxsd-catalog:ubl/operations" in discovered.sources
    schema = discovered.get(SCHEMA_ID)
    assert isinstance(schema, SchemaRecord)
    assert schema.namespace == NAMESPACE
    assert schema.provenance is not None
    assert schema.provenance.manifest_id == "ubl/schema"
    assert schema.provenance.manifest_path == "ubl/manifests/schema.toml"
    assert schema.provenance.manifest_revision == "2026-12-25"
    assert schema.provenance.source_id == "installed:pyxsd-catalog:pyxsd-catalog:ubl/schema"
    assert schema.language == "xsd"
    assert str(schema.resource.to_id()) == RESOURCE_ID
    assert schema.namespaces == (UBL_NS,)
    assert [str(item.to_id()) for item in schema.suggested_for] == [FORMAT_ID]
    assert [str(item.to_id()) for item in schema.closure] == [RESOURCE_ID]
    assert schema.binding is not None
    assert schema.binding.preset == "namespaced"
    assert dict(schema.binding.overrides) == {}
    assert schema.binding.to_policy() == ParseModes.NAMESPACED
    assert schema.resolver is None
    assert schema.extensions == "declared"
    assert schema.acquisition is not None
    assert schema.acquisition.origins == ORIGINS
    assert schema.acquisition.max_response_bytes == SOURCE_BYTES

    resource = discovered.get(RESOURCE_ID)
    assert isinstance(resource, ResourceRecord)
    assert resource.revision == "2021-06-15"
    assert resource.description == "OASIS UBL 2.3 Invoice schema closure."
    assert resource.url == ARCHIVE_URL
    assert resource.path is None
    assert resource.sha256 == ARCHIVE_SHA256
    assert resource.byte_size == ARCHIVE_BYTES
    assert resource.archive_entry == ENTRY
    assert resource.entry_sha256 == ENTRY_SHA256
    assert resource.media_type == "application/zip"
    assert resource.license == (
        "OASIS copyright notice; unmodified redistribution permitted with the notice retained"
    )
    assert resource.role == "UBL 2.3 Invoice schema closure"

    ubl_format = discovered.get(FORMAT_ID)
    assert isinstance(ubl_format, FormatRecord)
    assert ubl_format.revision == "1"
    assert ubl_format.representation == "xdm-document"
    assert ubl_format.media_type == "application/xml"
    assert ubl_format.root_namespaces == (UBL_NS,)
    assert ubl_format.root_local_names == ("Invoice",)
    assert [str(item.to_id()) for item in ubl_format.suggested_schemas] == [SCHEMA_ID]

    collection = discovered.extension_index.collections[COLLECTION_KEY]
    assert str(collection.target) == SCHEMA_ID
    assert collection.binding == "xsd"
    assert collection.entry_point == "ubl"
    assert collection.supplier == "pyxsd-catalog"
    assert collection.provenance.manifest_id == "ubl/operations"
    assert collection.provenance.manifest_path == "ubl/manifests/operations.toml"
    assert collection.provenance.source_id == "installed:pyxsd-catalog:pyxsd-catalog:ubl/operations"
    assert discovered.extension_index.defaults_for(SCHEMA_ID) == (COLLECTION_KEY,)

    manifests = Path(ubl.__file__).resolve().parent / "manifests"
    schema_manifest = ManifestReader.read(
        (manifests / "schema.toml").read_bytes(),
        source_id="package:pyxsd_catalog:ubl/manifests/schema.toml",
    )
    assert schema_manifest.manifest_id == "ubl/schema"
    assert schema_manifest.namespace == NAMESPACE
    assert schema_manifest.manifest_revision == "2026-12-25"
    assert schema_manifest.extension_data == {}
    operations_manifest = ManifestReader.read(
        (manifests / "operations.toml").read_bytes(),
        source_id="package:pyxsd_catalog:ubl/manifests/operations.toml",
    )
    assert operations_manifest.manifest_id == "ubl/operations"
    assert operations_manifest.namespace == NAMESPACE
    assert operations_manifest.manifest_revision == "2026-12-25"
    assert "pyxsd.bindings.v1" in operations_manifest.extension_data
    assert operations_manifest.extension_bindings is not None
    (draft,) = operations_manifest.extension_bindings.collections
    assert (draft.name, draft.revision, draft.binding) == ("ubl", "1", "xsd")


def test_ubl_schema_wrapper_and_old_manifests_are_absent():
    assert importlib.util.find_spec("pyxsd_catalog.ubl.schemas") is None
    assert importlib.util.find_spec("pyxsd_catalog._schemas") is None
    assert not hasattr(ubl, "compile_schema")
    assert not hasattr(ubl, "fetch_schema")
    ubl_root = Path(ubl.__file__).resolve().parent
    assert not (ubl_root / "schemas.py").exists()
    assert (ubl_root / "manifests" / "schema.toml").is_file()
    assert (ubl_root / "manifests" / "operations.toml").is_file()
    for name in ("ubl.toml", "ubl-extensions.toml", "ubl-methods.toml"):
        assert not (ubl_root.parent / "manifests" / name).exists()
    for path in sorted(ubl_root.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        assert "pyxsd_catalog._schemas" not in text, path.name
        assert "pyxsd.official" not in text, path.name
    assert "variant" not in inspect.signature(Catalog.schema_source).parameters
    for method in (SchemaSource.fetch, SchemaSource.compile):
        assert "variant" not in inspect.signature(method).parameters


def test_schema_source_declares_closure_acquisition_and_declared_extensions(tmp_path):
    cache = tmp_path / "cache"
    source = _source(Catalog.discover(), cache)
    assert isinstance(source, SchemaSource)
    assert str(source.record.id) == SCHEMA_ID
    assert source.schema is source.record
    assert [str(item.id) for item in source.closure] == [RESOURCE_ID]
    assert source.binding.preset == "namespaced"
    assert source.binding.to_policy() == ParseModes.NAMESPACED
    assert source.acquisition is not None
    assert source.acquisition.origins == ORIGINS
    assert source.acquisition.max_response_bytes == SOURCE_BYTES
    assert source.resolver is None
    assert source.extensions == "declared"
    assert not cache.exists()


def test_explicit_fetch_then_compile_offline_from_archive_members(ubl_cache, monkeypatch):
    catalog = _trusted_catalog()
    source = _source(catalog, ubl_cache)
    fetched = source.fetch()
    assert [str(item.record_id) for item in fetched] == [RESOURCE_ID]
    (item,) = fetched
    assert item.digest == ENTRY_SHA256
    assert item.source_digest == ARCHIVE_SHA256
    assert item.archive_entry == ENTRY
    assert ENTRY in item.archive.entry_names

    fake = _install_empty_transport(monkeypatch)
    _deny_temporary_materialization(monkeypatch)

    schema = source.compile()
    _assert_valid_schema(schema)
    _assert_grammar_parse(schema)
    assert fake.requests == []

    assert source.compile() is schema
    assert _source(catalog, Path(ubl_cache)).compile() is schema
    fresh = source.compile(fresh=True)
    assert fresh is not schema
    _assert_valid_schema(fresh)
    _assert_grammar_parse(fresh)
    assert fake.requests == []

    assert [str(item.record_id) for item in source.fetch()] == [RESOURCE_ID]
    assert fake.requests == []


def test_compile_allows_network_only_when_explicitly_requested(tmp_path, monkeypatch):
    cache = tmp_path / "ondemand"
    catalog = _trusted_catalog()
    source = _source(catalog, cache)
    schema = source.compile(extensions="declared", allow_network=True)
    _assert_valid_schema(schema)
    assert source.compile(extensions="declared", allow_network=True) is schema
    document = schema.parse(StringIO(SAMPLE_XML))
    assert document.report.error_count == 0
    total = document.root.monetary_total()
    assert total[f"{{{CBC}}}PayableAmount"]["$"] == "336.9"
    assert total[f"{{{CBC}}}TaxInclusiveAmount"]["$"] == "336.90"

    fake = _install_empty_transport(monkeypatch)
    _deny_temporary_materialization(monkeypatch)

    offline = source.compile(extensions="declared", fresh=True)
    assert offline is not schema
    _assert_valid_schema(offline)
    assert offline.parse(StringIO(SAMPLE_XML)).report.error_count == 0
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


def test_wrong_digest_fails_closed_without_transport(tmp_path, monkeypatch):
    fake = _install_empty_transport(monkeypatch)
    record = Catalog.discover().get(RESOURCE_ID)
    store = VerifiedResourceStore(
        ResourceCache(tmp_path / "tampered"), ResourceLimits(source_bytes=SOURCE_BYTES)
    )
    with pytest.raises(ResourceVerificationError):
        store.put(
            record,
            ResourceData(record.url, b"definitely not the pinned archive"),
            provenance=record.provenance,
        )
    assert fake.requests == []


def test_declared_extensions_require_a_grant(ubl_cache):
    catalog = Catalog.discover()
    source = _source(catalog, ubl_cache)
    selection = catalog.extension_selection(SCHEMA_ID)
    assert selection.claims and selection.claims[0].blocked
    assert not selection.claims[0].effective
    blocked = source.compile(extensions="declared")
    blocked_document = blocked.parse(StringIO(SAMPLE_XML))
    assert not hasattr(blocked_document.root, "invoice_parties")
    with pytest.raises(CatalogDefinitionError, match=r"blocked|grant"):
        source.compile(
            extensions="declared",
            extension_policy=ExtensionPolicy(collections=(COLLECTION_KEY,)),
        )


def test_compile_cache_partitions_stale_selections_and_roots(ubl_cache, tmp_path):
    catalog = _trusted_catalog()
    source = _source(catalog, ubl_cache)
    declared = source.compile(extensions="declared")
    assert source.compile(extensions="declared") is declared
    grammar = source.compile()
    declared_off = source.compile(extensions="declared", extension_policy="off")
    assert len({id(declared), id(grammar), id(declared_off)}) == 3

    untrusted = _source(Catalog.discover(), ubl_cache)
    untrusted_declared = untrusted.compile(extensions="declared")
    assert untrusted_declared is not declared
    assert not hasattr(untrusted_declared.parse(StringIO(SAMPLE_XML)).root, "invoice_parties")

    enforce = ExtensionPolicy(extension_validation="enforce")
    enforced = source.compile(extensions="declared", extension_policy=enforce)
    assert enforced is not declared
    assert source.compile(extensions="declared", extension_policy=enforce) is enforced

    fresh_one = source.compile(extensions="declared", fresh=True)
    fresh_two = source.compile(extensions="declared", fresh=True)
    assert fresh_one is not fresh_two and fresh_one is not declared
    assert (
        fresh_one.parse(StringIO(SAMPLE_XML)).root.monetary_total()[f"{{{CBC}}}PayableAmount"]["$"]
        == "336.9"
    )
    current = source.compile(extensions="declared")
    assert current is fresh_two

    other_root = tmp_path / "other-cache"
    shutil.copytree(ubl_cache, other_root)
    other = _source(catalog, other_root)
    other_declared = other.compile(extensions="declared")
    assert other_declared is not declared
    assert other.compile(extensions="declared") is other_declared

    private_builder = ubl.ubl_extensions()
    private_one = source.compile(extensions=private_builder)
    private_two = source.compile(extensions=private_builder)
    assert private_one is not private_two and private_one is not current
    assert (
        private_one.parse(StringIO(SAMPLE_XML)).root.monetary_total()[f"{{{CBC}}}PayableAmount"][
            "$"
        ]
        == "336.9"
    )
    assert source.compile(extensions="declared") is current
