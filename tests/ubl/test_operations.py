"""Canonical UBL invoice operations over the authoritative bound document.

The bound ``pyxsd.Document`` remains authoritative: these operations return
views of its untyped export without presentation choices. Repeated values stay
repeated in document order, structures keep all children, and monetary values
stay their exact lexical strings (``"336.9"`` is distinct from ``"336.90"``).
"""

from __future__ import annotations

import importlib.util
import inspect

import pytest

from pyxsd import Document
from pyxsd.validation import ValidationReport as DocumentReport
from pyxsd_catalog.ubl import invoice_lines, invoice_parties, monetary_total, tax_subtotals

CBC = "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"
CAC = "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"


def key(namespace: str, name: str) -> str:
    """Clark-notation key used by ``Document.to_dict``."""
    return f"{{{namespace}}}{name}"


def bound_document(root: dict) -> Document:
    document = Document(None, None, None, DocumentReport())
    document.to_dict = lambda typed=False, _root=root: _root
    return document


def invoice_root() -> dict:
    cbc, cac = CBC, CAC
    return {
        key(cbc, "ID"): "INV-42",
        key(cbc, "IssueDate"): "2026-01-01",
        key(cbc, "DueDate"): "2026-01-15",
        key(cbc, "InvoiceTypeCode"): "380",
        key(cbc, "DocumentCurrencyCode"): "EUR",
        key(cbc, "BuyerReference"): "buyer-7",
        key(cbc, "Note"): ["first note", "second note"],
        key(cac, "AccountingSupplierParty"): {
            key(cac, "Party"): {
                key(cac, "PartyName"): [
                    {key(cbc, "Name"): "Supplier GmbH"},
                    {key(cbc, "Name"): "Supplier Alternate"},
                ],
                key(cac, "PartyLegalEntity"): {
                    key(cbc, "RegistrationName"): "Supplier Legal GmbH",
                },
                key(cac, "PostalAddress"): {
                    key(cbc, "StreetName"): "Main 1",
                    key(cbc, "BuildingNumber"): "12",
                    key(cac, "AddressLine"): [
                        {key(cbc, "Line"): "Suite 4"},
                        {key(cbc, "Line"): "Floor 2"},
                    ],
                    key(cbc, "PostalZone"): "10115",
                    key(cbc, "CityName"): "Berlin",
                    key(cac, "Country"): {key(cbc, "IdentificationCode"): "DE"},
                },
                key(cac, "PartyTaxScheme"): {key(cbc, "CompanyID"): "DE123"},
                key(cbc, "EndpointID"): {"$": "supplier-endpoint", "@schemeID": "em"},
            }
        },
        key(cac, "AccountingCustomerParty"): {
            key(cac, "Party"): {
                key(cac, "PartyLegalEntity"): {key(cbc, "RegistrationName"): "Customer AG"},
                key(cac, "PostalAddress"): {key(cbc, "CityName"): "Paris"},
            }
        },
        key(cac, "LegalMonetaryTotal"): {
            key(cbc, "LineExtensionAmount"): "300.0",
            key(cbc, "TaxExclusiveAmount"): "300.0",
            key(cbc, "TaxInclusiveAmount"): "336.90",
            key(cbc, "PayableAmount"): "336.9",
        },
        key(cac, "AllowanceCharge"): [
            {
                key(cbc, "ChargeIndicator"): "true",
                key(cbc, "Amount"): "10",
                key(cbc, "AllowanceChargeReason"): "freight",
            },
            {key(cbc, "ChargeIndicator"): "false", key(cbc, "Amount"): "5"},
        ],
        key(cac, "TaxTotal"): [
            {
                key(cbc, "TaxAmount"): "36.90",
                key(cac, "TaxSubtotal"): [
                    {
                        key(cac, "TaxCategory"): {
                            key(cbc, "ID"): "S",
                            key(cbc, "Percent"): "19.0",
                            key(cac, "TaxScheme"): {key(cbc, "ID"): "VAT"},
                        },
                        key(cbc, "TaxableAmount"): "300.0",
                        key(cbc, "TaxAmount"): "36.90",
                    },
                    {
                        key(cac, "TaxCategory"): {},
                        key(cbc, "TaxableAmount"): "0",
                        key(cbc, "TaxAmount"): "0",
                    },
                ],
            },
            {
                key(cac, "TaxSubtotal"): {
                    key(cac, "TaxCategory"): {key(cbc, "ID"): "Z", key(cbc, "Percent"): "0.25"},
                    key(cbc, "TaxableAmount"): "10",
                    key(cbc, "TaxAmount"): "0.25",
                }
            },
        ],
        key(cac, "InvoiceLine"): [
            {
                key(cbc, "ID"): "1",
                key(cac, "Item"): {
                    key(cbc, "Description"): ["Widget", "Widget extended description"],
                    key(cbc, "Name"): "Ignored name",
                },
                key(cbc, "InvoicedQuantity"): {"$": "2", "@unitCode": "C62"},
                key(cbc, "LineExtensionAmount"): "100",
                key(cac, "Price"): {key(cbc, "PriceAmount"): "50"},
            },
            {
                key(cac, "Item"): {key(cbc, "Name"): "Fallback item"},
                key(cbc, "InvoicedQuantity"): "3",
                key(cbc, "LineExtensionAmount"): "200",
                key(cac, "Price"): {key(cbc, "PriceAmount"): "100"},
            },
            {
                key(cac, "Item"): {},
                key(cbc, "LineExtensionAmount"): "0",
                key(cac, "Price"): {key(cbc, "PriceAmount"): "0"},
            },
        ],
    }


