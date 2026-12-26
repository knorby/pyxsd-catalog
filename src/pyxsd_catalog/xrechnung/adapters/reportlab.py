"""ReportLab provider and transports for XRechnung invoice PDFs.

The adapter owns provider discovery, transport selection, and invocation for
the ``render.xrechnung.pdf`` capability. It renders the authoritative bound
``ubl`` invoice document. The in-process transport lays out the JSON-safe
invoice facts with :mod:`pyxsd_catalog.xrechnung.presentation`; the
prepared-runner transport sends the same facts to
``python -m pyxsd_catalog.xrechnung.runners.reportlab`` in a configured
interpreter. UBL facts come from the explicit summary projection in
:mod:`pyxsd_catalog.ubl.projections`.

ReportLab is imported lazily, only when the provider is probed or an
in-process transform is prepared; importing this module never imports
ReportLab. Rendering happens in memory and returns a binary PDF document;
nothing is written to a path, no transport falls back to another, and no
prerequisite is installed or probed beyond this provider.
"""

from __future__ import annotations

import os
import sys
from base64 import b64decode
from binascii import Error as BinasciiError
from collections.abc import Mapping
from dataclasses import dataclass, field
from importlib.metadata import PackageNotFoundError, version
from importlib.util import find_spec
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar

from pyxsd import Document
from pyxsd.pipeline import Validity
from pyxsd.pipeline.errors import (
    AdapterExecutionError,
    CapabilityUnavailable,
    Remediation,
)
from pyxsd.pipeline.values import FormatRef
from pyxsd.providers import ProviderProbe
from pyxsd.providers.local import (
    LocalInvocation,
    LocalProcessError,
    ProcessLimits,
    ProcessSpawnError,
    run_local,
)
from pyxsd.xdm import as_xdm
from pyxsd_catalog.runners._protocol import (
    MAX_REPLY_BYTES,
    ProtocolError,
    _parse_json_object,
    write_reply,
)
from pyxsd_catalog.ubl.invoice import InvoiceMixin
from pyxsd_catalog.ubl.projections import invoice_facts, selected_invoice_facts
from pyxsd_catalog.xrechnung.presentation import (
    _load_reportlab,
    _render_facts_pdf_bytes,
    _Renderer,
)

if TYPE_CHECKING:
    from pyxsd.catalog import ResolvedResource, TransformRecord
    from pyxsd.pipeline.adapters import AdapterContext, TransformAdapter, TransformInput
    from pyxsd.pipeline.documents import PipelineDocument
    from pyxsd.pipeline.providers import ProviderExecutionContext
    from pyxsd.providers import ProviderContext
    from pyxsd.resource_policy import ResourcePolicy

__all__ = ["ReportLabProvider", "ReportLabRunnerTransform", "ReportLabTransform", "provider"]

_CAPABILITY = "render.xrechnung.pdf"
_ADAPTER_ID = "pyxsd-catalog-xrechnung-reportlab"
_PDF_FORMAT = FormatRef("application/pdf", representation="binary")
_UVX_COMMAND = "uvx --with 'pyxsd[mcp]' --with 'pyxsd-catalog[reportlab]' pyxsd-mcp"
_RUNNER_MODULE = "pyxsd_catalog.xrechnung.runners.reportlab"
_PROBE_TIMEOUT_SECONDS = 5.0
_MAX_RUNNER_STDOUT_BYTES = MAX_REPLY_BYTES
_MAX_RUNNER_STDERR_BYTES = 1024 * 1024


def _remediation() -> Remediation:
    return Remediation(
        "Install ReportLab with the pyxsd-catalog[reportlab] extra: " + _UVX_COMMAND,
        adapter_id=_ADAPTER_ID,
        capabilities=(_CAPABILITY,),
    )


def _runner_remediation() -> Remediation:
    return Remediation(
        "Configure a prepared Python interpreter with the ReportLab extra "
        "(paths['runner-python'] or environment['PYXSD_RUNNER_PYTHON']): " + _UVX_COMMAND,
        adapter_id=_ADAPTER_ID,
        capabilities=(_CAPABILITY,),
        configuration_keys=("provider_paths", "environment"),
    )


