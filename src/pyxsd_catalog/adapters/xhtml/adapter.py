"""Prepare XHTML resource-package composition from catalog transforms.

Provider discovery and transform record translation live here; the
renderer-independent package composition helpers live in
:mod:`pyxsd_catalog.adapters.xhtml.composition`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar

from pyxsd.pipeline.documents import PipelineDocument
from pyxsd.pipeline.errors import AdapterExecutionError
from pyxsd.pipeline.values import FormatRef
from pyxsd.providers import ProviderProbe
from pyxsd_catalog.adapters.xhtml.composition import (
    _LEGACY_PACKAGE_FORMAT,
    _PACKAGE_FORMAT,
    build_general_package,
    build_legacy_package,
)

if TYPE_CHECKING:
    from pyxsd.catalog import ResolvedResource, TransformRecord
    from pyxsd.pipeline.adapters import AdapterContext, TransformAdapter, TransformInput
    from pyxsd.pipeline.providers import ProviderExecutionContext
    from pyxsd.providers import ProviderContext
    from pyxsd.resource_policy import ResourcePolicy

__all__ = [
    "XhtmlPackageTransform",
    "XhtmlResourcesProvider",
    "XhtmlResourcesTransform",
    "provider",
]

_CAPABILITY = "compose.xhtml.resources"
_ADAPTER_ID = "pyxsd-catalog-xhtml-resources"


@dataclass(frozen=True, kw_only=True, slots=True)
class XhtmlResourcesTransform:
    """Package the legacy invoice XHTML and stylesheet resources.

    Revision 1 keeps its invoice member paths, base URI, and serialization
    parameters exactly. The serialized bytes retain their automatic
    content-type metadata, and the document tree is parsed from those same
    bytes so the fixed package snapshot stays inspectable.
    """

    stylesheet: ResolvedResource | None
    output_format: FormatRef = _LEGACY_PACKAGE_FORMAT
    adapter_id: ClassVar[str] = _ADAPTER_ID
    config_digest: ClassVar[None] = None

    def transform(self, input: TransformInput, context: AdapterContext) -> PipelineDocument:
        """Return a fresh legacy invoice package derived from the input document."""
        return build_legacy_package(
            input.document,
            context,
            stylesheet=self.stylesheet,
            output_format=self.output_format,
            adapter_id=self.adapter_id,
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class XhtmlPackageTransform:
    """Compose a general XHTML package from settings and verified resources."""

    document_uri: str
    base_uri: str | None
    stylesheet: ResolvedResource | None
    stylesheet_uri: str
    assets: tuple[tuple[str, str, ResolvedResource | None], ...]
    output_format: FormatRef = _PACKAGE_FORMAT
    adapter_id: ClassVar[str] = _ADAPTER_ID
    config_digest: ClassVar[None] = None

    def transform(self, input: TransformInput, context: AdapterContext) -> PipelineDocument:
        """Return a fresh package built with the supported XHTML composition."""
        return build_general_package(
            input.document,
            context,
            document_uri=self.document_uri,
            base_uri=self.base_uri,
            stylesheet=self.stylesheet,
            stylesheet_uri=self.stylesheet_uri,
            assets=self.assets,
            output_format=self.output_format,
            adapter_id=self.adapter_id,
        )


def _required_setting(settings: Mapping[str, object], name: str) -> str:
    value = settings.get(name)
    if not isinstance(value, str) or not value:
        raise AdapterExecutionError(
            f"XHTML composition requires a nonempty string {name!r} setting",
            adapter_id=_ADAPTER_ID,
            reason="shape",
        )
    return value


def _package_transform(
    record: TransformRecord,
    resources: Mapping[str, ResolvedResource],
    context: ProviderExecutionContext,
) -> XhtmlPackageTransform:
    settings = record.settings
    document_uri = _required_setting(settings, "document_uri")
    stylesheet_uri = _required_setting(settings, "stylesheet_uri")
    _required_setting(settings, "stylesheet")
    base_uri = settings.get("base_uri")
    if base_uri is not None and not isinstance(base_uri, str):
        raise AdapterExecutionError(
            "XHTML composition 'base_uri' must be a string or omitted",
            adapter_id=_ADAPTER_ID,
            reason="shape",
        )
    raw_assets = settings.get("assets", {})
    if not isinstance(raw_assets, Mapping):
        raise AdapterExecutionError(
            "XHTML composition 'assets' must be a mapping of member paths to resource names",
            adapter_id=_ADAPTER_ID,
            reason="shape",
        )
    assets = []
    for member, key in raw_assets.items():
        if not isinstance(member, str) or not member or not isinstance(key, str) or not key:
            raise AdapterExecutionError(
                "XHTML composition 'assets' must map nonempty member paths to resource names",
                adapter_id=_ADAPTER_ID,
                reason="shape",
            )
        assets.append((member, key, resources.get(key)))
    return XhtmlPackageTransform(
        document_uri=document_uri,
        base_uri=base_uri,
        stylesheet=resources.get("stylesheet"),
        stylesheet_uri=stylesheet_uri,
        assets=tuple(assets),
        output_format=context.output_format or _PACKAGE_FORMAT,
    )


class XhtmlResourcesProvider:
    """Compose XHTML documents with their stylesheet into resource packages."""

    def probe(self, context: ProviderContext) -> ProviderProbe:
        """Report the composition capability; no optional dependency is needed."""
        return ProviderProbe(
            context.provider_id,
            True,
            frozenset({_CAPABILITY}),
            "pyxsd XHTML resources",
            None,
            {},
            None,
        )

    def supports_transport(self, transport: str, policy: ResourcePolicy | None = None) -> bool:
        """Composition runs in-process; it never starts another transport."""
        return transport == "in-process"

    def transform(
        self,
        record: TransformRecord,
        *,
        resources: Mapping[str, ResolvedResource],
        context: ProviderExecutionContext,
    ) -> TransformAdapter:
        """Prepare legacy or general composition from the transform revision."""
        if record.revision == "2":
            return _package_transform(record, resources, context)
        return XhtmlResourcesTransform(
            stylesheet=resources.get("stylesheet"),
            output_format=context.output_format or _LEGACY_PACKAGE_FORMAT,
        )


provider = XhtmlResourcesProvider
