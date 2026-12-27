"""Resvg execution contracts: confinement, curated render env, streams, observation.

These focused tests restore the process-boundary contracts alongside the route
and adapter-boundary suites: available-setup refusals never launch a process,
denied confinement and missing executables make exactly one confined attempt
with no unconfined retry, render stdin and argv are fixed and ambient-free,
stream limits map to process limits, cancellation polls the callback, and
version observation times out or refuses unsupported platforms safely.
"""

from __future__ import annotations

import base64
import os
import shlex
import struct
import zlib
from io import BytesIO
from pathlib import Path

import pytest

from pyxsd.catalog import Catalog, CatalogId
from pyxsd.pipeline import (
    AdapterContext,
    AdapterExecutionError,
    BindingView,
    CapabilityUnavailable,
    DocumentProvenance,
    FormatRef,
    PipelineDocument,
    SourceRef,
    TransformInput,
    Validity,
)
from pyxsd.pipeline.documents import ValidatedXdmView
from pyxsd.pipeline.providers import ProviderExecutionContext
from pyxsd.providers import ProviderContext
from pyxsd.providers.local import ProcessCancelledError, ProcessLimitError
from pyxsd_catalog.svg.publication import drawing_from_input
from svg.conftest import (
    FIXTURES,
    PNG_FORMAT,
    RESVG_PROVIDER_ID,
    SCHEMA_ID,
    SVG_FORMAT_ID,
    SVG_PNG_TRANSFORM_ID,
    TESTED_RESVG_RELEASE,
)

BASE64_TYPE = "{http://www.w3.org/2001/XMLSchema}base64Binary"


def _resvg_module():
    import pyxsd_catalog.svg.adapters.resvg as mod

    return mod


def _resvg_record(settings=None):
    from dataclasses import replace

    record = Catalog.discover().get(SVG_PNG_TRANSFORM_ID)
    return replace(record, settings=settings or {})


def _provider_ctx(paths=None, environment=None, timeout=5.0):
    return ProviderContext(
        CatalogId.parse(RESVG_PROVIDER_ID),
        paths=paths or {},
        search_paths=(),
        environment=environment or {},
        probe_timeout=timeout,
        token="resvg-test-token",
    )


def _exec_ctx(
    transport="cli", paths=None, environment=None, budgets=None, output_format=PNG_FORMAT
):
    return ProviderExecutionContext(
        budgets=budgets or {},
        paths=paths or {},
        environment=environment or {},
        output_format=output_format,
        transport=transport,
    )


def _input_for(schema, xml: bytes, label: str = "drawing.svg") -> TransformInput:
    doc = schema.parse(BytesIO(xml), capture_xdm=True)
    xdm = doc.to_xdm()
    provenance = DocumentProvenance(SourceRef(label))
    view = ValidatedXdmView(
        "svg-rng", xdm, provenance, schema_pool=doc.schema, checked_document=doc
    )
    binding = BindingView(
        "svg", doc.root, Validity.VALID, "svg-rng", validated_view=view, bound_document=doc
    )
    pdoc = PipelineDocument(
        (xdm,),
        FormatRef("image/svg+xml", catalog_id=SVG_FORMAT_ID, representation="xdm-document"),
        provenance=provenance,
    )
    return TransformInput(pdoc, {"svg": binding}, {})


def _script(directory: Path, name: str, body: str) -> str:
    script = directory / name
    script.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    script.chmod(0o755)
    return str(script)


def _emit_script(
    directory: Path, name: str, stdout: bytes, *, stderr: bytes = b"", exit_code: int = 0
) -> str:
    parts: list[str] = []
    if stderr:
        err_file = directory / f"{name}.stderr"
        err_file.write_bytes(stderr)
        parts.append(f"/bin/cat {shlex.quote(str(err_file))} >&2")
    if stdout:
        out_file = directory / f"{name}.stdout"
        out_file.write_bytes(stdout)
        parts.append(f"/bin/cat {shlex.quote(str(out_file))}")
    parts.append(f"exit {exit_code}")
    return _script(directory, name, "\n".join(parts))


