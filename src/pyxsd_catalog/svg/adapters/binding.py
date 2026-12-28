"""Translate checked pipeline bindings into static SVG for publication adapters."""

from __future__ import annotations

from pyxsd.pipeline import AdapterExecutionError, TransformInput, Validity
from pyxsd.relaxng import RelaxNGDocument
from pyxsd_catalog.svg.publication import static_drawing

__all__ = ["drawing_from_input"]


def _binding_view_error(message: str) -> AdapterExecutionError:
    return AdapterExecutionError(message, adapter_id="svg-publication", reason="view")


def drawing_from_input(input: TransformInput) -> bytes:
    """Verify the ``svg`` binding on ``input`` and serialize its checked tree.

    The binding must be valid and come from ``svg-rng``. Its native document,
    schema and XDM snapshot must match the validated view for the same input
    provenance, and the document's interpretations must still be current.

    :param input: Transform adapter input carrying the profile's ``svg`` binding.
    :returns: Checked UTF-8 bytes from :func:`~pyxsd_catalog.svg.publication.static_drawing`.
    :raises TypeError: ``input`` is not a ``TransformInput``.
    :raises AdapterExecutionError: The ``svg`` binding is missing, invalid,
        foreign, mismatched, unverified or stale for ``input.document``.
    :raises ValidationError: The bound document failed grammar or enforced checks.
    :raises ValueError: The bound drawing is outside the supported static subset.
    """
    if not isinstance(input, TransformInput):
        raise TypeError("input must be a TransformInput")
    binding = input.bindings.get("svg")
    if binding is None:
        raise _binding_view_error("TransformInput lacks the required svg binding")
    if binding.source_action != "svg-rng":
        raise _binding_view_error("svg binding did not originate from svg-rng")
    if binding.validity is not Validity.VALID:
        raise _binding_view_error("svg binding is not valid")
    document = binding.bound_document
    if not isinstance(document, RelaxNGDocument):
        raise _binding_view_error("svg binding lacks a RelaxNGDocument bound_document")
    if not document.interpretations_current:
        raise _binding_view_error("svg bound_document interpretations are stale")
    view = binding.validated_view
    if view is None:
        raise _binding_view_error("svg binding lacks its T14 validated_view")
    if view.action_id != "svg-rng":
        raise _binding_view_error("svg binding validated_view is not svg-rng")
    if view.checked_document is not document:
        raise _binding_view_error("svg binding bound_document differs from checked_document")
    if view.schema_pool is not document.schema:
        raise _binding_view_error("svg binding schema differs from validated_view schema")
    if view.source is not input.document.provenance:
        raise _binding_view_error("svg binding was validated from another input document")
    if document.to_xdm() is not view.xdm:
        raise _binding_view_error("svg bound_document does not match the validated XDM view")
    return static_drawing(document)
