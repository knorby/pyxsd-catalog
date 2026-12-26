"""Prepared-interpreter runner transport for WeasyPrint PDF rendering.

The runner is invoked once with a version-1 request carrying one inspected
XHTML package: its primary member, logical base, verified primary bytes with
their digest, and every bag member. No transport-side path or vocabulary
member name is sent, and no fallback occurs after a failure.
"""

from __future__ import annotations

import os
import sys
from base64 import b64decode, b64encode
from binascii import Error as BinasciiError
from collections.abc import Mapping
from dataclasses import dataclass, field
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar

from pyxsd.formats.xhtml import XhtmlPackageInspection
from pyxsd.pipeline.errors import (
    AdapterExecutionError,
    CapabilityUnavailable,
    Remediation,
)
from pyxsd.pipeline.values import FormatRef
from pyxsd.providers.local import (
    LocalInvocation,
    LocalProcessError,
    ProcessLimits,
    ProcessSpawnError,
    run_local,
)
from pyxsd_catalog.runners._protocol import (
    MAX_REPLY_BYTES,
    ProtocolError,
    _parse_json_object,
    write_reply,
)
from pyxsd_catalog.xhtml.adapters._pdf import PDF_MAGIC
from pyxsd_catalog.xhtml.adapters.fetch import _check_budget, _inspect_package

if TYPE_CHECKING:
    from pyxsd.pipeline.adapters import AdapterContext, TransformInput
    from pyxsd.pipeline.documents import PipelineDocument

__all__ = [
    "WeasyPrintRunnerTransform",
]

_CAPABILITY = "render.xhtml.pdf"
_ADAPTER_ID = "pyxsd-catalog-weasyprint"
_DOCS = "https://doc.courtbouillon.org/weasyprint/stable/first_steps.html"
_PDF_FORMAT = FormatRef("application/pdf", representation="binary")
_RUNNER_MODULE = "pyxsd_catalog.xhtml.runners.weasyprint"
_PROBE_TIMEOUT_SECONDS = 5.0
_MAX_RUNNER_STDOUT_BYTES = MAX_REPLY_BYTES
_MAX_RUNNER_STDERR_BYTES = 1024 * 1024


def _runner_remediation() -> Remediation:
    return Remediation(
        "Configure a prepared Python interpreter with the WeasyPrint extra "
        "(paths['runner-python'] or environment['PYXSD_RUNNER_PYTHON']).",
        adapter_id=_ADAPTER_ID,
        capabilities=(_CAPABILITY,),
        configuration_keys=("provider_paths", "environment"),
        documentation_links=(_DOCS,),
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
        # WeasyPrint's native libraries are typically found through the
        # dyld fallback path on macOS; the parent environment (which may
        # carry it) is deliberately not inherited, so name the standard
        # prefixes directly. Nonexistent entries are harmless to dyld.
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
        pdf = b64decode(encoded, validate=True)
    except (BinasciiError, ValueError) as exc:
        raise AdapterExecutionError(
            "prepared runner reply pdf is not valid base64",
            adapter_id=_ADAPTER_ID,
            reason="conversion",
        ) from exc
    if not pdf.startswith(PDF_MAGIC):
        raise AdapterExecutionError(
            "prepared runner reply does not start with %PDF magic",
            adapter_id=_ADAPTER_ID,
            reason="conversion",
        )
    return pdf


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


def _runner_request(package: XhtmlPackageInspection) -> dict[str, object]:
    """Build the version-1 request that carries one inspected package.

    The request names the primary member and the logical base, carries the
    verified primary bytes with their digest, and lists every bag member.
    The runner reconstructs the same logical package from these values; no
    transport-side path or vocabulary member name is sent.
    """
    resources = [
        {
            "uri": member.uri,
            "media_type": member.media_type,
            "data": b64encode(member.read_bytes()).decode("ascii"),
        }
        for member in package.resources.resources
    ]
    return {
        "protocol": 1,
        "capability": _CAPABILITY,
        "input": {
            "document_uri": package.member_path,
            "base_uri": package.base_uri,
            "xhtml": b64encode(package.primary_bytes).decode("ascii"),
            "sha256": sha256(package.primary_bytes).hexdigest(),
            "resources": resources,
        },
    }


@dataclass(frozen=True, kw_only=True, slots=True)
class WeasyPrintRunnerTransform:
    """Derive a binary PDF by delegating a package to a prepared runner."""

    python: str
    budgets: Mapping[str, object] = field(default_factory=dict)
    output_format: FormatRef = _PDF_FORMAT
    adapter_id: ClassVar[str] = _ADAPTER_ID
    config_digest: ClassVar[None] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "budgets", MappingProxyType(dict(self.budgets)))

    def transform(self, input: TransformInput, context: AdapterContext) -> PipelineDocument:
        """Send the inspected package to the runner once; no fallback occurs."""
        from pyxsd.xdm import as_xdm

        budgets: dict[str, object] = {**self.budgets, **context.budgets}
        package = _inspect_package(input.document, self.adapter_id)
        _check_budget(budgets, "max_input_bytes", len(package.primary_bytes))  # type: ignore[arg-type]
        pdf = _convert_with_runner(self.python, _runner_request(package), budgets)
        _check_budget(budgets, "max_output_bytes", len(pdf))  # type: ignore[arg-type]
        return input.document.replace_xdm(
            as_xdm(pdf), action_id=context.action_id, format=self.output_format
        )