def _png_chunk(ctype: bytes, body: bytes) -> bytes:
    crc = zlib.crc32(ctype + body) & 0xFFFFFFFF
    return struct.pack(">I", len(body)) + ctype + body + struct.pack(">I", crc)


def _test_png(width: int = 120, height: int = 80) -> bytes:
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(b"\x00" * 6))
        + _png_chunk(b"IEND", b"")
    )


def _binary_bytes(document: PipelineDocument) -> bytes:
    items = document.xdm
    assert len(items) == 1 and items[0].type_name == BASE64_TYPE
    raw = base64.b64decode(items[0].lexical, validate=True)
    assert raw and items[0].value.to_bytes() == raw
    return raw


@pytest.fixture(scope="session")
def bare_schema(svg_cache):
    trusted_catalog = Catalog.discover()
    return trusted_catalog.schema_source(SCHEMA_ID, cache_root=svg_cache).compile(
        extension_policy="off", fresh=True
    )


def test_resvg_render_stdin_curated_env_full_argv_and_workspace_cleanup(
    bare_schema, tmp_path, monkeypatch
):
    mod = _resvg_module()
    png = _test_png()
    fake = _emit_script(tmp_path, "fake-resvg", png, stderr=b"note: benign warning\n")
    monkeypatch.setenv("PYXSD_AMBIENT_SECRET", "top-secret")
    monkeypatch.setenv("HOME", str(tmp_path / "ambient-home"))
    real_run_local = mod.run_local
    captured = []

    def spy_run_local(spec, *, input, limits, cancel=None):
        entries = sorted(path.name for path in spec.workspace.iterdir())
        captured.append((spec, input, limits, cancel, entries))
        return real_run_local(spec, input=input, limits=limits, cancel=cancel)

    monkeypatch.setattr(mod, "run_local", spy_run_local)
    ti = _input_for(bare_schema, (FIXTURES / "shapes.svg").read_bytes(), label="--query-all")
    out = mod.ResvgTransform(cli=fake).transform(ti, AdapterContext("png-step"))

    assert len(captured) == 1
    spec, fed_stdin, _limits, _cancel_arg, entries = captured[0]
    assert fed_stdin == drawing_from_input(ti)
    assert entries == ["cache", "home", "tmp"]  # no staged SVG file or resource dir
    workspace = spec.workspace
    assert not workspace.exists()  # private TemporaryDirectory removed after run
    assert spec.input_mode == "stdin" and spec.enforcement in {"sandbox-exec", "bwrap"}
    sep = spec.argv.index("--")
    inner = tuple(str(part) for part in spec.argv[sep + 1 :])
    assert inner == (
        fake,
        "--skip-system-fonts",
        "--resources-dir",
        str(workspace.resolve()),
        "-w",
        "120",
        "-h",
        "80",
        "-",
        "-c",
    )
    assert set(spec.environment) == {"TMPDIR", "HOME", "XDG_CACHE_HOME", "LANG", "LC_ALL"}
    assert "PYXSD_AMBIENT_SECRET" not in spec.environment and "PATH" not in spec.environment
    assert spec.environment["HOME"] != str(tmp_path / "ambient-home")

    raw = _binary_bytes(out)
    assert raw == png
    assert out.format == PNG_FORMAT and out.format.media_type == "image/png"
    assert out.provenance.parents == (ti.document.provenance,)
    assert out.provenance.action_id == "png-step"
    assert out.provenance.details.get("resvg-version") == TESTED_RESVG_RELEASE
    assert out.provenance.details.get("width") == "120"
    assert out.provenance.details.get("height") == "80"
    assert b"pyxsd" not in raw.lower()


