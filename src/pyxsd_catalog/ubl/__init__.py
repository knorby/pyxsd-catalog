"""Canonical UBL vocabulary operations and schema operations.

The bound ``pyxsd.Document`` remains authoritative. These operations preserve
structure, source order, repetition, and exact lexical values; the renderer's
summary projection lives separately in :mod:`pyxsd_catalog.ubl.projections`.
The UBL 2.3 Invoice schema is acquired and compiled by the sibling
:mod:`pyxsd_catalog.ubl.schemas` operations.
"""

from __future__ import annotations

from pyxsd_catalog.ubl.extensions import ubl_extensions
from pyxsd_catalog.ubl.invoice import (
    invoice_lines,
    invoice_parties,
    monetary_total,
    tax_subtotals,
)
from pyxsd_catalog.ubl.schemas import compile_schema, fetch_schema

__all__ = [
    "compile_schema",
    "fetch_schema",
    "invoice_lines",
    "invoice_parties",
    "monetary_total",
    "tax_subtotals",
    "ubl_extensions",
]
