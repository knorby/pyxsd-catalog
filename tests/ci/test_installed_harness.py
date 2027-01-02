"""The installed-wheel harness selects real tests, backend-only extras, and no retired layout.

The harness is loaded as data. Its selections are checked against the test
tree and against pytest's own collection, so a deleted, renamed, or stale
test path cannot stay selected, and the Linux suite deselects exactly the
sandbox-exec proofs that skip themselves everywhere else. The harness's own
tool checks, argument validation, environment cleanup, and patch gate are
exercised with stubs and real small fixtures.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import runpy
import subprocess
import sys
import tomllib
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
HARNESS = ROOT / "scripts" / "test_installed_wheel.py"
FILE_SELECTIONS = ("CROSS_FILES", "LAZY_TESTS", "CLEAN_WORKER_TESTS")
NODE_SELECTIONS = ("CROSS_NODES", "DARWIN_SANDBOX_NODES")
SVG_WORKFLOW_DIR = "tests/integration/svg"


@pytest.fixture(scope="module")
def harness() -> dict:
    return runpy.run_path(str(HARNESS))


def _fresh_harness(name: str) -> SimpleNamespace:
    import importlib.util

    spec = importlib.util.spec_from_file_location(name, HARNESS)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _file(selector: str) -> str:
    return selector.partition("::")[0]


def _collect(harness: dict, selectors) -> set[str]:
    """Node ids pytest collects for the files named by ``selectors``."""
    files = sorted({_file(selector) for selector in selectors})
    completed = subprocess.run(
        [
            sys.executable,
            "-I",
            "-m",
            "pytest",
            "--collect-only",
            "-q",
            "-p",
            "no:cacheprovider",
            *files,
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    return {line.strip() for line in completed.stdout.splitlines() if "::" in line}


def _assert_selected(selector: str, collected: set[str]) -> None:
    file, _, node = selector.partition("::")
    assert (ROOT / file).is_file(), f"selector names a missing test file: {selector}"
    if node:
        matches = {
            item for item in collected if item == selector or item.startswith(f"{selector}[")
        }
        assert matches, f"selector matches no collected test: {selector}"


def test_file_selections_name_existing_tests(harness):
    files = [selector for name in FILE_SELECTIONS for selector in harness[name]]
    assert files
    for selector in files:
        path = _file(selector)
        assert path.startswith("tests/") and path.endswith(".py"), selector
        assert (ROOT / path).is_file(), selector
    # The dependency-free base gates never select an old flat test module;
    # family and seam directories own every selected file.
    for name in ("LAZY_TESTS", "CLEAN_WORKER_TESTS"):
        assert harness[name], name
        assert all(selector.count("/") >= 2 for selector in harness[name]), harness[name]
    assert set(harness["LAZY_TESTS"]).isdisjoint(harness["CLEAN_WORKER_TESTS"])
    assert {_file(selector) for selector in harness["CLEAN_WORKER_TESTS"]} <= set(
        harness["CROSS_FILES"]
    )
    # No flat test module remains selected anywhere.
    assert not [selector for selector in files if _file(selector).count("/") == 1], files


def test_split_svg_workflow_selections_cover_all_public_seams(harness):
    split = {
        f"{SVG_WORKFLOW_DIR}/{name}.py"
        for name in (
            "test_python_workflow",
            "test_cli_workflow",
            "test_mcp_workflow",
            "test_installed_workflow",
        )
    }
    for name in split:
        assert (ROOT / name).is_file(), name
    # The installed workflow module needs the explicit candidate wheels; the
    # Python, CLI, and MCP seams run in the installed suite gate.
    assert f"{SVG_WORKFLOW_DIR}/test_installed_workflow.py" in harness["CROSS_FILES"]
    for node in (
        f"{SVG_WORKFLOW_DIR}/test_installed_workflow.py::test_lazy_base_svg_metadata_discovery",
    ):
        assert node in harness["LAZY_TESTS"], node
    for node in (
        f"{SVG_WORKFLOW_DIR}/test_installed_workflow.py::test_clean_worker_svg_metadata_and_offline_blockers",
        f"{SVG_WORKFLOW_DIR}/test_installed_workflow.py::test_clean_worker_svg_mcp_disabled_blocks_without_trusted_retry",
    ):
        assert node in harness["CLEAN_WORKER_TESTS"], node
    # Existing real Pandoc proofs stay mandatory and SVG real proofs are never
    # Darwin-only deselected.
    assert "tests/pandoc/test_integration.py" in harness["CROSS_FILES"]
    assert "tests/pandoc/test_adapter.py::test_real_pandoc_round_trip" in harness["CROSS_NODES"]
    assert not any("svg" in node for node in harness["DARWIN_SANDBOX_NODES"])
    svg_proofs = (
        "tests/svg/test_real_renderers.py::test_real_resvg_png_changes_visible_content",
        "tests/svg/test_real_renderers.py::test_real_svg_pdf_renders_two_drawings_on_all_modes_without_resvg",
        "tests/svg/test_real_renderers.py::"
        "test_cli_only_and_runner_only_render_without_in_process_renderer_installed",
        "tests/svg/test_resvg.py::"
        "test_resvg_denied_confinement_and_missing_executable_make_one_confined_attempt",
        "tests/svg/test_resvg.py::"
        "test_resvg_render_stdin_curated_env_full_argv_and_workspace_cleanup",
    )
    for node in svg_proofs:
        assert (ROOT / _file(node)).is_file(), node
    collected = _collect(harness, svg_proofs)
    for node in svg_proofs:
        _assert_selected(node, collected)


def test_node_selections_match_collected_tests(harness):
    nodes = [selector for name in NODE_SELECTIONS for selector in harness[name]]
    assert nodes
    collected = _collect(harness, nodes)
    for selector in nodes:
        _assert_selected(selector, collected)
    # File selectors may narrow to nodes; each must exist as well.
    narrowed = [
        selector for name in FILE_SELECTIONS for selector in harness[name] if "::" in selector
    ]
    if narrowed:
        collected = _collect(harness, narrowed)
        for selector in narrowed:
            _assert_selected(selector, collected)


def test_suite_deselections_differ_only_by_the_darwin_sandbox_proofs(harness):
    nodes = harness["CROSS_NODES"] + harness["DARWIN_SANDBOX_NODES"]
    assert set(harness["CROSS_NODES"]).isdisjoint(harness["DARWIN_SANDBOX_NODES"])
    assert len(set(nodes)) == len(nodes)
    assert harness["suite_deselections"](False) == tuple(
        f"--deselect={node}" for node in harness["CROSS_NODES"]
    )
    assert harness["suite_deselections"](True) == tuple(f"--deselect={node}" for node in nodes)
    # Each deselected proof skips itself away from sandbox-exec, so macOS runs
    # it and only the Linux suite has to deselect it.
    for selector in harness["DARWIN_SANDBOX_NODES"]:
        text = (ROOT / _file(selector)).read_text(encoding="utf-8")
        assert 'sys.platform != "darwin"' in text, selector
        assert "/usr/bin/sandbox-exec" in text, selector


def test_suite_installs_the_distribution_extras_and_no_vocabulary(harness):
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert set(harness["catalog_extras"](ROOT)) == set(project["project"]["optional-dependencies"])
    assert set(harness["RENDERERS"]) == {"html5lib", "reportlab", "weasyprint", "pypdfium2"}
    assert set(harness["PARSERS"]) == {"markdown_it", "linkify_it"}


def test_harness_names_no_retired_identity_or_flat_layout():
    source = HARNESS.read_text(encoding="utf-8")
    for retired in (
        "pyxsd.official",
        ":official:",
        "pyxsd_catalog.adapters",
        "xrechnung",
        "test_core_wheel_xhtml",
        "test_xrechnung_cli",
        "test_svg_workflows.py",
        "test_svg_examples.py",
        "test_pipeline_uvx_catalog.py",
        "test_core_wheel_private_extension.py",
    ):
        assert retired not in source, retired


def test_suite_uses_current_project_extra_names(tmp_path, harness):
    (tmp_path / "pyproject.toml").write_text(
        '[project.optional-dependencies]\nwidget = ["widget-engine>=2"]\n',
        encoding="utf-8",
    )
    assert harness["catalog_extras"](tmp_path) == ("widget",)


def test_suite_mode_installs_backend_extras_and_application_test_dependencies(
    tmp_path, harness, monkeypatch
):
    """Application dependencies are installed by the suite, without a new extra."""
    core = tmp_path / "pyxsd-1.5.0-py3-none-any.whl"
    core.write_bytes(b"core candidate")
    catalog = tmp_path / "pyxsd_catalog-0.1.0-py3-none-any.whl"
    catalog.write_bytes(b"catalog candidate")
    monkeypatch.setenv("PYXSD_WHEEL", str(core))
    monkeypatch.setenv("PYXSD_WHEEL_SHA256", hashlib.sha256(b"core candidate").hexdigest())
    monkeypatch.setenv("PYXSD_CATALOG_WHEEL", str(catalog))
    monkeypatch.delenv("PYXSD_WHEEL_URL", raising=False)
    scope = harness["run_gates"].__globals__
    commands = []
    project = tmp_path / "project"
    project.mkdir()
    (project / "pyproject.toml").write_text(
        '[project.optional-dependencies]\nwidget = ["widget-engine>=2"]\n',
        encoding="utf-8",
    )
    monkeypatch.setitem(scope, "ROOT", project)
    monkeypatch.setitem(scope, "export_constraints", lambda work, env: work / "constraints.txt")

    class Installed(Exception):
        """Raised once the harness issues its install command."""

    def fake_run(command, **options):
        commands.append(command)
        if "install" in command:
            raise Installed
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setitem(
        scope, "subprocess", SimpleNamespace(run=fake_run, DEVNULL=subprocess.DEVNULL)
    )
    monkeypatch.setitem(scope, "configure_suite_env", lambda env: None)
    work = tmp_path / "work"
    work.mkdir()
    with pytest.raises(Installed):
        harness["run_gates"](SimpleNamespace(mode="suite"), work)
    (install,) = [command for command in commands if "install" in command]
    python = work / "venv" / "bin" / "python"
    assert install == [
        "uv",
        "--no-config",
        "pip",
        "install",
        "--python",
        str(python),
        f"{work / core.name}[mcp,bundles]",
        f"{catalog}[widget]",
        "pytest",
        "pypdf",
        "pytest-cov",
        "pyyaml",
        "pypdfium2",
        "fastapi>=0.115,<1",
        "httpx>=0.28,<1",
        "matplotlib>=3.9,<4",
    ]


def test_require_weasyprint_branches(tmp_path, monkeypatch):
    mod = _fresh_harness("t25_weasy_harness")
    monkeypatch.setattr(mod.sys, "platform", "darwin")
    cli = tmp_path / "weasyprint"
    cli.write_text("#!/bin/sh\nprintf 'WeasyPrint version 70.0\\n'\n", encoding="ascii")
    cli.chmod(0o755)
    env = {"PATH": str(tmp_path), "DYLD_FALLBACK_LIBRARY_PATH": "/custom/lib"}
    assert mod.require_weasyprint(env) == str(cli)
    assert env["DYLD_FALLBACK_LIBRARY_PATH"] == "/custom/lib"

    env_no_dyld = {"PATH": str(tmp_path)}
    assert mod.require_weasyprint(env_no_dyld) == str(cli)
    assert env_no_dyld["DYLD_FALLBACK_LIBRARY_PATH"]

    explicit_dir = tmp_path / "explicit"
    explicit_dir.mkdir()
    other = explicit_dir / "weasy-custom"
    other.write_text(cli.read_text(encoding="ascii"), encoding="ascii")
    other.chmod(0o755)
    assert mod.require_weasyprint(
        {"PYXSD_WEASYPRINT_CLI": str(other), "PATH": str(tmp_path)}
    ) == str(other)

    with pytest.raises(ValueError, match="WeasyPrint CLI is required"):
        mod.require_weasyprint(
            {"PYXSD_WEASYPRINT_CLI": str(tmp_path / "absent"), "PATH": str(tmp_path / "empty")}
        )

    nonexec = tmp_path / "nonexec"
    nonexec.write_text("data", encoding="ascii")
    nonexec.chmod(0o644)
    with pytest.raises(ValueError, match="WeasyPrint CLI is required"):
        mod.require_weasyprint({"PYXSD_WEASYPRINT_CLI": str(nonexec), "PATH": str(tmp_path)})

    wrong = tmp_path / "wrong-ver"
    wrong.write_text("#!/bin/sh\nprintf 'WeasyPrint version 69.0\\n'\n", encoding="ascii")
    wrong.chmod(0o755)
    with pytest.raises(ValueError, match=r"WeasyPrint 70\.x is required"):
        mod.require_weasyprint({"PYXSD_WEASYPRINT_CLI": str(wrong), "PATH": str(tmp_path)})

    # Linux platform skips the darwin DYLD default branch and uses PATH discovery.
    monkeypatch.setattr(mod.sys, "platform", "linux")
    env_linux = {"PATH": str(tmp_path)}
    assert mod.require_weasyprint(env_linux) == str(cli)
    assert "DYLD_FALLBACK_LIBRARY_PATH" not in env_linux


def test_require_weasyprint_falls_back_to_interpreter_sibling(tmp_path, monkeypatch):
    mod = _fresh_harness("t25_weasy_fallback_harness")
    monkeypatch.setattr(mod.sys, "platform", "linux")
    fake_python = tmp_path / "fake-python"
    fake_python.write_text("#!/bin/sh\nexit 0\n", encoding="ascii")
    fake_python.chmod(0o755)
    sibling = tmp_path / "weasyprint"
    sibling.write_text("#!/bin/sh\nprintf 'WeasyPrint version 70.2\\n'\n", encoding="ascii")
    sibling.chmod(0o755)
    monkeypatch.setattr(mod.sys, "executable", str(fake_python))
    resolved = mod.require_weasyprint({"PATH": str(tmp_path / "empty")})
    assert Path(resolved).is_absolute() and resolved == str(sibling)


def test_require_confinement_branches(tmp_path, monkeypatch):
    mod = _fresh_harness("t25_confine_harness")
    real_isfile = os.path.isfile
    real_access = os.access
    sandbox_present = True
    sandbox_executable = True

    def fake_isfile(path):
        if str(path) == "/usr/bin/sandbox-exec":
            return sandbox_present
        return real_isfile(path)

    def fake_access(path, mode):
        if str(path) == "/usr/bin/sandbox-exec":
            return sandbox_executable
        return real_access(path, mode)

    executable = tmp_path / "local-tool"
    executable.write_text("#!/bin/sh\nexit 0\n", encoding="ascii")
    executable.chmod(0o755)
    plain = tmp_path / "plain-file"
    plain.write_text("data\n", encoding="ascii")
    plain.chmod(0o644)

    monkeypatch.setattr(mod.sys, "platform", "darwin")
    monkeypatch.setattr(mod.os.path, "isfile", fake_isfile)
    monkeypatch.setattr(mod.os, "access", fake_access)
    assert mod.os.path.isfile(executable)
    assert mod.os.access(executable, os.X_OK)
    assert mod.os.path.isfile(plain)
    assert not mod.os.access(plain, os.X_OK)
    assert mod.require_confinement({}) == "/usr/bin/sandbox-exec"

    sandbox_present = False
    with pytest.raises(ValueError, match="darwin sandbox-exec is required"):
        mod.require_confinement({})
    sandbox_present = True
    sandbox_executable = False
    with pytest.raises(ValueError, match="darwin sandbox-exec is required"):
        mod.require_confinement({})
    monkeypatch.undo()

    mod = _fresh_harness("t25_confine_linux_harness")
    monkeypatch.setattr(mod.sys, "platform", "linux")
    bwrap = tmp_path / "bwrap"
    bwrap.write_text("#!/bin/sh\nexit 0\n", encoding="ascii")
    bwrap.chmod(0o755)
    env = {"PATH": str(tmp_path)}
    assert mod.require_confinement(env) == str(bwrap)

    with pytest.raises(ValueError, match="bubblewrap \\(bwrap\\) is required"):
        mod.require_confinement({"PATH": str(tmp_path / "empty")})

    bwrap.write_text("#!/bin/sh\necho denied >&2\nexit 1\n", encoding="ascii")
    bwrap.chmod(0o755)
    with pytest.raises(ValueError, match="bwrap confinement capability probe failed"):
        mod.require_confinement(env)

    monkeypatch.setattr(mod.sys, "platform", "win32")
    with pytest.raises(ValueError, match="unsupported confinement platform"):
        mod.require_confinement(env)


def test_configure_suite_env_sets_pandoc_resvg_and_confinement(tmp_path, monkeypatch):
    mod = _fresh_harness("t25_configure_suite_harness")
    calls = []
    monkeypatch.setattr(mod, "require_pandoc", lambda env: calls.append("pandoc"))
    monkeypatch.setattr(mod, "require_resvg", lambda env: "/verified/resvg")
    monkeypatch.setattr(
        mod, "require_confinement", lambda env: calls.append("confine") or "/confine"
    )
    env = {"PATH": str(tmp_path)}
    mod.configure_suite_env(env)
    assert env["PYXSD_REQUIRE_PANDOC"] == "1"
    assert env["PYXSD_RESVG_CLI"] == "/verified/resvg"
    assert calls == ["pandoc", "confine"]


@pytest.mark.parametrize("mode", ["lazy-base", "clean-worker", "suite"])
def test_base_gates_strip_ambient_renderer_cli_env(tmp_path, monkeypatch, mode):
    harness = _fresh_harness(f"t25_env_strip_{mode}")
    calls: list[list[str]] = []
    install_envs: list[dict[str, str]] = []

    def fake_run(argv, **kwargs):
        calls.append([str(a) for a in argv])
        if "install" in argv:
            install_envs.append(dict(kwargs["env"]))
        for token in calls[-1]:
            if token.startswith("--junitxml="):
                report = Path(kwargs["cwd"]) / token.split("=", 1)[1]
                report.write_text("<testsuite></testsuite>\n", encoding="utf-8")
        return type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    monkeypatch.setattr(harness.subprocess, "run", fake_run)
    core_wheel_file = tmp_path / "pyxsd-1.5.0-py3-none-any.whl"
    core_wheel_file.write_bytes(b"core")
    catalog_wheel = tmp_path / "pyxsd_catalog-0.1.0-py3-none-any.whl"
    catalog_wheel.write_bytes(b"catalog")
    monkeypatch.setattr(harness, "core_wheel", lambda work, env: core_wheel_file)
    monkeypatch.setattr(harness, "export_constraints", lambda work, env: tmp_path / "c.txt")
    monkeypatch.setattr(harness, "configure_suite_env", lambda env: None)
    monkeypatch.setattr(harness, "require_weasyprint", lambda env: "/stub/weasyprint")
    monkeypatch.setattr(harness, "pytest_gate", lambda *args, **kwargs: None)
    monkeypatch.setenv("PYXSD_RESVG_CLI", "/ambient/resvg")
    monkeypatch.setenv("PYXSD_WEASYPRINT_CLI", "/ambient/weasyprint")
    monkeypatch.setenv("PYXSD_CATALOG_WHEEL", str(catalog_wheel))

    args = SimpleNamespace(
        mode=mode, exclude_darwin_sandbox=False, coverage_json=tmp_path / "cov.json"
    )
    harness.run_gates(args, tmp_path)
    pip_cmds = [c for c in calls if "install" in c]
    assert len(pip_cmds) == 1 and len(install_envs) == 1
    if mode != "suite":
        assert "PYXSD_RESVG_CLI" not in install_envs[0]
        assert "PYXSD_WEASYPRINT_CLI" not in install_envs[0]
    else:
        assert install_envs[0]["PYXSD_RESVG_CLI"] == "/ambient/resvg"
        assert install_envs[0]["PYXSD_WEASYPRINT_CLI"] == "/ambient/weasyprint"


@pytest.mark.parametrize("explicit", [None, "/operator/weasyprint"])
def test_suite_verifies_weasyprint_without_injecting_cli_override(tmp_path, monkeypatch, explicit):
    harness = _fresh_harness(f"t25_no_weasy_inject_{explicit is not None}")
    called = []
    gate_envs = []

    def capture_run(argv, **kwargs):
        gate_envs.append(dict(kwargs["env"]))
        return type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    core_wheel_file = tmp_path / "pyxsd-1.5.0-py3-none-any.whl"
    core_wheel_file.write_bytes(b"core")
    catalog_wheel = tmp_path / "pyxsd_catalog-0.1.0-py3-none-any.whl"
    catalog_wheel.write_bytes(b"catalog")
    monkeypatch.setattr(harness.subprocess, "run", capture_run)
    monkeypatch.setattr(harness, "core_wheel", lambda work, env: core_wheel_file)
    monkeypatch.setattr(harness, "export_constraints", lambda work, env: tmp_path / "c.txt")
    monkeypatch.setattr(harness, "configure_suite_env", lambda env: None)
    monkeypatch.setattr(harness, "require_weasyprint", lambda env: called.append("weasy") or "/w")
    monkeypatch.setattr(harness, "pytest_gate", lambda *args, **kwargs: None)
    if explicit is None:
        monkeypatch.delenv("PYXSD_WEASYPRINT_CLI", raising=False)
    else:
        monkeypatch.setenv("PYXSD_WEASYPRINT_CLI", explicit)
    monkeypatch.setenv("PYXSD_CATALOG_WHEEL", str(catalog_wheel))
    harness.run_gates(
        SimpleNamespace(
            mode="suite", exclude_darwin_sandbox=False, coverage_json=tmp_path / "c.json"
        ),
        tmp_path,
    )
    assert "weasy" in called
    venv_envs = [e for e in gate_envs if e.get("PYXSD_WHEEL")]
    assert venv_envs
    for env in venv_envs:
        if explicit is None:
            assert "PYXSD_WEASYPRINT_CLI" not in env
        else:
            assert env["PYXSD_WEASYPRINT_CLI"] == explicit


@pytest.mark.parametrize("mode", ["suite", "lazy-base"])
def test_harness_suite_installs_pypdfium2_raster_prerequisite(tmp_path, monkeypatch, mode):
    harness = _fresh_harness(f"t24_harness_{mode}")
    calls: list[list[str]] = []

    def fake_run(argv, **kwargs):
        calls.append([str(a) for a in argv])
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(harness.subprocess, "run", fake_run)
    core_wheel_file = tmp_path / "pyxsd-1.5.0-py3-none-any.whl"
    core_wheel_file.write_bytes(b"core")
    monkeypatch.setattr(harness, "core_wheel", lambda work, env: core_wheel_file)
    monkeypatch.setattr(
        harness, "export_constraints", lambda work, env: tmp_path / "constraints.txt"
    )
    monkeypatch.setattr(harness, "configure_suite_env", lambda env: None)
    monkeypatch.setattr(harness, "require_weasyprint", lambda env: str(tmp_path / "weasyprint"))
    gate_names: list[str] = []
    monkeypatch.setattr(
        harness, "pytest_gate", lambda run, work, name, paths, options=(): gate_names.append(name)
    )
    catalog_wheel = tmp_path / "pyxsd_catalog-0.1.0-py3-none-any.whl"
    catalog_wheel.write_bytes(b"catalog")
    args = SimpleNamespace(
        mode=mode, exclude_darwin_sandbox=False, coverage_json=tmp_path / "cov.json"
    )
    monkeypatch.setenv("PYXSD_CATALOG_WHEEL", str(catalog_wheel))
    harness.run_gates(args, tmp_path)

    pip_installs = [c for c in calls if "install" in c]
    assert len(pip_installs) == 1
    packages = pip_installs[0]
    probe_cmds = [c for c in calls if "-c" in c]
    assert probe_cmds, "harness must run its package availability check"
    probe_argv = probe_cmds[0]
    if mode == "suite":
        assert "pypdfium2" in packages
        assert "pypdfium2" in probe_argv
    else:
        assert "pypdfium2" not in packages
        assert "pypdfium2" not in probe_argv
        assert str(core_wheel_file) not in packages
        candidate = tmp_path / "core-candidate.txt"
        assert packages.count("--constraints") == 2 and str(candidate) in packages
        assert candidate.read_text(encoding="utf-8") == f"pyxsd @ {core_wheel_file.as_uri()}\n"
    assert gate_names


def test_require_resvg_precedence_and_digest_fail_closed(tmp_path, monkeypatch):
    mod = _fresh_harness("t23_harness_resvg")
    real_resvg = _resvg_executable()
    resvg_dir = tmp_path / "bin"
    resvg_dir.mkdir()
    (resvg_dir / "resvg").symlink_to(real_resvg)

    # Explicit PYXSD_RESVG_CLI wins over PATH (matching adapter precedence).
    env_override = {"PYXSD_RESVG_CLI": real_resvg, "PATH": str(tmp_path / "empty-bin")}
    assert mod.require_resvg(env_override) == os.path.abspath(real_resvg)
    # PATH lookup is used when PYXSD_RESVG_CLI is absent.
    assert mod.require_resvg({"PATH": str(resvg_dir)}) == str(resvg_dir / "resvg")

    # Missing / directory candidate fails cleanly.
    with pytest.raises(ValueError, match="is required on PATH"):
        mod.require_resvg({"PYXSD_RESVG_CLI": "", "PATH": str(tmp_path / "empty-bin")})
    with pytest.raises(ValueError, match="is required on PATH"):
        mod.require_resvg({"PYXSD_RESVG_CLI": str(tmp_path)})

    # Platform-independent digest mismatch: pin key forced to a mapped entry via
    # module globals (never global sys.platform), dummy executable has arbitrary
    # bytes, and the version subprocess is never reached.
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
        mod.require_resvg({"PYXSD_RESVG_CLI": str(dummy), "PATH": str(resvg_dir)})
    assert version_calls == []

    # With matching expected digest mapping value, version check runs and rejects wrong output.
    digest = hashlib.sha256(dummy.read_bytes()).hexdigest()
    monkeypatch.setitem(mod.RESVG_BINARY_SHA256, "darwin-arm64", digest)
    fake_subprocess_version_bad = SimpleNamespace(check_output=lambda *a, **k: "0.50.0\n")
    monkeypatch.setattr(mod, "subprocess", fake_subprocess_version_bad)
    with pytest.raises(ValueError, match=r"resvg 0\.51\.0 is required \(found '0\.50\.0'\)"):
        mod.require_resvg({"PYXSD_RESVG_CLI": str(dummy), "PATH": str(resvg_dir)})


@pytest.mark.parametrize(
    ("fake_platform", "machine"),
    [("linux", "aarch64"), ("linux", "arm64"), ("darwin", "i386"), ("win32", "amd64")],
)
def test_require_resvg_unmapped_platform_fails_without_version_process(
    tmp_path, monkeypatch, fake_platform, machine
):
    mod = _fresh_harness("t23_harness_unmapped")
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


def _resvg_executable() -> str:
    """The digest-pinned resvg binary required by the installed harness."""
    import platform
    import shutil

    candidate = os.environ.get("PYXSD_RESVG_CLI") or shutil.which("resvg")
    assert candidate, "digest-pinned resvg 0.51.0 is required via PYXSD_RESVG_CLI or PATH"
    resolved = os.path.abspath(candidate)
    harness = runpy.run_path(str(HARNESS))
    key = f"{sys.platform}-{platform.machine()}"
    expected = harness["RESVG_BINARY_SHA256"][key]
    with open(resolved, "rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    assert actual == expected, (
        f"resvg at {resolved} is not the digest-pinned {key} release: {actual} != {expected}"
    )
    return resolved


@pytest.mark.parametrize(
    ("mode", "example_resources"), [("suite", False), ("suite", True), ("core-only", False)]
)
def test_configure_suite_env_and_run_gates_modes(mode, example_resources, tmp_path, monkeypatch):
    real_resvg = _resvg_executable()
    mod = _fresh_harness(f"t23_harness_gates_{mode}")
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
            DEVNULL=subprocess.DEVNULL,
            check_output=subprocess.check_output,
        ),
    )
    monkeypatch.setattr(mod, "core_wheel", lambda w, e: core_file)
    monkeypatch.setattr(mod, "export_constraints", lambda w, e: w / "constraints.txt")
    pandoc_envs: list[dict] = []

    def fake_pandoc(env):
        pandoc_envs.append(dict(env))

    monkeypatch.setattr(mod, "require_pandoc", fake_pandoc)
    monkeypatch.setattr(mod, "require_weasyprint", lambda env: str(tmp_path / "weasyprint-cli"))
    monkeypatch.setenv("PYXSD_CATALOG_WHEEL", str(cat_path))
    monkeypatch.delenv("PYXSD_REQUIRE_RESVG", raising=False)
    monkeypatch.delenv("PYXSD_REQUIRE_PANDOC", raising=False)
    monkeypatch.delenv("PYXSD_WEASYPRINT_CLI", raising=False)
    if example_resources:
        monkeypatch.setenv("PYXSD_RUN_EXAMPLE_RESOURCES", "1")
    else:
        monkeypatch.delenv("PYXSD_RUN_EXAMPLE_RESOURCES", raising=False)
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
        (catalog_gate,) = [cmd for cmd, _ in run_records if "--junitxml=catalog-only.xml" in cmd]
        assert "--cov=pyxsd_catalog" in catalog_gate
        assert f"--cov={ROOT / 'scripts'}" in catalog_gate
        assert catalog_gate[-3:-1] == ["-m", "not example_resources"]
        example_gates = [
            cmd for cmd, _ in run_records if "--junitxml=family-example-resources.xml" in cmd
        ]
        if example_resources:
            (example_gate,) = example_gates
            assert example_gate[-3:-1] == ["-m", "example_resources"]
        else:
            assert not example_gates
    else:
        assert pandoc_envs == []
        assert "PYXSD_REQUIRE_PANDOC" not in install_envs[0]


def test_require_pandoc_refuses_a_different_release(tmp_path):
    require_pandoc = runpy.run_path(str(HARNESS))["require_pandoc"]
    pandoc = tmp_path / "pandoc"
    pandoc.write_text("#!/bin/sh\necho 'pandoc 3.13'\n", encoding="utf-8")
    pandoc.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"}
    with pytest.raises(ValueError, match=r"Pandoc 3\.14 is required"):
        require_pandoc(env)


def test_require_pandoc_accepts_the_pinned_release(tmp_path):
    require_pandoc = runpy.run_path(str(HARNESS))["require_pandoc"]
    pandoc = tmp_path / "pandoc"
    pandoc.write_text(
        '#!/bin/sh\ncase "$1" in --version) echo "pandoc 3.14";; *) printf "xml\\n";; esac\n',
        encoding="utf-8",
    )
    pandoc.chmod(0o755)
    require_pandoc({**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"})


def test_constraints_pin_tools_and_extras_without_emitting_a_checkout(tmp_path):
    export_constraints = runpy.run_path(str(HARNESS))["export_constraints"]
    path = export_constraints(tmp_path, os.environ.copy())
    requirements = {
        line
        for line in path.read_text(encoding="utf-8").splitlines()
        if line and not line.lstrip().startswith("#")
    }
    locked = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    declared = set()
    for specifier in project["dependency-groups"]["dev"]:
        declared.add(re.match(r"[A-Za-z0-9._-]+", specifier)[0].lower())
    for specifiers in project["project"]["optional-dependencies"].values():
        for specifier in specifiers:
            declared.add(re.match(r"[A-Za-z0-9._-]+", specifier)[0].lower())
    locked_names = {package["name"] for package in locked["package"]}
    expected = {
        f"{package['name']}=={package['version']}"
        for package in locked["package"]
        if package["name"] in declared & locked_names
    }
    assert {"pytest", "pytest-cov", "pypdf", "pyyaml", "reportlab", "weasyprint", "html5lib"} <= {
        item.partition("==")[0] for item in expected
    }
    assert expected <= {line.partition(";")[0].strip() for line in requirements}
    catalog = next(package for package in locked["package"] if package["name"] == "pyxsd-catalog")
    for dependencies in catalog["optional-dependencies"].values():
        for dependency in dependencies:
            if "marker" in dependency:
                assert (
                    f"{dependency['name']}=={dependency['version']} ; {dependency['marker']}"
                    in requirements
                )
    assert all("pyxsd-catalog" not in line and "file:" not in line for line in requirements)
    assert not any(line.startswith("pyxsd==") for line in requirements)
    assert any(line.startswith("elementpath==") for line in requirements)


def invoke(*args, env=None, cwd=ROOT):
    assert HARNESS.is_file(), "missing installed-wheel harness"
    return subprocess.run(
        [sys.executable, "-I", str(HARNESS), *map(str, args)],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def test_released_core_acquisition_pins_the_downloader(tmp_path):
    uv = tmp_path / "uv"
    uv.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\"\nexit 17\n", encoding="utf-8")
    uv.chmod(0o755)
    env = {
        key: val
        for key, val in os.environ.items()
        if key not in {"PYXSD_WHEEL", "PYXSD_WHEEL_URL", "PYXSD_WHEEL_SHA256"}
    }
    result = invoke("core-only", env={**env, "PATH": str(tmp_path)})
    assert result.returncode != 0
    assert (
        result.stdout.splitlines()[result.stdout.splitlines().index("--with") + 1] == "pip==26.1.2"
    )
    assert "--only-binary=:all:" in result.stdout
    assert "pyxsd>=1.6,<2" in result.stdout


@pytest.mark.parametrize(("skipped", "failed"), [(False, False), (True, False), (False, True)])
def test_required_pytest_gate_reports_properties_and_rejects_skips(
    tmp_path, skipped, failed, capsys, monkeypatch
):
    pytest_gate = runpy.run_path(str(HARNESS))["pytest_gate"]
    moments = iter((10.0, 12.5))
    monkeypatch.setitem(pytest_gate.__globals__, "monotonic", lambda: next(moments))

    def run(*args):
        assert "junit_family=xunit1" in args
        assert "--durations=30" in args
        skip = '<skipped message="missing native tool"/>' if skipped else ""
        (tmp_path / "proof.xml").write_text(
            f'<testsuite><testcase name="provider">{skip}</testcase></testsuite>'
        )
        if failed:
            raise RuntimeError("gate failed")

    if failed:
        with pytest.raises(RuntimeError, match="gate failed"):
            pytest_gate(run, tmp_path, "proof", ())
    elif skipped:
        with pytest.raises(ValueError, match="provider: missing native tool"):
            pytest_gate(run, tmp_path, "proof", ())
    else:
        pytest_gate(run, tmp_path, "proof", ())
    assert "=== proof: elapsed 2.50s ===" in capsys.readouterr().out


def test_known_core_regression_is_the_only_accepted_expected_failure(tmp_path):
    helpers = runpy.run_path(str(HARNESS))
    known = (
        '<testcase file="tests/integration/test_competing_edges.py" '
        'name="test_indirect_xslt_route_preserves_intermediate_values">'
        '<skipped type="pytest.xfail" message="pyxsd 1.6.0 strips constructed XSLT '
        'intermediate trees using placeholder source bytes"/></testcase>'
    )
    report = tmp_path / "proof.xml"
    report.write_text(f"<testsuite>{known}</testsuite>")
    assert len(helpers["_junit_identities"](report)) == 1
    helpers["pytest_gate"](lambda *_args: None, tmp_path, "proof", ())
    report.write_text(f"<testsuite>{known.replace('pytest.xfail', 'pytest.skip')}</testsuite>")
    with pytest.raises(ValueError, match="skipped"):
        helpers["_junit_identities"](report)
    with pytest.raises(ValueError, match="requires every selected test"):
        helpers["pytest_gate"](lambda *_args: None, tmp_path, "proof", ())
    report.write_text(f"<testsuite>{known.replace('test_indirect', 'test_other')}</testsuite>")
    with pytest.raises(ValueError, match="skipped"):
        helpers["_junit_identities"](report)
    report.write_text(
        f"<testsuite>{known.replace('placeholder source bytes', 'other')}</testsuite>"
    )
    with pytest.raises(ValueError, match="skipped"):
        helpers["_junit_identities"](report)


def test_catalog_input_cannot_be_a_checkout(tmp_path):
    result = invoke(
        "lazy-base",
        env={**os.environ, "PYXSD_CATALOG_WHEEL": str(tmp_path), "PATH": ""},
    )
    assert result.returncode != 0
    assert "PYXSD_CATALOG_WHEEL must name a catalog wheel" in result.stderr


def test_wheel_environment_cannot_be_created_under_a_checkout(tmp_path):
    (tmp_path / ".git").mkdir()
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    result = invoke("core-only", env={**os.environ, "TMPDIR": str(scratch), "PATH": ""})
    assert result.returncode != 0
    assert "temporary directory must be outside a checkout" in result.stderr
    assert list(scratch.iterdir()) == []


@pytest.mark.parametrize(
    ("local", "url", "digest", "error"),
    [
        (True, "", "", "require PYXSD_WHEEL_SHA256"),
        (True, "", "bad", "64 hexadecimal"),
        (True, "", "0" * 64, "SHA-256 mismatch"),
        (False, "", "0" * 64, "provide exactly one"),
        (True, "https://example.invalid/pyxsd-a.whl", "0" * 64, "provide exactly one"),
        (False, "http://example.invalid/pyxsd-a.whl", "0" * 64, "must be an HTTPS URL"),
        (False, "https://user@example.invalid/pyxsd-a.whl", "0" * 64, "without credentials"),
        (False, "https://example.invalid/archive.zip", "0" * 64, "must name a pyxsd wheel"),
    ],
)
def test_candidate_is_rejected_before_any_install(tmp_path, local, url, digest, error):
    wheel = tmp_path / "pyxsd-1.5.0-py3-none-any.whl"
    wheel.write_bytes(b"invalid candidate")
    env = {
        **os.environ,
        "PYXSD_WHEEL": str(wheel) if local else "",
        "PYXSD_WHEEL_URL": url,
        "PYXSD_WHEEL_SHA256": digest,
        "PATH": "",  # uv is unavailable: validation must precede any tooling invocation.
    }
    result = invoke("core-only", env=env)
    assert result.returncode != 0
    assert error in result.stderr


@pytest.mark.parametrize("remote", [False, True])
def test_verified_candidate_is_copied_for_installation(tmp_path, remote):
    source = tmp_path / "pyxsd-1.5.0-py3-none-any.whl"
    source.write_bytes(b"candidate bytes")
    tools = tmp_path / "tools"
    tools.mkdir()
    uv = tools / "uv"
    uv.write_text(
        '#!/bin/sh\nif [ "$2" = venv ]; then exit 0; fi\nprintf \'%s\\n\' "$PWD" "$@"\nexit 17\n',
        encoding="utf-8",
    )
    uv.chmod(0o755)
    curl = tools / "curl"
    curl.write_text(
        "#!/bin/sh\n"
        'while [ "$1" != "--output" ]; do shift; done\n'
        'printf "candidate bytes" > "$2"\n',
        encoding="utf-8",
    )
    curl.chmod(0o755)
    result = invoke(
        "core-only",
        env={
            **os.environ,
            "PYXSD_WHEEL": "" if remote else str(source),
            "PYXSD_WHEEL_URL": f"https://example.invalid/{source.name}" if remote else "",
            "PYXSD_WHEEL_SHA256": hashlib.sha256(source.read_bytes()).hexdigest(),
            "PATH": str(tools),
        },
    )
    assert result.returncode != 0
    workdir = Path(next(line for line in result.stdout.splitlines() if line.startswith("/")))
    assert not workdir.resolve().is_relative_to(ROOT)
    assert str(workdir / source.name) in result.stdout
    assert str(source) not in result.stdout


@pytest.mark.parametrize(
    ("missing_lines", "missing_branches", "branch_coverage", "expected"),
    [
        ([1], [[1, 3]], True, None),
        ([2], [], True, ":2: uncovered statement"),
        ([], [[2, 3]], True, ":2: uncovered branch to 3"),
        ([], [], False, "branch coverage"),
        ([], [], True, None),
    ],
)
def test_patch_gate_checks_changed_statements_and_branches(
    tmp_path, missing_lines, missing_branches, branch_coverage, expected
):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(tmp_path), *args], text=True).strip()

    git("init")
    source = tmp_path / "src/pyxsd_catalog/example.py"
    source.parent.mkdir(parents=True)
    source.write_text("def title(value):\n    if value:\n        return 1\n", encoding="utf-8")
    git("add", ".")
    base = git("write-tree")
    source.write_text("def title(value):\n    if not value:\n        return 1\n", encoding="utf-8")
    report = tmp_path / "coverage.json"
    report.write_text(
        json.dumps(
            {
                "meta": {"branch_coverage": branch_coverage},
                "files": {
                    "venv/lib/python3.13/site-packages/pyxsd_catalog/example.py": {
                        "executed_lines": [1, 2, 3],
                        "missing_lines": missing_lines,
                        "executed_branches": [[2, 3], [2, -1]],
                        "missing_branches": missing_branches,
                    },
                },
            }
        ),
        encoding="utf-8",
    )
    result = invoke("patch", "--base", base, "--coverage-json", report, cwd=tmp_path)
    if expected is None:
        assert result.returncode == 0, result.stderr
    else:
        assert result.returncode != 0
        assert expected in result.stderr


@pytest.mark.parametrize(
    ("missing_lines", "missing_branches", "expected"),
    [
        ([1], [], ":1: uncovered statement"),
        ([], [[1, 2]], ":1: uncovered branch to 2"),
        ([], [], None),
    ],
)
def test_patch_gate_checks_release_metadata_script(
    tmp_path, missing_lines, missing_branches, expected
):
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    script = tmp_path / "scripts" / "release_metadata.py"
    script.parent.mkdir()
    script.write_text("value = 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)
    base = subprocess.check_output(["git", "-C", str(tmp_path), "write-tree"], text=True).strip()
    script.write_text("value = 2\n", encoding="utf-8")
    report = tmp_path / "coverage.json"
    report.write_text(
        json.dumps(
            {
                "meta": {"branch_coverage": True},
                "files": {
                    str(script): {
                        "executed_lines": [1] if not missing_lines else [],
                        "missing_lines": missing_lines,
                        "executed_branches": [],
                        "missing_branches": missing_branches,
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    result = invoke("patch", "--base", base, "--coverage-json", report, cwd=tmp_path)
    if expected is None:
        assert result.returncode == 0, result.stderr
    else:
        assert result.returncode != 0
        assert f"scripts/release_metadata.py{expected}" in result.stderr


def test_patch_gate_rejects_coverage_from_another_release_script(tmp_path):
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    script = tmp_path / "scripts" / "release_metadata.py"
    script.parent.mkdir()
    script.write_text("value = 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)
    base = subprocess.check_output(["git", "-C", str(tmp_path), "write-tree"], text=True).strip()
    script.write_text("value = 2\n", encoding="utf-8")
    report = tmp_path / "coverage.json"
    report.write_text(
        json.dumps(
            {
                "meta": {"branch_coverage": True},
                "files": {
                    str(tmp_path / "other" / "scripts" / "release_metadata.py"): {
                        "executed_lines": [1],
                        "missing_lines": [],
                        "executed_branches": [],
                        "missing_branches": [],
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    result = invoke("patch", "--base", base, "--coverage-json", report, cwd=tmp_path)
    assert result.returncode != 0
    assert "missing production coverage data" in result.stderr


def test_catalog_groups_cover_selection_once(tmp_path):
    mod = _fresh_harness("catalog_groups_cover")
    env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    for exclude_darwin_sandbox in (False, True):
        excluded = (
            *(f"--ignore={ROOT / path}" for path in mod.CROSS_FILES),
            *mod.suite_deselections(exclude_darwin_sandbox),
        )
        serial_ids = mod.collect_catalog_nodes(
            sys.executable, tmp_path, env, excluded, "not example_resources"
        )
        grouped_ids = {
            name: mod.collect_catalog_nodes(sys.executable, tmp_path, env, excluded, marker)
            for name, marker in mod.CATALOG_GROUPS
        }
        mod.validate_catalog_selection(serial_ids, grouped_ids)
        combined = Counter(node for nodes in grouped_ids.values() for node in nodes)
        assert combined == Counter(serial_ids)
        assert all(count == 1 for count in combined.values())
        for name, expected in (
            ("test_catalog_groups_cover_selection_once", 1),
            ("test_catalog_group_failure_blocks_coverage", 6),
        ):
            matches = [
                node
                for node in grouped_ids["default"]
                if node.partition("::")[2].split("[", 1)[0] == name
            ]
            assert len(matches) == expected, name


@pytest.mark.parametrize(
    "failure",
    [
        "duplicate-collection",
        "duplicate-report",
        "skipped",
        "missing-report",
        "failed-subprocess",
        None,
    ],
)
def test_catalog_group_failure_blocks_coverage(tmp_path, monkeypatch, failure):
    mod = _fresh_harness(f"catalog_groups_{failure or 'success'}")
    serial = [f"tests/sample.py::test_{index}" for index in range(6)]
    grouped = {
        "default": serial[:2],
        "ci_group_b": serial[2:4],
        "ci_group_c": serial[4:],
    }
    if failure == "duplicate-collection":
        grouped["ci_group_c"] = [grouped["ci_group_b"][0], grouped["ci_group_c"][1]]
    group_by_marker = {marker: name for name, marker in mod.CATALOG_GROUPS}

    def fake_collect(python, work, env, excluded, marker):
        if marker == "not example_resources":
            return serial
        return grouped[group_by_marker[marker]]

    monkeypatch.setattr(mod, "collect_catalog_nodes", fake_collect)
    snapshots = []

    def write_report(argv, kwargs, group):
        token = next(arg for arg in argv if arg.startswith("--junitxml="))
        report = token.partition("=")[2]
        env = kwargs["env"]
        snapshots.append((group, env["TMPDIR"], env["COVERAGE_FILE"]))
        if failure == "failed-subprocess" and group == "ci_group_b":
            raise subprocess.CalledProcessError(2, argv)
        if failure == "missing-report" and group == "ci_group_b":
            return subprocess.CompletedProcess(argv, 0)
        cases = []
        for index in range(len(grouped[group])):
            name = f"test_{index}"
            if group == "ci_group_c" and failure == "duplicate-report":
                name = "test_duplicate"
            marker = (
                '<skipped message="missing prerequisite"/>'
                if failure == "skipped" and group == "ci_group_b" and index == 0
                else ""
            )
            cases.append(
                f'<testcase file="tests/sample.py" classname="tests.sample.{group}" '
                f'name="{name}">{marker}</testcase>'
            )
        (Path(kwargs["cwd"]) / report).write_text(
            f'<testsuite tests="{len(cases)}">{"".join(cases)}</testsuite>', encoding="utf-8"
        )
        return subprocess.CompletedProcess(argv, 0)

    fault = SimpleNamespace(
        run=lambda argv, **kwargs: write_report(
            argv,
            kwargs,
            Path(
                next(arg for arg in argv if arg.startswith("--junitxml=")).partition("=")[2]
            ).stem.removeprefix("catalog-only-"),
        ),
        CompletedProcess=subprocess.CompletedProcess,
        CalledProcessError=subprocess.CalledProcessError,
        DEVNULL=subprocess.DEVNULL,
    )
    monkeypatch.setattr(mod, "subprocess", fault)
    combined = []

    def run_combine(*command):
        combined.append(command)

    arguments = (sys.executable, tmp_path, {}, (), ("--cov",), 2, run_combine)
    if failure is None:
        mod.catalog_only_stage(*arguments)
        assert combined == [("-m", "coverage", "combine")]
        assert len(snapshots) == 3
        assert len({tmp for _, tmp, _ in snapshots}) == 3
        assert {group for group, _, _ in snapshots} == set(grouped)
        for group, _, coverage_file in snapshots:
            assert coverage_file == str(tmp_path / f".coverage.{group}")
        return
    with pytest.raises((ValueError, subprocess.CalledProcessError)):
        mod.catalog_only_stage(*arguments)
    assert combined == []
    if failure != "duplicate-collection":
        assert len(snapshots) == 3