def test_resvg_denied_confinement_and_missing_executable_make_one_confined_attempt(
    bare_schema, tmp_path, monkeypatch
):
    mod = _resvg_module()
    png = _test_png()
    fake = _emit_script(tmp_path, "resvg-ok", png, exit_code=0)
    ti = _input_for(bare_schema, (FIXTURES / "shapes.svg").read_bytes())
    real_run_local = mod.run_local
    calls = []

    def counting_run_local(spec, *, input, limits, cancel=None):
        calls.append((spec, input))
        return real_run_local(spec, input=input, limits=limits, cancel=cancel)

    monkeypatch.setattr(mod, "run_local", counting_run_local)

    with pytest.raises(AdapterExecutionError) as denied:
        mod.ResvgTransform(cli=fake, denied_roots=(str(tmp_path),)).transform(
            ti, AdapterContext("denied")
        )
    assert denied.value.reason == "conversion"
    assert "resvg" in str(denied.value).lower()
    assert len(calls) == 1  # one confined attempt only; zero unconfined retries
    assert Path(calls[0][0].executable).name in {"sandbox-exec", "bwrap"}

    calls.clear()
    missing = str(tmp_path / "not-there")
    with pytest.raises(AdapterExecutionError) as missing_error:
        mod.ResvgTransform(cli=missing).transform(ti, AdapterContext("missing"))
    assert missing_error.value.reason == "conversion"
    assert "exited with status" in str(missing_error.value)
    assert len(calls) == 1
    assert Path(calls[0][0].executable).name in {"sandbox-exec", "bwrap"}
    assert Path(calls[0][0].executable).name != "resvg-ok"


def test_resvg_unavailable_setup_denies_probe_and_transform_without_process(tmp_path, monkeypatch):
    mod = _resvg_module()
    monkeypatch.delenv("PYXSD_RESVG_CLI", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path / "ambient-empty"))
    attempts = []

    def refuse_launch(*args, **kwargs):
        attempts.append((args, kwargs))
        raise AssertionError("process must not launch for unavailable setup")

    monkeypatch.setattr(mod, "run_local", refuse_launch)
    provider = mod.ResvgProvider()
    missing = str(tmp_path / "missing-resvg")
    plain = tmp_path / "nonexec"
    plain.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    plain.chmod(0o644)
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    for paths, env in (
        ({"resvg-cli": missing}, {}),
        ({}, {"PATH": str(empty)}),
        ({"resvg-cli": "relative-resvg"}, {"PATH": ""}),
        ({"resvg-cli": str(plain)}, {"PATH": ""}),
    ):
        probe = provider.probe(_provider_ctx(paths=paths, environment=env))
        assert not probe.available and probe.remediation is not None
        assert probe.remediation.summary and "resvg" in probe.remediation.summary.lower()
        with pytest.raises(CapabilityUnavailable) as caught:
            provider.transform(
                _resvg_record(), resources={}, context=_exec_ctx(paths=paths, environment=env)
            )
        assert caught.value.remediation is not None and caught.value.remediation.summary
    assert attempts == []


def test_resvg_oversized_stdout_limits_and_cancel_poll_callback(bare_schema, tmp_path, monkeypatch):
    mod = _resvg_module()
    ti = _input_for(bare_schema, (FIXTURES / "shapes.svg").read_bytes())
    big = b"x" * 200_000
    big_out = _emit_script(tmp_path, "big-out", big)
    with pytest.raises(AdapterExecutionError) as output_caught:
        mod.ResvgTransform(cli=big_out, limits=mod.ResvgLimits(max_output_bytes=4096)).transform(
            ti, AdapterContext("max-output")
        )
    assert isinstance(output_caught.value.__cause__, ProcessLimitError)

    big_stdout = _emit_script(tmp_path, "big-stdout", big)
    with pytest.raises(AdapterExecutionError) as stdout_caught:
        mod.ResvgTransform(cli=big_stdout, limits=mod.ResvgLimits(max_stdout_bytes=2048)).transform(
            ti, AdapterContext("max-stdout")
        )
    assert isinstance(stdout_caught.value.__cause__, ProcessLimitError)

    sleeper = _script(tmp_path, "cancel-sleeper", "/bin/sleep 5")
    polls = []

    def cancel_later():
        polls.append(1)
        return len(polls) >= 2

    with pytest.raises(AdapterExecutionError) as cancelled:
        mod.ResvgTransform(
            cli=sleeper, limits=mod.ResvgLimits(timeout_seconds=5.0), cancel=cancel_later
        ).transform(ti, AdapterContext("cancel-poll"))
    assert isinstance(cancelled.value.__cause__, ProcessCancelledError)
    assert len(polls) >= 2

    polls_before = len(polls)
    with pytest.raises(AdapterExecutionError) as cancelled_now:
        mod.ResvgTransform(cli=sleeper, cancel=lambda: True).transform(
            ti, AdapterContext("cancel-immediate")
        )
    assert isinstance(cancelled_now.value.__cause__, ProcessCancelledError)
    assert len(polls) == polls_before


