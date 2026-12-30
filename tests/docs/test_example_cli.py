"""Smoke-test documented CLI entry points without relying on test imports."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RENDERER_CLIS = sorted(
    path.relative_to(ROOT).as_posix()
    for server in ROOT.glob("examples/*/server.py")
    for path in server.parent.glob("*.py")
    if '__name__ == "__main__"' in path.read_text(encoding="utf-8")
)


@pytest.mark.parametrize("relative", RENDERER_CLIS)
def test_renderer_cli_help_runs_from_repo_root(relative: str):
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    result = subprocess.run(
        [sys.executable, relative, "--help"],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "usage:" in result.stdout.lower()
