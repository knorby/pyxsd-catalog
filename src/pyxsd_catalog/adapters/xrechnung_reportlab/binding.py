"""Reconstruct the bound UBL ``Document`` used for ReportLab PDF renders.

A pipeline XSD binding exposes the typed root element, not the ``Document``
the example renderer consumes. The binding's validated view retains both the
tree that was validated/bound and the compiled schema that produced it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pyxsd import Document
from pyxsd.pipeline.errors import AdapterExecutionError

if TYPE_CHECKING:
    from pyxsd.pipeline.adapters import BindingView, TransformInput

__all__ = ["_bind_document", "_bound_document"]


def _bind_document(binding: BindingView | None, adapter_id: str) -> Document:
    """Reconstruct the bound ``Document`` a pipeline ``ubl`` binding carries.

    A pipeline XSD binding exposes the typed root element, not the
    ``Document`` the example renderer consumes. The binding's validated
    view retains both the tree that was validated/bound and the compiled
    schema that produced it, so *that* tree — never the transform input's
    possibly different document — is bound again through the public
    ``Schema.parse`` seam. A reconstruction whose report has errors
    (an invalid or mismatched validated tree) is rejected instead of
    rendering its partial facts. The returned document's
    ``to_dict(typed=False)`` export keeps exact lexical values.
    """
    from pyxsd import Schema

    view = binding.validated_view if binding is not None else None
    schema = view.schema_pool if view is not None else None
    if view is None or not isinstance(schema, Schema):
        raise AdapterExecutionError(
            "ReportLab rendering requires the 'ubl' binding to be a Document",
            adapter_id=adapter_id,
            reason="view",
        )
    try:
        from io import StringIO

        from pyxsd.xslt import SerializationParameters, encode_xdm

        parameters = SerializationParameters(method="xml", encoding="UTF-8")
        serialized = encode_xdm((view.xdm,), parameters)
        document = schema.parse(StringIO(serialized.decode("utf-8")))
    except Exception as exc:
        raise AdapterExecutionError(
            f"ReportLab could not bind the invoice document: {exc}",
            adapter_id=adapter_id,
            reason="conversion",
        ) from exc
    if document.report.has_errors:
        errors = "; ".join(
            issue.message for issue in document.report.issues if issue.severity.value == "error"
        )
        raise AdapterExecutionError(
            f"ReportLab bound an invalid invoice document: {errors or 'schema errors'}",
            adapter_id=adapter_id,
            reason="conversion",
        )
    return document


def _bound_document(input: TransformInput, adapter_id: str) -> Document:
    """Return the bound invoice document a ReportLab transform renders."""
    binding = input.bindings.get("ubl")
    value = binding.value if binding is not None else None
    return value if isinstance(value, Document) else _bind_document(binding, adapter_id)
