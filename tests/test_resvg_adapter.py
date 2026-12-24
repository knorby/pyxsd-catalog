"""Selectivity, confinement, budgets and failure handling for the resvg adapter."""

from __future__ import annotations

import base64
import json
import os
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
import textwrap
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest

from pyxsd import Base64Binary
from pyxsd.catalog import TransformRecord
from pyxsd.catalog.ids import CatalogId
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
from pyxsd.providers.local import (
    ProcessCancelledError,
    ProcessLimitError,
    ProcessSpawnError,
    ProcessTimeoutError,
)
from pyxsd.xdm import XdmAtomic
from test_svg_png import (
    BASE64_TYPE,
    CLI_REQUIREMENT_ID,
    FORMAT_ID,
    FORMULA_ID,
    IMPLEMENTATION_ID,
    NS,
    PNG_FORMAT,
    PROFILE_ID,
    PROVIDER_ID,
    TESTED_RESVG_RELEASE,
    TRANSFORM_ID,
    _png_chunk,
    _tested_resvg,
    encode_test_png,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "svg"
REAL_WHICH = shutil.which


def _adapter_mod():
    import pyxsd_catalog.adapters.resvg.adapter as mod

    return mod


def _cli_mod():
    import pyxsd_catalog.adapters.resvg.cli as mod

    return mod


def _pkg():
    import pyxsd_catalog.adapters.resvg as pkg

    return pkg


@pytest.fixture(scope="session")
def svg_cache() -> Path:
    root = Path(tempfile.gettempdir()) / "pyxsd-catalog-svg-test-cache"
    from pyxsd_catalog import svg

    svg.fetch_schema(cache_root=root)
    return root


@pytest.fixture(scope="session")
def bare_schema(svg_cache):
    from pyxsd_catalog import svg

    return svg.compile_schema(cache_root=svg_cache, fresh=True, extension_policy="off")


@pytest.fixture
def clear_resvg_env(monkeypatch):
    monkeypatch.delenv("PYXSD_RESVG_CLI", raising=False)
    return monkeypatch


@pytest.fixture
def run_spy(monkeypatch):
    mod = _cli_mod()
    calls = []
    real = mod.run_local

    def wrapper(spec, *, input, limits, cancel=None):
        entries = sorted(p.name for p in spec.workspace.iterdir())
        calls.append((spec, input, limits, cancel, entries))
        return real(spec, input=input, limits=limits, cancel=cancel)

    monkeypatch.setattr(mod, "run_local", wrapper)
    return calls


def _input_for(schema, xml: bytes, label: str = "drawing.svg") -> TransformInput:
    doc = schema.parse(BytesIO(xml), capture_xdm=True)
    xdm = doc.to_xdm()
    provenance = DocumentProvenance(SourceRef(label))
    view = ValidatedXdmView(
        "svg-rng", xdm, provenance, schema_pool=doc.schema, checked_document=doc
    )
    binding = BindingView(
        "svg",
        doc.root,
        Validity.VALID,
        "svg-rng",
        validated_view=view,
        bound_document=doc,
    )
    fmt = FormatRef("image/svg+xml", catalog_id=f"{NS}/format/svg@1", representation="xdm-document")
    pdoc = PipelineDocument((xdm,), fmt, provenance=provenance)
    return TransformInput(pdoc, {"svg": binding}, {})


def _context(budgets=None, action_id="svg-png") -> AdapterContext:
    return AdapterContext(action_id, budgets=budgets or {})


def _provider_ctx(paths=None, environment=None, timeout=5.0) -> ProviderContext:
    return ProviderContext(
        CatalogId.parse(PROVIDER_ID),
        paths=paths or {},
        search_paths=(),
        environment=environment or {},
        probe_timeout=timeout,
        token="resvg-test-token",
    )


def _exec_ctx(
    transport="cli", paths=None, environment=None, budgets=None, output_format=PNG_FORMAT
) -> ProviderExecutionContext:
    return ProviderExecutionContext(
        budgets=budgets or {},
        paths=paths or {},
        environment=environment or {},
        output_format=output_format,
        transport=transport,
    )


def _record(settings=None) -> TransformRecord:
    return TransformRecord(
        namespace="pyxsd.official",
        name="svg-png-resvg",
        revision="1",
        input="format/svg@1",
        output="format/png@1",
        provider="provider/resvg@adapter-1",
        capability="render.svg.png",
        required_bindings=("svg",),
        settings=settings or {},
    )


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


def _version_script(directory: Path, name: str, version_bytes: bytes) -> str:
    return _emit_script(directory, name, version_bytes)


def _png_item_bytes(document: PipelineDocument) -> bytes:
    assert len(document.xdm) == 1 and isinstance(document.xdm[0], XdmAtomic)
    item = document.xdm[0]
    assert item.type_name == BASE64_TYPE
    assert isinstance(item.value, Base64Binary)
    raw = item.value.to_bytes()
    assert raw and item.lexical == base64.b64encode(raw).decode("ascii")
    return raw


# --- Required selectivity test ---


def test_resvg_mode_is_selective(bare_schema, tmp_path, monkeypatch, clear_resvg_env):
    # 1. Metadata/discovery/preflight/lock require no process and load no provider module.
    script = textwrap.dedent(
        f"""
        import json, subprocess, sys

        blocked_prefixes = (
            "weasyprint", "reportlab", "pandoc",
            "pyxsd_catalog.ubl", "pyxsd_catalog.xrechnung",
            "pyxsd_catalog.pandoc",
            "pyxsd_catalog.adapters.weasyprint", "pyxsd_catalog.adapters.pandoc",
            "pyxsd_catalog.adapters.xrechnung_reportlab",
        )

        class Blocker:
            def find_spec(self, fullname, path=None, target=None):
                if any(fullname == p or fullname.startswith(p + ".") for p in blocked_prefixes):
                    raise AssertionError(f"forbidden dependency import: {{fullname}}")
                return None

        def no_process(*args, **kwargs):
            raise AssertionError("metadata path started a process")

        sys.meta_path.insert(0, Blocker())
        subprocess.Popen = no_process
        subprocess.run = no_process

        from pyxsd.catalog import Catalog, CatalogLock, FormulaPreflight, ResourceCache, VerifiedResourceStore, resolve_formula

        catalog = Catalog.discover()
        for rid in ({PROVIDER_ID!r}, {TRANSFORM_ID!r}, {FORMAT_ID!r}, {CLI_REQUIREMENT_ID!r}, {FORMULA_ID!r}, {IMPLEMENTATION_ID!r}):
            catalog.get(rid)
        resolve_formula(catalog, {FORMULA_ID!r})
        FormulaPreflight(catalog, VerifiedResourceStore(ResourceCache({str(tmp_path / "meta-cache")!r}))).describe({FORMULA_ID!r})
        CatalogLock.create(catalog, {FORMULA_ID!r}, implementation={IMPLEMENTATION_ID!r}).verify(catalog)
        CatalogLock.create(catalog, {PROFILE_ID!r}).verify(catalog)
        assert "pyxsd_catalog.adapters.resvg" not in sys.modules
        assert not any(name.startswith("pyxsd_catalog.adapters") for name in sys.modules)

        import pyxsd_catalog.adapters.resvg as pkg
        assert callable(pkg.provider.probe)
        assert not any(name == "weasyprint" or name.startswith("reportlab") for name in sys.modules)
        print(json.dumps({{"ok": True}}))
        """
    )
    completed = subprocess.run(
        [sys.executable, "-I", "-c", script],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        cwd=tmp_path,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert json.loads(completed.stdout.strip().splitlines()[-1]) == {"ok": True}

    # Also in-process import with import blocker via fresh finder: no unrelated modules.
    before_modules = set(sys.modules)
    pkg = _pkg()
    assert pkg.provider is _adapter_mod().provider
    added = set(sys.modules) - before_modules
    for forbidden in ("weasyprint", "reportlab", "pyxsd_catalog.ubl", "pyxsd_catalog.xrechnung"):
        assert not any(name == forbidden or name.startswith(forbidden + ".") for name in added)
    assert not any(name.startswith("pyxsd_catalog.adapters.pandoc") for name in added)
    assert not any(name.startswith("pyxsd_catalog.adapters.weasyprint") for name in added)

    # 2. Unavailable executable: remediation and no output, and no process ever launched.
    launch_attempts: list[object] = []

    def refuse_launch(*args, **kwargs):
        launch_attempts.append((args, kwargs))
        raise AssertionError("process must not launch for unavailable setup")

    import pyxsd_catalog.adapters.resvg.cli as cli_mod

    real_run_local = cli_mod.run_local
    monkeypatch.setattr(cli_mod, "run_local", refuse_launch)
    provider = pkg.provider if not isinstance(pkg.provider, type) else pkg.provider()
    missing = str(tmp_path / "missing-resvg")

    p_missing = provider.probe(
        _provider_ctx(paths={"resvg-cli": missing}, environment={"PATH": ""})
    )
    assert not p_missing.available and p_missing.remediation is not None
    assert p_missing.remediation.summary and "resvg" in p_missing.remediation.summary.lower()
    assert "PYXSD_RESVG_CLI" in p_missing.remediation.summary or set(
        p_missing.remediation.configuration_keys
    ) == {"provider_paths", "environment"}

    for paths, env in (
        ({"resvg-cli": missing}, {}),
        ({}, {"PATH": str(tmp_path / "empty-bin")}),
        ({"resvg-cli": "relative-resvg"}, {"PATH": ""}),
    ):
        ctx = _exec_ctx(paths=paths, environment=env)
        with pytest.raises(CapabilityUnavailable) as caught:
            provider.transform(_record(), resources={}, context=ctx)
        assert caught.value.remediation is not None and caught.value.remediation.summary
    assert launch_attempts == []

    # Non-executable regular file is denied as an executable choice without launching.
    plain_file = tmp_path / "nonexec"
    plain_file.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    plain_file.chmod(0o644)
    denied = provider.probe(
        _provider_ctx(paths={"resvg-cli": str(plain_file)}, environment={"PATH": ""})
    )
    assert not denied.available and denied.remediation is not None
    assert launch_attempts == []

    # 3. Wrong version (real confined --version probe against fake 0.50.0 executable).
    version_script = _version_script(tmp_path, "wrong-ver", b"0.50.0\n")
    monkeypatch.setattr(cli_mod, "run_local", real_run_local)
    host_path = os.environ.get("PATH", "")
    p_wrong = provider.probe(
        _provider_ctx(paths={"resvg-cli": version_script}, environment={"PATH": host_path})
    )
    assert not p_wrong.available and p_wrong.remediation is not None
    assert TESTED_RESVG_RELEASE in p_wrong.remediation.summary
    assert p_wrong.observed_version == "0.50.0"

    calls = []

    def spy_run_local(spec, *, input, limits, cancel=None):
        calls.append(spec)
        return real_run_local(spec, input=input, limits=limits, cancel=cancel)

    monkeypatch.setattr(cli_mod, "run_local", spy_run_local)
    ctx_wrong = _exec_ctx(paths={"resvg-cli": version_script}, environment={"PATH": host_path})
    with pytest.raises(CapabilityUnavailable) as wrong_caught:
        provider.transform(_record(), resources={}, context=ctx_wrong)
    assert wrong_caught.value.remediation is not None
    assert TESTED_RESVG_RELEASE in wrong_caught.value.remediation.summary
    assert len(calls) == 1 and calls[0].argv[-1] == "--version"  # never rendered

    # 4. Absent confinement: no unconfined probe or render process ever runs.
    calls.clear()
    monkeypatch.setattr(cli_mod, "_platform_name", lambda: "win32")
    p_conf = provider.probe(_provider_ctx(paths={"resvg-cli": version_script}, environment={}))
    assert not p_conf.available and p_conf.remediation is not None
    assert (
        provider.supports_transport("cli", None, _provider_ctx(paths={"resvg-cli": version_script}))
        is False
    )
    with pytest.raises(CapabilityUnavailable) as conf_caught:
        provider.transform(
            _record(),
            resources={},
            context=_exec_ctx(paths={"resvg-cli": version_script}, environment={}),
        )
    assert conf_caught.value.remediation is not None
    assert calls == []  # no unconfined --version and no render attempted

    # 5. Denied execution by confinement profile (denied_roots hides executable): no output, no retry.
    monkeypatch.setattr(cli_mod, "_platform_name", lambda: sys.platform)
    cli_mod_real_run_local = real_run_local

    def count_real(spec, *, input, limits, cancel=None):
        calls.append(spec)
        return cli_mod_real_run_local(spec, input=input, limits=limits, cancel=cancel)

    monkeypatch.setattr(cli_mod, "run_local", count_real)
    import pyxsd_catalog.adapters.resvg.adapter as adapter_mod

    limits = adapter_mod.ResvgLimits()
    transform = adapter_mod.ResvgTransform(
        cli=version_script, limits=limits, denied_roots=(str(tmp_path),)
    )
    with pytest.raises(AdapterExecutionError) as denied_exec:
        transform.transform(
            _input_for(bare_schema, (FIXTURES / "shapes.svg").read_bytes()), _context()
        )
    assert denied_exec.value.reason == "conversion"
    assert "resvg" in str(denied_exec.value).lower()
    assert len(calls) == 1  # one confined attempt only; zero unconfined retries
    assert Path(calls[0].executable).name in {"sandbox-exec", "bwrap"}


# --- Provider package surface and executable selection ---


def test_resvg_package_exports_and_docstrings():
    pkg = _pkg()
    adapter = _adapter_mod()
    cli = _cli_mod()
    assert pkg.provider is adapter.provider
    assert pkg.ResvgProvider is adapter.ResvgProvider
    assert pkg.ResvgTransform is adapter.ResvgTransform
    assert pkg.ResvgLimits is adapter.ResvgLimits
    assert pkg.PNG_FORMAT == adapter.PNG_FORMAT == PNG_FORMAT
    assert pkg.__all__ == adapter.__all__
    assert set(pkg.__all__) == {
        "PNG_FORMAT",
        "ResvgLimits",
        "ResvgProvider",
        "ResvgTransform",
        "provider",
    }
    import types

    for module in (pkg, adapter, cli):
        assert module.__all__ and module.__doc__
        for name in module.__all__:
            obj = getattr(module, name)
            if isinstance(obj, (type, types.FunctionType)):
                assert obj.__doc__
    assert adapter.ResvgTransform.transform.__doc__
    assert adapter.ResvgLimits.__doc__
    assert cli.render_png.__doc__ and ":param " in cli.render_png.__doc__
    assert cli.observe_version.__doc__ and ":param " in cli.observe_version.__doc__
    assert cli.validate_png.__doc__ and ":param " in cli.validate_png.__doc__
    assert cli.resolve_cli.__doc__ and ":param " in cli.resolve_cli.__doc__
    assert cli.build_profile.__doc__ and ":param " in cli.build_profile.__doc__


def test_resolve_cli_precedence_and_host_only_selection(tmp_path, clear_resvg_env, monkeypatch):
    mod = _cli_mod()
    bin_a = tmp_path / "bin-a"
    bin_b = tmp_path / "bin-b"
    bin_a.mkdir()
    bin_b.mkdir()
    exe_a = _script(bin_a, "resvg", "exit 0")
    exe_b = _script(bin_b, "resvg", "exit 0")
    path_env = {"PATH": str(bin_b)}

    # Explicit resvg-cli path wins over resvg path, env and PATH.
    assert (
        mod.resolve_cli(
            {"resvg-cli": exe_a, "resvg": exe_b}, {**path_env, "PYXSD_RESVG_CLI": exe_b}
        )
        == exe_a
    )
    # Secondary path key resvg is honored when resvg-cli is absent.
    assert mod.resolve_cli({"resvg": exe_a}, {**path_env}) == exe_a
    # Configured env slice wins over parent os.environ and PATH.
    monkeypatch.setenv("PYXSD_RESVG_CLI", exe_b)
    assert mod.resolve_cli({}, {"PYXSD_RESVG_CLI": exe_a, **path_env}) == exe_a
    assert mod.resolve_cli({}, path_env) == exe_b
    # Parent os.environ PYXSD_RESVG_CLI is used only when slices omit it.
    monkeypatch.setenv("PYXSD_RESVG_CLI", exe_a)
    assert mod.resolve_cli({}, path_env) == exe_a

    # Present-but-invalid explicit settings block fallback (never silently pick another binary).
    for bad in ("relative/resvg", str(bin_a), str(tmp_path / "missing"), "", 123):
        assert mod.resolve_cli({"resvg-cli": bad}, path_env) is None
        assert mod.resolve_cli({"resvg": bad}, path_env) is None
        assert mod.resolve_cli({}, {"PYXSD_RESVG_CLI": bad, **path_env}) is None
    monkeypatch.setenv("PYXSD_RESVG_CLI", "relative/bad")
    assert mod.resolve_cli({}, path_env) is None
    monkeypatch.delenv("PYXSD_RESVG_CLI")

    # PATH search only: parent PATH is not used when environment supplies PATH.
    assert mod.resolve_cli({}, {"PATH": str(tmp_path / "empty")}) is None
    assert mod.resolve_cli({}, {"PATH": ""}) is None
    assert mod.resolve_cli({}, {"PATH": 123}) is None
    monkeypatch.setattr(mod.shutil, "which", lambda name, path=None: "relative/resvg")
    assert mod.resolve_cli({}, {"PATH": str(bin_b)}) is None
    monkeypatch.setattr(mod.shutil, "which", lambda name, path=None: None)
    assert mod.resolve_cli({}, {"PATH": str(bin_b)}) is None

    # Executable in current working directory is never selected: only configured PATH is searched.
    monkeypatch.setattr(mod.shutil, "which", REAL_WHICH)
    work_cwd = tmp_path / "cwd"
    work_cwd.mkdir()
    cwd_resvg = _script(work_cwd, "resvg", "exit 99")
    assert cwd_resvg != os.path.abspath(str(bin_b / "resvg"))
    monkeypatch.chdir(work_cwd)
    assert mod.resolve_cli({}, {"PATH": str(bin_b)}) == os.path.abspath(str(bin_b / "resvg"))
    # Ambient parent PATH pointing at cwd is only used when environment omits PATH;
    # explicitly configured PATH never consults ambient parent PATH.
    monkeypatch.setenv("PATH", str(work_cwd))
    assert mod.resolve_cli({}, {"PATH": str(bin_b)}) == os.path.abspath(str(bin_b / "resvg"))


def test_path_env_branches(monkeypatch):
    mod = _cli_mod()
    monkeypatch.setenv("PATH", "/ambient/path")
    assert mod._path_env({"PATH": "/given"}) == "/given"
    assert mod._path_env({"PATH": None}) is None
    assert mod._path_env({}) == "/ambient/path"
    monkeypatch.delenv("PATH", raising=False)
    assert mod._path_env({}) is None


# --- ResvgLimits, provider modes, settings and budgets ---


def _limit_names() -> tuple[str, ...]:
    return (
        "max_input_bytes",
        "max_output_bytes",
        "max_stdout_bytes",
        "max_stderr_bytes",
        "max_pixels",
        "max_dimension",
        "max_aspect_ratio",
    )


@pytest.mark.parametrize("field_name", sorted(_limit_names()))
def test_resvg_limits_integer_fields_reject_bad_values(field_name):
    mod = _adapter_mod()
    with pytest.raises(TypeError):
        mod.ResvgLimits(**{field_name: True})
    with pytest.raises(TypeError):
        mod.ResvgLimits(**{field_name: "12"})
    with pytest.raises(ValueError):
        mod.ResvgLimits(**{field_name: 0})
    with pytest.raises(ValueError):
        mod.ResvgLimits(**{field_name: -5})
    ok = mod.ResvgLimits(**{field_name: 10})
    assert getattr(ok, field_name) == 10


@pytest.mark.parametrize("bad", [True, "soon", 0, -1.5, float("inf"), float("nan"), 10**400])
def test_resvg_limits_timeout_rejects_bad_values(bad):
    mod = _adapter_mod()
    with pytest.raises((TypeError, ValueError)):
        mod.ResvgLimits(timeout_seconds=bad)


def test_resvg_limits_timeout_accepts_int_and_float():
    mod = _adapter_mod()
    assert mod.ResvgLimits(timeout_seconds=5).timeout_seconds == 5.0
    assert mod.ResvgLimits(timeout_seconds=0.25).timeout_seconds == 0.25


def test_provider_transform_transport_output_settings_and_tightening():
    mod = _adapter_mod()
    provider = mod.provider if not isinstance(mod.provider, type) else mod.provider()
    real_resvg = _tested_resvg()

    for transport in (None, "in-process", "runner"):
        with pytest.raises(CapabilityUnavailable) as caught:
            provider.transform(_record(), resources={}, context=_exec_ctx(transport=transport))
        assert caught.value.remediation is not None

    for fmt in (
        FormatRef("application/pdf", representation="binary"),
        FormatRef("image/png", representation="xdm-document"),
    ):
        with pytest.raises(AdapterExecutionError) as bad_fmt:
            provider.transform(_record(), resources={}, context=_exec_ctx(output_format=fmt))
        assert bad_fmt.value.reason == "shape"

    # Record settings allow only 'limits' with ResvgLimits fields; never executable or flags.
    for bad_settings in (
        {"extra_args": ["--query-all"]},
        {"executable": "/tmp/evil"},
        {"limits": "not-a-table"},
        {"limits": {"unknown_limit": 5}},
        {"limits": {"timeout_seconds": "soon"}},
        {"limits": {"max_pixels": -3}},
        {"limits": {"max_output_bytes": 1.5}},
    ):
        with pytest.raises(AdapterExecutionError) as bad_s:
            provider.transform(_record(bad_settings), resources={}, context=_exec_ctx())
        assert bad_s.value.reason == "shape"

    for bad_budgets in ({"max_output_bytes": "bad"}, {"max_output_bytes": 0}, {"max_pixels": -2}):
        with pytest.raises(AdapterExecutionError):
            provider.transform(_record(), resources={}, context=_exec_ctx(budgets=bad_budgets))

    # Provider limits win over looser host budgets; tighter host budgets tighten them.
    tighter_host = provider.transform(
        _record({"limits": {"max_output_bytes": 5_000_000, "timeout_seconds": 12}}),
        resources={},
        context=_exec_ctx(
            paths={"resvg-cli": real_resvg},
            budgets={"max_output_bytes": 2_000_000, "timeout_seconds": 30, "unrelated": 0},
            output_format=None,
        ),
    )
    assert isinstance(tighter_host, mod.ResvgTransform)
    assert tighter_host.limits.max_output_bytes == 2_000_000
    assert tighter_host.limits.timeout_seconds == 12.0
    assert tighter_host.output_format == PNG_FORMAT

    custom_png = FormatRef("image/png", catalog_id=FORMAT_ID, representation="binary")
    custom = provider.transform(
        _record(),
        resources={},
        context=_exec_ctx(paths={"resvg-cli": real_resvg}, output_format=custom_png),
    )
    assert custom.output_format is custom_png


def test_supports_transport_context_and_confinement(monkeypatch, tmp_path):
    mod = _cli_mod()
    amod = _adapter_mod()
    provider = amod.ResvgProvider()
    exe = _script(tmp_path, "resvg", "exit 0")
    real_path = os.environ.get("PATH", "")

    assert provider.supports_transport("in-process", None) is False
    assert provider.supports_transport("runner", None, _provider_ctx()) is False
    monkeypatch.delenv("PYXSD_RESVG_CLI", raising=False)
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    monkeypatch.setenv("PATH", str(empty_bin))
    assert provider.supports_transport("cli", None) is False  # context=None branch
    assert provider.supports_transport("cli", None, None) is False
    assert (
        provider.supports_transport(
            "cli", None, _provider_ctx(environment={"PATH": str(empty_bin)})
        )
        is False
    )

    # No process started by supports_transport.
    import pyxsd_catalog.adapters.resvg.cli as cli_mod

    monkeypatch.setattr(
        cli_mod,
        "run_local",
        lambda *a, **k: pytest.fail("supports_transport must not start a process"),
    )
    assert (
        provider.supports_transport(
            "cli", None, _provider_ctx(paths={"resvg-cli": exe}, environment={"PATH": real_path})
        )
        is True
    )

    # Platform confinement branches.
    assert mod._check_confinement(real_path)[0] in ("sandbox-exec", "bwrap")
    monkeypatch.setattr(mod, "_platform_name", lambda: "darwin")
    monkeypatch.setattr(mod, "_SANDBOX_EXEC", str(tmp_path / "absent-sandbox-exec"))
    with pytest.raises(CapabilityUnavailable) as d_conf:
        mod._check_confinement(real_path)
    assert d_conf.value.remediation is not None

    monkeypatch.setattr(mod, "_platform_name", lambda: "linux")
    fake_bwrap = _script(tmp_path, "bwrap", "exit 0")
    monkeypatch.setattr(
        mod.shutil, "which", lambda name, path=None: fake_bwrap if name == "bwrap" else None
    )
    kind, bpath = mod._check_confinement(real_path)
    assert kind == "bwrap" and bpath == os.path.abspath(fake_bwrap)
    assert mod._lookup_path(None) == os.environ.get("PATH")
    assert mod._lookup_path("/explicit") == "/explicit"
    mod._check_confinement(None)  # exercises _lookup_path(None) in bwrap lookup
    monkeypatch.setattr(mod.shutil, "which", lambda name, path=None: None)
    with pytest.raises(CapabilityUnavailable):
        mod._check_confinement(real_path)
    monkeypatch.setattr(mod, "_lookup_path", lambda value: "")
    with pytest.raises(CapabilityUnavailable):
        mod._check_confinement(None)

    monkeypatch.setattr(mod, "_platform_name", lambda: "freebsd13")
    monkeypatch.setattr(mod, "_lookup_path", lambda value: value or "")
    with pytest.raises(CapabilityUnavailable):
        mod._check_confinement(real_path)


# --- Confinement profile and version probe ---


def test_build_profile_sandbox_and_bwrap_and_escape(tmp_path):
    mod = _cli_mod()
    workspace = tmp_path / "ws with space"
    workspace.mkdir()
    denied = (str(tmp_path / "secret-a"), str(tmp_path / "secret-b"))

    sb = mod.build_profile(
        workspace=workspace,
        kind="sandbox-exec",
        executable="/usr/bin/sandbox-exec",
        denied_roots=denied,
    )
    assert sb.kind == "sandbox-exec" and sb.network is False and sb.environment == {}
    assert sb.argv_prefix[0] == "/usr/bin/sandbox-exec" and sb.argv_prefix[1] == "-p"
    assert sb.argv_prefix[-1] == "--"
    text = sb.argv_prefix[2]
    assert "(deny network*)" in text and "(allow file-read*)" in text
    assert str(workspace.resolve()) in text and all(root in text for root in denied)
    assert sb.write_roots == (str(workspace.resolve()),) and sb.denied_roots == tuple(
        str(Path(r).resolve()) for r in denied
    )

    sb_none = mod.build_profile(
        workspace=workspace, kind="sandbox-exec", executable="/usr/bin/sandbox-exec"
    )
    assert "(deny network*)" in sb_none.argv_prefix[2]

    bw = mod.build_profile(
        workspace=workspace, kind="bwrap", executable="/usr/bin/bwrap", denied_roots=denied
    )
    assert bw.kind == "bwrap" and bw.network is False
    argv = bw.argv_prefix
    assert argv[0] == "/usr/bin/bwrap" and argv[-1] == "--" and "--unshare-net" in argv
    assert argv.count("--tmpfs") == 2 and "--ro-bind" in argv and str(workspace.resolve()) in argv
    bw_none = mod.build_profile(
        workspace=workspace, kind="bwrap", executable="/usr/bin/bwrap", denied_roots=()
    )
    assert "--tmpfs" not in bw_none.argv_prefix

    with pytest.raises(ValueError):
        mod.build_profile(workspace=workspace, kind="chroot", executable="/usr/sbin/chroot")
    with pytest.raises(ValueError):
        mod.build_profile(
            workspace=workspace,
            kind="sandbox-exec",
            executable="/usr/bin/sandbox-exec",
            denied_roots=("relative/root",),
        )
    escaped = mod._sbpl_escape('a"b\\c\n\r\td')
    assert escaped == 'a\\"b\\\\c\\n\\r\\td'


@pytest.mark.parametrize(
    ("name", "stdout", "exit_code", "expected"),
    [
        ("ok", b"0.51.0\n", 0, "0.51.0"),
        ("ok_no_nl", b"0.51.0", 0, "0.51.0"),
        ("nonzero", b"0.51.0\n", 3, None),
        ("non_utf8", b"\xff\xfe\n", 0, None),
        ("prefixed", b"resvg 0.51.0\n", 0, None),
        ("two_part", b"0.51\n", 0, None),
        ("extra_lines", b"0.51.0\nextra\n", 0, None),
        ("blank", b"\n", 0, None),
        ("huge", b"9" * 100_000 + b".1.0\n", 0, None),
    ],
)
def test_observe_version_outputs_and_limits(tmp_path, name, stdout, exit_code, expected):
    mod = _cli_mod()
    script = _emit_script(tmp_path, name, stdout, exit_code=exit_code)
    observed = mod.observe_version(cli=script, path_env=None, timeout=5.0)
    assert observed == expected


def test_observe_version_timeout_and_confinement(tmp_path, monkeypatch):
    mod = _cli_mod()
    sleeper = _script(tmp_path, "slow-ver", "/bin/sleep 5")
    assert mod.observe_version(cli=sleeper, path_env=None, timeout=0.2) is None

    monkeypatch.setattr(mod, "_platform_name", lambda: "win32")
    with pytest.raises(CapabilityUnavailable):
        mod.observe_version(cli=sleeper, path_env=None, timeout=1.0)


# --- ResvgTransform invocation, budgets, failures ---


def test_transform_fixed_argv_stdin_curated_env_and_base64(
    bare_schema, tmp_path, run_spy, monkeypatch
):
    adapter = _adapter_mod()
    from pyxsd_catalog.svg.publication import drawing_from_input

    png = encode_test_png(120, 80, (255, 0, 0, 255), filter_kind=0)
    fake = _emit_script(tmp_path, "fake-resvg", png, stderr=b"note: benign warning\n")
    monkeypatch.setenv("PYXSD_AMBIENT_SECRET", "top-secret")
    monkeypatch.setenv("HOME", str(tmp_path / "ambient-home"))

    xml = (FIXTURES / "shapes.svg").read_bytes()
    ti = _input_for(bare_schema, xml, label="--query-all")
    transform = adapter.ResvgTransform(cli=fake)
    out = transform.transform(ti, _context(action_id="png-step"))

    assert len(run_spy) == 1
    spec, fed_stdin, _limits, _cancel_arg, entries = run_spy[0]
    assert fed_stdin == drawing_from_input(ti)
    assert entries == ["cache", "home", "tmp"]  # no staged SVG file or resource dir
    ws = spec.workspace
    assert not ws.exists()  # private TemporaryDirectory removed after run
    assert spec.input_mode == "stdin" and spec.enforcement in {"sandbox-exec", "bwrap"}
    sep = spec.argv.index("--")
    inner = spec.argv[sep + 1 :]
    assert inner == (
        fake,
        "--skip-system-fonts",
        "--resources-dir",
        str(ws.resolve()),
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

    raw = _png_item_bytes(out)
    assert raw == png
    assert out.format == PNG_FORMAT and out.format.media_type == "image/png"
    assert out.provenance.parents == (ti.document.provenance,)
    assert out.provenance.action_id == "png-step"
    assert out.provenance.details.get("resvg-version") == TESTED_RESVG_RELEASE
    assert out.provenance.details.get("width") == "120"
    assert out.provenance.details.get("height") == "80"
    assert b"pyxsd" not in raw.lower()


def test_transform_real_resvg_direct_standalone(bare_schema, tmp_path, run_spy):
    adapter = _adapter_mod()
    real_resvg = _tested_resvg()
    xml = (FIXTURES / "shapes.svg").read_bytes()
    ti = _input_for(bare_schema, xml)
    transform = adapter.ResvgTransform(cli=real_resvg, path_env=os.environ.get("PATH"))
    out = transform.transform(ti, _context())
    raw = _png_item_bytes(out)
    assert raw.startswith(b"\x89PNG\r\n\x1a\n")
    from test_svg_png import decode_png

    decoded = decode_png(raw)
    assert (decoded.width, decoded.height) == (120, 80)
    assert decoded.pixel(10, 10) == (255, 0, 0, 255)
    assert decoded.pixel(90, 40) == (0, 0, 255, 255)
    assert len(run_spy) == 1


def test_transform_budget_tightening_and_rejection(bare_schema, tmp_path, run_spy, monkeypatch):
    adapter = _adapter_mod()
    mod = _cli_mod()
    png = encode_test_png(120, 80, (255, 0, 0, 255), filter_kind=0)
    fake = _emit_script(tmp_path, "png-ok", png)

    # Host budgets tighter than provider limits win; looser host budgets never loosen provider limits.
    base_limits = adapter.ResvgLimits(
        timeout_seconds=10.0,
        max_output_bytes=100_000,
        max_stdout_bytes=90_000,
        max_stderr_bytes=50_000,
    )
    transform = adapter.ResvgTransform(cli=fake, limits=base_limits)
    ti = _input_for(bare_schema, (FIXTURES / "shapes.svg").read_bytes())

    # Use spy that returns valid PNG without executing to inspect limits cleanly, or real execution.
    calls = []
    real_run = mod.run_local

    def inspect_limits(spec, *, input, limits, cancel=None):
        calls.append((spec, limits))
        return real_run(spec, input=input, limits=limits, cancel=cancel)

    monkeypatch.setattr(mod, "run_local", inspect_limits)
    out = transform.transform(
        ti,
        _context(
            budgets={
                "timeout_seconds": 3,
                "max_output_bytes": 50_000,
                "max_stderr_bytes": 100_000,
                "unrelated_budget": 7,
            }
        ),
    )
    assert _png_item_bytes(out) == png
    _spec, seen_limits = calls[-1]
    assert seen_limits.timeout_seconds == 3.0
    assert seen_limits.max_stdout_bytes == 50_000  # min(max_stdout=90k, max_output=50k)
    assert seen_limits.max_stderr_bytes == 50_000  # provider 50k tighter than host 100k

    # Zero host output budget is invalid and stops before any process launch.
    before = len(calls)
    with pytest.raises(AdapterExecutionError) as zero_b:
        transform.transform(ti, _context(budgets={"max_output_bytes": 0}))
    assert zero_b.value.reason == "shape" and len(calls) == before


def test_viewport_and_input_budgets_fail_before_launch(bare_schema, tmp_path, run_spy):
    adapter = _adapter_mod()
    ti = _input_for(bare_schema, (FIXTURES / "shapes.svg").read_bytes())

    # max_input_bytes below serialized static drawing size.
    with pytest.raises(AdapterExecutionError) as too_in:
        adapter.ResvgTransform(
            cli="unused", limits=adapter.ResvgLimits(max_input_bytes=10)
        ).transform(ti, _context())
    assert too_in.value.reason == "shape" and run_spy == []

    # Viewport width rounding below one pixel (0.1 px is valid in T22 static boundary).
    tiny_svg = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="0.1" height="80">'
        b'<rect width="1" height="1"/></svg>'
    )
    with pytest.raises(AdapterExecutionError) as tiny_w:
        adapter.ResvgTransform(cli="unused").transform(
            _input_for(bare_schema, tiny_svg), _context()
        )
    assert tiny_w.value.reason == "shape" and run_spy == []

    # max_dimension smaller than selected width/height (each side).
    with pytest.raises(AdapterExecutionError):
        adapter.ResvgTransform(
            cli="unused", limits=adapter.ResvgLimits(max_dimension=100)
        ).transform(ti, _context())
    tall_svg = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="80" height="120">'
        b'<rect width="1" height="1"/></svg>'
    )
    with pytest.raises(AdapterExecutionError):
        adapter.ResvgTransform(
            cli="unused", limits=adapter.ResvgLimits(max_dimension=100)
        ).transform(_input_for(bare_schema, tall_svg), _context())
    assert run_spy == []

    # Explicit small max_pixels and default max_pixels on 16384x16384 (T22 max viewport).
    with pytest.raises(AdapterExecutionError):
        adapter.ResvgTransform(cli="unused", limits=adapter.ResvgLimits(max_pixels=1000)).transform(
            ti, _context()
        )
    huge_svg = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="16384" height="16384">'
        b'<rect width="1" height="1"/></svg>'
    )
    with pytest.raises(AdapterExecutionError):
        adapter.ResvgTransform(cli="unused").transform(
            _input_for(bare_schema, huge_svg), _context()
        )
    assert run_spy == []

    # Extreme aspect ratios (wide and tall) rejected before launch.
    with pytest.raises(AdapterExecutionError):
        adapter.ResvgTransform(
            cli="unused", limits=adapter.ResvgLimits(max_aspect_ratio=1)
        ).transform(ti, _context())
    with pytest.raises(AdapterExecutionError):
        adapter.ResvgTransform(
            cli="unused", limits=adapter.ResvgLimits(max_aspect_ratio=1)
        ).transform(_input_for(bare_schema, tall_svg), _context())
    assert run_spy == []

    # Huge dimensions beyond machine word size (multiplication/overflow class) via helper.
    limits = adapter.ResvgLimits()
    for w, h in ((10**80, 10**80), (10**80, 1), (1, 10**80), (0, 10), (-3, 5), (5, 0)):
        with pytest.raises(AdapterExecutionError):
            adapter._check_viewport(w, h, limits)


