"""Confined resvg CLI execution and PNG structural validation.

This module owns executable resolution from host configuration, OS confinement
profiles (darwin ``sandbox-exec``, linux ``bwrap``), curated environments, the
fixed resvg argument vector and bounded subprocess execution through
:mod:`pyxsd.providers.local`, plus structural validation of the PNG result.
It never invokes a shell, never merges ``os.environ`` into the child process and
never falls back to unconfined execution.
"""

from __future__ import annotations

import os
import re
import shutil
import struct
import sys
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Literal

from pyxsd.pipeline import AdapterExecutionError, CapabilityUnavailable, Remediation
from pyxsd.providers.local import (
    ConfinementProfile,
    LocalInvocation,
    LocalProcessError,
    ProcessLimits,
    ProcessResult,
    confine_local,
    run_local,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

__all__ = [
    "RESVG_VERSION",
    "build_profile",
    "observe_version",
    "render_png",
    "resolve_cli",
    "validate_png",
]

RESVG_VERSION = "0.51.0"

_ADAPTER_ID = "pyxsd-catalog-resvg"
_CAPABILITY = "render.svg.png"
_DOCS = "https://github.com/linebender/resvg/releases/tag/v0.51.0"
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


def _platform_name() -> str:
    return sys.platform


def _cli_remediation() -> Remediation:
    return Remediation(
        f"Provide the tested resvg {RESVG_VERSION} CLI via provider paths['resvg-cli'], "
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
        f"resvg CLI must be the tested release {RESVG_VERSION} (observed "
        f"{observed or 'no usable version'}); point paths['resvg-cli'] or "
        f"PYXSD_RESVG_CLI at the pinned resvg {RESVG_VERSION} executable.",
        adapter_id=_ADAPTER_ID,
        capabilities=(_CAPABILITY,),
        configuration_keys=("provider_paths", "environment"),
        documentation_links=(_DOCS,),
    )


def _unavailable(summary: str, remediation: Remediation) -> CapabilityUnavailable:
    return CapabilityUnavailable(
        "capability-unavailable",
        summary,
        adapter_id=_ADAPTER_ID,
        capabilities=(_CAPABILITY,),
        remediation=remediation,
    )


def _error(
    message: str,
    reason: Literal["shape", "conversion", "view", "provenance", "document"] = "conversion",
) -> AdapterExecutionError:
    return AdapterExecutionError(message, adapter_id=_ADAPTER_ID, reason=reason)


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
