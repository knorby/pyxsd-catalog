"""Direct UBL 2.3 Invoice schema acquisition and offline compilation proofs.

These tests use the real pinned OASIS-hosted UBL 2.3 archive through the public
catalog policy. The archive's UBL-Invoice-2.3.xsd entry imports its common
aggregate, basic, and extension components by relative location, which bind to
sibling members of the same verified archive. After acquisition, the default
transport is replaced with an empty fake and archive materialization is denied,
so offline compilation proves that only verified archive bytes are read with
zero requests.
"""

from __future__ import annotations

import inspect
import socket
import tempfile
from io import StringIO
from types import SimpleNamespace

import pytest

from pyxsd import HttpClientTransport, ParseModes
from pyxsd.catalog import ResolvedArchive, ResourceUnavailable
from pyxsd_catalog import ubl
from pyxsd_catalog.ubl import schemas as ubl_schemas

RESOURCE_ID = "catalog:pyxsd.official/resource/ubl-invoice-2.3-xsd@2021-06-15"
DIGEST = "17be67538966292a3e8e7bd6404c9017b38919184cb7d4c8dc12f0937358e1a4"
SOURCE_DIGEST = "623bef8310db4d979ff28000a96bcc56dbcdda4f6206cf094c0aa79b75817970"
ARCHIVE_ENTRY = "xsd/maindoc/UBL-Invoice-2.3.xsd"
CBC = "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"
CAC = "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
SAMPLE = """\
<?xml version="1.0" encoding="UTF-8"?>
<ubl:Invoice xmlns:ubl="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
             xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
             xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"
             xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
             xsi:schemaLocation="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2 http://docs.oasis-open.org/ubl/os-UBL-2.3/xsd/maindoc/UBL-Invoice-2.3.xsd">
  <cbc:CustomizationID>urn:cen.eu:en16931:2017#compliant#urn:xeinkauf.de:kosit:xrechnung_3.0</cbc:CustomizationID>
  <cbc:ProfileID>urn:fdc:peppol.eu:2017:poacc:billing:01:1.0</cbc:ProfileID>
  <cbc:ID>INV-42</cbc:ID>
  <cbc:IssueDate>2026-01-01</cbc:IssueDate>
  <cbc:InvoiceTypeCode>380</cbc:InvoiceTypeCode>
  <cbc:DocumentCurrencyCode>EUR</cbc:DocumentCurrencyCode>
  <cbc:BuyerReference>04011000-12345-03</cbc:BuyerReference>
  <cac:AccountingSupplierParty>
    <cac:Party>
      <cac:PartyName><cbc:Name>Supplier GmbH</cbc:Name></cac:PartyName>
      <cac:PostalAddress>
        <cbc:CityName>Berlin</cbc:CityName>
        <cac:Country><cbc:IdentificationCode>DE</cbc:IdentificationCode></cac:Country>
      </cac:PostalAddress>
      <cac:PartyTaxScheme>
        <cbc:CompanyID>DE123456789</cbc:CompanyID>
        <cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme>
      </cac:PartyTaxScheme>
      <cac:PartyLegalEntity>
        <cbc:RegistrationName>Supplier GmbH</cbc:RegistrationName>
      </cac:PartyLegalEntity>
    </cac:Party>
  </cac:AccountingSupplierParty>
  <cac:AccountingCustomerParty>
    <cac:Party>
      <cac:PostalAddress>
        <cbc:CityName>Paris</cbc:CityName>
        <cac:Country><cbc:IdentificationCode>FR</cbc:IdentificationCode></cac:Country>
      </cac:PostalAddress>
      <cac:PartyTaxScheme><cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:PartyTaxScheme>
      <cac:PartyLegalEntity>
        <cbc:RegistrationName>Customer AG</cbc:RegistrationName>
      </cac:PartyLegalEntity>
    </cac:Party>
  </cac:AccountingCustomerParty>
  <cac:TaxTotal>
    <cbc:TaxAmount currencyID="EUR">36.90</cbc:TaxAmount>
    <cac:TaxSubtotal>
      <cbc:TaxableAmount currencyID="EUR">300.00</cbc:TaxableAmount>
      <cbc:TaxAmount currencyID="EUR">36.90</cbc:TaxAmount>
      <cac:TaxCategory>
        <cbc:ID>S</cbc:ID>
        <cbc:Percent>12.3</cbc:Percent>
        <cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme>
      </cac:TaxCategory>
    </cac:TaxSubtotal>
  </cac:TaxTotal>
  <cac:LegalMonetaryTotal>
    <cbc:LineExtensionAmount currencyID="EUR">300.00</cbc:LineExtensionAmount>
    <cbc:TaxExclusiveAmount currencyID="EUR">300.00</cbc:TaxExclusiveAmount>
    <cbc:TaxInclusiveAmount currencyID="EUR">336.90</cbc:TaxInclusiveAmount>
    <cbc:PayableAmount currencyID="EUR">336.90</cbc:PayableAmount>
  </cac:LegalMonetaryTotal>
  <cac:InvoiceLine>
    <cbc:ID>1</cbc:ID>
    <cbc:InvoicedQuantity unitCode="EA">1</cbc:InvoicedQuantity>
    <cbc:LineExtensionAmount currencyID="EUR">300.00</cbc:LineExtensionAmount>
    <cac:Item>
      <cbc:Name>Service</cbc:Name>
      <cac:ClassifiedTaxCategory>
        <cbc:ID>S</cbc:ID>
        <cbc:Percent>12.3</cbc:Percent>
        <cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme>
      </cac:ClassifiedTaxCategory>
    </cac:Item>
    <cac:Price><cbc:PriceAmount currencyID="EUR">300.00</cbc:PriceAmount></cac:Price>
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


def _assert_schema_parses(schema):
    assert schema.mode == ParseModes.NAMESPACED
    assert schema.report.error_count == 0
    assert not schema.report.issues
    document = schema.parse(StringIO(SAMPLE))
    assert document.report.error_count == 0
    assert not document.report.issues
    assert type(document.root).__name__ == "InvoiceType"
    total = ubl.monetary_total(document)
    payable = total[f"{{{CBC}}}PayableAmount"]
    assert payable["@currencyID"] == "EUR"
    assert payable["$"] == "336.90"
    assert len(ubl.invoice_lines(document)) == 1
    return document


def test_fetch_schema_then_compile_offline_from_archive_members(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    fetched = ubl.fetch_schema(cache_root=cache)
    assert [str(item.record_id) for item in fetched] == [RESOURCE_ID]
    (item,) = fetched
    assert item.digest == DIGEST
    assert item.source_digest == SOURCE_DIGEST
    assert item.archive_entry == ARCHIVE_ENTRY
    assert ARCHIVE_ENTRY in item.archive.entry_names

    fake = _install_empty_transport(monkeypatch)
    _deny_temporary_materialization(monkeypatch)

    schema = ubl.compile_schema(cache_root=cache)
    _assert_schema_parses(schema)
    assert fake.requests == []

    assert ubl.compile_schema(cache_root=cache) is schema
    assert ubl.compile_schema(cache_root=str(cache)) is schema
    fresh = ubl.compile_schema(cache_root=cache, fresh=True)
    assert fresh is not schema
    _assert_schema_parses(fresh)
    assert fake.requests == []

    assert [str(item.record_id) for item in ubl.fetch_schema(cache_root=cache)] == [RESOURCE_ID]
    assert fake.requests == []


def test_compile_schema_allows_network_from_empty_cache(tmp_path, monkeypatch):
    cache = tmp_path / "ondemand"
    schema = ubl.compile_schema(cache_root=cache, allow_network=True)
    _assert_schema_parses(schema)
    assert ubl.compile_schema(cache_root=cache, allow_network=True) is schema

    fake = _install_empty_transport(monkeypatch)
    _deny_temporary_materialization(monkeypatch)

    offline = ubl.compile_schema(cache_root=cache, fresh=True)
    assert offline is not schema
    _assert_schema_parses(offline)
    assert fake.requests == []

    assert [str(item.record_id) for item in ubl.fetch_schema(cache_root=cache)] == [RESOURCE_ID]
    assert fake.requests == []


def test_compile_schema_without_network_never_fetches_missing_resources(tmp_path, monkeypatch):
    fake = _install_empty_transport(monkeypatch)
    with pytest.raises(ResourceUnavailable) as caught:
        ubl.compile_schema(cache_root=tmp_path / "empty")
    assert fake.requests == []
    assert caught.value.remediation is not None
    assert "Catalog.fetch" in caught.value.remediation.summary


def test_schema_operations_expose_exact_signatures_and_reject_variants():
    fetch_signature = inspect.signature(ubl.fetch_schema)
    assert list(fetch_signature.parameters) == ["cache_root", "refresh"]
    for parameter in fetch_signature.parameters.values():
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
    assert fetch_signature.parameters["cache_root"].default is None
    assert fetch_signature.parameters["refresh"].default is False

    compile_signature = inspect.signature(ubl.compile_schema)
    assert list(compile_signature.parameters) == [
        "cache_root",
        "allow_network",
        "fresh",
        "extension_policy",
        "extensions",
    ]
    for parameter in compile_signature.parameters.values():
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
    assert compile_signature.parameters["cache_root"].default is None
    assert compile_signature.parameters["allow_network"].default is False
    assert compile_signature.parameters["fresh"].default is False
    assert compile_signature.parameters["extension_policy"].default is None
    assert compile_signature.parameters["extensions"].default is None

    assert not hasattr(ubl_schemas, "ENTRIES")
    assert not hasattr(ubl_schemas, "materialize")
    assert not hasattr(ubl_schemas, "_localize")
    for call in (
        lambda: ubl.compile_schema("1.7"),
        lambda: ubl.compile_schema(variant="1.7"),
        lambda: ubl.fetch_schema("1.7"),
        lambda: ubl.fetch_schema(variant="1.7"),
    ):
        with pytest.raises(TypeError):
            call()
