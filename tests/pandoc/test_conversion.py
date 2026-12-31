"""Direct bounded Pandoc conversion without provider or pipeline contexts."""

from __future__ import annotations

import importlib
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from pandoc.fixtures import AST_BYTES
from pandoc.fixtures import fake_pandoc as fake_pandoc
from pyxsd_catalog.pandoc import (
    PandocConversionError,
    PandocError,
    PandocLimits,
    PandocResult,
    PandocUnavailableError,
    convert,
)

XML_READERS = b"html\njson\nmarkdown\nxml\n"
XML_WRITERS = b"docx\nhtml\njson\nxml\n"


@pytest.fixture
def conversion_module():
    return importlib.import_module("pyxsd_catalog.pandoc.conversion")


def test_convert_returns_bytes_and_version_without_provider_contexts(fake_pandoc):
    source = "# Café\n--filter=ignore".encode()
    result = convert(
        source,
        reader="markdown",
        writer="json",
        executable=str(fake_pandoc.executable),
        extensions=("+smart", "-raw_html"),
        standalone=True,
    )

    assert result == PandocResult(content=AST_BYTES, pandoc_version="3.14")
    assert result.content == AST_BYTES
    assert result.pandoc_version == "3.14"
    assert [call[0] for call in fake_pandoc.calls()[:3]] == [
        ["--version"],
        ["--list-input-formats"],
        ["--list-output-formats"],
    ]
    conversions = [call for call in fake_pandoc.calls() if call[0][0] == "--sandbox"]
    assert len(conversions) == 1
    args, stdin, cwd, files = conversions[0]
    assert args == [
        "--sandbox",
        "--from=markdown+smart-raw_html",
        "--to=json",
        "-o",
        "-",
        "--standalone",
    ]
    assert bytes.fromhex(stdin) == source
    assert files == []
    assert not Path(cwd).exists()


def test_convert_preserves_binary_result_bytes(fake_pandoc):
    fake_pandoc.respond(conversion={"stdout": b"PK\x00\xff".hex()})
    result = convert(
        b"\x00",
        reader="json",
        writer="docx",
        executable=str(fake_pandoc.executable),
    )
    assert result.content == b"PK\x00\xff"
    assert result.pandoc_version == "3.14"


def test_convert_default_executable_resolves_path(fake_pandoc):
    result = convert(b"source", reader="markdown", writer="json")
    assert result.content == AST_BYTES
    assert result.pandoc_version == "3.14"
    assert [call[0][0] for call in fake_pandoc.calls()].count("--sandbox") == 1


@pytest.mark.parametrize(
    ("reader", "writer", "extensions", "standalone", "expected"),
    [
        (
            "html",
            "xml",
            ("+smart",),
            False,
            ["--sandbox", "--from=html+smart", "--to=xml", "-o", "-", "--standalone"],
        ),
        (
            "xml",
            "docx",
            ("-raw_html",),
            False,
            ["--sandbox", "--from=xml", "--to=docx-raw_html", "-o", "-"],
        ),
        (
            "json",
            "html",
            ("+smart",),
            True,
            ["--sandbox", "--from=json", "--to=html+smart", "-o", "-", "--standalone"],
        ),
    ],
)
def test_convert_sandbox_argv_places_extensions_and_standalone(
    fake_pandoc, reader, writer, extensions, standalone, expected
):
    fake_pandoc.respond(
        **{
            "--list-input-formats": {"stdout": XML_READERS.hex()},
            "--list-output-formats": {"stdout": XML_WRITERS.hex()},
        }
    )
    convert(
        b"input",
        reader=reader,
        writer=writer,
        executable=str(fake_pandoc.executable),
        extensions=extensions,
        standalone=standalone,
    )
    assert fake_pandoc.calls()[-1][0] == expected


