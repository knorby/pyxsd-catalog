"""XRechnung schema delegation and separate validation-resource acquisition proofs.

These tests use the real pinned UBL 2.3 archive and the EN 16931 and XRechnung
Schematron validation archives through the public catalog policy. XRechnung
schema compilation delegates to the UBL family, while validation rules are
separately selectable resources: compiling the schema never provisions them,
and acquiring them never provisions the schema archive. After acquisition, the
default transport is replaced with an empty fake and archive materialization is
denied, so later offline operations make zero requests.
"""

from __future__ import annotations

import inspect
import socket
import tempfile
from io import StringIO
from types import SimpleNamespace

import pytest

from pyxsd import HttpClientTransport, ParseModes
from pyxsd.catalog import (
    Catalog,
    ResolvedArchive,
    ResourceCache,
    ResourceLimits,
    ResourceUnavailable,
    VerifiedResourceStore,
)
from pyxsd_catalog import ubl, xrechnung
from pyxsd_catalog.xrechnung import schemas as xrechnung_schemas

UBL_RESOURCE_ID = "catalog:pyxsd.official/resource/ubl-invoice-2.3-xsd@2021-06-15"
EN16931_ID = "catalog:pyxsd.official/resource/en16931-ubl-validation@validation-1.3.16"
XRECHNUNG_ID = "catalog:pyxsd.official/resource/xrechnung-ubl-validation@2.6.0"
VALIDATION_IDS = (EN16931_ID, XRECHNUNG_ID)
VALIDATION_DIGESTS = (
    "210bcd857ff342841e341b6e27ab9b0bb806e2a2ae4235451d57bc8ab541f75a",
    "e143facbe9e6a39cc89d68de0576e81806f21a64830b102250c706a524f35ee6",
)
VALIDATION_ENTRIES = (
    "schematron/EN16931-UBL-validation.sch",
    "schematron/ubl/XRechnung-UBL-validation.sch",
)
VALIDATION_SOURCE_DIGESTS = (
    "bafada015efbc5248bf5e05ad2191e1d9833ef96e9dd5f4bce420a747342da85",
    "ca5e07afd04e72cd283d581590ffff3a15f4aac9d2f40c993345d78e67ea22b4",
)
SAMPLE = """\
<ubl:Invoice xmlns:ubl="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
             xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
             xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
  <cbc:CustomizationID>urn:cen.eu:en16931:2017#compliant#urn:xeinkauf.de:kosit:xrechnung_3.0</cbc:CustomizationID>
  <cbc:ID>INV-42</cbc:ID>
  <cbc:IssueDate>2026-01-01</cbc:IssueDate>
  <cbc:InvoiceTypeCode>380</cbc:InvoiceTypeCode>
  <cbc:DocumentCurrencyCode>EUR</cbc:DocumentCurrencyCode>
  <cac:AccountingSupplierParty><cac:Party>
    <cac:PartyTaxScheme><cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:PartyTaxScheme>
    <cac:PartyLegalEntity><cbc:RegistrationName>Supplier GmbH</cbc:RegistrationName></cac:PartyLegalEntity>
  </cac:Party></cac:AccountingSupplierParty>
  <cac:AccountingCustomerParty><cac:Party>
    <cac:PartyLegalEntity><cbc:RegistrationName>Customer AG</cbc:RegistrationName></cac:PartyLegalEntity>
  </cac:Party></cac:AccountingCustomerParty>
  <cac:LegalMonetaryTotal>
    <cbc:PayableAmount currencyID="EUR">336.90</cbc:PayableAmount>
  </cac:LegalMonetaryTotal>
  <cac:InvoiceLine>
    <cbc:ID>1</cbc:ID>
    <cbc:InvoicedQuantity unitCode="EA">1</cbc:InvoicedQuantity>
    <cbc:LineExtensionAmount currencyID="EUR">300.00</cbc:LineExtensionAmount>
    <cac:Item><cbc:Name>Service</cbc:Name></cac:Item>
  </cac:InvoiceLine>
</ubl:Invoice>
"""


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
    assert schema.mode == ParseModes.NAMESPACED
    assert schema.report.error_count == 0
    assert not schema.report.issues
    document = schema.parse(StringIO(SAMPLE))
    assert document.report.error_count == 0
    assert not document.report.issues
    assert type(document.root).__name__ == "InvoiceType"


def _is_cached(cache, record_id: str) -> bool:
    catalog = Catalog.discover()
    record = catalog.get(record_id)
    store = VerifiedResourceStore(
        ResourceCache(cache), ResourceLimits(source_bytes=80 * 1024 * 1024)
    )
    view = store.cached(
        record, provenance=record.provenance, authorize=lambda _record, _origins: None
    )
    return view is not None


