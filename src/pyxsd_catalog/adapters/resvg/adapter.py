"""Provider and pipeline transform adapter for confined resvg SVG-to-PNG rendering.

The adapter consumes T22's checked ``svg`` binding via
:func:`~pyxsd_catalog.svg.publication.drawing_from_input`, validates target
pixel dimensions, aspect ratio and byte/pixel/time budgets before launch, and
runs the pinned resvg CLI once through network-denied OS confinement with
fixed arguments on stdin/stdout. Output container structure is validated
before emitting one canonical nonempty ``xs:base64Binary`` item. No renderer
other than the external resvg CLI is imported or required.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, ClassVar, Literal, cast
from xml.etree import ElementTree

from pyxsd.pipeline import (
    AdapterContext,
    AdapterExecutionError,
    CapabilityUnavailable,
    DocumentProvenance,
    FormatRef,
    PipelineDocument,
    Remediation,
    TransformInput,
)
from pyxsd.providers import ProviderProbe
from pyxsd.providers.local import ProcessLimits
from pyxsd.xdm import as_xdm
from pyxsd_catalog.svg.publication import drawing_from_input

from .cli import (
    RESVG_VERSION,
    _check_confinement,
    _cli_remediation,
    _path_env,
    _version_remediation,
    observe_version,
    render_png,
    resolve_cli,
    validate_png,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from pyxsd.catalog import ResolvedResource, TransformRecord
    from pyxsd.pipeline.adapters import TransformAdapter
    from pyxsd.pipeline.providers import ProviderExecutionContext
    from pyxsd.providers import ProviderContext
    from pyxsd.resource_policy import ResourcePolicy

__all__ = [
    "PNG_FORMAT",
    "ResvgLimits",
    "ResvgProvider",
    "ResvgTransform",
    "provider",
]

PNG_FORMAT = FormatRef(
    "image/png",
    catalog_id="catalog:pyxsd.official/format/png@1",
    representation="binary",
)

_ADAPTER_ID = "pyxsd-catalog-resvg"
_CAPABILITY = "render.svg.png"
_RESVG_DOC = "https://github.com/linebender/resvg/releases/tag/v0.51.0"

_INT_FIELDS = (
    "max_input_bytes",
    "max_output_bytes",
    "max_stdout_bytes",
    "max_stderr_bytes",
    "max_pixels",
    "max_dimension",
    "max_aspect_ratio",
)
_LIMIT_FIELDS = frozenset((*_INT_FIELDS, "timeout_seconds"))


@dataclass(frozen=True, slots=True)
class ResvgLimits:
    """Positive budgets and pixel bounds for one confined resvg render.

    Byte, pixel and dimension fields are positive integers. ``timeout_seconds``
    is a positive finite number. ``max_pixels`` defaults to 16,777,216 (16 MP,
    about 64 MiB uncompressed RGBA), ``max_dimension`` to 16,384 and
    ``max_aspect_ratio`` to 1,000 (width:height within 1000:1..1:1000).

    :param max_input_bytes: Maximum serialized static SVG bytes on stdin.
    :param max_output_bytes: Maximum accepted PNG output bytes.
    :param max_stdout_bytes: Maximum captured stdout stream bytes.
    :param max_stderr_bytes: Maximum captured stderr stream bytes.
    :param timeout_seconds: Maximum wall time for one render process.
    :param max_pixels: Maximum ``width * height`` pixel count before launch.
    :param max_dimension: Maximum width or height in pixels before launch.
    :param max_aspect_ratio: Maximum width:height (or height:width) ratio.
    :raises TypeError: An integer field is not an exact ``int``, or timeout is
        not a real number (booleans are rejected).
    :raises ValueError: A field is non-positive or timeout is not finite.
    """

    max_input_bytes: int = 16 * 1024 * 1024
    max_output_bytes: int = 64 * 1024 * 1024
    max_stdout_bytes: int = 64 * 1024 * 1024
    max_stderr_bytes: int = 1024 * 1024
    timeout_seconds: float = 30.0
    max_pixels: int = 16_777_216
    max_dimension: int = 16_384
    max_aspect_ratio: int = 1_000

    def __post_init__(self) -> None:
        for name in _INT_FIELDS:
            value = getattr(self, name)
            if type(value) is not int:
                raise TypeError(f"{name} must be an integer")
            if value <= 0:
                raise ValueError(f"{name} must be positive")
        timeout = self.timeout_seconds
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
            raise TypeError("timeout_seconds must be a finite number")
        try:
            seconds = float(timeout)
        except OverflowError as exc:
            raise ValueError("timeout_seconds must be a finite number") from exc
        if not math.isfinite(seconds) or seconds <= 0:
            raise ValueError("timeout_seconds must be positive and finite")
        object.__setattr__(self, "timeout_seconds", seconds)


def _error(
    message: str,
    reason: Literal["shape", "conversion", "view", "provenance", "document"] = "shape",
) -> AdapterExecutionError:
    return AdapterExecutionError(message, adapter_id=_ADAPTER_ID, reason=reason)


def _tighten(limits: ResvgLimits, budgets: Mapping[str, object]) -> ResvgLimits:
    """Apply only recognized budgets, keeping the minimum (tightest) limit."""
    try:
        caps = {
            name: min(value, getattr(limits, name))
            for name, value in budgets.items()
            if name in _LIMIT_FIELDS
        }
        return replace(limits, **caps)
    except (TypeError, ValueError) as exc:
        raise _error(f"Invalid resvg limits or budgets: {exc}", "shape") from exc


def _limits_from_record(
    settings: Mapping[str, object], budgets: Mapping[str, object]
) -> ResvgLimits:
    unknown = settings.keys() - {"limits"}
    if unknown:
        raise _error(f"Unsupported resvg settings: {', '.join(sorted(unknown))}", "shape")
    raw_limits = settings.get("limits", {})
    if not isinstance(raw_limits, Mapping) or raw_limits.keys() - _LIMIT_FIELDS:
        raise _error("resvg 'limits' settings must contain only ResvgLimits fields", "shape")
    try:
        base = ResvgLimits(**dict(raw_limits))
    except (TypeError, ValueError) as exc:
        raise _error(f"Invalid resvg limits settings: {exc}", "shape") from exc
    return _tighten(base, budgets)


def _to_pixels(raw: str) -> int:
    value = float(raw.strip().removesuffix("px"))
    return math.floor(value + 0.5)


def _viewport_size(svg_bytes: bytes) -> tuple[int, int]:
    root = ElementTree.fromstring(svg_bytes)
    width = _to_pixels(root.attrib.get("width", ""))
    height = _to_pixels(root.attrib.get("height", ""))
    return width, height


def _check_viewport(width: int, height: int, limits: ResvgLimits) -> None:
    if width < 1 or height < 1:
        raise _error(
            f"selected PNG viewport dimensions must be positive integers, got {(width, height)}",
            "shape",
        )
    if width > limits.max_dimension or height > limits.max_dimension:
        raise _error(
            f"selected PNG viewport {(width, height)} exceeds max_dimension={limits.max_dimension}",
            "shape",
        )
    if width * height > limits.max_pixels:
        raise _error(
            f"selected PNG viewport {(width, height)} exceeds max_pixels={limits.max_pixels}",
            "shape",
        )
    if width > height * limits.max_aspect_ratio or height > width * limits.max_aspect_ratio:
        raise _error(
            f"selected PNG viewport {(width, height)} exceeds max_aspect_ratio="
            f"{limits.max_aspect_ratio}",
            "shape",
        )


def _unavailable(summary: str, remediation: Remediation) -> CapabilityUnavailable:
    return CapabilityUnavailable(
        "capability-unavailable",
        summary,
        adapter_id=_ADAPTER_ID,
        capabilities=(_CAPABILITY,),
        remediation=remediation,
    )


@dataclass(frozen=True, kw_only=True, slots=True)
class ResvgTransform:
    """Render one checked static SVG drawing to PNG with a confined resvg CLI.

    ``cli`` is the resolved executable verified against the tested release by
    the provider. ``limits`` are provider/record limits; run ``AdapterContext``
    budgets can only tighten them (taking the minimum of both). Dimensions,
    pixel budget and aspect ratio are validated before any process launches.

    :param cli: Absolute path to the resvg executable.
    :param limits: Provider limits and budget defaults.
    :param path_env: Configured ``PATH`` for locating ``bwrap`` on linux.
    :param version: Verified renderer version recorded in provenance details.
    :param denied_roots: Additional absolute paths denied for reading in confinement.
    :param cancel: Optional cancellation callback passed to ``run_local``.
    :param output_format: Binary PNG target format reference.
    """

    cli: str
    limits: ResvgLimits = field(default_factory=ResvgLimits)
    path_env: str | None = None
    version: str = RESVG_VERSION
    denied_roots: tuple[str, ...] = ()
    cancel: Callable[[], bool] | None = None
    output_format: FormatRef = PNG_FORMAT
    adapter_id: ClassVar[str] = _ADAPTER_ID
    config_digest: ClassVar[None] = None

    def transform(self, input: TransformInput, context: AdapterContext) -> PipelineDocument:
        """Validate and render the bound SVG drawing into one ``xs:base64Binary`` item.

        :param input: Pipeline transform input carrying the checked ``svg`` binding.
        :param context: Pipeline action context (``budgets`` and ``action_id``).
        :returns: A new binary PNG ``PipelineDocument`` with provenance outside the PNG.
        :raises AdapterExecutionError: On invalid input/binding ownership, static
            subset violation, budget/viewport failure, process failure or invalid PNG.
        """
        try:
            svg_bytes = drawing_from_input(input)
        except ValueError as exc:
            raise _error(
                f"SVG drawing is outside the static rendering subset: {exc}", "shape"
            ) from exc
        limits = _tighten(self.limits, context.budgets)
        if len(svg_bytes) > limits.max_input_bytes:
            raise _error(
                f"SVG input of {len(svg_bytes)} bytes exceeds max_input_bytes={limits.max_input_bytes}",
                "shape",
            )
        width, height = _viewport_size(svg_bytes)
        _check_viewport(width, height, limits)
        process_limits = ProcessLimits(
            timeout_seconds=limits.timeout_seconds,
            max_stdout_bytes=min(limits.max_stdout_bytes, limits.max_output_bytes),
            max_stderr_bytes=limits.max_stderr_bytes,
        )
        png = render_png(
            cli=self.cli,
            svg=svg_bytes,
            width=width,
            height=height,
            path_env=self.path_env,
            limits=process_limits,
            denied_roots=self.denied_roots,
            cancel=self.cancel,
        )
        try:
            validate_png(png, width=width, height=height)
        except ValueError as exc:
            raise _error(f"resvg output failed PNG validation: {exc}", "conversion") from exc
        document = input.document
        provenance = DocumentProvenance(
            document.provenance.source,
            parents=(document.provenance,),
            action_id=context.action_id,
            details={
                "resvg-version": self.version,
                "width": str(width),
                "height": str(height),
            },
        )
        return PipelineDocument(
            as_xdm(png),
            self.output_format,
            resources=document.resources,
            provenance=provenance,
        )


class ResvgProvider:
    """Probe and prepare the confined resvg 0.51.0 CLI provider (CLI transport only).

    Executable paths and PATH values come only from provider context slices
    (never from transform records or documents). Probes and version checks run
    ``--version`` under the same OS confinement as rendering; probe and render
    fail closed with remediation when the executable, version or confinement is
    unavailable. No tool is ever installed at runtime.
    """

    def probe(self, context: ProviderContext) -> ProviderProbe:
        """Probe executable, confinement and tested resvg version without rendering."""
        try:
            cli = resolve_cli(context.paths, context.environment)
            if cli is None:
                raise _unavailable("resvg executable was not found", _cli_remediation())
            path_env = _path_env(context.environment)
            kind, _confinement_exec = _check_confinement(path_env)
            timeout = min(5.0, context.probe_timeout * 0.5)
            version = observe_version(cli=cli, path_env=path_env, timeout=timeout)
        except CapabilityUnavailable as exc:
            return ProviderProbe(
                context.provider_id,
                False,
                frozenset(),
                None,
                None,
                {"error": str(exc)},
                cast("Remediation", exc.remediation),
            )
        if version != RESVG_VERSION:
            remediation = _version_remediation(version)
            return ProviderProbe(
                context.provider_id,
                False,
                frozenset(),
                "resvg",
                version,
                {"error": remediation.summary},
                remediation,
            )
        return ProviderProbe(
            context.provider_id,
            True,
            frozenset({_CAPABILITY}),
            "resvg",
            version,
            {"confinement": kind},
            None,
        )

    def supports_transport(
        self,
        transport: str,
        policy: ResourcePolicy | None = None,
        context: ProviderContext | ProviderExecutionContext | None = None,
    ) -> bool:
        """Return whether ``cli`` transport has an executable and confinement without spawning.

        :param transport: Requested formula transport token.
        :param policy: Resource policy (unused; resvg inputs are static).
        :param context: Optional provider or execution configuration slice.
        :returns: ``True`` only for ``cli`` with an executable and OS confinement.
        """
        if transport != "cli":
            return False
        paths = context.paths if context is not None else {}
        environment = context.environment if context is not None else {}
        cli = resolve_cli(paths, environment)
        if cli is None:
            return False
        try:
            _check_confinement(_path_env(environment))
        except CapabilityUnavailable:
            return False
        return True

    def transform(
        self,
        record: TransformRecord,
        *,
        resources: Mapping[str, ResolvedResource],
        context: ProviderExecutionContext,
    ) -> TransformAdapter:
        """Verify CLI mode, binary PNG target, limits, confinement and version.

        :param record: Transform record (only ``limits`` settings are read).
        :param resources: Resolved catalog resources (unused).
        :param context: Execution context with ``cli`` transport configuration.
        :returns: A configured :class:`ResvgTransform`.
        :raises CapabilityUnavailable: Wrong transport, missing executable,
            absent confinement or wrong resvg version.
        :raises AdapterExecutionError: Unsupported output format or invalid
            record settings or budgets.
        """
        if context.transport != "cli":
            raise _unavailable(
                f"resvg supports only the 'cli' transport, not {context.transport!r}",
                _cli_remediation(),
            )
        target = context.output_format or PNG_FORMAT
        if target.media_type != "image/png" or target.representation != "binary":
            raise _error("resvg requires a binary image/png output format", "shape")
        limits = _limits_from_record(record.settings, context.budgets)
        cli = resolve_cli(context.paths, context.environment)
        if cli is None:
            raise _unavailable("resvg executable was not found for transform", _cli_remediation())
        path_env = _path_env(context.environment)
        _check_confinement(path_env)
        version = observe_version(
            cli=cli, path_env=path_env, timeout=min(5.0, limits.timeout_seconds)
        )
        if version != RESVG_VERSION:
            raise _unavailable(
                f"resvg CLI version is {version or 'unobserved'}, expected {RESVG_VERSION}",
                _version_remediation(version),
            )
        return ResvgTransform(
            cli=cli,
            limits=limits,
            path_env=path_env,
            version=version,
            output_format=target,
        )


provider = ResvgProvider