def test_input_boundary_failures_before_process(bare_schema, tmp_path, run_spy):
    adapter = _adapter_mod()
    xml = (FIXTURES / "shapes.svg").read_bytes()
    with pytest.raises(TypeError):
        adapter.ResvgTransform(cli="unused").transform(object(), _context())

    plain_doc = _input_for(bare_schema, xml).document
    with pytest.raises(AdapterExecutionError):
        adapter.ResvgTransform(cli="unused").transform(
            TransformInput(plain_doc, {}, {}), _context()
        )

    xml_lang = (
        b'<svg xmlns="http://www.w3.org/2000/svg" xml:lang="en" width="120" height="80">'
        b'<rect width="10" height="10"/></svg>'
    )
    for bad_xml in (xml_lang, (FIXTURES / "cycle.svg").read_bytes()):
        with pytest.raises(AdapterExecutionError) as static_fail:
            adapter.ResvgTransform(cli="unused").transform(
                _input_for(bare_schema, bad_xml), _context()
            )
        assert static_fail.value.reason == "shape"
    assert run_spy == []  # static/grammar boundary refused before any process launch


def test_process_nonzero_exit_and_stderr(bare_schema, tmp_path, run_spy):
    adapter = _adapter_mod()
    fake = _emit_script(
        tmp_path, "fail3", b"partial junk", stderr=b"fatal render error", exit_code=4
    )
    ti = _input_for(bare_schema, (FIXTURES / "shapes.svg").read_bytes())
    with pytest.raises(AdapterExecutionError) as caught:
        adapter.ResvgTransform(cli=fake).transform(ti, _context())
    assert caught.value.reason == "conversion"
    assert "4" in str(caught.value) and "fatal render error" in str(caught.value)
    assert len(run_spy) == 1
    spec = run_spy[0][0]
    assert spec.enforcement in {"sandbox-exec", "bwrap"}
    assert Path(spec.executable).name in {"sandbox-exec", "bwrap"}