# ---------------------------------------------------------------------------
# The authoritative bound invoice document
# ---------------------------------------------------------------------------


def _binds_invoice_methods(document: Document) -> bool:
    """Return whether *document*'s schema binds the UBL invoice methods.

    A grammar-only document has no such registration; a document parsed
    against a schema that selected the ``ubl`` collection (or a private
    override of it) carries the methods on its root.
    """
    snapshot = getattr(document.schema, "extension_snapshot", None)
    return snapshot is not None and any(
        issubclass(reg.mixin, InvoiceMixin) for reg in snapshot.registrations
    )


def _bound_document(input: TransformInput, adapter_id: str) -> tuple[Document, bool]:
    """Return the invoice document a ReportLab transform renders.

    The ``ubl`` binding's checked ``bound_document`` is the authoritative
    document; a caller may also supply the document directly as the binding
    value. Checked evidence must belong to the binding's own validated view.
    An invalid document is rejected instead of rendering its partial facts.
    The second item reports whether the document's schema binds the UBL
    invoice methods, in which case the selected methods win over the
    standalone canonical projection.

    :raises AdapterExecutionError: The binding, its evidence, or the document
        is missing, foreign, or invalid.
    """
    binding = input.bindings.get("ubl")
    if binding is None:
        raise AdapterExecutionError(
            "ReportLab rendering requires the 'ubl' binding",
            adapter_id=adapter_id,
            reason="view",
        )
    document = binding.bound_document
    if document is not None:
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
    else:
        document = binding.value
    if not isinstance(document, Document):
        raise AdapterExecutionError(
            "ReportLab rendering requires the 'ubl' binding to be a Document",
            adapter_id=adapter_id,
            reason="view",
        )
    if binding.validity is Validity.INVALID or not document.is_valid:
        raise AdapterExecutionError(
            "ReportLab cannot render an invalid invoice document",
            adapter_id=adapter_id,
            reason="conversion",
        )
    return document, _binds_invoice_methods(document)


def _invoice_facts(input: TransformInput, adapter_id: str) -> dict[str, object]:
    """Project the bound invoice through its selected methods when bound."""
    document, selected = _bound_document(input, adapter_id)
    return selected_invoice_facts(document) if selected else invoice_facts(document)


# ---------------------------------------------------------------------------
# In-process transport
# ---------------------------------------------------------------------------


@dataclass(frozen=True, kw_only=True, slots=True)
class ReportLabTransform:
    """Derive a binary PDF document from the bound ``ubl`` invoice."""

    renderer: _Renderer
    output_format: FormatRef = _PDF_FORMAT
    adapter_id: ClassVar[str] = _ADAPTER_ID
    config_digest: ClassVar[None] = None

    def transform(self, input: TransformInput, context: AdapterContext) -> PipelineDocument:
        """Return a fresh PDF document or raise an operational adapter error."""
        try:
            pdf = _render_facts_pdf_bytes(_invoice_facts(input, self.adapter_id), self.renderer)
        except AdapterExecutionError:
            raise
        except Exception as exc:
            raise AdapterExecutionError(
                f"ReportLab could not render PDF: {exc}",
                adapter_id=self.adapter_id,
                reason="conversion",
            ) from exc
        return input.document.replace_xdm(
            as_xdm(pdf), action_id=context.action_id, format=self.output_format
        )


# ---------------------------------------------------------------------------
# Prepared-runner transport
# ---------------------------------------------------------------------------


def _runner_package_root() -> Path:
    """Return the directory holding the ``pyxsd_catalog`` package."""
    return Path(__file__).resolve().parents[3]


def _context_tables(context: object) -> tuple[Mapping[str, object], Mapping[str, object]]:
    """Return the ``paths`` and ``environment`` tables a context carries."""
    if context is None:
        return {}, {}
    if isinstance(context, Mapping):
        paths, environment = context.get("paths"), context.get("environment")
    else:
        paths = getattr(context, "paths", None)
        environment = getattr(context, "environment", None)
    return (
        paths if isinstance(paths, Mapping) else {},
        environment if isinstance(environment, Mapping) else {},
    )