@pytest.mark.parametrize(
    ("stdin", "kwargs", "error", "message"),
    [
        ("text", {"reader": "markdown", "writer": "json"}, TypeError, "stdin"),
        (b"", {"reader": "markdown", "writer": "json", "executable": 1}, TypeError, "executable"),
        (
            b"",
            {"reader": "markdown", "writer": "json", "executable": "  "},
            ValueError,
            "executable",
        ),
        (
            b"",
            {"reader": "markdown", "writer": "json", "executable": "bad\x00path"},
            ValueError,
            "executable",
        ),
        (
            b"",
            {"reader": "https://example.test/source", "writer": "json"},
            ValueError,
            "Pandoc",
        ),
        (b"", {"reader": "markdown;another-command", "writer": "json"}, ValueError, "Pandoc"),
        (b"", {"reader": 1, "writer": "json"}, ValueError, "Pandoc"),
        (b"", {"reader": "markdown", "writer": "./writer.lua"}, ValueError, "Pandoc"),
        (b"", {"reader": "markdown", "writer": "pdf"}, ValueError, "not supported"),
        (b"", {"reader": "markdown", "writer": "chunkedhtml"}, ValueError, "not supported"),
        (b"", {"reader": "markdown", "writer": "json", "standalone": 1}, ValueError, "standalone"),
        (
            b"",
            {"reader": "markdown", "writer": "json", "extensions": "+smart"},
            ValueError,
            "extensions",
        ),
        (
            b"",
            {"reader": "markdown", "writer": "json", "extensions": ["+smart"]},
            ValueError,
            "extensions",
        ),
        (
            b"",
            {"reader": "markdown", "writer": "json", "extensions": ("--filter",)},
            ValueError,
            "extensions",
        ),
        (
            b"",
            {"reader": "markdown", "writer": "json", "extensions": (1,)},
            ValueError,
            "extensions",
        ),
        (b"", {"reader": "markdown", "writer": "json", "limits": {}}, TypeError, "limits"),
    ],
)
def test_convert_rejects_invalid_arguments_before_any_process(
    fake_pandoc, stdin, kwargs, error, message
):
    with pytest.raises(error, match=message):
        convert(stdin, **kwargs)
    assert fake_pandoc.calls() == []


@pytest.mark.parametrize(
    ("response", "limits", "message"),
    [
        ({"status": 9, "stderr": b"cannot convert\xff".hex()}, {}, "status 9.*cannot convert"),
        ({"delay": 5}, {"max_time_seconds": 1.0}, "timeout"),
        ({"stdout": (b"x" * 16384).hex()}, {"max_stdout_bytes": 8}, "stdout"),
        ({"stderr": (b"x" * 16384).hex()}, {"max_stderr_bytes": 8}, "stderr"),
    ],
)
def test_convert_reports_process_failures_and_limits(fake_pandoc, response, limits, message):
    fake_pandoc.respond(conversion=response)
    with pytest.raises(PandocConversionError, match=message) as caught:
        convert(
            b"input",
            reader="markdown",
            writer="json",
            executable=str(fake_pandoc.executable),
            limits=PandocLimits(**limits),
        )
    assert isinstance(caught.value, PandocError)
    assert len([call for call in fake_pandoc.calls() if call[0][0] == "--sandbox"]) <= 1


def test_convert_delayed_probe_uses_total_time_budget(fake_pandoc):
    fake_pandoc.respond(**{"--version": {"delay": 5}})
    started = time.monotonic()
    with pytest.raises(PandocUnavailableError, match=r"timeout|time budget"):
        convert(
            b"input",
            reader="markdown",
            writer="json",
            executable=str(fake_pandoc.executable),
            limits=PandocLimits(max_time_seconds=0.4),
        )
    assert time.monotonic() - started < 1.2
    assert not any(call[0][0] == "--sandbox" for call in fake_pandoc.calls())