def test_process_timeout(bare_schema, tmp_path, run_spy):
    adapter = _adapter_mod()
    sleeper = _script(tmp_path, "sleeper", "/bin/sleep 5")
    ti = _input_for(bare_schema, (FIXTURES / "shapes.svg").read_bytes())
    with pytest.raises(AdapterExecutionError) as caught:
        adapter.ResvgTransform(
            cli=sleeper, limits=adapter.ResvgLimits(timeout_seconds=0.2)
        ).transform(ti, _context())
    assert isinstance(caught.value.__cause__, ProcessTimeoutError)
    assert len(run_spy) == 1


def test_process_cancellation(bare_schema, tmp_path, run_spy):
    adapter = _adapter_mod()
    sleeper = _script(tmp_path, "cancel-sleeper", "/bin/sleep 5")
    ti = _input_for(bare_schema, (FIXTURES / "shapes.svg").read_bytes())
    polls = []

    def cancel_later():
        polls.append(1)
        return len(polls) >= 2

    with pytest.raises(AdapterExecutionError) as caught:
        adapter.ResvgTransform(
            cli=sleeper, limits=adapter.ResvgLimits(timeout_seconds=5.0), cancel=cancel_later
        ).transform(ti, _context())
    assert isinstance(caught.value.__cause__, ProcessCancelledError)
    assert polls  # callback really polled

    with pytest.raises(AdapterExecutionError) as caught_now:
        adapter.ResvgTransform(cli=sleeper, cancel=lambda: True).transform(ti, _context())
    assert isinstance(caught_now.value.__cause__, ProcessCancelledError)
    assert len(run_spy) == 2


