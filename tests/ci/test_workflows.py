"""CI workflow gates: what each job runs, on which interpreters, and with which extras.

The workflows select harness modes; the harness itself is pinned by
``test_installed_harness.py``. These tests read the workflow text so a renamed
or removed gate, a dropped interpreter, or a vocabulary extra cannot slip into
CI unnoticed.
"""

from __future__ import annotations

import re
import runpy
import tomllib
from pathlib import Path

import pytest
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
        assert "--catalog-workers 3" in text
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


@pytest.mark.parametrize(("workflow", "name"), [("ci", "base"), ("integration", "real-tools")])
def test_matrix_jobs_run_the_harness_under_the_matrix_interpreter(workflow, name):
    job = read_workflow(workflow)["jobs"][name]
    steps = job["steps"]
    (setup,) = [step for step in steps if step.get("uses", "").startswith("astral-sh/setup-uv@")]
    assert setup["with"]["python-version"] == "${{ matrix.python }}"
    (select,) = [step for step in steps if "uv python install" in command(step)]
    run = command(select)
    # setup-uv only pins UV_PYTHON. The harness mirrors the interpreter that
    # invokes it, so `python` on PATH must be the matrix interpreter itself
    # before any harness mode runs. `uv python find` prefers a `.venv` in the
    # working directory even for --managed-python, so the lookup must run
    # outside the workspace.
    assert 'uv python install "${{ matrix.python }}"' in run
    assert (
        'cd "$RUNNER_TEMP" && dirname "$(uv python find --managed-python "${{ matrix.python }}")"'
    ) in run
    assert run.rstrip().endswith('echo "$bin" >> "$GITHUB_PATH"')
    assert steps.index(setup) < steps.index(select) < steps.index(harness_steps(job)[0][0])


def test_workflows_never_install_a_vocabulary_extra_or_name_a_retired_layout():
    text = workflow_text("ci", "integration", "release")
    assert "xrechnung" not in text
    assert "pyxsd_catalog.adapters" not in text
    assert "pyxsd.official" not in text
    assert set(re.findall(r"pyxsd-catalog\[([^\]]*)\]", text)) == set()
    assert set(re.findall(r"pyxsd_catalog\[[^\]]*\]", text)) == set()


def test_project_and_lock_declare_the_same_backend_extras_only():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["project"]["dependencies"] == ["pyxsd>=1.6,<2"]
    extras = project["project"]["optional-dependencies"]
    assert extras == {
        "html5lib": ["html5lib>=1.1"],
        "markdown-it": ["markdown-it-py>=4,<5", "linkify-it-py>=1,<3"],
        "numpy": ["numpy>=2,<3"],
        "reportlab": ["reportlab>=5,<6"],
        "scipy": ["scipy>=1.14,<2"],
        "tinycss2": ["tinycss2>=1.5.1,<2"],
        "weasyprint": ["weasyprint>=70,<71"],
    }
    assert "xrechnung" not in extras
    assert "sources" not in project["tool"].get("uv", {})
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    (catalog,) = [package for package in lock["package"] if package["name"] == "pyxsd-catalog"]
    assert catalog["dependencies"] == [{"name": "pyxsd"}]
    locked_extras = catalog["optional-dependencies"]
    assert set(locked_extras) == set(extras) and "xrechnung" not in locked_extras
    for extra, specifiers in extras.items():
        assert {item["name"] for item in locked_extras[extra]} == {
            re.match(r"[A-Za-z0-9._-]+", specifier)[0] for specifier in specifiers
        }, extra
    locked = {package["name"] for package in lock["package"]}
    assert {
        item["name"] for dependencies in locked_extras.values() for item in dependencies
    } <= locked
    # A system executable is provisioned by the operator; no Python
    # distribution is locked for Pandoc or resvg.
    assert not {"pandoc", "pandocfilters", "resvg"} & locked


