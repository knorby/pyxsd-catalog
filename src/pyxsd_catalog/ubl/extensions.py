"""UBL Invoice 2.3 ``Extensions`` registrations for canonical invoice operations."""

from __future__ import annotations

from pyxsd import Extensions
from pyxsd_catalog.ubl.invoice import InvoiceMixin

COLLECTION_NAME = "pyxsd.official:ubl"
COLLECTION_REVISION = "1"
COLLECTION_KEY = f"{COLLECTION_NAME}@{COLLECTION_REVISION}"
INVOICE_TYPE = "{urn:oasis:names:specification:ubl:schema:xsd:Invoice-2}InvoiceType"

__all__ = ["ubl_extensions"]


def ubl_extensions() -> Extensions:
    """Return a fresh :class:`~pyxsd.Extensions` builder for UBL Invoice 2.3.

    Every call returns a new builder carrying collection provenance
    ``pyxsd.official:ubl@1`` that registers :class:`~pyxsd_catalog.ubl.invoice.InvoiceMixin`
    on the ``InvoiceType`` complex type of the UBL Invoice 2.3 namespace. It
    declares no validation rules and imports no renderer. The caller owns
    binding, compilation and policy; this function performs no I/O or schema
    compilation.

    :returns: A new ``Extensions`` instance safe to customize for one selection.
    """
    extensions = Extensions(
        collection=COLLECTION_NAME,
        revision=COLLECTION_REVISION,
    )
    extensions.for_type(INVOICE_TYPE, mixin=InvoiceMixin)
    return extensions
