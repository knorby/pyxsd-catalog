"""Explicit JSON-safe summary projection of a bound UBL invoice.

This module is a presentation-oriented convenience projection for the
ReportLab renderer and runner, not canonical UBL interpretation. Its choices
are documented here so they never leak into other vocabulary consumers:

* Repeated scalar children collapse to their first occurrence (``_first``).
* Party ``name`` prefers the first ``cac:PartyName/cbc:Name`` and falls back
  to the legal registration name (``cac:PartyLegalEntity/cbc:RegistrationName``).
* ``address`` is a list of display lines: street name, then postal zone plus
  city combined, then country; other structured address fields and repeated
  ``cac:AddressLine`` entries are omitted.
* Line ``description`` prefers the first item description and falls back to
  the item name.
* Totals, allowances, tax subtotals, and lines keep only the fields required
  by the PDF report; tax entries flatten category/percent/amounts and drop the
  rest of the UBL subtotal structure.
* Monetary and quantity values stay exact lexical strings (``"336.9"`` is
  neither formatted nor converted to a float); display formatting happens at
  render time.

Use :mod:`pyxsd_catalog.ubl.invoice` for canonical interpretation preserving
structure, order, repetition, and exact lexical values.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from pyxsd import Document
from pyxsd_catalog.ubl.invoice import (
    CAC,
    CBC,
    _elements,
    _key,
    _lines_from_root,
    _mapping,
    _monetary_total_from_root,
    _parties_from_root,
    _tax_subtotals_from_root,
)

__all__ = ["invoice_facts", "selected_invoice_facts"]


def _first(value: object) -> object:
    """A single export node is a value; repeated children become a list."""
    if isinstance(value, list):
        return value[0] if value else None
    return value


def _text(value: object) -> str | None:
    """Character data of an exported element (``$`` once it has attributes)."""
    value = _first(value)
    if isinstance(value, dict):
        value = value.get("$")
    return value if isinstance(value, str) else None


def _strings(value: object) -> list[str]:
    """Every non-empty character value of a (possibly repeated) simple child."""
    items = value if isinstance(value, list) else [value]
    texts = (_text(item) for item in items)
    return [text for text in texts if text]


def _address(party: Mapping[str, object]) -> list[str]:
    """Postal address as display lines: street, postal code + city, country."""
    address = _mapping(party.get(_key(CAC, "PostalAddress")))
    lines = []
    street = _text(address.get(_key(CBC, "StreetName")))
    if street:
        lines.append(street)
    city = _text(address.get(_key(CBC, "CityName")))
    postal = _text(address.get(_key(CBC, "PostalZone")))
    locality = " ".join(part for part in (postal, city) if part)
    if locality:
        lines.append(locality)
    country = _text(
        _mapping(address.get(_key(CAC, "Country"))).get(_key(CBC, "IdentificationCode"))
    )
    if country:
        lines.append(country)
    return lines


def _party(container: Mapping[str, object]) -> dict[str, object]:
    """Name, address, tax id, and routing endpoint of one invoice party."""
    party = _mapping(container.get(_key(CAC, "Party")))
    legal = _mapping(party.get(_key(CAC, "PartyLegalEntity")))
    name = _text(_mapping(party.get(_key(CAC, "PartyName"))).get(_key(CBC, "Name")))
    if not name:
        name = _text(legal.get(_key(CBC, "RegistrationName")))
    endpoint = _first(party.get(_key(CBC, "EndpointID")))
    return {
        "name": name,
        "address": _address(party),
        "tax_id": _text(
            _mapping(party.get(_key(CAC, "PartyTaxScheme"))).get(_key(CBC, "CompanyID"))
        ),
        "endpoint": _text(endpoint),
        "endpoint_scheme": endpoint.get("@schemeID") if isinstance(endpoint, dict) else None,
    }


def _totals(total: Mapping[str, object]) -> dict[str, object]:
    """The four ``cac:LegalMonetaryTotal`` amounts, exactly as written."""
    return {
        "line_extension": _text(total.get(_key(CBC, "LineExtensionAmount"))),
        "tax_exclusive": _text(total.get(_key(CBC, "TaxExclusiveAmount"))),
        "tax_inclusive": _text(total.get(_key(CBC, "TaxInclusiveAmount"))),
        "payable": _text(total.get(_key(CBC, "PayableAmount"))),
    }


def _allowances(root: Mapping[str, object]) -> list[dict[str, object]]:
    """Document-level allowances and charges (``cac:AllowanceCharge``)."""
    entries = []
    for charge in _elements(root, _key(CAC, "AllowanceCharge")):
        entries.append(
            {
                "charge": _text(charge.get(_key(CBC, "ChargeIndicator"))) in {"true", "1"},
                "amount": _text(charge.get(_key(CBC, "Amount"))),
                "reason": _text(charge.get(_key(CBC, "AllowanceChargeReason"))),
            }
        )
    return entries


def _tax_subtotals(subtotals: Iterable[Mapping[str, object]]) -> list[dict[str, object]]:
    """Per-category VAT breakdown flattened from canonical subtotal views."""
    entries = []
    for subtotal in subtotals:
        category = _mapping(subtotal.get(_key(CAC, "TaxCategory")))
        entries.append(
            {
                "category": _text(category.get(_key(CBC, "ID"))),
                "percent": _text(category.get(_key(CBC, "Percent"))),
                "taxable_amount": _text(subtotal.get(_key(CBC, "TaxableAmount"))),
                "tax_amount": _text(subtotal.get(_key(CBC, "TaxAmount"))),
            }
        )
    return entries


def _lines(lines: Iterable[Mapping[str, object]]) -> list[dict[str, object]]:
    """One entry per canonical invoice line; description falls back to item name."""
    entries = []
    for line in lines:
        item = _mapping(line.get(_key(CAC, "Item")))
        quantity = _first(line.get(_key(CBC, "InvoicedQuantity")))
        entries.append(
            {
                "id": _text(line.get(_key(CBC, "ID"))),
                "description": _text(item.get(_key(CBC, "Description")))
                or _text(item.get(_key(CBC, "Name"))),
                "quantity": _text(quantity),
                "unit_code": quantity.get("@unitCode") if isinstance(quantity, dict) else None,
                "line_extension": _text(line.get(_key(CBC, "LineExtensionAmount"))),
                "price": _text(
                    _mapping(line.get(_key(CAC, "Price"))).get(_key(CBC, "PriceAmount"))
                ),
            }
        )
    return entries


def _facts_from_parts(
    root: Mapping[str, object],
    *,
    parties: Mapping[str, Mapping[str, object]],
    total: Mapping[str, object],
    subtotals: Iterable[Mapping[str, object]],
    lines: Iterable[Mapping[str, object]],
) -> dict[str, object]:
    """Assemble the summary facts from header export fields and four subtrees."""
    return {
        "id": _text(root.get(_key(CBC, "ID"))),
        "issue_date": _text(root.get(_key(CBC, "IssueDate"))),
        "due_date": _text(root.get(_key(CBC, "DueDate"))),
        "type_code": _text(root.get(_key(CBC, "InvoiceTypeCode"))),
        "currency": _text(root.get(_key(CBC, "DocumentCurrencyCode"))),
        "buyer_reference": _text(root.get(_key(CBC, "BuyerReference"))),
        "notes": _strings(root.get(_key(CBC, "Note"))),
        "supplier": _party(parties["supplier"]),
        "customer": _party(parties["customer"]),
        "totals": _totals(total),
        "allowances": _allowances(root),
        "tax_subtotals": _tax_subtotals(subtotals),
        "lines": _lines(lines),
    }


def invoice_facts(document: Document) -> dict[str, object]:
    """Return the invoice's business facts as JSON-safe primitives.

    This explicit summary projection is the payload shared by the ReportLab
    renderer and runner. Its choices are documented at module level: first
    party name with legal-name fallback, display address lines, first item
    description with item-name fallback, flattened report fields, and exact
    lexical monetary and quantity strings (``"336.9"``, not ``336.90`` and
    not a float); formatting happens at render time. Missing optional elements
    are ``None``. The subtrees are read through the standalone canonical
    functions' root logic, not through bound mixin methods.
    """
    root = document.to_dict(typed=False)
    return _facts_from_parts(
        root,
        parties=_parties_from_root(root),
        total=_monetary_total_from_root(root),
        subtotals=_tax_subtotals_from_root(root),
        lines=_lines_from_root(root),
    )


def selected_invoice_facts(document: Document) -> dict[str, object]:
    """Return ``invoice_facts`` data produced through the root's selected methods.

    The four subtrees come from calling ``invoice_parties``, ``monetary_total``,
    ``tax_subtotals`` and ``invoice_lines`` on ``document.root`` (so a selected
    override wins), while document header fields and allowances come from one
    untyped export of *document*. Presentation choices stay identical to
    :func:`invoice_facts`. Callers must supply a bound document carrying the
    selected UBL invoice methods on its root.

    :param document: Bound UBL invoice document with selected methods bound.
    :returns: JSON-safe summary facts mapping with exact lexical values.
    """
    root_node = document.root
    root = document.to_dict(typed=False)
    return _facts_from_parts(
        root,
        parties=root_node.invoice_parties(),
        total=root_node.monetary_total(),
        subtotals=root_node.tax_subtotals(),
        lines=root_node.invoice_lines(),
    )
