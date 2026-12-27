"""CI workflow gates: what each job runs, on which interpreters, and with which extras.

The workflows select harness modes; the harness itself is pinned by
``test_installed_harness.py``. These tests read the workflow text so a renamed
or removed gate, a dropped interpreter, or a vocabulary extra cannot slip into
CI unnoticed.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
HARNESS_MODE = re.compile(
    r"test_installed_wheel\.py (core-only|lazy-base|clean-worker|suite|patch)"
)
PYTHONS = ["3.11", "3.12", "3.13", "3.14", "3.15"]
OPERATING_SYSTEMS = {"ubuntu-latest", "macos-15"}
BASE_MODES = ["core-only", "lazy-base", "clean-worker"]


def read_workflow(name: str) -> dict:
    path = WORKFLOWS / f"{name}.yml"
    assert path.is_file(), f"missing required workflow: {name}"
    return yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)


def command(step: dict) -> str:
    return step.get("run", "")


def harness_steps(job: dict) -> list[tuple[dict, str, str]]:
    """Return ``(step, command, mode)`` for every harness invocation of a job."""
    return [
        (step, command(step), mode)
        for step in job["steps"]
        for mode in HARNESS_MODE.findall(command(step))
    ]


def workflow_text(*names: str) -> str:
    return "\n".join((WORKFLOWS / f"{name}.yml").read_text(encoding="utf-8") for name in names)


def test_quality_job_checks_the_lock_lint_hooks_and_workflows():
    job = read_workflow("ci")["jobs"]["quality"]
    text = "\n".join(command(step) for step in job["steps"])
    for invocation in (
        "uv lock --check",
        "ruff check .",
        "ruff format --check .",
        "pre-commit validate-config",
        "pre-commit run --all-files",
        "actionlint",
    ):
        assert invocation in text, invocation


def test_base_job_runs_core_only_lazy_base_and_clean_worker_on_every_python():
    job = read_workflow("ci")["jobs"]["base"]
    assert job["strategy"]["matrix"]["python"] == PYTHONS
    assert job["strategy"]["fail-fast"] == "false"
    found = harness_steps(job)
    assert [mode for _, _, mode in found] == BASE_MODES
    (core, lazy, clean) = [step for step, _, _ in found]
    # Core-only proves that no catalog is installed; the two catalog gates
    # build the wheel first and hand it to the harness explicitly.
    assert "PYXSD_CATALOG_WHEEL" not in command(core)
    assert job["steps"].index(core) < job["steps"].index(lazy) < job["steps"].index(clean)
    build = [step for step in job["steps"] if command(step).split() == ["uv", "build"]]
    assert len(build) == 1 and job["steps"].index(build[0]) == job["steps"].index(lazy) - 1
    for step in (lazy, clean):
        assert "python -I scripts/test_installed_wheel.py" in command(step)
        assert 'PYXSD_CATALOG_WHEEL="${wheel[0]}"' in command(step)
        assert "wheel=(dist/pyxsd_catalog-*.whl)" in command(step)
    assert job["env"] == {
        "PYXSD_WHEEL_URL": "${{ inputs.core_wheel_url || vars.PYXSD_WHEEL_URL }}",
        "PYXSD_WHEEL_SHA256": "${{ inputs.core_wheel_sha256 || vars.PYXSD_WHEEL_SHA256 }}",
    }


def test_real_tools_job_runs_the_suite_on_both_systems_and_the_patch_gate_on_macos():
    job = read_workflow("integration")["jobs"]["real-tools"]
    assert job["strategy"]["matrix"]["python"] == PYTHONS
    assert set(job["strategy"]["matrix"]["os"]) == OPERATING_SYSTEMS
    assert job["strategy"]["fail-fast"] == "false"
    assert job["env"]["PYXSD_REQUIRE_PANDOC"] == "1"
    suite = [(step, text) for step, text, mode in harness_steps(job) if mode == "suite"]
    assert len(suite) == 2
    assert {step["if"] for step, _ in suite} == {
        "runner.os == 'Linux'",
        "runner.os == 'macOS'",
    }
    for step, text in suite:
        assert 'PYXSD_CATALOG_WHEEL="${wheel[0]}"' in text
        if step["if"] == "runner.os == 'Linux'":
            assert "--exclude-darwin-sandbox" in text
            assert "DYLD_FALLBACK_LIBRARY_PATH" not in text
        else:
            assert "--exclude-darwin-sandbox" not in text
            assert 'DYLD_FALLBACK_LIBRARY_PATH="$(brew --prefix)/lib"' in text
    patch = [(step, text) for step, text, mode in harness_steps(job) if mode == "patch"]
    assert len(patch) == 1 and patch[0][0]["if"] == "runner.os == 'macOS'"
    assert "PATCH_BASE" in patch[0][1]
    assert [mode for _, _, mode in harness_steps(job)] == ["suite", "suite", "patch"]


def test_workflows_never_install_a_vocabulary_extra_or_name_a_retired_layout():
    text = workflow_text("ci", "integration", "release")
    assert "xrechnung" not in text
    assert "pyxsd_catalog.adapters" not in text
    assert "pyxsd.official" not in text
    assert set(re.findall(r"pyxsd-catalog\[([^\]]*)\]", text)) == set()
    assert set(re.findall(r"pyxsd_catalog\[[^\]]*\]", text)) == set()


def test_project_and_lock_declare_the_same_backend_extras_only():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["project"]["dependencies"] == []
    extras = project["project"]["optional-dependencies"]
    assert extras == {
        "html5lib": ["html5lib>=1.1"],
        "reportlab": ["reportlab>=5,<6"],
        "weasyprint": ["weasyprint>=70,<71"],
    }
    assert "xrechnung" not in extras
    assert "sources" not in project["tool"].get("uv", {})
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    (catalog,) = [package for package in lock["package"] if package["name"] == "pyxsd-catalog"]
    locked_extras = catalog["optional-dependencies"]
    assert set(locked_extras) == set(extras) and "xrechnung" not in locked_extras
    for extra, specifiers in extras.items():
        assert [item["name"] for item in locked_extras[extra]] == [
            re.match(r"[A-Za-z0-9._-]+", specifier)[0] for specifier in specifiers
        ], extra
    locked = {package["name"] for package in lock["package"]}
    assert {"html5lib", "reportlab", "weasyprint"} <= locked
    # A system executable is provisioned by the operator; no Python
    # distribution is locked for Pandoc or resvg.
    assert not {"pandoc", "pandocfilters", "resvg"} & locked
