"""Compose the captured static SVG drawing into a minimal XHTML package.

The transform consumes the checked ``svg`` binding via
:func:`~pyxsd_catalog.svg.adapters.binding.drawing_from_input` and composes a fresh
``format/xhtml-package@1`` package with ``drawing.xhtml``, page-local
``print.css`` and the exact serialized ``drawing.svg`` bytes. No catalog
stylesheet, persistent resource registration, raster intermediate, or external
origin is used, and importing this module never imports WeasyPrint.
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from typing import TYPE_CHECKING, ClassVar, Literal

from pyxsd.formats.xhtml import XhtmlPackageError, compose_xhtml
from pyxsd.pipeline import (
    AdapterExecutionError,
    CapabilityUnavailable,
    FormatRef,
    PipelineDocument,
    PipelineResource,
    Remediation,
    SourceRef,
    TransformInput,
)
from pyxsd.providers import ProviderProbe
from pyxsd.xdm import XdmDocument
from pyxsd_catalog.svg.adapters.binding import drawing_from_input
from pyxsd_catalog.svg.publication import drawing_viewport

if TYPE_CHECKING:
    from collections.abc import Mapping

    from pyxsd.catalog import ResolvedResource, TransformRecord
    from pyxsd.pipeline.adapters import AdapterContext
    from pyxsd.pipeline.providers import ProviderExecutionContext
    from pyxsd.providers import ProviderContext
    from pyxsd.resource_policy import ResourcePolicy

__all__ = [
    "XHTML_PACKAGE_FORMAT",
    "SvgPackageTransform",
    "SvgXhtmlProvider",
    "provider",
]

XHTML_PACKAGE_FORMAT = FormatRef(
    "application/vnd.pyxsd.xhtml-package",
    catalog_id="catalog:pyxsd-catalog/format/xhtml-package@1",
    representation="resource-package",
)

_ADAPTER_ID = "pyxsd-catalog-svg-xhtml"
_CAPABILITY = "compose.svg.xhtml"
_PACKAGE_MEDIA_TYPE = "application/vnd.pyxsd.xhtml-package"
_DOCUMENT_URI = "drawing.xhtml"
_STYLESHEET_URI = "print.css"
_IMAGE_URI = "drawing.svg"

_XHTML_SOURCE_FORMAT = FormatRef(
    "application/xhtml+xml",
    catalog_id="catalog:pyxsd-catalog/format/xhtml@1",
    representation="xdm-document",
)
_PAGE_XHTML = (
    b'<html xmlns="http://www.w3.org/1999/xhtml"><head>'
    b'<link rel="stylesheet" type="text/css" href="print.css"/>'
    b'</head><body><img src="drawing.svg" alt="drawing"/></body></html>'
)


def _error(message: str, reason: Literal["shape", "conversion"]) -> AdapterExecutionError:
    return AdapterExecutionError(message, adapter_id=_ADAPTER_ID, reason=reason)


def _unavailable() -> CapabilityUnavailable:
    summary = "svg-xhtml composition runs in-process only."
    return CapabilityUnavailable(
        "capability-unavailable",
        summary,
        adapter_id=_ADAPTER_ID,
        capabilities=(_CAPABILITY,),
        remediation=Remediation(summary, adapter_id=_ADAPTER_ID, capabilities=(_CAPABILITY,)),
    )


def _css_length(value: float) -> str:
    if value.is_integer():
        return f"{int(value)}px"
    return f"{value:.6f}".rstrip("0").rstrip(".") + "px"


def _print_css(width: float, height: float) -> bytes:
    w, h = _css_length(width), _css_length(height)
    text = (
        f"@page {{ size: {w} {h}; margin: 0; }}\n"
        f"html, body {{ margin: 0; padding: 0; width: {w}; height: {h}; }}\n"
        f"img {{ display: block; width: {w}; height: {h}; }}\n"
    )
    return text.encode("utf-8")


@dataclass(frozen=True, kw_only=True, slots=True)
class SvgPackageTransform:
    """Compose a checked runtime SVG drawing into an ``xhtml-package@1`` snapshot.

    ``output_format`` is the target ``format/xhtml-package@1`` format reference.
    Each call reads the authoritative bound tree through ``drawing_from_input``
    and builds a fresh package whose ``drawing.svg`` member is byte-identical to
    ``static_drawing(bound_document)``.

    :param output_format: Target resource-package format reference.
    """

    output_format: FormatRef = XHTML_PACKAGE_FORMAT
    adapter_id: ClassVar[str] = _ADAPTER_ID
    config_digest: ClassVar[None] = None

    def transform(self, input: TransformInput, context: AdapterContext) -> PipelineDocument:
        """Compose ``drawing.xhtml``, ``print.css`` and ``drawing.svg`` from ``input``.

        :param input: Transform input carrying the checked ``svg`` binding.
        :param context: Pipeline adapter action context.
        :returns: A verified XHTML resource package with exactly three members.
        :raises AdapterExecutionError: On binding ownership, static subset or
            package composition failure.
        """
        try:
            svg_bytes = drawing_from_input(input)
        except ValueError as exc:
            raise _error(
                f"SVG drawing is outside the static rendering subset: {exc}", "shape"
            ) from exc
        width, height = drawing_viewport(svg_bytes)
        css_bytes = _print_css(width, height)
        source = input.document.provenance.source
        svg_origin = SourceRef(source.source_id, source.base_uri, sha256(svg_bytes).hexdigest())
        css_origin = SourceRef(_STYLESHEET_URI, sha256=sha256(css_bytes).hexdigest())
        stylesheet = PipelineResource.from_bytes(
            _STYLESHEET_URI,
            css_bytes,
            media_type="text/css",
            origin=css_origin,
        )
        asset = PipelineResource.from_bytes(
            _IMAGE_URI,
            svg_bytes,
            media_type="image/svg+xml",
            origin=svg_origin,
        )
        xhtml_document = PipelineDocument(
            (XdmDocument.parse(_PAGE_XHTML),),
            _XHTML_SOURCE_FORMAT,
            provenance=input.document.provenance,
        )
        try:
            return compose_xhtml(
                xhtml_document,
                document_uri=_DOCUMENT_URI,
                stylesheet=stylesheet,
                assets=(asset,),
                output_format=self.output_format,
                action_id=context.action_id,
            )
        except XhtmlPackageError as exc:
            raise _error(f"SVG XHTML package composition failed: {exc}", "shape") from exc


class SvgXhtmlProvider:
    """In-process provider composing runtime SVG drawings into XHTML packages."""

    def probe(self, context: ProviderContext) -> ProviderProbe:
        """Report the composition capability without importing any renderer."""
        return ProviderProbe(
            context.provider_id,
            True,
            frozenset({_CAPABILITY}),
            "pyxsd XHTML composition",
            None,
            {},
            None,
        )

    def supports_transport(
        self,
        transport: str,
        policy: ResourcePolicy | None = None,
        context: object = None,
    ) -> bool:
        """Composition runs only in-process; it never starts a transport."""
        return transport == "in-process"

    def transform(
        self,
        record: TransformRecord,
        *,
        resources: Mapping[str, ResolvedResource],
        context: ProviderExecutionContext,
    ) -> SvgPackageTransform:
        """Prepare runtime composition from the transform record and context.

        :raises CapabilityUnavailable: The requested transport is not in-process.
        :raises AdapterExecutionError: Record settings, catalog resources, or
            the target format violate the runtime composition contract.
        """
        if context.transport not in (None, "in-process"):
            raise _unavailable()
        if record.settings:
            raise _error("svg-xhtml composition accepts no record settings", "shape")
        if resources:
            raise _error("svg-xhtml composition uses no catalog resources", "shape")
        target = context.output_format or XHTML_PACKAGE_FORMAT
        if target.representation != "resource-package" or target.media_type != _PACKAGE_MEDIA_TYPE:
            raise _error(
                "svg-xhtml composition requires the format/xhtml-package@1 resource-package format",
                "shape",
            )
        return SvgPackageTransform(output_format=target)


provider = SvgXhtmlProvider
