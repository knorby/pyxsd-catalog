"""Explicitly named presentation projections remain opt-in over canonical views.

The ReportLab-facing summary mapping is a documented presentation choice, not
canonical UBL interpretation. ``invoice_facts`` reads the document's untyped
export; ``selected_invoice_facts`` explicitly opts into the bound selected
invoice methods. Neither projection feeds canonical operations.
"""

from __future__ import annotations

import json

import pytest

from pyxsd import Document
from pyxsd.validation import ValidationReport as DocumentReport
from pyxsd_catalog.ubl.projections import invoice_facts, selected_invoice_facts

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


def test_invoice_facts_is_the_documented_summary_projection():
    facts = invoice_facts(bound_document(invoice_root()))

    assert facts["id"] == "INV-42"
    assert facts["notes"] == ["first note", "second note"]
    assert facts["totals"] == {
        "line_extension": "300.0",
        "tax_exclusive": "300.0",
        "tax_inclusive": "336.90",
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
            "tax_amount": "36.90",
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
    assert facts["totals"]["tax_inclusive"] == "336.90"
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


class _SelectedRoot:
    """Stand-in bound root exposing the four selected invoice methods."""

    def __init__(self, raw: dict, calls: list[str]) -> None:
        self._raw = raw
        self._calls = calls

    def invoice_parties(self) -> dict[str, dict[str, object]]:
        self._calls.append("invoice_parties")
        return {
            "supplier": {
                key(CAC, "Party"): {
                    key(CAC, "PartyName"): {key(CBC, "Name"): "Selected Supplier"},
                }
            },
            "customer": {},
        }

    def monetary_total(self) -> dict[str, object]:
        self._calls.append("monetary_total")
        return {
            key(CBC, "LineExtensionAmount"): "300.0",
            key(CBC, "TaxInclusiveAmount"): "336.90",
            key(CBC, "PayableAmount"): "999.9",
        }

    def tax_subtotals(self) -> list[dict[str, object]]:
        self._calls.append("tax_subtotals")
        return [
            {
                key(CAC, "TaxCategory"): {key(CBC, "ID"): "S", key(CBC, "Percent"): "19.0"},
                key(CBC, "TaxableAmount"): "300.0",
                key(CBC, "TaxAmount"): "36.90",
            }
        ]

    def invoice_lines(self) -> list[dict[str, object]]:
        self._calls.append("invoice_lines")
        return [
            {
                key(CBC, "ID"): "L1",
                key(CAC, "Item"): {key(CBC, "Name"): "Selected item"},
                key(CBC, "InvoicedQuantity"): {"$": "1", "@unitCode": "EA"},
                key(CBC, "LineExtensionAmount"): "100",
                key(CAC, "Price"): {key(CBC, "PriceAmount"): "100"},
            }
        ]


def test_selected_invoice_facts_is_explicit_opt_in_over_selected_methods():
    root = invoice_root()
    document, export_calls = _counting_document(root)
    selected_calls: list[str] = []
    document.root = _SelectedRoot(root, selected_calls)

    # Plain invoice_facts ignores bound selected methods and projects the raw export.
    plain = invoice_facts(document)
    assert selected_calls == []
    assert export_calls == [False]
    assert plain["supplier"]["name"] == "Supplier GmbH"
    assert plain["totals"]["payable"] == "336.9"
    assert len(plain["tax_subtotals"]) == 3
    assert [line["id"] for line in plain["lines"]] == ["1", None, None]

    # Explicitly selecting the projected facts calls each selected method once.
    selected = selected_invoice_facts(document)
    assert selected_calls == [
        "invoice_parties",
        "monetary_total",
        "tax_subtotals",
        "invoice_lines",
    ]
    assert export_calls == [False, False]
    assert selected["supplier"]["name"] == "Selected Supplier"
    assert selected["totals"]["payable"] == "999.9"
    assert selected["totals"]["tax_inclusive"] == "336.90"
    assert selected["tax_subtotals"] == [
        {
            "category": "S",
            "percent": "19.0",
            "taxable_amount": "300.0",
            "tax_amount": "36.90",
        }
    ]
    assert selected["lines"] == [
        {
            "id": "L1",
            "description": "Selected item",
            "quantity": "1",
            "unit_code": "EA",
            "line_extension": "100",
            "price": "100",
        }
    ]
    assert selected["customer"] == {
        "name": None,
        "address": [],
        "tax_id": None,
        "endpoint": None,
        "endpoint_scheme": None,
    }
    json.dumps(selected)
