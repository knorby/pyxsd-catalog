"""Validate executable declarations in the contribution guide."""

import re
import tomllib
from pathlib import Path

import pytest

GUIDE = Path(__file__).resolve().parents[2] / "CONTRIBUTING.md"


def _toml_fences(text: str) -> list[str]:
    return re.findall(r"```toml\n(.*?)```", text, re.DOTALL)


def test_contribution_toml_fences_parse():
    snippets = _toml_fences(GUIDE.read_text(encoding="utf-8"))
    assert snippets
    for snippet in snippets:
        tomllib.loads(snippet)


def test_invalid_contribution_toml_is_rejected():
    (snippet,) = _toml_fences("```toml\n[broken\n```")
    with pytest.raises(tomllib.TOMLDecodeError):
        tomllib.loads(snippet)
