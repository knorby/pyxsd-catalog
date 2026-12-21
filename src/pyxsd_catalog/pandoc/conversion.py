"""Run bounded, sandboxed Pandoc conversions through a local executable.

This module owns the ordinary conversion operation: validated format,
extension, standalone, executable, and limit inputs; the sandboxed argv;
version and reader/writer observation; and the bounded local subprocess.
Provider discovery, pipeline record translation, document conversion, and
provenance live in :mod:`pyxsd_catalog.adapters.pandoc`.
"""

from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from pyxsd.providers.local import LocalInvocation, LocalProcessError, ProcessLimits, run_local

__all__ = [
    "PandocConversionError",
    "PandocError",
    "PandocLimits",
    "PandocResult",
    "PandocUnavailableError",
    "convert",
]

_FORMAT_TOKEN = re.compile(r"[a-z][a-z0-9_]*", re.ASCII)
_EXTENSION_TOKEN = re.compile(r"[+-][a-z][a-z0-9_]*", re.ASCII)
_VERSION_LINE = re.compile(r"pandoc ((?:0|[1-9][0-9]*)(?:\.[0-9]+)*)(?:[ \t].*)?")
_UNSUPPORTED_WRITERS = frozenset({"pdf", "chunkedhtml"})


class PandocError(RuntimeError):
    """Base error for a direct Pandoc conversion operation."""


class PandocUnavailableError(PandocError):
    """The executable or its observed Pandoc capabilities cannot run the conversion."""


class PandocConversionError(PandocError):
    """The bounded Pandoc process failed or exceeded an input or output limit."""


@dataclass(frozen=True, slots=True)
class PandocLimits:
    """Independent byte and wall-time limits for one Pandoc conversion.

    :raises TypeError: A byte limit is not an integer, or time is not numeric.
    :raises ValueError: A limit is non-positive or time is not finite.
    """

    max_stdin_bytes: int = 16 * 1024 * 1024
    max_stdout_bytes: int = 64 * 1024 * 1024
    max_stderr_bytes: int = 1024 * 1024
    max_time_seconds: float = 30.0

    def __post_init__(self) -> None:
        if type(self.max_stdin_bytes) is not int:
            raise TypeError("max_stdin_bytes must be a positive integer")
        if self.max_stdin_bytes <= 0:
            raise ValueError("max_stdin_bytes must be a positive integer")
        self._process_limits()

    def _process_limits(self) -> ProcessLimits:
        return ProcessLimits(self.max_time_seconds, self.max_stdout_bytes, self.max_stderr_bytes)


@dataclass(frozen=True, slots=True)
class PandocResult:
    """Bytes produced by one bounded Pandoc conversion and its observed version."""

    content: bytes
    pandoc_version: str


def _format_token(value: object) -> str:
    if not isinstance(value, str) or not _FORMAT_TOKEN.fullmatch(value):
        raise ValueError("Pandoc requires explicit built-in 'from' and 'to' format names.")
    return value


def _writer_token(value: object) -> str:
    writer = _format_token(value)
    if writer in _UNSUPPORTED_WRITERS:
        raise ValueError(f"Pandoc writer {writer!r} is not supported by the sandboxed CLI.")
    return writer


def _extension_tokens(value: object) -> tuple[str, ...]:
    if not isinstance(value, tuple) or any(
        not isinstance(token, str) or not _EXTENSION_TOKEN.fullmatch(token) for token in value
    ):
        raise ValueError("Pandoc extensions must be a list of +name or -name tokens.")
    return value


def _standalone_token(value: object) -> bool:
    if type(value) is not bool:
        raise ValueError("Pandoc 'standalone' must be a boolean.")
    return value


def _limits_value(value: object) -> PandocLimits:
    if not isinstance(value, PandocLimits):
        raise TypeError("Pandoc 'limits' must be a PandocLimits instance.")
    return value


