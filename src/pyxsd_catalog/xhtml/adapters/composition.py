"""Adapt pipeline documents and verified resources for XHTML composition.

The package keeps one primary XHTML member, one verified stylesheet, and the
nested assets a transform names. Member paths, the optional logical base, and
the stylesheet member come from the transform settings; the bytes come from
verified catalog resources. Relative references in the document and in the
stylesheet resolve from the package bag, and reserved-origin misses are
denied downstream by whichever renderer edge consumes the package.
"""

from __future__ import annotations

import posixpath
from typing import TYPE_CHECKING, Literal

from pyxsd.formats.xhtml import XhtmlPackageError, compose_xhtml
from pyxsd.pipeline.errors import AdapterExecutionError, ResourceUriError
from pyxsd.pipeline.resources import PipelineResource
from pyxsd.pipeline.values import FormatRef, SourceRef
from pyxsd.xslt import XsltSerializationError

if TYPE_CHECKING:
    from pyxsd.catalog import ResolvedResource
    from pyxsd.pipeline.adapters import AdapterContext
    from pyxsd.pipeline.documents import PipelineDocument

__all__ = ["XHTML_PACKAGE_FORMAT", "build_package"]

XHTML_PACKAGE_FORMAT = FormatRef(
    "application/vnd.pyxsd.xhtml-package",
    catalog_id="catalog:pyxsd-catalog/format/xhtml-package@1",
    representation="resource-package",
)
"""The ``format/xhtml-package@1`` port written by the shared composition edge."""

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


def build_package(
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
    """Build a fresh package from the document and its verified resources.

    ``stylesheet`` is the verified resource named ``stylesheet`` by the
    transform; each entry of ``assets`` pairs a package member path and the
    resource name with its verified resource. Both are read once, and their
    origins retain the catalog source and digest of the bytes they carry.

    :raises AdapterExecutionError: ``shape`` when the stylesheet or a named
        asset has no verified resource or a member path is unsafe;
        ``conversion`` when a verified resource cannot be read or the XHTML
        tree cannot be serialized.
    """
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
