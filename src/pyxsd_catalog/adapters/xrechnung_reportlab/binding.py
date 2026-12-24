"""Reconstruct the bound UBL ``Document`` used for ReportLab PDF renders.

A pipeline XSD binding exposes the typed root element, not the ``Document``
the example renderer consumes. The binding's validated view retains both the
tree that was validated/bound and the compiled schema that produced it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pyxsd import Document
from pyxsd.pipeline import Validity
from pyxsd.pipeline.errors import AdapterExecutionError
from pyxsd_catalog.ubl.invoice import InvoiceMixin

if TYPE_CHECKING:
    from pyxsd.pipeline.adapters import BindingView, TransformInput

__all__ = ["_bind_document", "_bound_document", "_selected_bound_document"]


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


def _selected_bound_document(input: TransformInput, adapter_id: str) -> Document:
    """Return the checked ``bound_document`` carrying the selected UBL methods.

    The ``@2`` transform never serializes or reparses the validated tree. It
    requires the T14 ``bound_document`` retained on the ``ubl`` ``BindingView``
    to be a valid ``Document`` from the same schema pool and
    ``checked_document`` of its validated view, and to carry ``InvoiceMixin``
    (or a subclass) in the owning schema's extension snapshot. Missing,
    unextended, foreign or invalid evidence raises
    :class:`~pyxsd.pipeline.errors.AdapterExecutionError` before rendering.

    :param input: Transform input carrying the ``ubl`` binding view.
    :param adapter_id: Adapter identifier for diagnostic errors.
    :raises AdapterExecutionError: Evidence is missing, foreign or invalid.
    """
    binding = input.bindings.get("ubl")
    if binding is None:
        raise AdapterExecutionError(
            "ReportLab selected rendering requires the 'ubl' binding",
            adapter_id=adapter_id,
            reason="view",
        )
    document = binding.bound_document
    if not isinstance(document, Document):
        raise AdapterExecutionError(
            "ReportLab selected rendering requires the checked bound_document evidence",
            adapter_id=adapter_id,
            reason="view",
        )
    view = binding.validated_view
    if (
        view is None
        or view.checked_document is not document
        or document.schema is not view.schema_pool
    ):
        raise AdapterExecutionError(
            "ReportLab bound_document evidence is foreign to the ubl binding view",
            adapter_id=adapter_id,
            reason="view",
        )
    if binding.value is not document.root:
        raise AdapterExecutionError(
            "ReportLab binding root differs from the bound_document root",
            adapter_id=adapter_id,
            reason="view",
        )
    if binding.validity is Validity.INVALID or not document.is_valid:
        raise AdapterExecutionError(
            "ReportLab selected rendering cannot use an invalid invoice document",
            adapter_id=adapter_id,
            reason="conversion",
        )
    snapshot = getattr(document.schema, "extension_snapshot", None)
    if snapshot is None or not any(
        issubclass(reg.mixin, InvoiceMixin) for reg in snapshot.registrations
    ):
        raise AdapterExecutionError(
            "ReportLab bound_document evidence lacks the selected UBL invoice methods",
            adapter_id=adapter_id,
            reason="view",
        )
    return document