def _runner_python(context: object) -> str | None:
    """Resolve the prepared interpreter configured on *context*, if any."""
    paths, environment = _context_tables(context)
    candidate = paths.get("runner-python")
    if candidate is None and "PYXSD_RUNNER_PYTHON" in environment:
        candidate = environment["PYXSD_RUNNER_PYTHON"]
    if candidate is None:
        candidate = os.environ.get("PYXSD_RUNNER_PYTHON")
    if not isinstance(candidate, str) or not Path(candidate).is_absolute():
        return None
    return candidate


def _runner_environment() -> dict[str, str]:
    environment = {
        "PYTHONPATH": str(_runner_package_root()),
        "PYTHONUTF8": "1",
        "PATH": os.defpath,
    }
    if sys.platform == "darwin":
        # Keep the curated environment identical across renderers; see the
        # WeasyPrint adapter for why the dyld fallback prefixes are named.
        environment["DYLD_FALLBACK_LIBRARY_PATH"] = os.pathsep.join(
            ("/opt/homebrew/lib", "/usr/local/lib")
        )
    return environment


def _invoke_runner(python: str, argv: tuple[str, ...], payload: bytes, timeout: float):
    """Run one prepared-runner invocation under bounded local-process limits."""
    with TemporaryDirectory() as workspace:
        spec = LocalInvocation(
            executable=python,
            argv=argv,
            workspace=Path(workspace),
            environment=_runner_environment(),
            enforcement="prepared-python",
            input_mode="stdin",
        )
        return run_local(
            spec,
            input=payload,
            limits=ProcessLimits(
                timeout_seconds=timeout,
                max_stdout_bytes=_MAX_RUNNER_STDOUT_BYTES,
                max_stderr_bytes=_MAX_RUNNER_STDERR_BYTES,
            ),
        )


def _probe_runner(python: str) -> bool:
    """Report whether *python*'s runner answers the protocol-v1 probe."""
    try:
        result = _invoke_runner(
            python, ("-m", _RUNNER_MODULE, "--probe"), b"", _PROBE_TIMEOUT_SECONDS
        )
    except Exception:
        return False
    if result.returncode != 0:
        return False
    try:
        payload = _parse_json_object(result.stdout)
    except ProtocolError:
        return False
    protocol = payload.get("protocol")
    return (
        type(protocol) is int
        and protocol == 1
        and payload.get("capability") == _CAPABILITY
        and payload.get("ready") is True
    )


def _parse_runner_reply(stdout: bytes) -> bytes:
    """Return the PDF bytes of one successful runner reply."""
    try:
        payload = _parse_json_object(stdout)
    except ProtocolError as exc:
        raise AdapterExecutionError(
            "prepared runner returned a malformed reply",
            adapter_id=_ADAPTER_ID,
            reason="conversion",
        ) from exc
    protocol = payload.get("protocol")
    if type(protocol) is not int or protocol != 1:
        raise AdapterExecutionError(
            "prepared runner reply protocol mismatch",
            adapter_id=_ADAPTER_ID,
            reason="conversion",
        )
    if payload.get("ok") is not True:
        error = payload.get("error")
        code = error.get("code") if isinstance(error, Mapping) else None
        message = error.get("message") if isinstance(error, Mapping) else None
        code_text = code if isinstance(code, str) and code else "conversion-failed"
        message_text = message if isinstance(message, str) and message else code_text
        if code_text == "renderer-unavailable":
            raise CapabilityUnavailable(
                code_text,
                f"prepared runner unavailable: {message_text}",
                adapter_id=_ADAPTER_ID,
                capabilities=(_CAPABILITY,),
                remediation=_runner_remediation(),
            )
        raise AdapterExecutionError(
            f"prepared runner failed ({code_text}): {message_text}",
            adapter_id=_ADAPTER_ID,
            reason="conversion",
        )
    output = payload.get("output")
    encoded = output.get("pdf") if isinstance(output, Mapping) else None
    if not isinstance(encoded, str) or not encoded:
        raise AdapterExecutionError(
            "prepared runner reply carries no pdf output",
            adapter_id=_ADAPTER_ID,
            reason="conversion",
        )
    try:
        return b64decode(encoded, validate=True)
    except (BinasciiError, ValueError) as exc:
        raise AdapterExecutionError(
            "prepared runner reply pdf is not valid base64",
            adapter_id=_ADAPTER_ID,
            reason="conversion",
        ) from exc


