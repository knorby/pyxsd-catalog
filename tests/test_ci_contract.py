"""Contracts for the standalone distribution's required CI gates."""

import hashlib
import json
import os
import runpy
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
    assert set(job["strategy"]["matrix"]["os"]) == {"ubuntu-latest", "macos-15"}
    assert "brew install pango" in run
    assert "libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz0b bubblewrap" in run
    assert "brew install pandoc" not in run
    suite_steps = [
        step for step in job["steps"] if "test_installed_wheel.py suite" in step.get("run", "")
    ]
    assert len(suite_steps) == 2
    assert {step["if"] for step in suite_steps} == {"runner.os == 'Linux'", "runner.os == 'macOS'"}
    for step in suite_steps:
        if step["if"] == "runner.os == 'Linux'":
            assert "--exclude-darwin-sandbox" in step["run"]
        else:
            assert 'DYLD_FALLBACK_LIBRARY_PATH="$(brew --prefix)/lib"' in step["run"]
            assert "--exclude-darwin-sandbox" not in step["run"]
    assert "pandoc_version=3.14" in run
    assert "shasum -a 256 -c" in run
    assert "pandoc-3.14-linux-amd64.tar.gz" in run
    assert "pandoc-3.14-arm64-macOS.zip" in run
    assert "pandoc-3.14-x86_64-macOS.zip" in run
    assert "test_installed_wheel.py suite" in run
    patch_steps = [
        step for step in job["steps"] if "test_installed_wheel.py patch" in step.get("run", "")
    ]
    assert len(patch_steps) == 1 and patch_steps[0]["if"] == "runner.os == 'macOS'"
    assert "github.event.pull_request.base.sha" in str(job)


def test_only_darwin_sandbox_proofs_are_deselected_on_ubuntu():
    harness = runpy.run_path(str(HARNESS))
    suite_deselections = harness["suite_deselections"]
    macos = suite_deselections(False)
    linux = suite_deselections(True)
    assert linux[: len(macos)] == macos
    assert set(linux) - set(macos) == {
        f"--deselect=tests/{node}"
        for node in (
            "test_xhtml_publication.py::test_real_transports_use_declared_type_for_extensionless_stylesheet[cli]",
            "test_xhtml_publication.py::test_real_confined_cli_refuses_cross_origin_member_lookalikes",
            "test_xhtml_publication.py::test_real_confined_cli_preserves_scheme_relative_authority_in_html_and_css",
            "test_xhtml_publication.py::test_real_confined_cli_resolves_every_reference_form",
            "test_xhtml_publication.py::test_real_confined_cli_resolves_normalized_members",
            "test_xhtml_publication.py::test_real_confined_cli_article_pdf",
            "test_xrechnung_local_transports.py::test_real_weasyprint_cli_allowed_asset",
            "test_xrechnung_local_transports.py::test_real_weasyprint_cli_provider_route",
            "test_xrechnung_local_transports.py::test_real_weasyprint_cli_supports_probe",
            "test_xrechnung_local_transports.py::test_real_weasyprint_cli_denied_asset",
            "test_xrechnung_local_transports.py::test_real_weasyprint_cli_network_denied",
        )
    }
    assert "tests/test_xrechnung_cli.py" in harness["CROSS_FILES"]
    assert "tests/integration/test_pipeline_uvx_catalog.py" in harness["CROSS_FILES"]


def test_darwin_deselections_match_collected_nodes():
    harness = runpy.run_path(str(HARNESS))

    def collect(options):
        files = [
            str(ROOT / path)
            for path in (
                "tests/test_xhtml_publication.py",
                "tests/test_xrechnung_local_transports.py",
            )
        ]
        completed = subprocess.run(
            [sys.executable, "-I", "-m", "pytest", "--collect-only", "-q", *files, *options],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert completed.returncode == 0, completed.stdout + completed.stderr
        return {line.strip() for line in completed.stdout.splitlines() if "::" in line}

    baseline = collect(())
    remaining = collect(harness["suite_deselections"](True))
    for node in (*harness["CROSS_NODES"], *harness["DARWIN_SANDBOX_NODES"]):
        if node.split("::", 1)[0] not in {
            "tests/test_xrechnung_local_transports.py",
            "tests/test_xhtml_publication.py",
        }:
            continue
        matching = {item for item in baseline if item == node or item.startswith(f"{node}[")}
        assert matching, f"selector matches no node: {node}"
        assert not matching & remaining, f"selector did not deselect: {node}"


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
    names = {"pytest", "pytest-cov", "pypdf", "pyyaml", "reportlab", "weasyprint", "html5lib"}
    assert {
        f"{package['name']}=={package['version']}"
        for package in locked["package"]
        if package["name"] in names
    } <= requirements
    assert all("pyxsd-catalog" not in line and "file:" not in line for line in requirements)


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


@pytest.mark.parametrize("skipped", [False, True])
def test_required_pytest_gate_reports_properties_and_rejects_skips(tmp_path, skipped):
    pytest_gate = runpy.run_path(str(HARNESS))["pytest_gate"]

    def run(*args):
        assert "junit_family=xunit1" in args
        skip = '<skipped message="missing native tool"/>' if skipped else ""
        (tmp_path / "proof.xml").write_text(
            f'<testsuite><testcase name="provider">{skip}</testcase></testsuite>'
        )

    if skipped:
        with pytest.raises(ValueError, match="provider: missing native tool"):
            pytest_gate(run, tmp_path, "proof", ())
    else:
        pytest_gate(run, tmp_path, "proof", ())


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
