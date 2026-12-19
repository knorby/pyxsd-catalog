"""Contracts for the standalone distribution's required CI gates."""

import hashlib
import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
HARNESS = ROOT / "scripts/test_installed_wheel.py"
PYTHONS = ["3.11", "3.12", "3.13", "3.14", "3.15"]


def read_workflow(name):
    path = ROOT / ".github" / "workflows" / f"{name}.yml"
    assert path.is_file(), f"missing required workflow: {name}"
    return yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)


def commands(job):
    return "\n".join(step.get("run", "") for step in job["steps"])


def test_ci_runs_lint_and_base_without_renderer_extras():
    jobs = read_workflow("ci")["jobs"]
    lint = commands(jobs["quality"])
    for invocation in (
        "uv lock --check",
        "ruff check .",
        "ruff format --check .",
        "pre-commit run --all-files",
        "actionlint",
    ):
        assert invocation in lint
    base = jobs["base"]
    assert base["strategy"]["matrix"]["python"] == PYTHONS
    assert "test_installed_wheel.py core-only" in commands(base)
    assert "test_installed_wheel.py lazy-base" in commands(base)
    assert "test_installed_wheel.py clean-worker" in commands(base)
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["project"]["dependencies"] == []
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


def test_required_real_tool_and_patch_coverage_matrix():
    workflow = read_workflow("integration")
    job = workflow["jobs"]["real-tools"]
    assert job["strategy"]["matrix"]["python"] == PYTHONS
    assert job["env"]["PYXSD_REQUIRE_PANDOC"] == "1"
    run = commands(job)
    assert "brew install pandoc pango" in run
    assert "test_installed_wheel.py suite" in run
    assert "test_installed_wheel.py patch" in run
    assert "github.event.pull_request.base.sha" in str(job)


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