def _convert_with_runner(
    python: str, request: Mapping[str, object], budgets: Mapping[str, object]
) -> bytes:
    """Encode *request*, run the prepared runner once, and return its PDF."""
    buffer = BytesIO()
    try:
        write_reply(buffer, request)
    except (ProtocolError, TypeError, ValueError) as exc:
        raise AdapterExecutionError(
            f"prepared runner request could not be encoded: {exc}",
            adapter_id=_ADAPTER_ID,
            reason="conversion",
        ) from exc
    try:
        result = _invoke_runner(
            python,
            ("-m", _RUNNER_MODULE),
            buffer.getvalue(),
            budgets.get("runner_timeout_seconds", 60.0),  # type: ignore[arg-type]
        )
    except ProcessSpawnError as exc:
        remediation = _runner_remediation()
        raise CapabilityUnavailable(
            "capability-unavailable",
            f"prepared runner could not be started: {exc}",
            adapter_id=_ADAPTER_ID,
            capabilities=(_CAPABILITY,),
            remediation=remediation,
        ) from exc
    except LocalProcessError as exc:
        raise AdapterExecutionError(
            f"prepared runner did not complete: {exc}",
            adapter_id=_ADAPTER_ID,
            reason="conversion",
        ) from exc
    except (TypeError, ValueError) as exc:
        raise AdapterExecutionError(
            f"invalid prepared runner timeout budget: {exc}",
            adapter_id=_ADAPTER_ID,
            reason="conversion",
        ) from exc
    if result.returncode != 0:
        diagnostic = result.stderr.decode("utf-8", "replace").strip()[-2000:]
        raise AdapterExecutionError(
            f"prepared runner exited with status {result.returncode}: {diagnostic}",
            adapter_id=_ADAPTER_ID,
            reason="conversion",
        )
    return _parse_runner_reply(result.stdout)


@dataclass(frozen=True, kw_only=True, slots=True)
class ReportLabRunnerTransform:
    """Derive a binary PDF by delegating facts to a prepared runner.

    Only the plain JSON-safe ``facts`` mapping crosses the runner boundary.
    """

    python: str
    budgets: Mapping[str, object] = field(default_factory=dict)
    output_format: FormatRef = _PDF_FORMAT
    adapter_id: ClassVar[str] = _ADAPTER_ID
    config_digest: ClassVar[None] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "budgets", MappingProxyType(dict(self.budgets)))

    def transform(self, input: TransformInput, context: AdapterContext) -> PipelineDocument:
        """Send the bound invoice's facts to the runner; no fallback occurs."""
        budgets: dict[str, object] = {**self.budgets, **context.budgets}
        try:
            facts = _invoice_facts(input, self.adapter_id)
            pdf = _convert_with_runner(
                self.python,
                {"protocol": 1, "capability": _CAPABILITY, "input": {"facts": facts}},
                budgets,
            )
        except (AdapterExecutionError, CapabilityUnavailable):
            raise
        except Exception as exc:
            raise AdapterExecutionError(
                f"ReportLab runner could not render PDF: {exc}",
                adapter_id=self.adapter_id,
                reason="conversion",
            ) from exc
        return input.document.replace_xdm(
            as_xdm(pdf), action_id=context.action_id, format=self.output_format
        )


# ---------------------------------------------------------------------------
# Provider
# ---------------------------------------------------------------------------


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
                python=python,
                budgets=context.budgets,
                output_format=target,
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