def test_observe_version_timeout_and_unsupported_platform(tmp_path, monkeypatch):
    mod = _resvg_module()
    sleeper = _script(tmp_path, "slow-ver", "/bin/sleep 5")
    assert mod.observe_version(cli=sleeper, path_env=None, timeout=0.2) is None
    monkeypatch.setattr(mod, "_platform_name", lambda: "win32")
    with pytest.raises(CapabilityUnavailable):
        mod.observe_version(cli=sleeper, path_env=None, timeout=1.0)


def test_resvg_wrong_version_probe_and_transform_never_render(tmp_path, monkeypatch):
    mod = _resvg_module()
    provider = mod.ResvgProvider()
    version_script = _emit_script(tmp_path, "wrong-ver", b"0.50.0\n")
    host_path = os.environ.get("PATH", "")
    real_run_local = mod.run_local
    calls = []

    def spy_run_local(spec, *, input, limits, cancel=None):
        calls.append(spec)
        return real_run_local(spec, input=input, limits=limits, cancel=cancel)

    monkeypatch.setattr(mod, "run_local", spy_run_local)
    probed = provider.probe(
        _provider_ctx(paths={"resvg-cli": version_script}, environment={"PATH": host_path})
    )
    assert not probed.available and probed.remediation is not None
    assert TESTED_RESVG_RELEASE in probed.remediation.summary
    assert probed.observed_version == "0.50.0"
    assert len(calls) == 1 and calls[0].argv[-1] == "--version"

    calls.clear()
    with pytest.raises(CapabilityUnavailable) as wrong_caught:
        provider.transform(
            _resvg_record(),
            resources={},
            context=_exec_ctx(paths={"resvg-cli": version_script}, environment={"PATH": host_path}),
        )
    assert wrong_caught.value.remediation is not None
    assert TESTED_RESVG_RELEASE in wrong_caught.value.remediation.summary
    assert len(calls) == 1 and calls[0].argv[-1] == "--version"  # never rendered


def test_resvg_absent_confinement_probe_and_transform_never_spawn(tmp_path, monkeypatch):
    mod = _resvg_module()
    exe = _emit_script(tmp_path, "resvg", _test_png())
    monkeypatch.setattr(mod, "_platform_name", lambda: "win32")
    calls = []

    def refuse(*args, **kwargs):
        calls.append(args)
        pytest.fail("resvg must not launch without OS confinement")

    monkeypatch.setattr(mod, "run_local", refuse)
    provider = mod.ResvgProvider()
    probe = provider.probe(_provider_ctx(paths={"resvg-cli": exe}))
    assert not probe.available and probe.remediation is not None
    assert (
        provider.supports_transport("cli", None, _provider_ctx(paths={"resvg-cli": exe})) is False
    )
    with pytest.raises(CapabilityUnavailable) as caught:
        provider.transform(
            _resvg_record(), resources={}, context=_exec_ctx(paths={"resvg-cli": exe})
        )
    assert caught.value.remediation is not None
    assert calls == []
