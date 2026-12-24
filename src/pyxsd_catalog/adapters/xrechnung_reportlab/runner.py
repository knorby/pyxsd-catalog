"""Prepared-interpreter runner transport for XRechnung ReportLab PDFs.

The runner is invoked once with a version-1 request carrying the JSON-safe
invoice facts mapped from the bound ``ubl`` invoice document. No fallback
occurs after a failure, and ReportLab is never imported here.
"""

from __future__ import annotations

import os
import sys
from base64 import b64decode
from binascii import Error as BinasciiError
from collections.abc import Mapping
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar

from pyxsd.pipeline.errors import AdapterExecutionError, CapabilityUnavailable, Remediation
from pyxsd.pipeline.values import FormatRef
from pyxsd.providers.local import (
    LocalInvocation,
    LocalProcessError,
    ProcessLimits,
    ProcessSpawnError,
    run_local,
)
from pyxsd.xdm import as_xdm
from pyxsd_catalog.adapters.xrechnung_reportlab.binding import (
    _bound_document,
    _selected_bound_document,
)
from pyxsd_catalog.runners._protocol import (
    MAX_REPLY_BYTES,
    ProtocolError,
    _parse_json_object,
    write_reply,
)
from pyxsd_catalog.ubl.projections import invoice_facts as _invoice_facts
from pyxsd_catalog.ubl.projections import selected_invoice_facts as _selected_invoice_facts

if TYPE_CHECKING:
    from pyxsd.pipeline.adapters import AdapterContext, TransformInput
    from pyxsd.pipeline.documents import PipelineDocument

__all__ = ["ReportLabRunnerTransform"]

_CAPABILITY = "render.xrechnung.pdf"
_ADAPTER_ID = "pyxsd-catalog-xrechnung-reportlab"
_PDF_FORMAT = FormatRef("application/pdf", representation="binary")
_UVX_COMMAND = "uvx --with 'pyxsd[mcp]' --with 'pyxsd-catalog[reportlab]' pyxsd-mcp"
_RUNNER_MODULE = "pyxsd_catalog.runners.reportlab"
_PROBE_TIMEOUT_SECONDS = 5.0
_MAX_RUNNER_STDOUT_BYTES = MAX_REPLY_BYTES
_MAX_RUNNER_STDERR_BYTES = 1024 * 1024


def _runner_remediation() -> Remediation:
    return Remediation(
        "Configure a prepared Python interpreter with the ReportLab extra "
        "(paths['runner-python'] or environment['PYXSD_RUNNER_PYTHON']): " + _UVX_COMMAND,
        adapter_id=_ADAPTER_ID,
        capabilities=(_CAPABILITY,),
        configuration_keys=("provider_paths", "environment"),
    )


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

    With ``selected_methods=True`` (``@2``), facts come from the retained
    ``bound_document``'s selected methods without reparsing; only the plain
    JSON-safe ``facts`` mapping crosses the runner boundary in either mode.
    """

    python: str
    budgets: Mapping[str, object] = field(default_factory=dict)
    output_format: FormatRef = _PDF_FORMAT
    selected_methods: bool = False
    adapter_id: ClassVar[str] = _ADAPTER_ID
    config_digest: ClassVar[None] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "budgets", MappingProxyType(dict(self.budgets)))

    def transform(self, input: TransformInput, context: AdapterContext) -> PipelineDocument:
        """Send the bound invoice's facts to the runner; no fallback occurs."""
        if self.selected_methods:
            document = _selected_bound_document(input, self.adapter_id)
        else:
            document = _bound_document(input, self.adapter_id)
        budgets: dict[str, object] = {**self.budgets, **context.budgets}
        try:
            facts = (
                _selected_invoice_facts(document)
                if self.selected_methods
                else _invoice_facts(document)
            )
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