def test_convert_delayed_conversion_shares_the_observation_deadline(
    conversion_module, fake_pandoc, monkeypatch
):
    # Probe observations consume most of the 1.2s budget, leaving 0.4s for
    # conversion. The process startup cost on a loaded runner must not decide
    # whether the conversion is reached.
    moments = iter((0.0, 0.1, 0.4, 0.5, 0.8))
    calls = []

    def fake_run(executable, argv, stdin, limits):
        calls.append((argv, limits.timeout_seconds))
        if argv == ("--version",):
            return b"pandoc 3.14\n"
        if argv == ("--list-input-formats",):
            return b"markdown\njson\n"
        if argv == ("--list-output-formats",):
            return b"json\n"
        assert argv[0] == "--sandbox"
        return AST_BYTES

    monkeypatch.setattr(conversion_module, "monotonic", lambda: next(moments))
    monkeypatch.setattr(conversion_module, "_run", fake_run)
    result = convert(
        b"input",
        reader="markdown",
        writer="json",
        executable=str(fake_pandoc.executable),
        limits=PandocLimits(max_time_seconds=1.2),
    )
    assert result == PandocResult(content=AST_BYTES, pandoc_version="3.14")
    timeouts = [limit for argv, limit in calls]
    assert timeouts == pytest.approx([1.1, 0.8, 0.7, 0.4])
    assert len([argv for argv, _ in calls if argv[0] == "--sandbox"]) == 1


def test_convert_rejects_conversion_when_probe_consumes_the_budget(
    conversion_module, fake_pandoc, monkeypatch
):
    moments = iter((0.0, 0.1, 0.2, 0.3, 10.0))
    monkeypatch.setattr(conversion_module, "monotonic", lambda: next(moments))
    with pytest.raises(PandocConversionError, match="timeout"):
        convert(
            b"input",
            reader="markdown",
            writer="json",
            executable=str(fake_pandoc.executable),
            limits=PandocLimits(max_time_seconds=1.0),
        )
    assert all("--sandbox" not in call[0] for call in fake_pandoc.calls())
    assert len(fake_pandoc.calls()) == 3


def test_convert_checks_stdin_limit_before_any_process(fake_pandoc):
    with pytest.raises(PandocConversionError, match=r"stdin.*2"):
        convert(
            "é!".encode(),
            reader="markdown",
            writer="json",
            executable=str(fake_pandoc.executable),
            limits=PandocLimits(max_stdin_bytes=2),
        )
    assert fake_pandoc.calls() == []


def test_pandoc_limits_defaults_and_validation():
    limits = PandocLimits()
    assert (
        limits.max_stdin_bytes,
        limits.max_stdout_bytes,
        limits.max_stderr_bytes,
        limits.max_time_seconds,
    ) == (16 * 1024 * 1024, 64 * 1024 * 1024, 1024 * 1024, 30.0)
    for field, value, error, message in (
        ("max_stdin_bytes", True, TypeError, "max_stdin_bytes"),
        ("max_stdin_bytes", 0, ValueError, "max_stdin_bytes"),
        ("max_stdout_bytes", -1, ValueError, "max_stdout_bytes"),
        ("max_stderr_bytes", 0.1, TypeError, "max_stderr_bytes"),
        ("max_time_seconds", 0, ValueError, "timeout_seconds"),
        ("max_time_seconds", float("inf"), ValueError, "timeout_seconds"),
    ):
        with pytest.raises(error, match=message):
            PandocLimits(**{field: value})


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"--version": {"stdout": b"pandoc 2.19\n".hex()}}, "Pandoc 3"),
        ({"--version": {"stdout": b"unrecognized\n".hex()}}, "version"),
        ({"--version": {"stdout": b"\xff".hex()}}, "UTF-8"),
        ({"--list-input-formats": {"stdout": b"".hex()}}, "formats"),
        (
            {"--list-output-formats": {"status": 7, "stderr": b"failed".hex()}},
            "status 7",
        ),
        ({"--version": {"stdout": (b"x" * 65537).hex()}}, "stdout"),
    ],
)
def test_convert_executable_and_version_errors(fake_pandoc, overrides, message):
    fake_pandoc.respond(**overrides)
    with pytest.raises(PandocUnavailableError, match=message):
        convert(
            b"",
            reader="markdown",
            writer="json",
            executable=str(fake_pandoc.executable),
        )
    assert all("--sandbox" not in call[0] for call in fake_pandoc.calls())