def test_quality_job_pins_coverage_and_pre_commit_hook_set():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert not project["tool"].get("uv", {}).get("sources")
    assert project["tool"]["coverage"]["run"] == {"branch": True, "source": ["pyxsd_catalog"]}
    hooks = yaml.safe_load((ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8"))
    enabled = {hook["id"] for repo in hooks["repos"] for hook in repo["hooks"]}
    assert {
        "ruff-check",
        "ruff-format",
        "detect-aws-credentials",
        "detect-private-key",
        "gitleaks-system",
        "trufflehog",
        "shellcheck",
        "python-no-eval",
    } <= enabled
    job = read_workflow("ci")["jobs"]["quality"]
    assert "pre-commit validate-config" in "\n".join(command(step) for step in job["steps"])


def test_real_tools_job_installs_pinned_pandoc_and_resvg_and_native_libraries():
    job = read_workflow("integration")["jobs"]["real-tools"]
    run = "\n".join(command(step) for step in job["steps"])
    assert "brew install pango" in run
    assert "libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz0b bubblewrap" in run
    assert "brew install pandoc" not in run
    for token in (
        "pandoc_version=3.14",
        "shasum -a 256 -c",
        "pandoc-3.14-linux-amd64.tar.gz",
        "pandoc-3.14-arm64-macOS.zip",
        "pandoc-3.14-x86_64-macOS.zip",
        "resvg_tag=v0.51.0",
        "resvg-linux-x86_64.tar.gz",
        "resvg-macos-aarch64.zip",
        "resvg-macos-x86_64.zip",
        "PYXSD_PANDOC_UPSTREAM_RNC=$grammar",
        "Pandoc XML grammar is unavailable at the pinned upstream URL",
    ):
        assert token in run, token
    manifest = tomllib.loads(
        (ROOT / "src/pyxsd_catalog/pandoc/manifests/xml.toml").read_text(encoding="utf-8")
    )
    resource = manifest["resources"]["pandoc-xml-rnc"]
    assert resource["sha256"] in run
    assert resource["url"] in run
    patch_steps = [
        step for step in job["steps"] if "test_installed_wheel.py patch" in command(step)
    ]
    assert len(patch_steps) == 1 and patch_steps[0]["if"] == "runner.os == 'macOS'"
    assert "github.event.pull_request.base.sha" in str(job)


def test_resvg_provisioning_pins_match_the_harness():
    harness = runpy.run_path(str(ROOT / "scripts" / "test_installed_wheel.py"))
    expected = {
        "darwin-arm64": "83b83a7cceeb6266d4915d9af3062c228bdd4a0234715ac7cd06bd702c9cf9d6",
        "darwin-x86_64": "a77189b151dfbe9ad7f6df94592828661482b97445b3e84b2222b8091177640e",
        "linux-x86_64": "fa6d8b1fb091c23cb1528fb42a2f747a0d406887dca199d1d31e216aed0550ce",
    }
    assert harness["RESVG_BINARY_SHA256"] == expected
    assert harness["RESVG_VERSION"] == "0.51.0"
    text = workflow_text("integration")
    for digest in expected.values():
        assert digest in text, digest
    for archive_digest in (
        "e2a3e1fd663fe4d1bb9569b8080dd86115194a47cdf3462c98bdcb2f1c453bb8",
        "6720c6c1cea5ea65297571a49f765183c3074977a9e84554cdc036296c5c7b57",
        "7456793302f49bafba1f7438c4e6d23e86c9596d1d3fa017c9b0e6afc4c25b1b",
    ):
        assert archive_digest in text, archive_digest


@pytest.mark.parametrize("name", ["ci", "integration"])
def test_workflows_are_read_only_and_accept_paired_candidate_inputs(name):
    workflow = read_workflow(name)
    inputs = workflow["on"]["workflow_dispatch"]["inputs"]
    assert inputs["core_wheel_url"]["required"] == inputs["core_wheel_sha256"]["required"] == "true"
    assert workflow["permissions"] == {"contents": "read"}
    for job in workflow["jobs"].values():
        assert "continue-on-error" not in job
        for step in job["steps"]:
            assert "continue-on-error" not in step
            action = step.get("uses", "")
            run = step.get("run", "")
            assert not any(word in action for word in ("publish", "upload", "release", "deploy"))
            assert not any(
                command in run
                for command in ("uv publish", "twine upload", "git tag", "git push", "../pyxsd")
            )
            if action.startswith("actions/checkout@"):
                assert not {"repository", "path"} & step.get("with", {}).keys()
                assert step["with"]["persist-credentials"] == "false"


def test_release_workflow_is_manual_read_only_and_dry_run_default():
    workflow = read_workflow("release")
    assert set(workflow["on"]) == {"workflow_dispatch"}
    inputs = workflow["on"]["workflow_dispatch"]["inputs"]
    assert inputs["dry_run"]["type"] == "boolean"
    assert inputs["dry_run"]["default"] == "true"
    assert inputs["core_wheel_url"]["required"] == "true"
    assert inputs["core_wheel_sha256"]["required"] == "true"
    assert workflow["permissions"] == {"contents": "read"}
    for job in workflow["jobs"].values():
        assert "continue-on-error" not in job
        run = "\n".join(command(step) for step in job["steps"])
        assert "build_release_assets.py build" in run
        assert run.count("build_release_assets.py build") >= 2
        assert "build_release_assets.py verify" in run
        (guard,) = [
            step for step in job["steps"] if "build_release_assets.py check-lock" in command(step)
        ]
        assert guard["if"] == "${{ !inputs.dry_run }}"
        for step in job["steps"]:
            assert "continue-on-error" not in step
            action = step.get("uses", "")
            step_run = command(step)
            assert not any(word in action for word in ("publish", "upload", "release", "deploy"))
            assert not any(
                forbidden in step_run
                for forbidden in (
                    "uv publish",
                    "twine upload",
                    "git tag",
                    "git push",
                    "gh release",
                    "../pyxsd",
                )
            )
            if action.startswith("actions/checkout@"):
                assert not {"repository", "path"} & step.get("with", {}).keys()
                assert step["with"]["persist-credentials"] == "false"