def _validate_arguments(
    stdin: bytes,
    *,
    reader: object,
    writer: object,
    executable: object,
    extensions: object,
    standalone: object,
    limits: object,
) -> tuple[str, str, tuple[str, ...], bool, PandocLimits]:
    if not isinstance(stdin, bytes):
        raise TypeError("Pandoc stdin must be bytes.")
    if not isinstance(executable, str):
        raise TypeError("Pandoc executable must be a string path.")
    if not executable.strip() or "\x00" in executable:
        raise ValueError("Pandoc executable must be a nonblank string path without NUL.")
    return (
        _format_token(reader),
        _writer_token(writer),
        _extension_tokens(extensions),
        _standalone_token(standalone),
        _limits_value(limits),
    )


def _resolve_executable(executable: str) -> str:
    if os.name != "posix":
        raise PandocUnavailableError("The bounded Pandoc CLI transport requires POSIX.")
    if os.sep not in executable and (os.altsep is None or os.altsep not in executable):
        found = shutil.which(executable)
        if found is None:
            raise PandocUnavailableError(
                "Install Pandoc 3 or later; no Pandoc executable was found."
            )
        return os.path.abspath(found)
    path = Path(executable)
    if not path.exists():
        raise PandocUnavailableError(f"Pandoc executable {executable!r} was not found.")
    if not path.is_file():
        raise PandocUnavailableError(f"Pandoc executable {executable!r} is not a regular file.")
    if not os.access(executable, os.X_OK):
        raise PandocUnavailableError(f"Pandoc executable {executable!r} is not executable.")
    return os.path.abspath(executable)


def _run(executable: str, argv: tuple[str, ...], stdin: bytes, limits: ProcessLimits) -> bytes:
    try:
        with TemporaryDirectory(prefix="pandoc-") as directory:
            result = run_local(
                LocalInvocation(
                    executable,
                    argv,
                    Path(directory),
                    {},
                    "pandoc-sandbox" if argv[0] == "--sandbox" else "pandoc-probe",
                ),
                input=stdin,
                limits=limits,
            )
    except (LocalProcessError, OSError) as error:
        raise PandocConversionError(f"Pandoc {argv[0]} failed: {error}") from error
    if result.returncode:
        diagnostic = result.stderr[:512].decode("utf-8", errors="replace").strip()
        raise PandocConversionError(
            f"Pandoc {argv[0]} exited with status {result.returncode}: {diagnostic}"
        )
    return result.stdout


@dataclass(frozen=True, slots=True)
class _Observed:
    version: str
    inputs: tuple[str, ...]
    outputs: tuple[str, ...]


def _observe(executable: str, timeout: float, *, deadline: float | None = None) -> _Observed:
    if deadline is None:
        # Reserve time for process polling and cleanup before the registry's deadline.
        deadline = monotonic() + min(3.0, timeout - 0.15)

    def inspect(option: str) -> str:
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise PandocUnavailableError("Pandoc probe exceeded its time budget.")
        try:
            stdout = _run(executable, (option,), b"", ProcessLimits(remaining, 65536, 65536))
        except PandocConversionError as error:
            raise PandocUnavailableError(str(error)) from error
        try:
            return stdout.decode("utf-8")
        except UnicodeError as error:
            raise PandocUnavailableError(f"Pandoc {option} did not emit UTF-8.") from error

    version_line = inspect("--version").partition("\n")[0].rstrip("\r")
    match = _VERSION_LINE.fullmatch(version_line)
    if match is None:
        raise PandocUnavailableError("Pandoc --version did not report a recognizable version.")
    version = match[1]
    if version.partition(".")[0] in {"0", "1", "2"}:
        raise PandocUnavailableError("Pandoc 3 or later is required.")
    inputs = tuple(inspect("--list-input-formats").split())
    outputs = tuple(inspect("--list-output-formats").split())
    if not inputs or not outputs:
        raise PandocUnavailableError("Pandoc did not report input and output formats.")
    return _Observed(version, inputs, outputs)