def test_oversized_stdout_and_stderr_streams(bare_schema, tmp_path, run_spy):
    adapter = _adapter_mod()
    ti = _input_for(bare_schema, (FIXTURES / "shapes.svg").read_bytes())
    big = b"x" * 200_000
    big_out = _emit_script(tmp_path, "big-out", big)
    with pytest.raises(AdapterExecutionError) as out_caught:
        adapter.ResvgTransform(
            cli=big_out, limits=adapter.ResvgLimits(max_output_bytes=4096)
        ).transform(ti, _context())
    assert isinstance(out_caught.value.__cause__, ProcessLimitError)

    big_stdout_only = _emit_script(tmp_path, "big-out2", big)
    with pytest.raises(AdapterExecutionError) as out_caught2:
        adapter.ResvgTransform(
            cli=big_stdout_only, limits=adapter.ResvgLimits(max_stdout_bytes=2048)
        ).transform(ti, _context())
    assert isinstance(out_caught2.value.__cause__, ProcessLimitError)

    big_err = _emit_script(tmp_path, "big-err", b"", stderr=big, exit_code=0)
    with pytest.raises(AdapterExecutionError) as err_caught:
        adapter.ResvgTransform(
            cli=big_err, limits=adapter.ResvgLimits(max_stderr_bytes=1024)
        ).transform(ti, _context())
    assert isinstance(err_caught.value.__cause__, ProcessLimitError)
    assert len(run_spy) == 3


