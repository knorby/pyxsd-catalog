"""Provider and in-process transform translation for XRechnung ReportLab PDFs.

The adapter owns provider discovery and in-process transform preparation.
Binding reconstruction lives in :mod:`pyxsd_catalog.adapters.xrechnung_reportlab.binding`
and the prepared-runner transport in
:mod:`pyxsd_catalog.adapters.xrechnung_reportlab.runner`. UBL facts come from
the explicit summary projection in :mod:`pyxsd_catalog.ubl.projections`, and
ReportLab loading, formatting, and layout live in
:mod:`pyxsd_catalog.xrechnung.reportlab`. ReportLab is imported lazily, only
when the provider is probed or a transform is prepared; importing this module
never imports ReportLab. Rendering happens in memory and returns a binary PDF
document; nothing is written to a path.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from importlib.util import find_spec
from typing import TYPE_CHECKING, ClassVar

from pyxsd.pipeline.errors import (
    AdapterExecutionError,
    CapabilityUnavailable,
    Remediation,
)
from pyxsd.pipeline.values import FormatRef
from pyxsd.providers import ProviderProbe
from pyxsd.xdm import as_xdm
from pyxsd_catalog.adapters.xrechnung_reportlab.binding import _bound_document
from pyxsd_catalog.adapters.xrechnung_reportlab.runner import (
    _ADAPTER_ID,
    _CAPABILITY,
    _PDF_FORMAT,
    _UVX_COMMAND,
    ReportLabRunnerTransform,
    _probe_runner,
    _runner_python,
    _runner_remediation,
)
from pyxsd_catalog.xrechnung.reportlab import (
    _load_reportlab,
    _render_pdf_bytes,
    _Renderer,
    render_facts_pdf_bytes,
    render_pdf_bytes,
)

if TYPE_CHECKING:
    from pyxsd.catalog import ResolvedResource, TransformRecord
    from pyxsd.pipeline.adapters import AdapterContext, TransformAdapter, TransformInput
    from pyxsd.pipeline.documents import PipelineDocument
    from pyxsd.pipeline.providers import ProviderExecutionContext
    from pyxsd.providers import ProviderContext
    from pyxsd.resource_policy import ResourcePolicy

__all__ = [
    "ReportLabProvider",
    "ReportLabRunnerTransform",
    "ReportLabTransform",
    "provider",
    "render_facts_pdf_bytes",
    "render_pdf_bytes",
]


def _remediation() -> Remediation:
    return Remediation(
        "Install ReportLab with the pyxsd-catalog[reportlab] extra: " + _UVX_COMMAND,
        adapter_id=_ADAPTER_ID,
        capabilities=(_CAPABILITY,),
    )


@dataclass(frozen=True, kw_only=True, slots=True)
class ReportLabTransform:
    """Derive a binary PDF document from the bound ``ubl`` invoice."""

    renderer: _Renderer
    output_format: FormatRef = _PDF_FORMAT
    adapter_id: ClassVar[str] = _ADAPTER_ID
    config_digest: ClassVar[None] = None

    def transform(self, input: TransformInput, context: AdapterContext) -> PipelineDocument:
        """Return a fresh PDF document or raise an operational adapter error."""
        document = _bound_document(input, self.adapter_id)
        try:
            pdf = _render_pdf_bytes(document, self.renderer)
        except Exception as exc:
            raise AdapterExecutionError(
                f"ReportLab could not render PDF: {exc}",
                adapter_id=self.adapter_id,
                reason="conversion",
            ) from exc
        return input.document.replace_xdm(
            as_xdm(pdf), action_id=context.action_id, format=self.output_format
        )


class ReportLabProvider:
    """Probe an installed ReportLab and prepare an in-memory invoice PDF."""

    def probe(self, context: ProviderContext) -> ProviderProbe:
        """Report rendering capability and optional distribution diagnostics.

        The probe is configuration-aware: when the in-process renderer
        cannot load but a configured prepared runner is available, the
        provider still reports the capability available, because transport
        selection (not this probe) decides which mode a formula step uses.
        With no configured runner the probe stays unavailable with the
        in-process remediation. ReportLab is never imported in the executor
        process by the runner check; readiness comes from the bounded
        runner probe reply.
        """
        load_error: ImportError | OSError | None = None
        try:
            _load_reportlab()
        except (ImportError, OSError) as exc:
            load_error = exc
        if load_error is not None and not self.supports_transport("runner", None, context):
            return ProviderProbe(
                context.provider_id,
                False,
                frozenset(),
                None,
                None,
                {"error": f"{type(load_error).__name__}: {load_error}"},
                _remediation(),
            )
        try:
            observed_version = version("reportlab")
        except PackageNotFoundError:
            observed_name, observed_version = "ReportLab", None
        else:
            observed_name = "ReportLab"
        return ProviderProbe(
            context.provider_id,
            True,
            frozenset({_CAPABILITY}),
            observed_name,
            observed_version,
            {},
            None,
        )

    def supports_transport(
        self, transport: str, policy: ResourcePolicy | None = None, context: object = None
    ) -> bool:
        """Report in-process and prepared-runner availability without converting.

        ``context`` (a provider or execution context, when supplied)
        carries the configured prepared interpreter; without one the
        runner transport is unavailable rather than guessing the parent
        interpreter.
        """
        if transport == "in-process":
            try:
                return find_spec("reportlab") is not None
            except (ImportError, AttributeError, ValueError):
                return False
        if transport == "runner":
            python = _runner_python(context)
            return python is not None and _probe_runner(python)
        return False

    def transform(
        self,
        record: TransformRecord,
        *,
        resources: Mapping[str, ResolvedResource],
        context: ProviderExecutionContext,
    ) -> TransformAdapter:
        """Prepare in-memory or prepared-runner rendering of the ``ubl`` binding.

        :raises CapabilityUnavailable: ReportLab cannot be imported, the
            selected transport is unsupported, or no prepared interpreter
            is configured for the runner transport.
        :raises AdapterExecutionError: The target is not a binary PDF.
        """
        if context.transport == "runner":
            target = context.output_format or _PDF_FORMAT
            if target.media_type != "application/pdf" or target.representation != "binary":
                raise AdapterExecutionError(
                    "ReportLab requires a binary PDF output format",
                    adapter_id=_ADAPTER_ID,
                    reason="shape",
                )
            python = _runner_python(context)
            if python is None:
                remediation = _runner_remediation()
                raise CapabilityUnavailable(
                    "capability-unavailable",
                    remediation.summary,
                    adapter_id=str(record.provider),
                    capabilities=(_CAPABILITY,),
                    remediation=remediation,
                )
            return ReportLabRunnerTransform(
                python=python, budgets=context.budgets, output_format=target
            )
        if context.transport is not None and context.transport != "in-process":
            remediation = _remediation()
            raise CapabilityUnavailable(
                "capability-unavailable",
                f"transport {context.transport!r} is unavailable for ReportLab",
                adapter_id=str(record.provider),
                capabilities=(_CAPABILITY,),
                remediation=remediation,
            )
        try:
            renderer = _load_reportlab()
        except (ImportError, OSError) as exc:
            remediation = _remediation()
            raise CapabilityUnavailable(
                "capability-unavailable",
                remediation.summary,
                adapter_id=str(record.provider),
                capabilities=(_CAPABILITY,),
                remediation=remediation,
            ) from exc
        target = context.output_format or _PDF_FORMAT
        if target.media_type != "application/pdf" or target.representation != "binary":
            raise AdapterExecutionError(
                "ReportLab requires a binary PDF output format",
                adapter_id=_ADAPTER_ID,
                reason="shape",
            )
        return ReportLabTransform(renderer=renderer, output_format=target)


provider = ReportLabProvider