def test_compile_schema_delegates_to_ubl_and_validation_stays_separate(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    schema = xrechnung.compile_schema(cache_root=cache, allow_network=True)
    _assert_schema_parses(schema)
    assert xrechnung.compile_schema(cache_root=cache, allow_network=True) is schema
    assert _is_cached(cache, UBL_RESOURCE_ID)
    assert not _is_cached(cache, EN16931_ID)
    assert not _is_cached(cache, XRECHNUNG_ID)

    fake = _install_empty_transport(monkeypatch)
    _deny_temporary_materialization(monkeypatch)

    assert xrechnung.compile_schema(cache_root=cache) is ubl.compile_schema(cache_root=cache)
    assert xrechnung.compile_schema(cache_root=cache) is not schema
    offline = xrechnung.compile_schema(cache_root=cache, fresh=True)
    assert offline is not schema
    _assert_schema_parses(offline)
    assert fake.requests == []

    with pytest.raises(AssertionError, match=r"network (?:fetch|address resolution) attempted"):
        xrechnung.fetch_validation(cache_root=cache)

    monkeypatch.undo()
    fetched = xrechnung.fetch_validation(cache_root=cache)
    assert [str(item.record_id) for item in fetched] == list(VALIDATION_IDS)
    assert [item.digest for item in fetched] == list(VALIDATION_DIGESTS)
    assert [item.archive_entry for item in fetched] == list(VALIDATION_ENTRIES)
    assert [item.source_digest for item in fetched] == list(VALIDATION_SOURCE_DIGESTS)
    assert _is_cached(cache, EN16931_ID)
    assert _is_cached(cache, XRECHNUNG_ID)

    fake = _install_empty_transport(monkeypatch)
    _deny_temporary_materialization(monkeypatch)
    assert [str(item.record_id) for item in xrechnung.fetch_validation(cache_root=cache)] == (
        list(VALIDATION_IDS)
    )
    assert fake.requests == []


def test_fetch_validation_ahead_of_time_keeps_schema_compilation_separate(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    fetched = xrechnung.fetch_validation(cache_root=cache)
    assert [str(item.record_id) for item in fetched] == list(VALIDATION_IDS)
    assert [item.digest for item in fetched] == list(VALIDATION_DIGESTS)
    assert [item.archive_entry for item in fetched] == list(VALIDATION_ENTRIES)
    assert [item.source_digest for item in fetched] == list(VALIDATION_SOURCE_DIGESTS)
    assert not _is_cached(cache, UBL_RESOURCE_ID)

    fake = _install_empty_transport(monkeypatch)
    _deny_temporary_materialization(monkeypatch)

    assert [str(item.record_id) for item in xrechnung.fetch_validation(cache_root=cache)] == (
        list(VALIDATION_IDS)
    )
    assert fake.requests == []
    with pytest.raises(ResourceUnavailable) as caught:
        xrechnung.compile_schema(cache_root=cache)
    assert fake.requests == []
    assert caught.value.remediation is not None
    assert "Catalog.fetch" in caught.value.remediation.summary

    monkeypatch.undo()
    ubl.fetch_schema(cache_root=cache)

    fake = _install_empty_transport(monkeypatch)
    _deny_temporary_materialization(monkeypatch)

    schema = xrechnung.compile_schema(cache_root=cache)
    _assert_schema_parses(schema)
    assert fake.requests == []
    assert [str(item.record_id) for item in xrechnung.fetch_validation(cache_root=cache)] == (
        list(VALIDATION_IDS)
    )
    assert fake.requests == []


def test_compile_schema_without_network_never_fetches_missing_resources(tmp_path, monkeypatch):
    fake = _install_empty_transport(monkeypatch)
    with pytest.raises(ResourceUnavailable) as caught:
        xrechnung.compile_schema(cache_root=tmp_path / "empty")
    assert fake.requests == []
    assert caught.value.remediation is not None
    assert "Catalog.fetch" in caught.value.remediation.summary


def test_validation_rules_are_separately_selectable_catalog_schemas():
    catalog = Catalog.discover()
    for schema_id, resource_id in (
        ("catalog:pyxsd.official/schema/en16931-ubl-1.3.16@1", EN16931_ID),
        ("catalog:pyxsd.official/schema/xrechnung-ubl-3.0.2@1", XRECHNUNG_ID),
    ):
        schema_record = catalog.get(schema_id)
        assert schema_record.language == "schematron"
        assert str(catalog.resolve(schema_record.resource).id) == resource_id


def test_schema_operations_expose_exact_signatures_and_reject_variants():
    fetch_signature = inspect.signature(xrechnung.fetch_validation)
    assert list(fetch_signature.parameters) == ["cache_root", "refresh"]
    for parameter in fetch_signature.parameters.values():
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
    assert fetch_signature.parameters["cache_root"].default is None
    assert fetch_signature.parameters["refresh"].default is False

    compile_signature = inspect.signature(xrechnung.compile_schema)
    assert list(compile_signature.parameters) == ["cache_root", "allow_network", "fresh"]
    for parameter in compile_signature.parameters.values():
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
    assert compile_signature.parameters["cache_root"].default is None
    assert compile_signature.parameters["allow_network"].default is False
    assert compile_signature.parameters["fresh"].default is False

    assert not hasattr(xrechnung_schemas, "ENTRIES")
    assert not hasattr(xrechnung_schemas, "materialize")
    assert not hasattr(xrechnung_schemas, "_localize")
    for call in (
        lambda: xrechnung.compile_schema("1.7"),
        lambda: xrechnung.compile_schema(variant="1.7"),
        lambda: xrechnung.fetch_validation("1.7"),
        lambda: xrechnung.fetch_validation(variant="1.7"),
    ):
        with pytest.raises(TypeError):
            call()
