"""Offline tests for bpmn example sources and formatting."""

from __future__ import annotations

import tomllib
from importlib import import_module
from pathlib import Path

import pytest


def test_render_helpers_escape_and_wrap():
    render = import_module("examples.bpmn.common.render")
    assert render.esc('<a href="x">&amp;</a>') == "&lt;a href=&quot;x&quot;&gt;&amp;amp;&lt;/a&gt;"
    assert render.num(1.0) == "1"
    assert render.num(-0.0001) == "0"
    assert render.num(2.567) == "2.57"
    out = render.svg("<rect/>", width=800, height=600)
    assert out.startswith('<svg xmlns="http://www.w3.org/2000/svg" width="800" height="600"')
    assert out.endswith('viewBox="0 0 800 600"><rect/></svg>')


BPMN_SCHEMA_COMMIT = "ee4826e5e76c2348a1510ef46a2f4ccd3b080e48"
BPMN_JS_COMMIT = "e7b7435ed60f662b3d80caaefe5dccba5d3a4c75"
BPMN_EXAMPLES_COMMIT = "e6a99f5c6741599476859c65c6c05a17e2186ae5"
BPMN_RESOURCE = "catalog:pyxsd-catalog/resource/"
BPMN_SCHEMA_SELECTION = {
    "bpmn-schema": {
        "entry": "BPMN20.xsd",
        "files": [
            ("BPMN20.xsd", f"{BPMN_RESOURCE}bpmn-2.0-bpmn20-xsd@{BPMN_SCHEMA_COMMIT}"),
            ("BPMNDI.xsd", f"{BPMN_RESOURCE}bpmn-2.0-bpmndi-xsd@{BPMN_SCHEMA_COMMIT}"),
            ("DC.xsd", f"{BPMN_RESOURCE}bpmn-2.0-dc-xsd@{BPMN_SCHEMA_COMMIT}"),
            ("DI.xsd", f"{BPMN_RESOURCE}bpmn-2.0-di-xsd@{BPMN_SCHEMA_COMMIT}"),
            ("Semantic.xsd", f"{BPMN_RESOURCE}bpmn-2.0-semantic-xsd@{BPMN_SCHEMA_COMMIT}"),
        ],
    },
    "bpmn-data": {
        "entry": "starter.bpmn",
        "files": [
            (
                "nested-subprocesses.bpmn",
                f"{BPMN_RESOURCE}bpmn-js-nested-subprocesses-bpmn@{BPMN_JS_COMMIT}",
            ),
            (
                "sequence-flows.bpmn",
                f"{BPMN_RESOURCE}bpmn-js-sequence-flows-bpmn@{BPMN_JS_COMMIT}",
            ),
            ("simple.bpmn", f"{BPMN_RESOURCE}bpmn-js-simple-bpmn@{BPMN_JS_COMMIT}"),
            (
                "starter.bpmn",
                f"{BPMN_RESOURCE}bpmn-js-examples-starter-bpmn@{BPMN_EXAMPLES_COMMIT}",
            ),
        ],
    },
}


def test_bpmn_selects_only_verified_catalog_resources():
    root = Path(__file__).resolve().parents[2]
    selection = tomllib.loads(
        (root / "examples" / "bpmn" / "sources.toml").read_text(encoding="utf-8")
    )
    assert selection == {
        name: {
            "entry": expected["entry"],
            "files": [{"path": path, "resource": resource} for path, resource in expected["files"]],
        }
        for name, expected in BPMN_SCHEMA_SELECTION.items()
    }
    sources = import_module("examples.bpmn.common.sources")
    assert {
        name: expected["entry"] for name, expected in BPMN_SCHEMA_SELECTION.items()
    } == sources.SECTION_ENTRIES
    assert {
        name: tuple(expected["files"]) for name, expected in BPMN_SCHEMA_SELECTION.items()
    } == sources.SECTION_FILES
    assert {
        name: tuple(resource for _, resource in expected["files"])
        for name, expected in BPMN_SCHEMA_SELECTION.items()
    } == sources.SOURCE_IDS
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
    assert "examples/bpmn/download_sources.py" in sources.SETUP_HINT
    assert "--only bpmn-schema --only bpmn-data" in sources.SETUP_HINT
    for expected in BPMN_SCHEMA_SELECTION.values():
        for _, resource in expected["files"]:
            assert resource in sources.SETUP_HINT


@pytest.mark.parametrize(
    "relative",
    [
        "examples/bpmn/common/sources.py",
        "examples/bpmn/download_sources.py",
        "examples/bpmn/common/schemas.py",
    ],
)
def test_bpmn_family_has_no_legacy_cache_or_downloader_code(relative):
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


@pytest.mark.parametrize(
    "relative",
    [
        "examples/bpmn/server.py",
        "examples/bpmn/render_svg.py",
        "examples/bpmn/common/render.py",
    ],
)
def test_bpmn_family_has_no_stale_cache_paths(relative):
    path = Path(__file__).resolve().parents[2] / relative
    text = path.read_text(encoding="utf-8")
    for forbidden in (".cache/", '".cache"'):
        assert forbidden not in text, (relative, forbidden)