def test_ubl_package_exposes_canonical_operations_without_schema_wrapper():
    import pyxsd_catalog.ubl as ubl
    from pyxsd_catalog.ubl import extensions, invoice

    assert importlib.util.find_spec("pyxsd_catalog.ubl.schemas") is None
    assert set(ubl.__all__) == {
        "invoice_lines",
        "invoice_parties",
        "monetary_total",
        "tax_subtotals",
        "ubl_extensions",
    }
    assert not hasattr(ubl, "compile_schema")
    assert not hasattr(ubl, "fetch_schema")
    assert ubl.ubl_extensions is extensions.ubl_extensions
    assert ubl.invoice_parties is invoice.invoice_parties
    assert ubl.monetary_total is invoice.monetary_total
    assert ubl.tax_subtotals is invoice.tax_subtotals
    assert ubl.invoice_lines is invoice.invoice_lines


def test_invoice_parties_preserve_repeated_structure_without_fallbacks():
    root = invoice_root()
    parties = invoice_parties(bound_document(root))

    assert set(parties) == {"supplier", "customer"}
    supplier = parties["supplier"]
    assert supplier == root[key(CAC, "AccountingSupplierParty")]
    party = supplier[key(CAC, "Party")]
    assert party[key(CAC, "PartyName")] == [
        {key(CBC, "Name"): "Supplier GmbH"},
        {key(CBC, "Name"): "Supplier Alternate"},
    ]
    assert party[key(CAC, "PartyLegalEntity")][key(CBC, "RegistrationName")] == (
        "Supplier Legal GmbH"
    )
    address = party[key(CAC, "PostalAddress")]
    assert address[key(CBC, "BuildingNumber")] == "12"
    assert address[key(CAC, "AddressLine")] == [
        {key(CBC, "Line"): "Suite 4"},
        {key(CBC, "Line"): "Floor 2"},
    ]
    assert "name" not in supplier
    assert "address" not in supplier

    customer = parties["customer"]
    assert customer == root[key(CAC, "AccountingCustomerParty")]
    customer_party = customer[key(CAC, "Party")]
    assert key(CAC, "PartyName") not in customer_party
    assert customer_party[key(CAC, "PartyLegalEntity")][key(CBC, "RegistrationName")] == (
        "Customer AG"
    )
    assert "name" not in customer


def test_monetary_total_preserves_exact_lexical_values():
    root = invoice_root()
    total = monetary_total(bound_document(root))

    assert total == root[key(CAC, "LegalMonetaryTotal")]
    assert total[key(CBC, "LineExtensionAmount")] == "300.0"
    assert total[key(CBC, "TaxInclusiveAmount")] == "336.90"
    assert total[key(CBC, "PayableAmount")] == "336.9"
    assert total[key(CBC, "PayableAmount")] != total[key(CBC, "TaxInclusiveAmount")]
    assert type(total[key(CBC, "PayableAmount")]) is str
    assert type(total[key(CBC, "TaxInclusiveAmount")]) is str