@pytest.mark.parametrize(
    ("reader", "writer", "message"),
    [
        ("rst", "json", "reader 'rst'"),
        ("json", "rst", "writer 'rst'"),
    ],
)
def test_convert_requires_observed_reader_and_writer(fake_pandoc, reader, writer, message):
    with pytest.raises(PandocUnavailableError, match=message):
        convert(
            b"input",
            reader=reader,
            writer=writer,
            executable=str(fake_pandoc.executable),
        )
    assert len(fake_pandoc.calls()) == 3
    assert all("--sandbox" not in call[0] for call in fake_pandoc.calls())


def test_convert_xml_endpoint_requires_pandoc_3_8(fake_pandoc):
    fake_pandoc.respond(
        **{
            "--version": {"stdout": b"pandoc 3.7.9\n".hex()},
            "--list-input-formats": {"stdout": b"html\nxml\n".hex()},
            "--list-output-formats": {"stdout": b"xml\ndocx\n".hex()},
        }
    )
    with pytest.raises(PandocUnavailableError, match=r"Pandoc 3\.8"):
        convert(
            b"",
            reader="html",
            writer="xml",
            executable=str(fake_pandoc.executable),
        )
    assert all("--sandbox" not in call[0] for call in fake_pandoc.calls())


@pytest.mark.parametrize(
    ("option", "reported", "message"),
    [
        ("--list-input-formats", b"html\njson\n", "reader 'xml'"),
        ("--list-output-formats", b"json\ndocx\n", "writer 'xml'"),
    ],
)
def test_convert_xml_endpoint_requires_xml_reader_and_writer(
    fake_pandoc, option, reported, message
):
    fake_pandoc.respond(
        **{
            "--version": {"stdout": b"pandoc 3.14\n".hex()},
            "--list-input-formats": {"stdout": b"html\nxml\n".hex()},
            "--list-output-formats": {"stdout": b"xml\ndocx\n".hex()},
            option: {"stdout": reported.hex()},
        }
    )
    with pytest.raises(PandocUnavailableError, match=message):
        convert(
            b"input",
            reader="html",
            writer="xml",
            executable=str(fake_pandoc.executable),
        )
    assert all("--sandbox" not in call[0] for call in fake_pandoc.calls())


def test_convert_xml_endpoint_accepts_newer_major_version(fake_pandoc):
    fake_pandoc.respond(
        **{
            "--version": {"stdout": b"pandoc 4.0\n".hex()},
            "--list-input-formats": {"stdout": b"html\nxml\n".hex()},
            "--list-output-formats": {"stdout": b"xml\ndocx\n".hex()},
        }
    )
    result = convert(
        b"<p>Hello</p>",
        reader="html",
        writer="xml",
        executable=str(fake_pandoc.executable),
    )
    assert result.pandoc_version == "4.0"
    assert result.content == AST_BYTES


def test_convert_reports_missing_and_unusable_executable(fake_pandoc, tmp_path):
    with pytest.raises(PandocUnavailableError, match="no Pandoc executable"):
        convert(b"", reader="markdown", writer="json", executable="definitely-missing-pandoc")
    missing = tmp_path / "missing-pandoc"
    with pytest.raises(PandocUnavailableError, match="was not found"):
        convert(b"", reader="markdown", writer="json", executable=str(missing))
    directory = tmp_path / "pandoc-directory"
    directory.mkdir()
    with pytest.raises(PandocUnavailableError, match="regular file"):
        convert(b"", reader="markdown", writer="json", executable=str(directory))
    not_executable = tmp_path / "plain-pandoc"
    not_executable.write_text("#!/bin/sh\n", encoding="utf-8")
    not_executable.chmod(0o644)
    with pytest.raises(PandocUnavailableError, match="not executable"):
        convert(
            b"",
            reader="markdown",
            writer="json",
            executable=str(not_executable),
        )
    assert fake_pandoc.calls() == []


def test_convert_requires_posix(conversion_module, fake_pandoc, monkeypatch):
    monkeypatch.setattr(conversion_module, "os", SimpleNamespace(name="nt"))
    with pytest.raises(PandocUnavailableError, match="requires POSIX"):
        convert(
            b"",
            reader="markdown",
            writer="json",
            executable=str(fake_pandoc.executable),
        )
    assert fake_pandoc.calls() == []
