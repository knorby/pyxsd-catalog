"""Enforce full statement and branch coverage of the executable SVG example scripts.

The README blocks run the example scripts as subprocesses, so process coverage
cannot attribute their lines. This gate runs the focused in-process branch
tests in ``tests/svg/test_example_scripts.py`` under ``coverage`` against a
fresh verified cache and requires 100% statement and branch coverage for every
``examples/svg/*.py`` script.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from pyxsd.catalog import Catalog

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_ID = "catalog:pyxsd-catalog/schema/svg-tiny-1.2@1"
SCRIPTS = (
    "examples/svg/download_sources.py",
    "examples/svg/inspect_shapes.py",
    "examples/svg/render.py",
)


def _coverage_env(tmp_path: Path, cache: Path) -> dict[str, str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in {"PYTHONPATH", "PYTHONHOME", "COVERAGE_FILE", "COVERAGE_RCFILE"}
    }
    env["PYXSD_SVG_EXAMPLE_CACHE"] = str(cache)
    env["COVERAGE_FILE"] = str(tmp_path / ".coverage")
    return env


def test_example_scripts_have_full_statement_and_branch_coverage(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    Catalog.discover().schema_source(SCHEMA_ID, cache_root=cache).fetch()
    rcfile = tmp_path / "coverage.rc"
    rcfile.write_text("[run]\nbranch = True\n", encoding="utf-8")
    data_file = tmp_path / ".coverage"
    env = _coverage_env(tmp_path, cache)
    run = subprocess.run(
        [
            sys.executable,
            "-m",
            "coverage",
            "run",
            f"--rcfile={rcfile}",
            "--branch",
            f"--data-file={data_file}",
            "--include=examples/svg/*",
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            str(ROOT / "tests" / "svg" / "test_example_scripts.py"),
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=900,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    report_file = tmp_path / "coverage.json"
    report = subprocess.run(
        [
            sys.executable,
            "-m",
            "coverage",
            "json",
            f"--rcfile={rcfile}",
            f"--data-file={data_file}",
            "--include=examples/svg/*",
            "-o",
            str(report_file),
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    assert report.returncode == 0, report.stdout + report.stderr
    files = json.loads(report_file.read_text(encoding="utf-8"))["files"]
    assert sorted(files) == sorted(SCRIPTS)
    for name in SCRIPTS:
        entry = files[name]
        summary = entry["summary"]
        assert summary["covered_lines"] == summary["num_statements"], (
            name,
            entry["missing_lines"],
        )
        assert summary["covered_branches"] == summary["num_branches"], (
            name,
            entry["missing_branches"],
        )
        assert summary["percent_covered"] == 100.0, (name, summary)