def test_tax_subtotals_preserve_full_structure_and_document_order():
    root = invoice_root()
    subtotals = tax_subtotals(bound_document(root))

    assert isinstance(subtotals, tuple)
    assert len(subtotals) == 3
    assert [entry[key(CBC, "TaxAmount")] for entry in subtotals] == ["36.90", "0", "0.25"]
    assert subtotals[0] == root[key(CAC, "TaxTotal")][0][key(CAC, "TaxSubtotal")][0]
    assert subtotals[1] == root[key(CAC, "TaxTotal")][0][key(CAC, "TaxSubtotal")][1]
    assert subtotals[2] == root[key(CAC, "TaxTotal")][1][key(CAC, "TaxSubtotal")]
    category = subtotals[0][key(CAC, "TaxCategory")]
    assert category[key(CAC, "TaxScheme")][key(CBC, "ID")] == "VAT"
    assert category[key(CBC, "Percent")] == "19.0"


def test_invoice_lines_preserve_repeated_descriptions_without_fallback():
    root = invoice_root()
    lines = invoice_lines(bound_document(root))

    assert isinstance(lines, tuple)
    assert len(lines) == 3
    assert lines[0] == root[key(CAC, "InvoiceLine")][0]
    assert lines[1] == root[key(CAC, "InvoiceLine")][1]
    assert lines[2] == root[key(CAC, "InvoiceLine")][2]
    item = lines[0][key(CAC, "Item")]
    assert item[key(CBC, "Description")] == ["Widget", "Widget extended description"]
    assert lines[1][key(CAC, "Item")] == {key(CBC, "Name"): "Fallback item"}
    assert key(CBC, "Description") not in lines[1][key(CAC, "Item")]
    assert "description" not in lines[1]


def test_canonical_operations_handle_missing_elements():
    document = bound_document({})
    assert invoice_parties(document) == {"supplier": {}, "customer": {}}
    assert monetary_total(document) == {}
    assert tax_subtotals(document) == ()
    assert invoice_lines(document) == ()


def test_canonical_operations_preserve_single_form_elements():
    cbc, cac = CBC, CAC
    subtotal = {
        key(cac, "TaxCategory"): {key(cbc, "ID"): "Z"},
        key(cbc, "TaxableAmount"): "10",
        key(cbc, "TaxAmount"): "0",
    }
    line = {
        key(cbc, "ID"): "9",
        key(cac, "Item"): {key(cbc, "Name"): "Single"},
        key(cbc, "InvoicedQuantity"): {"@unitCode": "HUR"},
        key(cbc, "LineExtensionAmount"): "10",
        key(cac, "Price"): {key(cbc, "PriceAmount"): "10"},
    }
    document = bound_document(
        {
            key(cac, "TaxTotal"): {key(cac, "TaxSubtotal"): subtotal},
            key(cac, "InvoiceLine"): line,
        }
    )
    assert tax_subtotals(document) == (subtotal,)
    assert invoice_lines(document) == (line,)


def test_canonical_operation_signatures_and_return_shapes():
    for operation in (invoice_parties, monetary_total, tax_subtotals, invoice_lines):
        signature = inspect.signature(operation)
        assert list(signature.parameters) == ["document"]
        parameter = signature.parameters["document"]
        assert parameter.kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
        assert parameter.default is inspect.Parameter.empty
    document = bound_document(invoice_root())
    assert isinstance(invoice_parties(document), dict)
    assert isinstance(monetary_total(document), dict)
    assert isinstance(tax_subtotals(document), tuple)
    assert isinstance(invoice_lines(document), tuple)


def _counting_document(root: dict) -> tuple[Document, list[bool]]:
    document = Document(None, None, None, DocumentReport())
    calls: list[bool] = []

    def to_dict(typed=False):
        calls.append(typed)
        return root

    document.to_dict = to_dict
    return document, calls


@pytest.mark.parametrize(
    "operation",
    [invoice_parties, monetary_total, tax_subtotals, invoice_lines],
)
def test_canonical_invoice_operations_export_the_document_once(operation):
    document, calls = _counting_document(invoice_root())
    operation(document)
    assert calls == [False]
