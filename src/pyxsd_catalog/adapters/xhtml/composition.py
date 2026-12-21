"""Renderer-independent composition helpers for XHTML resource packages.

Revision 1 keeps the legacy invoice package contract: its fixed invoice
member paths, base URI, serialization parameters, and serialized bytes are
unchanged. Revision 2 uses general composition with the document member,
optional logical base, stylesheet, and assets supplied by transform settings
and verified catalog resources. Both formats may carry the stylesheet and
nested assets; relative references resolve from the package bag and
reserved-origin misses are denied downstream.
"""

from __future__ import annotations

import posixpath
from hashlib import sha256
from typing import TYPE_CHECKING, Literal

from pyxsd.formats.xhtml import XhtmlPackageError, compose_xhtml
from pyxsd.pipeline.documents import PipelineDocument
from pyxsd.pipeline.errors import AdapterExecutionError, ResourceUriError
from pyxsd.pipeline.resources import PipelineResource, ResourceBag
from pyxsd.pipeline.values import DocumentProvenance, FormatRef, SourceRef
from pyxsd.xslt import SerializationParameters, XsltSerializationError, encode_xdm

if TYPE_CHECKING:
    from pyxsd.catalog import ResolvedResource
    from pyxsd.pipeline.adapters import AdapterContext

_LEGACY_PACKAGE_BASE_URI = "https://pyxsd.invalid/invoice.xhtml"
_LEGACY_XHTML_URI = "invoice.xhtml"
_LEGACY_CSS_URI = "styles/invoice.css"
_LEGACY_PACKAGE_FORMAT = FormatRef(
    "application/vnd.pyxsd.xhtml-package",
    catalog_id="catalog:pyxsd.official/format/xhtml-package@1",
    representation="resource-package",
)
_PACKAGE_FORMAT = FormatRef(
    "application/vnd.pyxsd.xhtml-package",
    catalog_id="catalog:pyxsd.official/format/xhtml-package@2",
    representation="resource-package",
)
_LEGACY_SERIALIZATION = SerializationParameters(
    method="xhtml",
    html_version="5.0",
    omit_xml_declaration=True,
    byte_order_mark=True,
)
_ASSET_MEDIA_TYPES = {
    ".css": "text/css",
    ".gif": "image/gif",
    ".jpeg": "image/jpeg",
    ".jpg": "image/jpeg",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
}


def _asset_media_type(member: str) -> str | None:
    return _ASSET_MEDIA_TYPES.get(posixpath.splitext(member)[1].lower())


def _resource_origin(resolved: ResolvedResource) -> SourceRef:
    return SourceRef(resolved.source, sha256=resolved.digest)


def build_legacy_package(
    document: PipelineDocument,
    context: AdapterContext,
    *,
    stylesheet: ResolvedResource | None,
    output_format: FormatRef,
    adapter_id: str,
) -> PipelineDocument:
    """Build a fresh legacy invoice package from the input document."""
    if stylesheet is None:
        raise AdapterExecutionError(
            "XHTML composition requires a verified stylesheet resource named 'stylesheet'",
            adapter_id=adapter_id,
            reason="shape",
        )
    try:
        stylesheet_bytes = stylesheet.read_bytes()
    except Exception as exc:
        raise AdapterExecutionError(
            f"XHTML composition could not read the stylesheet: {exc}",
            adapter_id=adapter_id,
            reason="conversion",
        ) from exc
    try:
        xhtml = encode_xdm(document.xdm, _LEGACY_SERIALIZATION)
        source = SourceRef(
            _LEGACY_PACKAGE_BASE_URI,
            _LEGACY_PACKAGE_BASE_URI,
            sha256(xhtml).hexdigest(),
        )
        primary = PipelineResource.from_bytes(
            _LEGACY_XHTML_URI,
            xhtml,
            media_type="application/xhtml+xml",
            origin=source,
        )
        snapshot = primary.to_xdm()
    except Exception as exc:
        raise AdapterExecutionError(
            f"XHTML composition could not serialize the XHTML document: {exc}",
            adapter_id=adapter_id,
            reason="conversion",
        ) from exc
    resources = ResourceBag(
        (
            primary,
            PipelineResource.from_bytes(
                _LEGACY_CSS_URI,
                stylesheet_bytes,
                media_type="text/css",
                origin=source,
            ),
        )
    )
    provenance = DocumentProvenance(
        source, parents=(document.provenance,), action_id=context.action_id
    )
    return PipelineDocument((snapshot,), output_format, provenance=provenance, resources=resources)


def build_general_package(
    document: PipelineDocument,
    context: AdapterContext,
    *,
    document_uri: str,
    base_uri: str | None,
    stylesheet: ResolvedResource | None,
    stylesheet_uri: str,
    assets: tuple[tuple[str, str, ResolvedResource | None], ...],
    output_format: FormatRef,
    adapter_id: str,
) -> PipelineDocument:
    """Build a fresh package with the supported XHTML composition."""
    if stylesheet is None:
        raise AdapterExecutionError(
            "XHTML composition requires a verified stylesheet resource named 'stylesheet'",
            adapter_id=adapter_id,
            reason="shape",
        )
    try:
        stylesheet_bytes = stylesheet.read_bytes()
    except Exception as exc:
        raise AdapterExecutionError(
            f"XHTML composition could not read the stylesheet: {exc}",
            adapter_id=adapter_id,
            reason="conversion",
        ) from exc
    try:
        stylesheet_resource = PipelineResource.from_bytes(
            stylesheet_uri,
            stylesheet_bytes,
            media_type="text/css",
            origin=_resource_origin(stylesheet),
        )
        package_assets = []
        for member, key, resolved in assets:
            if resolved is None:
                raise AdapterExecutionError(
                    f"XHTML composition requires a verified asset resource {key!r} "
                    f"for member {member!r}",
                    adapter_id=adapter_id,
                    reason="shape",
                )
            try:
                data = resolved.read_bytes()
            except Exception as exc:
                raise AdapterExecutionError(
                    f"XHTML composition could not read asset {member!r}: {exc}",
                    adapter_id=adapter_id,
                    reason="conversion",
                ) from exc
            package_assets.append(
                PipelineResource.from_bytes(
                    member,
                    data,
                    media_type=_asset_media_type(member),
                    origin=_resource_origin(resolved),
                )
            )
    except ResourceUriError as exc:
        raise AdapterExecutionError(
            f"XHTML composition has an invalid package member path: {exc}",
            adapter_id=adapter_id,
            reason="shape",
        ) from exc
    try:
        return compose_xhtml(
            document,
            document_uri=document_uri,
            stylesheet=stylesheet_resource,
            assets=tuple(package_assets),
            base_uri=base_uri,
            output_format=output_format,
            action_id=context.action_id,
        )
    except XhtmlPackageError as exc:
        reason: Literal["shape", "conversion"] = (
            "conversion" if isinstance(exc.__cause__, XsltSerializationError) else "shape"
        )
        raise AdapterExecutionError(
            f"XHTML composition failed: {exc}",
            adapter_id=adapter_id,
            reason=reason,
        ) from exc
