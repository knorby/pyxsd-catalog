"""Confined resvg SVG-to-PNG provider, adapter, CLI execution, and validation.

The adapter consumes the checked ``svg`` binding via
:func:`~pyxsd_catalog.svg.adapters.binding.drawing_from_input`, validates target
pixel dimensions, aspect ratio and byte/pixel/time budgets before launch, and
runs a supported resvg 0.51.x CLI once through network-denied OS confinement with
fixed arguments on stdin/stdout. Output container structure is validated
before emitting one canonical nonempty ``xs:base64Binary`` item. The CLI
helpers own executable resolution from host configuration, confinement
profiles (darwin ``sandbox-exec``, linux ``bwrap``), curated environments, and
bounded subprocess execution through :mod:`pyxsd.providers.local`. No shell is
invoked, ambient environment is never merged, and no renderer other than the
external resvg CLI is imported or required.
"""

from __future__ import annotations

import math
import os
import re
import shutil
import struct
import sys
import zlib
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from tempfile import TemporaryDirectory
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
from pyxsd.providers.local import (
    ConfinementProfile,
    LocalInvocation,
    LocalProcessError,
    ProcessLimits,
    ProcessResult,
    confine_local,
    run_local,
)
from pyxsd.xdm import as_xdm
from pyxsd_catalog.svg.adapters.binding import drawing_from_input

if TYPE_CHECKING:
    from collections.abc import Callable

    from pyxsd.catalog import ResolvedResource, TransformRecord
    from pyxsd.pipeline.adapters import TransformAdapter
    from pyxsd.pipeline.providers import ProviderExecutionContext
    from pyxsd.providers import ProviderContext
    from pyxsd.resource_policy import ResourcePolicy

__all__ = [
    "PNG_FORMAT",
    "RESVG_VERSION",
    "ResvgLimits",
    "ResvgProvider",
    "ResvgTransform",
    "build_profile",
    "observe_version",
    "provider",
    "render_png",
    "resolve_cli",
    "validate_png",
]


PNG_FORMAT = FormatRef(
    "image/png",
    catalog_id="catalog:pyxsd-catalog/format/png@1",
    representation="binary",
)


RESVG_VERSION = "0.51.0"

_ADAPTER_ID = "pyxsd-catalog-resvg"
_CAPABILITY = "render.svg.png"
_SUPPORTED_RELEASE_LINE = "0.51"
_SUPPORTED_RANGE = ">=0.51.0,<0.52"
_DOCS = "https://github.com/linebender/resvg/releases"
_SANDBOX_EXEC = "/usr/bin/sandbox-exec"
_PROBE_MAX_BYTES = 65_536
_MAX_PNG_DIM = (1 << 31) - 1
_PNG_SIG = b"\x89PNG\r\n\x1a\n"
_VERSION_RE = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
_CHUNK_TYPE_RE = re.compile(rb"[A-Za-z]{4}")
_COLOR_DEPTHS: dict[int, tuple[int, ...]] = {
    0: (1, 2, 4, 8, 16),
    2: (8, 16),
    3: (1, 2, 4, 8),
    4: (8, 16),
    6: (8, 16),
}
_KNOWN_CRITICAL = frozenset((b"IHDR", b"PLTE", b"IDAT", b"IEND"))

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


def _platform_name() -> str:
    return sys.platform


def _cli_remediation() -> Remediation:
    return Remediation(
        f"Provide a compatible resvg CLI ({_SUPPORTED_RANGE}) via provider paths['resvg-cli'], "
        "environment['PYXSD_RESVG_CLI'], or a 'resvg' executable on the configured "
        "PATH (environment['PATH']); resvg is never installed at runtime.",
        adapter_id=_ADAPTER_ID,
        capabilities=(_CAPABILITY,),
        configuration_keys=("provider_paths", "environment"),
        documentation_links=(_DOCS,),
    )


def _confinement_remediation() -> Remediation:
    return Remediation(
        "resvg rendering requires OS confinement with network denied: darwin "
        "/usr/bin/sandbox-exec or linux bwrap on the configured PATH. The renderer "
        "never runs unconfined.",
        adapter_id=_ADAPTER_ID,
        capabilities=(_CAPABILITY,),
        configuration_keys=("provider_paths", "environment"),
        documentation_links=(_DOCS,),
    )


