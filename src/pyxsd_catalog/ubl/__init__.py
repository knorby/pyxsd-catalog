"""Canonical UBL vocabulary operations and extension registrations.

The bound ``pyxsd.Document`` remains authoritative. These operations preserve
structure, source order, repetition, and exact lexical values; the renderer's
summary projection lives separately in :mod:`pyxsd_catalog.ubl.projections`.
The UBL 2.3 Invoice schema is declared in the family manifest and consumed
through the catalog's public ``SchemaSource`` interface.
"""

from __future__ import annotations

from pyxsd_catalog.ubl.extensions import ubl_extensions
from pyxsd_catalog.ubl.invoice import (
    invoice_lines,
    invoice_parties,
    monetary_total,
    tax_subtotals,
)

__all__ = [
    "invoice_lines",
    "invoice_parties",
    "monetary_total",
    "tax_subtotals",
    "ubl_extensions",
]
