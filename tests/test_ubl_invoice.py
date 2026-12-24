"""Canonical UBL invoice operations versus the explicit summary projection.

The bound ``pyxsd.Document`` export is authoritative: canonical operations
preserve structure, source order, repetition, and exact lexical values. The
ReportLab facts mapping is a separately named projection whose display choices
are documented and tested here alongside the adapter ownership seam.
"""

from __future__ import annotations

import json

import pytest

from pyxsd import Document
from pyxsd.validation import ValidationReport as DocumentReport
from pyxsd_catalog.ubl import invoice_lines, invoice_parties, monetary_total, tax_subtotals
from pyxsd_catalog.ubl.projections import invoice_facts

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
            key(cbc, "TaxInclusiveAmount"): "336.9",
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
                key(cbc, "TaxAmount"): "36.9",
                key(cac, "TaxSubtotal"): [
                    {
                        key(cac, "TaxCategory"): {
                            key(cbc, "ID"): "S",
                            key(cbc, "Percent"): "19.0",
                            key(cac, "TaxScheme"): {key(cbc, "ID"): "VAT"},
                        },
                        key(cbc, "TaxableAmount"): "300.0",
                        key(cbc, "TaxAmount"): "36.9",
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


def test_ubl_package_exposes_canonical_operations():
    import pyxsd_catalog.ubl as ubl
    from pyxsd_catalog.ubl import invoice, schemas

    assert set(ubl.__all__) == {
        "compile_schema",
        "fetch_schema",
        "invoice_lines",
        "invoice_parties",
        "monetary_total",
        "tax_subtotals",
        "ubl_extensions",
    }
    from pyxsd_catalog.ubl import extensions as ubl_extensions_module

    assert ubl.ubl_extensions is ubl_extensions_module.ubl_extensions
    assert ubl.invoice_parties is invoice.invoice_parties
    assert ubl.monetary_total is invoice.monetary_total
    assert ubl.tax_subtotals is invoice.tax_subtotals
    assert ubl.invoice_lines is invoice.invoice_lines
    assert ubl.compile_schema is schemas.compile_schema
    assert ubl.fetch_schema is schemas.fetch_schema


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
    assert total[key(CBC, "TaxInclusiveAmount")] == "336.9"
    assert total[key(CBC, "PayableAmount")] == "336.9"
    assert type(total[key(CBC, "PayableAmount")]) is str


def test_tax_subtotals_preserve_full_structure_and_document_order():
    root = invoice_root()
    subtotals = tax_subtotals(bound_document(root))

    assert isinstance(subtotals, tuple)
    assert len(subtotals) == 3
    assert [entry[key(CBC, "TaxAmount")] for entry in subtotals] == ["36.9", "0", "0.25"]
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


def test_invoice_facts_is_the_documented_summary_projection():
    facts = invoice_facts(bound_document(invoice_root()))

    assert facts["id"] == "INV-42"
    assert facts["notes"] == ["first note", "second note"]
    assert facts["totals"] == {
        "line_extension": "300.0",
        "tax_exclusive": "300.0",
        "tax_inclusive": "336.9",
        "payable": "336.9",
    }
    assert facts["supplier"] == {
        "name": "Supplier GmbH",
        "address": ["Main 1", "10115 Berlin", "DE"],
        "tax_id": "DE123",
        "endpoint": "supplier-endpoint",
        "endpoint_scheme": "em",
    }
    assert facts["customer"] == {
        "name": "Customer AG",
        "address": ["Paris"],
        "tax_id": None,
        "endpoint": None,
        "endpoint_scheme": None,
    }
    assert facts["allowances"] == [
        {"charge": True, "amount": "10", "reason": "freight"},
        {"charge": False, "amount": "5", "reason": None},
    ]
    assert facts["tax_subtotals"] == [
        {
            "category": "S",
            "percent": "19.0",
            "taxable_amount": "300.0",
            "tax_amount": "36.9",
        },
        {"category": None, "percent": None, "taxable_amount": "0", "tax_amount": "0"},
        {"category": "Z", "percent": "0.25", "taxable_amount": "10", "tax_amount": "0.25"},
    ]
    assert facts["lines"] == [
        {
            "id": "1",
            "description": "Widget",
            "quantity": "2",
            "unit_code": "C62",
            "line_extension": "100",
            "price": "50",
        },
        {
            "id": None,
            "description": "Fallback item",
            "quantity": "3",
            "unit_code": None,
            "line_extension": "200",
            "price": "100",
        },
        {
            "id": None,
            "description": None,
            "quantity": None,
            "unit_code": None,
            "line_extension": "0",
            "price": "0",
        },
    ]
    assert facts["totals"]["payable"] == "336.9"
    assert facts["totals"]["payable"] != "336.90"
    json.dumps(facts)


@pytest.mark.parametrize(
    ("lexical", "expected"),
    [("true", True), ("1", True), ("false", False), ("0", False)],
)
def test_invoice_facts_understands_all_xml_schema_boolean_charge_forms(lexical, expected):
    root = {
        key(CAC, "AllowanceCharge"): {
            key(CBC, "ChargeIndicator"): lexical,
            key(CBC, "Amount"): "1",
            key(CBC, "AllowanceChargeReason"): "test",
        }
    }
    facts = invoice_facts(bound_document(root))
    assert facts["allowances"] == [{"charge": expected, "amount": "1", "reason": "test"}]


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


def test_invoice_facts_reuses_one_document_export_for_all_views():
    document, calls = _counting_document(invoice_root())
    facts = invoice_facts(document)
    assert set(facts) == {
        "id",
        "issue_date",
        "due_date",
        "type_code",
        "currency",
        "buyer_reference",
        "notes",
        "supplier",
        "customer",
        "totals",
        "allowances",
        "tax_subtotals",
        "lines",
    }
    assert calls == [False]


def test_adapter_aliases_point_at_projection_and_presentation_owners():
    from pyxsd_catalog.adapters import xrechnung_reportlab as adapter
    from pyxsd_catalog.ubl import projections
    from pyxsd_catalog.xrechnung import reportlab as presentation

    assert adapter._invoice_facts is projections.invoice_facts
    assert adapter.render_pdf_bytes is presentation.render_pdf_bytes
    assert adapter.render_facts_pdf_bytes is presentation.render_facts_pdf_bytes
    assert adapter._load_reportlab is presentation._load_reportlab