def _version_remediation(observed: str | None) -> Remediation:
    return Remediation(
        f"resvg CLI requires {_SUPPORTED_RANGE} (observed "
        f"{observed or 'no usable version'}); point paths['resvg-cli'] or "
        "PYXSD_RESVG_CLI at a compatible executable.",
        adapter_id=_ADAPTER_ID,
        capabilities=(_CAPABILITY,),
        configuration_keys=("provider_paths", "environment"),
        documentation_links=(_DOCS,),
    )


def _executable_candidate(value: object) -> str | None:
    if not isinstance(value, str) or not Path(value).is_absolute():
        return None
    candidate = Path(value)
    if not candidate.is_file() or not os.access(candidate, os.X_OK):
        return None
    return os.path.abspath(value)


def _path_env(environment: Mapping[str, object]) -> str | None:
    if "PATH" in environment:
        value = environment["PATH"]
        return value if isinstance(value, str) else None
    return os.environ.get("PATH")


def _lookup_path(path_env: str | None) -> str | None:
    return os.environ.get("PATH") if path_env is None else path_env


def resolve_cli(paths: Mapping[str, object], environment: Mapping[str, object]) -> str | None:
    """Resolve the resvg executable from trusted host/provider configuration.

    Precedence is ``paths['resvg-cli']``, ``paths['resvg']``,
    ``environment['PYXSD_RESVG_CLI']``, ``os.environ['PYXSD_RESVG_CLI']`` and
    finally ``resvg`` on the configured ``PATH``. A present but unusable
    configured value blocks fallback (returns ``None``). Only absolute paths to
    executable regular files are accepted; current directory and document
    inputs are never consulted.

    :param paths: Provider path configuration slice.
    :param environment: Provider environment configuration slice.
    :returns: Absolute path to an executable file, or ``None`` if unavailable.
    """
    if "resvg-cli" in paths:
        return _executable_candidate(paths["resvg-cli"])
    if "resvg" in paths:
        return _executable_candidate(paths["resvg"])
    if "PYXSD_RESVG_CLI" in environment:
        return _executable_candidate(environment["PYXSD_RESVG_CLI"])
    if "PYXSD_RESVG_CLI" in os.environ:
        return _executable_candidate(os.environ["PYXSD_RESVG_CLI"])
    path_env = _path_env(environment)
    if not path_env:
        return None
    return _executable_candidate(shutil.which("resvg", path=path_env))


def _check_confinement(path_env: str | None) -> tuple[str, str]:
    platform = _platform_name()
    if platform == "darwin":
        sandbox = _executable_candidate(_SANDBOX_EXEC)
        if sandbox is None:
            raise _unavailable(
                "darwin sandbox-exec is unavailable for resvg", _confinement_remediation()
            )
        return ("sandbox-exec", sandbox)
    if platform == "linux":
        bwrap = shutil.which("bwrap", path=_lookup_path(path_env))
        candidate = _executable_candidate(bwrap)
        if candidate is None:
            raise _unavailable(
                "bwrap is unavailable on the configured PATH for resvg",
                _confinement_remediation(),
            )
        return ("bwrap", candidate)
    raise _unavailable(
        f"no supported resvg confinement on platform {platform!r}", _confinement_remediation()
    )


def _sbpl_escape(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )


def _darwin_profile_text(workspace: Path, denied_roots: tuple[str, ...]) -> str:
    lines = ["(version 1)", "(deny default)", "(allow process*)", "(allow sysctl-read)"]
    for root in denied_roots:
        lines.append(f'(deny file-read* (subpath "{_sbpl_escape(root)}"))')
    lines.append("(allow file-read*)")
    lines.append(f'(allow file-write* (subpath "{_sbpl_escape(str(workspace))}"))')
    lines.append("(deny network*)")
    return "\n".join(lines) + "\n"


