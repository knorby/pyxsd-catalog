"""Offline tests for musicxml example sources and formatting."""

from __future__ import annotations

import tomllib
from importlib import import_module
from pathlib import Path

import pytest


def test_render_helpers_escape_and_wrap():
    render = import_module("examples.musicxml.common.render")
    assert render.esc('<a href="x">&amp;</a>') == "&lt;a href=&quot;x&quot;&gt;&amp;amp;&lt;/a&gt;"
    assert render.num(1.0) == "1"
    assert render.num(-0.0001) == "0"
    assert render.num(2.567) == "2.57"
    out = render.svg("<rect/>", width=800, height=600)
    assert out.startswith('<svg xmlns="http://www.w3.org/2000/svg" width="800" height="600"')
    assert out.endswith('viewBox="0 0 800 600"><rect/></svg>')


MUSICXML_RESOURCE = "catalog:pyxsd-catalog/resource/musicxml-4.0-xsd@4.0"


def test_musicxml_selects_only_the_verified_catalog_schema():
    root = Path(__file__).resolve().parents[2]
    selection = tomllib.loads(
        (root / "examples" / "musicxml" / "sources.toml").read_text(encoding="utf-8")
    )
    assert selection == {"musicxml-schema": {"resource": MUSICXML_RESOURCE}}
    sources = import_module("examples.musicxml.common.sources")
    assert sources.SOURCE_IDS == {"musicxml-schema": MUSICXML_RESOURCE}
    for name in (
        "resource",
        "materialize",
        "samples",
        "resolve_sample",
        "fetch_sources",
        "cache_root",
        "SETUP_HINT",
        "SETTINGS",
        "CACHE_ROOT",
    ):
        assert hasattr(sources, name), name
    assert sources.CACHE_ROOT is None
    assert "examples/musicxml/download_sources.py" in sources.SETUP_HINT
    assert MUSICXML_RESOURCE in sources.SETUP_HINT


@pytest.mark.parametrize(
    "relative",
    [
        "examples/musicxml/common/sources.py",
        "examples/musicxml/download_sources.py",
        "examples/musicxml/common/schemas.py",
    ],
)
def test_musicxml_family_has_no_legacy_cache_or_downloader_code(relative):
    path = Path(__file__).resolve().parents[2] / relative
    text = path.read_text(encoding="utf-8")
    for forbidden in (
        ".cache/",
        '".cache"',
        "urllib",
        "zipfile",
        "verified.json",
        "require_cache",
        "cache_path",
        "_download",
        "hashlib",
        "MIRROR_PREFIXES",
    ):
        assert forbidden not in text, (relative, forbidden)