def test_spawn_failure_no_unconfined_retry(bare_schema, tmp_path, run_spy):
    adapter = _adapter_mod()
    missing = str(tmp_path / "not-there")
    ti = _input_for(bare_schema, (FIXTURES / "shapes.svg").read_bytes())
    # Missing executable inside the confinement wrapper fails confined (exit nonzero), never unconfined.
    with pytest.raises(AdapterExecutionError) as caught:
        adapter.ResvgTransform(cli=missing).transform(ti, _context())
    assert caught.value.reason == "conversion" and "exited with status" in str(caught.value)
    assert len(run_spy) == 1
    assert Path(run_spy[0][0].executable).name in {"sandbox-exec", "bwrap"}


def test_process_spawn_error_cause(bare_schema, tmp_path, monkeypatch):
    adapter = _adapter_mod()
    cli_mod = _cli_mod()

    def raise_spawn(spec, *, input, limits, cancel=None):
        assert spec.enforcement in {"sandbox-exec", "bwrap"}
        raise ProcessSpawnError("simulated spawn denial")

    monkeypatch.setattr(cli_mod, "run_local", raise_spawn)
    ti = _input_for(bare_schema, (FIXTURES / "shapes.svg").read_bytes())
    with pytest.raises(AdapterExecutionError) as caught:
        adapter.ResvgTransform(cli=str(tmp_path / "bin")).transform(ti, _context())
    assert isinstance(caught.value.__cause__, ProcessSpawnError)