def build_profile(
    *,
    workspace: Path,
    kind: str,
    executable: str,
    denied_roots: tuple[str, ...] = (),
) -> ConfinementProfile:
    """Build a network-denying confinement profile for a private workspace.

    The profile denies network access and writes outside *workspace* while
    keeping only the supplied ``denied_roots`` unreadable. The workspace and
    denied roots are resolved to canonical absolute paths.

    :param workspace: Private per-invocation workspace directory.
    :param kind: Either ``"sandbox-exec"`` (darwin) or ``"bwrap"`` (linux).
    :param executable: Absolute path to the ``sandbox-exec`` or ``bwrap`` binary.
    :param denied_roots: Additional absolute paths denied for reading.
    :returns: A :class:`~pyxsd.providers.local.ConfinementProfile` with ``network=False``.
    :raises ValueError: ``kind`` is unsupported or a denied root is relative.
    """
    if kind not in ("sandbox-exec", "bwrap"):
        raise ValueError(f"unsupported resvg confinement kind: {kind!r}")
    for root in denied_roots:
        if not Path(root).is_absolute():
            raise ValueError(f"denied root must be an absolute path: {root!r}")
    resolved_workspace = workspace.resolve()
    denied = tuple(str(Path(root).resolve()) for root in denied_roots)
    if kind == "sandbox-exec":
        text = _darwin_profile_text(resolved_workspace, denied)
        return ConfinementProfile(
            kind=kind,
            argv_prefix=(executable, "-p", text, "--"),
            environment={},
            read_roots=("/",),
            write_roots=(str(resolved_workspace),),
            denied_roots=denied,
            network=False,
        )
    argv: list[str] = [executable, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc"]
    for root in denied:
        argv += ["--tmpfs", root]
    argv += [
        "--bind",
        str(resolved_workspace),
        str(resolved_workspace),
        "--unshare-net",
        "--die-with-parent",
        "--chdir",
        str(resolved_workspace),
        "--",
    ]
    return ConfinementProfile(
        kind=kind,
        argv_prefix=tuple(argv),
        environment={},
        read_roots=("/",),
        write_roots=(str(resolved_workspace),),
        denied_roots=denied,
        network=False,
    )


def _curated_environment(workspace: Path) -> dict[str, str]:
    for name in ("tmp", "home", "cache"):
        (workspace / name).mkdir(parents=True, exist_ok=True)
    return {
        "TMPDIR": str(workspace / "tmp"),
        "HOME": str(workspace / "home"),
        "XDG_CACHE_HOME": str(workspace / "cache"),
        "LANG": "C",
        "LC_ALL": "C",
    }


def _execute(
    *,
    cli: str,
    argv_for: Callable[[Path], tuple[str, ...]],
    input_bytes: bytes,
    path_env: str | None,
    limits: ProcessLimits,
    denied_roots: tuple[str, ...],
    cancel: Callable[[], bool] | None,
) -> ProcessResult:
    kind, confinement_exec = _check_confinement(path_env)
    with TemporaryDirectory(prefix="pyxsd-resvg-") as temporary:
        workspace = Path(temporary).resolve()
        environment = _curated_environment(workspace)
        profile = build_profile(
            workspace=workspace,
            kind=kind,
            executable=confinement_exec,
            denied_roots=denied_roots,
        )
        invocation = LocalInvocation(
            executable=cli,
            argv=argv_for(workspace),
            workspace=workspace,
            environment=environment,
            enforcement=profile.kind,
            input_mode="stdin",
        )
        confined = confine_local(invocation, profile, workspace=workspace)
        return run_local(confined, input=input_bytes, limits=limits, cancel=cancel)


def observe_version(
    *,
    cli: str,
    path_env: str | None,
    timeout: float,
    denied_roots: tuple[str, ...] = (),
) -> str | None:
    """Run confined ``resvg --version`` and return the exact dotted version token.

    The probe runs under the same network-denied confinement and curated
    environment as rendering, with a small byte cap on both output streams.

    :param cli: Absolute path to the candidate resvg executable.
    :param path_env: Configured ``PATH`` used to locate ``bwrap`` on linux.
    :param timeout: Maximum probe duration in seconds.
    :param denied_roots: Additional absolute paths denied for reading.
    :returns: Dotted ``major.minor.patch`` string, or ``None`` on probe failure.
    :raises CapabilityUnavailable: When OS confinement is unavailable (never run unconfined).
    """
    limits = ProcessLimits(
        timeout_seconds=timeout,
        max_stdout_bytes=_PROBE_MAX_BYTES,
        max_stderr_bytes=_PROBE_MAX_BYTES,
    )
    try:
        result = _execute(
            cli=cli,
            argv_for=lambda _workspace: ("--version",),
            input_bytes=b"",
            path_env=path_env,
            limits=limits,
            denied_roots=denied_roots,
            cancel=None,
        )
    except LocalProcessError:
        return None
    if result.returncode != 0:
        return None
    try:
        text = result.stdout.decode("utf-8")
    except UnicodeDecodeError:
        return None
    match = _VERSION_RE.fullmatch(text.strip())
    return match.group(0) if match is not None else None


def render_png(
    *,
    cli: str,
    svg: bytes,
    width: int,
    height: int,
    path_env: str | None,
    limits: ProcessLimits,
    denied_roots: tuple[str, ...] = (),
    cancel: Callable[[], bool] | None = None,
) -> bytes:
    """Render *svg* bytes once in confinement from stdin to PNG stdout.

    Uses the fixed argument vector ``--skip-system-fonts --resources-dir <ws>
    -w <width> -h <height> - -c`` with no shell, no ambient fonts or resource
    directory and a curated environment. There is exactly one confined attempt
    and no retry or fallback.

    :param cli: Absolute path to the tested resvg executable.
    :param svg: Checked static SVG UTF-8 bytes fed on stdin.
    :param width: Selected target pixel width.
    :param height: Selected target pixel height.
    :param path_env: Configured ``PATH`` used to locate ``bwrap`` on linux.
    :param limits: Time and per-stream byte budgets for the subprocess.
    :param denied_roots: Additional absolute paths denied for reading.
    :param cancel: Optional cancellation callback polled by ``run_local``.
    :returns: Raw captured stdout bytes (PNG bytes).
    :raises AdapterExecutionError: On process limit, timeout, cancellation,
        spawn failure or nonzero exit.
    :raises CapabilityUnavailable: When OS confinement is unavailable.
    """

    def argv_for(workspace: Path) -> tuple[str, ...]:
        return (
            "--skip-system-fonts",
            "--resources-dir",
            str(workspace),
            "-w",
            str(width),
            "-h",
            str(height),
            "-",
            "-c",
        )

    try:
        result = _execute(
            cli=cli,
            argv_for=argv_for,
            input_bytes=svg,
            path_env=path_env,
            limits=limits,
            denied_roots=denied_roots,
            cancel=cancel,
        )
    except LocalProcessError as exc:
        raise _error(
            f"resvg CLI process failed: {exc}; {_cli_remediation().summary}", "conversion"
        ) from exc
    if result.returncode != 0:
        tail = result.stderr.decode("utf-8", "replace").strip()[-2000:]
        raise _error(
            f"resvg CLI exited with status {result.returncode}: {tail}; "
            f"{_cli_remediation().summary}",
            "conversion",
        )
    return result.stdout


def validate_png(data: bytes, *, width: int, height: int) -> None:
    """Validate PNG signature, chunk CRCs, IHDR dimensions and IEND framing.

    Checks chunk bounds and CRC32 checksums, requires IHDR as the single first
    13-byte chunk with positive dimensions equal to the selected viewport and
    valid depth/color/compression/filter/interlace fields, requires consecutive
    IDAT chunks (at least one) and ends on a terminal zero-length IEND chunk
    with no trailing bytes. Unknown critical chunks and nonzero chunk-type
    reserved bits (lowercase third letter) are rejected. This checks container
    integrity, not visible content.

    :param data: Candidate PNG bytes from renderer stdout.
    :param width: Selected target pixel width the IHDR must match.
    :param height: Selected target pixel height the IHDR must match.
    :raises ValueError: Any signature, framing, checksum, IHDR or IEND check fails.
    """
    if not data.startswith(_PNG_SIG):
        raise ValueError("resvg output does not start with the PNG signature")
    pos = len(_PNG_SIG)
    total = len(data)
    saw_idat = False
    idat_ended = False
    saw_iend = False
    while pos < total:
        if pos + 12 > total:
            raise ValueError("PNG chunk header or CRC is truncated")
        length = int.from_bytes(data[pos : pos + 4], "big")
        ctype = data[pos + 4 : pos + 8]
        end = pos + 12 + length
        if end > total:
            raise ValueError("PNG chunk payload or CRC is truncated")
        payload = data[pos + 8 : pos + 8 + length]
        crc = int.from_bytes(data[pos + 8 + length : end], "big")
        if zlib.crc32(ctype + payload) & 0xFFFFFFFF != crc:
            raise ValueError("PNG chunk CRC checksum mismatch")
        if _CHUNK_TYPE_RE.fullmatch(ctype) is None:
            raise ValueError("PNG chunk type must be four ASCII letters")
        # PNG naming (bit 5 = 0x20): bit set means lowercase ASCII letter. The
        # reserved third letter must be uppercase (bit 5 clear); a clear first
        # bit means a critical chunk, which must be a known critical type.
        if ctype[2] & 0x20:
            raise ValueError(
                "PNG chunk type reserved bit is nonzero (third letter must be uppercase)"
            )
        if not (ctype[0] & 0x20) and ctype not in _KNOWN_CRITICAL:
            raise ValueError(f"unknown critical PNG chunk type {ctype!r}")
        if pos == len(_PNG_SIG):
            if ctype != b"IHDR" or length != 13:
                raise ValueError("PNG first chunk must be a 13-byte IHDR")
            w, h, depth, color, comp, filt, interlace = struct.unpack(">IIBBBBB", payload)
            if w == 0 or h == 0:
                raise ValueError("PNG IHDR width and height must be nonzero")
            if w > _MAX_PNG_DIM or h > _MAX_PNG_DIM:
                raise ValueError("PNG IHDR dimensions exceed the PNG 2^31-1 limit")
            if w != width or h != height:
                raise ValueError(
                    f"PNG dimensions {(w, h)} do not match selected viewport {(width, height)}"
                )
            if color not in _COLOR_DEPTHS:
                raise ValueError(f"unsupported PNG color type {color}")
            if depth not in _COLOR_DEPTHS[color]:
                raise ValueError(f"invalid PNG bit depth {depth} for color type {color}")
            if comp != 0:
                raise ValueError("unsupported PNG compression method")
            if filt != 0:
                raise ValueError("unsupported PNG filter method")
            if interlace not in (0, 1):
                raise ValueError("unsupported PNG interlace method")
        elif ctype == b"IHDR":
            raise ValueError("duplicate PNG IHDR chunk")
        elif ctype == b"IDAT":
            if idat_ended:
                raise ValueError("PNG IDAT chunks must be consecutive")
            saw_idat = True
        elif ctype == b"IEND":
            if length != 0:
                raise ValueError("PNG IEND chunk must have zero length")
            if end != total:
                raise ValueError("PNG contains trailing bytes after IEND")
            if not saw_idat:
                raise ValueError("PNG contains no IDAT image data")
            saw_iend = True
            break
        if ctype != b"IDAT":
            idat_ended = saw_idat
        pos = end
    if not saw_iend:
        raise ValueError("PNG is missing its IEND chunk (truncated or incomplete)")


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
    """Probe and prepare the confined resvg 0.51.x CLI provider (CLI transport only).

    Executable paths and PATH values come only from provider context slices
    (never from transform records or documents). Probes and version checks run
    ``--version`` under the same OS confinement as rendering; probe and render
    fail closed with remediation when the executable, version or confinement is
    unavailable. No tool is ever installed at runtime.
    """

    def probe(self, context: ProviderContext) -> ProviderProbe:
        """Probe executable, confinement and compatible resvg version without rendering."""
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
        if version is None or not version.startswith(f"{_SUPPORTED_RELEASE_LINE}."):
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
        if version is None or not version.startswith(f"{_SUPPORTED_RELEASE_LINE}."):
            raise _unavailable(
                f"resvg CLI version is {version or 'unobserved'}, expected {_SUPPORTED_RANGE}",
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
