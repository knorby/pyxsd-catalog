"""Canonical UBL invoice operations over the bound ``pyxsd.Document``.

These functions return views of the authoritative bound document without
presentation choices. Repeated values stay repeated in source order, address
structures keep every child, and monetary values remain their exact lexical
strings; no first-occurrence collapse, legal-name fallback, display-address
aggregation, or description/name fallback is applied. Those report choices
belong to :mod:`pyxsd_catalog.ubl.projections`.

Returned mappings follow the ``Document.to_dict(typed=False)`` export
convention: Clark-notation child keys, ``@`` attributes, ``$`` character data,
and lists for repeated children. They are fresh mappings produced by the
document export and do not mutate the bound document.
"""

from __future__ import annotations

from collections.abc import Mapping

from pyxsd import Document

__all__ = ["invoice_lines", "invoice_parties", "monetary_total", "tax_subtotals"]

CBC = "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"
CAC = "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"


def _key(namespace: str, name: str) -> str:
    """Return the Clark-notation key used by ``Document.to_dict``."""
    return f"{{{namespace}}}{name}"


def _mapping(value: object) -> dict[str, object]:
    """Return the element-only export node for *value* (empty when absent)."""
    if isinstance(value, list):
        value = value[0] if value else None
    return value if isinstance(value, dict) else {}


def _elements(container: Mapping[str, object], key: str) -> list[dict[str, object]]:
    """Return every element-only child under *key* in source order."""
    value = container.get(key)
    items = value if isinstance(value, list) else [value]
    return [item for item in items if isinstance(item, dict)]


def _export(document: Document) -> dict[str, object]:
    """Return the bound document's raw, untyped export mapping."""
    return document.to_dict(typed=False)


def _parties_from_root(root: Mapping[str, object]) -> Mapping[str, Mapping[str, object]]:
    return {
        "supplier": _mapping(root.get(_key(CAC, "AccountingSupplierParty"))),
        "customer": _mapping(root.get(_key(CAC, "AccountingCustomerParty"))),
    }


def _monetary_total_from_root(root: Mapping[str, object]) -> Mapping[str, object]:
    return _mapping(root.get(_key(CAC, "LegalMonetaryTotal")))


def _tax_subtotals_from_root(root: Mapping[str, object]) -> tuple[Mapping[str, object], ...]:
    entries: list[dict[str, object]] = []
    for total in _elements(root, _key(CAC, "TaxTotal")):
        entries.extend(_elements(total, _key(CAC, "TaxSubtotal")))
    return tuple(entries)


def _lines_from_root(root: Mapping[str, object]) -> tuple[Mapping[str, object], ...]:
    return tuple(_elements(root, _key(CAC, "InvoiceLine")))


def invoice_parties(document: Document) -> Mapping[str, Mapping[str, object]]:
    """Return the raw supplier and customer accounting subtrees.

    The result maps ``"supplier"`` and ``"customer"`` to the bound document's
    ``AccountingSupplierParty`` and ``AccountingCustomerParty`` export
    mappings (empty when absent). Party names, legal entities, structured
    postal addresses, repeated address lines, tax schemes, and endpoints keep
    their document order and repetition; no display name, fallback name, or
    flattened address is derived.
    """
    return _parties_from_root(_export(document))


def monetary_total(document: Document) -> Mapping[str, object]:
    """Return the raw ``LegalMonetaryTotal`` subtree with exact lexical values.

    Every amount remains the document's exact lexical string (``"336.9"`` is
    not rounded, reformatted, or converted to a number). The mapping is empty
    when the element is absent.
    """
    return _monetary_total_from_root(_export(document))


def tax_subtotals(document: Document) -> tuple[Mapping[str, object], ...]:
    """Return every raw ``TaxSubtotal`` subtree in document order.

    Subtotals are collected from every ``TaxTotal`` in source order; each
    entry keeps its complete exported UBL structure, including nested tax
    category, tax scheme, exemption details, and exact lexical amounts. Single
    and repeated elements both produce a tuple. No flattened report fields are
    derived.
    """
    return _tax_subtotals_from_root(_export(document))


def invoice_lines(document: Document) -> tuple[Mapping[str, object], ...]:
    """Return every raw ``InvoiceLine`` subtree in document order.

    Each line keeps its complete exported UBL structure: item names and every
    repeated description, quantities and unit-code attributes, prices,
    allowances, and exact lexical amounts. No description/name fallback or
    first-value collapse is applied. A single line still returns a one-item
    tuple.
    """
    return _lines_from_root(_export(document))
