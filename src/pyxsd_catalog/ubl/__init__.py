"""Canonical UBL vocabulary operations.

The bound ``pyxsd.Document`` remains authoritative. These operations preserve
structure, source order, repetition, and exact lexical values; the renderer's
summary projection lives separately in :mod:`pyxsd_catalog.ubl.projections`.
"""

from __future__ import annotations

from pyxsd_catalog.ubl.invoice import (
    invoice_lines,
    invoice_parties,
    monetary_total,
    tax_subtotals,
)

__all__ = ["invoice_lines", "invoice_parties", "monetary_total", "tax_subtotals"]
