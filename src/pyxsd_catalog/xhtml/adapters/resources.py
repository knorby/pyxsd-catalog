"""Compose XHTML documents and their verified resources into resource packages.

Provider discovery and transform record translation live here; the
renderer-independent package composition lives in
:mod:`pyxsd_catalog.xhtml.adapters.composition`. The provider is vocabulary-neutral:
which document member, stylesheet, and assets a package holds is declared by
the transform record that uses it, never by this module.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar

from pyxsd.pipeline.errors import AdapterExecutionError, CapabilityUnavailable, Remediation
from pyxsd.providers import ProviderProbe
from pyxsd_catalog.xhtml.adapters.composition import XHTML_PACKAGE_FORMAT, build_package

if TYPE_CHECKING:
    from pyxsd.catalog import ResolvedResource, TransformRecord
    from pyxsd.pipeline.adapters import AdapterContext, TransformAdapter, TransformInput
    from pyxsd.pipeline.documents import PipelineDocument
    from pyxsd.pipeline.providers import ProviderExecutionContext
    from pyxsd.pipeline.values import FormatRef
    from pyxsd.providers import ProviderContext
    from pyxsd.resource_policy import ResourcePolicy

__all__ = ["XhtmlPackageTransform", "XhtmlResourcesProvider", "provider"]

_CAPABILITY = "compose.xhtml.resources"
_ADAPTER_ID = "pyxsd-catalog-xhtml-resources"
_PACKAGE_MEDIA_TYPE = XHTML_PACKAGE_FORMAT.media_type


def _error(message: str) -> AdapterExecutionError:
    return AdapterExecutionError(message, adapter_id=_ADAPTER_ID, reason="shape")


def _unavailable() -> CapabilityUnavailable:
    summary = "XHTML resource composition runs in-process only."
    return CapabilityUnavailable(
        "capability-unavailable",
        summary,
        adapter_id=_ADAPTER_ID,
        capabilities=(_CAPABILITY,),
        remediation=Remediation(summary, adapter_id=_ADAPTER_ID, capabilities=(_CAPABILITY,)),
    )


@dataclass(frozen=True, kw_only=True, slots=True)
class XhtmlPackageTransform:
    """Compose a package from one XHTML document and its verified resources."""

    document_uri: str
    base_uri: str | None
    stylesheet: ResolvedResource | None
    stylesheet_uri: str
    assets: tuple[tuple[str, str, ResolvedResource | None], ...]
    output_format: FormatRef = XHTML_PACKAGE_FORMAT
    adapter_id: ClassVar[str] = _ADAPTER_ID
    config_digest: ClassVar[None] = None

    def transform(self, input: TransformInput, context: AdapterContext) -> PipelineDocument:
        """Return a fresh package built from the input document."""
        return build_package(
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
        raise _error(f"XHTML composition requires a nonempty string {name!r} setting")
    return value


def _package_transform(
    record: TransformRecord,
    resources: Mapping[str, ResolvedResource],
    output_format: FormatRef,
) -> XhtmlPackageTransform:
    settings = record.settings
    document_uri = _required_setting(settings, "document_uri")
    stylesheet_uri = _required_setting(settings, "stylesheet_uri")
    base_uri = settings.get("base_uri")
    if base_uri is not None and not isinstance(base_uri, str):
        raise _error("XHTML composition 'base_uri' must be a string or omitted")
    raw_assets = settings.get("assets", {})
    if not isinstance(raw_assets, Mapping):
        raise _error(
            "XHTML composition 'assets' must be a mapping of member paths to resource names"
        )
    assets = []
    for member, key in raw_assets.items():
        if not member or not isinstance(key, str) or not key:
            raise _error(
                "XHTML composition 'assets' must map nonempty member paths to resource names"
            )
        assets.append((member, key, resources.get(key)))
    return XhtmlPackageTransform(
        document_uri=document_uri,
        base_uri=base_uri,
        stylesheet=resources.get("stylesheet"),
        stylesheet_uri=stylesheet_uri,
        assets=tuple(assets),
        output_format=output_format,
    )


class XhtmlResourcesProvider:
    """Compose XHTML documents with their stylesheet and assets into packages."""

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
        """Prepare one package composition from the transform record.

        :raises CapabilityUnavailable: The selected transport is not
            in-process.
        :raises AdapterExecutionError: The record settings or the target
            format violate the composition contract.
        """
        if context.transport not in (None, "in-process"):
            raise _unavailable()
        target = context.output_format or XHTML_PACKAGE_FORMAT
        if target.representation != "resource-package" or target.media_type != _PACKAGE_MEDIA_TYPE:
            raise _error(
                "XHTML composition requires an 'application/vnd.pyxsd.xhtml-package' "
                "resource-package output format"
            )
        return _package_transform(record, resources, target)


provider = XhtmlResourcesProvider