def _load_script_module(name: str, script_name: str):
    import importlib.util

    script = Path(__file__).resolve().parents[1] / "scripts" / script_name
    spec = importlib.util.spec_from_file_location(name, script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(name, None)
    return module


def test_harness_require_resvg_precedence_and_digest_fail_closed(tmp_path, monkeypatch):
    mod = _load_script_module("t23_harness_resvg", "test_installed_wheel.py")
    real_resvg = _tested_resvg()
    resvg_dir = str(Path(real_resvg).parent)

    # Explicit PYXSD_RESVG_CLI wins over PATH (matching adapter precedence).
    env_override = {"PYXSD_RESVG_CLI": real_resvg, "PATH": str(tmp_path / "empty-bin")}
    assert mod.require_resvg(env_override) == os.path.abspath(real_resvg)
    # PATH lookup is used when PYXSD_RESVG_CLI is absent.
    assert mod.require_resvg({"PATH": resvg_dir}) == os.path.abspath(real_resvg)

    # Missing / directory candidate fails cleanly.
    with pytest.raises(ValueError, match="is required on PATH"):
        mod.require_resvg({"PYXSD_RESVG_CLI": "", "PATH": str(tmp_path / "empty-bin")})
    with pytest.raises(ValueError, match="is required on PATH"):
        mod.require_resvg({"PYXSD_RESVG_CLI": str(tmp_path)})

    # Platform-independent digest mismatch: pin key forced to a mapped entry via module
    # globals (never global sys.platform), dummy executable has arbitrary bytes, and
    # version subprocess is never reached. PYXSD_RESVG_CLI also beats a valid PATH binary.
    dummy = tmp_path / "untrusted-resvg"
    dummy.write_bytes(b"not the pinned binary bytes")
    dummy.chmod(0o755)
    monkeypatch.setattr(mod, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(mod, "platform", SimpleNamespace(machine=lambda: "arm64"))
    version_calls = []
    fake_subprocess = SimpleNamespace(
        check_output=lambda *a, **k: version_calls.append((a, k)) or "0.51.0"
    )
    monkeypatch.setattr(mod, "subprocess", fake_subprocess)
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        mod.require_resvg({"PYXSD_RESVG_CLI": str(dummy), "PATH": resvg_dir})
    assert version_calls == []

    # With matching expected digest mapping value, version check runs and rejects wrong output.
    import hashlib

    digest = hashlib.sha256(dummy.read_bytes()).hexdigest()
    monkeypatch.setitem(mod.RESVG_BINARY_SHA256, "darwin-arm64", digest)
    fake_subprocess_version_bad = SimpleNamespace(check_output=lambda *a, **k: "0.50.0\n")
    monkeypatch.setattr(mod, "subprocess", fake_subprocess_version_bad)
    with pytest.raises(ValueError, match=r"resvg 0\.51\.0 is required \(found '0\.50\.0'\)"):
        mod.require_resvg({"PYXSD_RESVG_CLI": str(dummy), "PATH": resvg_dir})


@pytest.mark.parametrize(
    ("fake_platform", "machine"),
    [("linux", "aarch64"), ("linux", "arm64"), ("darwin", "i386"), ("win32", "amd64")],
)
def test_harness_require_resvg_unmapped_platform_fails_without_version_process(
    tmp_path, monkeypatch, fake_platform, machine
):
    mod = _load_script_module("t23_harness_unmapped", "test_installed_wheel.py")
    exe = tmp_path / "resvg-fake"
    exe.write_bytes(b"#!/bin/sh\n")
    exe.chmod(0o755)
    monkeypatch.setattr(mod, "sys", SimpleNamespace(platform=fake_platform))
    monkeypatch.setattr(mod, "platform", SimpleNamespace(machine=lambda: machine))

    def forbidden_version(*args, **kwargs):
        raise AssertionError("version subprocess must not run for unmapped platform")

    monkeypatch.setattr(mod, "subprocess", SimpleNamespace(check_output=forbidden_version))
    with pytest.raises(ValueError, match="unsupported resvg platform"):
        mod.require_resvg({"PYXSD_RESVG_CLI": str(exe), "PATH": str(tmp_path)})


@pytest.mark.parametrize("mode", ["suite", "core-only"])
def test_harness_configure_suite_env_and_run_gates_modes(mode, tmp_path, monkeypatch):
    import subprocess as real_subprocess

    real_resvg = _tested_resvg()
    mod = _load_script_module(f"t23_harness_gates_{mode}", "test_installed_wheel.py")
    work = tmp_path / f"work-{mode}"
    work.mkdir()
    core_file = work / "pyxsd-1.5.0-py3-none-any.whl"
    core_file.write_bytes(b"core wheel placeholder")
    cat_path = tmp_path / "pyxsd_catalog-0.1.0-py3-none-any.whl"
    cat_path.write_bytes(b"catalog wheel placeholder")

    run_records: list[tuple[list[str], dict]] = []

    def fake_run(cmd, **kwargs):
        cmd_list = list(cmd)
        env_snap = dict(kwargs.get("env", {}))
        run_records.append((cmd_list, env_snap))
        for token in cmd_list:
            if token.startswith("--junitxml="):
                report_name = token.split("=", 1)[1]
                report_path = Path(kwargs["cwd"]) / report_name
                report_path.write_text("<testsuite></testsuite>\n", encoding="utf-8")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(
        mod,
        "subprocess",
        SimpleNamespace(
            run=fake_run,
            DEVNULL=real_subprocess.DEVNULL,
            check_output=real_subprocess.check_output,
        ),
    )
    monkeypatch.setattr(mod, "core_wheel", lambda w, e: core_file)
    monkeypatch.setattr(mod, "export_constraints", lambda w, e: w / "constraints.txt")
    pandoc_envs: list[dict] = []

    def fake_pandoc(env):
        pandoc_envs.append(dict(env))

    monkeypatch.setattr(mod, "require_pandoc", fake_pandoc)
    monkeypatch.setenv("PYXSD_CATALOG_WHEEL", str(cat_path))
    monkeypatch.delenv("PYXSD_REQUIRE_RESVG", raising=False)
    if mode == "suite":
        monkeypatch.setenv("PYXSD_RESVG_CLI", real_resvg)
    else:
        monkeypatch.delenv("PYXSD_RESVG_CLI", raising=False)

    if mode == "suite":
        direct_env = {
            "PATH": os.environ.get("PATH", ""),
            "PYXSD_RESVG_CLI": real_resvg,
        }
        mod.configure_suite_env(direct_env)
        assert direct_env["PYXSD_REQUIRE_PANDOC"] == "1"
        assert direct_env["PYXSD_RESVG_CLI"] == os.path.abspath(real_resvg)
        assert "PYXSD_REQUIRE_RESVG" not in direct_env
        pandoc_envs.clear()

    args = SimpleNamespace(mode=mode, exclude_darwin_sandbox=False, coverage_json=work / "cov.json")
    mod.run_gates(args, work)

    install_envs = [
        env for cmd, env in run_records if len(cmd) > 2 and cmd[1:3] == ["--no-config", "pip"]
    ]
    assert install_envs, f"no pip install recorded for {mode}"
    for env_snap in [env for _, env in run_records]:
        assert "PYXSD_REQUIRE_RESVG" not in env_snap
    if mode == "suite":
        assert len(pandoc_envs) == 1
        assert install_envs[0]["PYXSD_RESVG_CLI"] == os.path.abspath(real_resvg)
        assert install_envs[0]["PYXSD_REQUIRE_PANDOC"] == "1"
    else:
        assert pandoc_envs == []
        assert "PYXSD_REQUIRE_PANDOC" not in install_envs[0]


# --- PNG structural validation ---

_SIG = b"\x89PNG\r\n\x1a\n"


def _ihdr_chunk(
    w: int, h: int, depth: int = 8, color: int = 6, comp: int = 0, filt: int = 0, inter: int = 0
) -> bytes:
    return _png_chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, depth, color, comp, filt, inter))