def convert(
    stdin: bytes,
    *,
    reader: str,
    writer: str,
    executable: str = "pandoc",
    extensions: tuple[str, ...] = (),
    standalone: bool = False,
    limits: PandocLimits = PandocLimits(),
) -> PandocResult:
    """Convert *stdin* bytes with a bounded, sandboxed Pandoc invocation.

    Only built-in format tokens, allowlisted extension tokens, ``--sandbox``,
    ``--from=``, ``--to=``, ``-o -``, and an optional ``--standalone`` are
    passed. The XML AST endpoints require Pandoc 3.8 or later with both the
    ``xml`` reader and writer; a writer of ``json`` or an XML output applies
    extensions to the reader, and an XML output is always standalone. Input
    bytes, output bytes, stderr, and wall time are bounded by *limits*.

    :param stdin: Input document bytes.
    :param reader: Built-in Pandoc reader format name.
    :param writer: Built-in Pandoc writer format name; PDF and chunked HTML
        writers are rejected.
    :param executable: Pandoc executable name on ``PATH`` or an explicit path.
    :param extensions: Allowlisted ``+name`` or ``-name`` extension tokens.
    :param standalone: Whether to pass ``--standalone``.
    :param limits: Independent input, output, stderr, and time limits.
    :returns: The exact output bytes and the observed Pandoc executable version.
    :raises TypeError: An argument has the wrong type.
    :raises ValueError: A format, extension, executable, or writer value is
        invalid or unsupported.
    :raises PandocUnavailableError: The executable is missing, unusable, or
        lacks the required Pandoc version, reader, or writer.
    :raises PandocConversionError: The process failed or exceeded a limit.
    """
    reader, writer, extensions, standalone, limits = _validate_arguments(
        stdin,
        reader=reader,
        writer=writer,
        executable=executable,
        extensions=extensions,
        standalone=standalone,
        limits=limits,
    )
    if len(stdin) > limits.max_stdin_bytes:
        raise PandocConversionError(
            f"Pandoc stdin exceeded its {limits.max_stdin_bytes}-byte limit."
        )
    deadline = monotonic() + limits.max_time_seconds
    resolved = _resolve_executable(executable)
    observed = _observe(resolved, limits.max_time_seconds, deadline=deadline)
    xml_ast = "xml" in (reader, writer)
    if xml_ast:
        major, minor = (observed.version + ".0").split(".")[:2]
        if major == "3" and re.fullmatch(r"0*[0-7]", minor):
            raise PandocUnavailableError("Pandoc 3.8 or later is required.")
        if "xml" not in observed.inputs:
            raise PandocUnavailableError("Pandoc does not provide reader 'xml'.")
        if "xml" not in observed.outputs:
            raise PandocUnavailableError("Pandoc does not provide writer 'xml'.")
    if reader not in observed.inputs:
        raise PandocUnavailableError(f"Pandoc does not provide reader {reader!r}.")
    if writer not in observed.outputs:
        raise PandocUnavailableError(f"Pandoc does not provide writer {writer!r}.")
    reader_format, writer_format = reader, writer
    extension_text = "".join(extensions)
    if writer == "json" or (xml_ast and writer == "xml"):
        reader_format += extension_text
    else:
        writer_format += extension_text
    argv: tuple[str, ...] = (
        "--sandbox",
        f"--from={reader_format}",
        f"--to={writer_format}",
        "-o",
        "-",
    )
    if standalone or (xml_ast and writer == "xml"):
        argv += ("--standalone",)
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise PandocConversionError("Pandoc conversion timeout exceeded.")
    content = _run(
        resolved,
        argv,
        stdin,
        ProcessLimits(remaining, limits.max_stdout_bytes, limits.max_stderr_bytes),
    )
    return PandocResult(content, observed.version)
