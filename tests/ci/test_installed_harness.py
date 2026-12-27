"""The installed-wheel harness selects real tests, backend-only extras, and no retired layout.

The harness is loaded as data. Its selections are checked against the test
tree and against pytest's own collection, so a deleted, renamed, or stale
test path cannot stay selected, and the Linux suite deselects exactly the
sandbox-exec proofs that skip themselves everywhere else.
"""

from __future__ import annotations

import hashlib
import runpy
import subprocess
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
HARNESS = ROOT / "scripts" / "test_installed_wheel.py"
BACKEND_EXTRAS = {"html5lib", "reportlab", "weasyprint"}
FILE_SELECTIONS = ("CROSS_FILES", "LAZY_TESTS", "CLEAN_WORKER_TESTS")
NODE_SELECTIONS = ("CROSS_NODES", "DARWIN_SANDBOX_NODES")


@pytest.fixture(scope="module")
def harness() -> dict:
    return runpy.run_path(str(HARNESS))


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
        assert selector.startswith("tests/") and selector.endswith(".py"), selector
        assert (ROOT / selector).is_file(), selector
    # The dependency-free base gates never select an old flat test module;
    # family and seam directories own every selected file.
    for name in ("LAZY_TESTS", "CLEAN_WORKER_TESTS"):
        assert harness[name], name
        assert all(selector.count("/") >= 2 for selector in harness[name]), harness[name]
    assert set(harness["LAZY_TESTS"]).isdisjoint(harness["CLEAN_WORKER_TESTS"])
    assert set(harness["CLEAN_WORKER_TESTS"]) <= set(harness["CROSS_FILES"])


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
    assert set(harness["CATALOG_EXTRAS"]) == BACKEND_EXTRAS
    assert set(harness["CATALOG_EXTRAS"]) == set(project["project"]["optional-dependencies"])
    assert set(harness["RENDERERS"]) == BACKEND_EXTRAS | {"pypdfium2"}


def test_harness_names_no_retired_identity_or_flat_layout():
    source = HARNESS.read_text(encoding="utf-8")
    for retired in (
        "pyxsd.official",
        ":official:",
        "pyxsd_catalog.adapters",
        "xrechnung",
        "test_core_wheel_xhtml",
        "test_xrechnung_cli",
    ):
        assert retired not in source, retired


def test_suite_mode_installs_the_backend_extras_only(tmp_path, harness, monkeypatch):
    """The suite install command names the core extras and exactly the backend extras."""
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
        f"{catalog}[html5lib,reportlab,weasyprint]",
        "pytest",
        "pypdf",
        "pytest-cov",
        "pyyaml",
        "pypdfium2",
    ]