def _minimal_png(w: int = 120, h: int = 80) -> bytes:
    return (
        _SIG
        + _ihdr_chunk(w, h)
        + _png_chunk(b"IDAT", b"compressed-pixels")
        + _png_chunk(b"IEND", b"")
    )


def _png_cases() -> list[tuple[str, bytes]]:
    ihdr = _ihdr_chunk(120, 80)
    idat = _png_chunk(b"IDAT", b"data")
    iend = _png_chunk(b"IEND", b"")
    valid = _minimal_png()
    return [
        ("empty", b""),
        ("short_magic", b"\x89PNG"),
        ("wrong_magic", b"\x89PNH\r\n\x1a\n" + valid[8:]),
        ("sig_only", _SIG),
        ("truncated_hdr", _SIG + b"\x00\x00\x00\x0d"),
        ("truncated_body", _SIG + struct.pack(">I", 13) + b"IHDR" + b"abcd"),
        ("truncated_crc", _SIG + struct.pack(">I", 0) + b"IEND" + b"\x00"),
        ("bad_crc", encode_test_png(120, 80, filter_kind=0, crc_xor=1)),
        ("idat_first", _SIG + idat + iend),
        ("bad_chunk_type", _SIG + _png_chunk(b"IH1R", b"1234") + idat + iend),
        ("ihdr_short", _SIG + _png_chunk(b"IHDR", b"123456789012") + idat + iend),
        ("dup_ihdr", _SIG + ihdr + ihdr + idat + iend),
        ("w_zero", _SIG + _ihdr_chunk(0, 80) + idat + iend),
        ("h_zero", _SIG + _ihdr_chunk(120, 0) + idat + iend),
        ("w_too_big", _SIG + _ihdr_chunk(2**31, 80) + idat + iend),
        ("h_too_big", _SIG + _ihdr_chunk(120, 2**31) + idat + iend),
        ("w_mismatch", _SIG + _ihdr_chunk(119, 80) + idat + iend),
        ("h_mismatch", _SIG + _ihdr_chunk(120, 81) + idat + iend),
        ("color_unknown", _SIG + _ihdr_chunk(120, 80, 8, 9) + idat + iend),
        ("depth_bad_for_color", _SIG + _ihdr_chunk(120, 80, 4, 6) + idat + iend),
        ("compression", _SIG + _ihdr_chunk(120, 80, 8, 6, 1, 0, 0) + idat + iend),
        ("filter_method", _SIG + _ihdr_chunk(120, 80, 8, 6, 0, 1, 0) + idat + iend),
        ("interlace_bad", _SIG + _ihdr_chunk(120, 80, 8, 6, 0, 0, 2) + idat + iend),
        ("no_idat", _SIG + ihdr + iend),
        ("iend_nonzero_len", _SIG + ihdr + idat + _png_chunk(b"IEND", b"x")),
        ("iend_trailing", valid + b"\x00"),
        ("missing_iend", _SIG + ihdr + idat),
        ("truncated_idat", valid[:-18]),
        (
            "nonconsecutive_idat_tEXt",
            _SIG + ihdr + idat + _png_chunk(b"tEXt", b"k\x00v") + idat + iend,
        ),
        (
            "nonconsecutive_idat_pHYs",
            _SIG + ihdr + idat + _png_chunk(b"pHYs", b"\x00" * 9) + idat + iend,
        ),
        (
            "nonconsecutive_idat_PLTE",
            _SIG + ihdr + idat + _png_chunk(b"PLTE", b"\x00" * 6) + idat + iend,
        ),
        ("unknown_critical_chunk", _SIG + ihdr + _png_chunk(b"ZXYL", b"abcd") + idat + iend),
        ("reserved_bit_IDaT", _SIG + ihdr + _png_chunk(b"IDaT", b"abcd") + idat + iend),
        ("reserved_bit_texT", _SIG + ihdr + idat + _png_chunk(b"texT", b"k\x00v") + iend),
    ]


@pytest.mark.parametrize("name,data", _png_cases(), ids=lambda v: v if isinstance(v, str) else None)
def test_validate_png_structure_rejections(name, data):
    mod = _cli_mod()
    with pytest.raises(ValueError):
        mod.validate_png(data, width=120, height=80)


@pytest.mark.parametrize(
    ("depth", "color"),
    [
        (1, 0),
        (2, 0),
        (4, 0),
        (8, 0),
        (16, 0),
        (8, 2),
        (16, 2),
        (1, 3),
        (4, 3),
        (8, 3),
        (8, 4),
        (16, 4),
        (8, 6),
        (16, 6),
    ],
)
@pytest.mark.parametrize("interlace", [0, 1])
def test_validate_png_accepts_valid_ihdr_variants(depth, color, interlace):
    mod = _cli_mod()
    data = (
        _SIG
        + _ihdr_chunk(120, 80, depth, color, 0, 0, interlace)
        + _png_chunk(b"IDAT", b"x")
        + _png_chunk(b"IEND", b"")
    )
    assert mod.validate_png(data, width=120, height=80) is None


def test_validate_png_allows_ancillary_before_and_after_consecutive_idat_run():
    mod = _cli_mod()
    data = (
        _SIG
        + _ihdr_chunk(120, 80)
        + _png_chunk(b"pHYs", b"\x00" * 9)
        + _png_chunk(b"PLTE", b"\x00" * 6)
        + _png_chunk(b"IDAT", b"first-part")
        + _png_chunk(b"IDAT", b"second-part")
        + _png_chunk(b"tEXt", b"key\x00value")
        + _png_chunk(b"sRGB", b"\x00")
        + _png_chunk(b"IEND", b"")
    )
    assert mod.validate_png(data, width=120, height=80) is None


@pytest.mark.parametrize("kind", ["empty_stdout", "bad_crc", "wrong_viewport", "not_png"])
def test_renderer_exit_zero_with_bad_output_rejected_and_no_output(
    bare_schema, tmp_path, run_spy, kind
):
    adapter = _adapter_mod()
    if kind == "empty_stdout":
        payload = b""
    elif kind == "bad_crc":
        payload = encode_test_png(120, 80, filter_kind=0, crc_xor=7)
    elif kind == "wrong_viewport":
        payload = encode_test_png(99, 80, filter_kind=0)
    else:
        payload = b"this is not a png at all"
    fake = _emit_script(tmp_path, f"emit-{kind}", payload, exit_code=0)
    ti = _input_for(bare_schema, (FIXTURES / "shapes.svg").read_bytes())
    with pytest.raises(AdapterExecutionError) as caught:
        adapter.ResvgTransform(cli=fake).transform(ti, _context())
    assert caught.value.reason == "conversion"
    assert len(run_spy) == 1
    spec = run_spy[0][0]
    assert spec.enforcement in {"sandbox-exec", "bwrap"}


def _limit_names() -> tuple[str, ...]:
    return (
        "max_input_bytes",
        "max_output_bytes",
        "max_stdout_bytes",
        "max_stderr_bytes",
        "max_pixels",
        "max_dimension",
        "max_aspect_ratio",
    )
