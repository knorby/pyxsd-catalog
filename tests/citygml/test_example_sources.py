"""Offline tests for citygml example sources and formatting."""

from __future__ import annotations

import tomllib
from importlib import import_module
from pathlib import Path

import pytest


def test_render_helpers_escape_and_wrap():
    render = import_module("examples.citygml.common.render")
    assert render.esc('<a href="x">&amp;</a>') == "&lt;a href=&quot;x&quot;&gt;&amp;amp;&lt;/a&gt;"
    assert render.num(1.0) == "1"
    assert render.num(-0.0001) == "0"
    assert render.num(2.567) == "2.57"
    out = render.svg("<rect/>", width=800, height=600)
    assert out.startswith('<svg xmlns="http://www.w3.org/2000/svg" width="800" height="600"')
    assert out.endswith('viewBox="0 0 800 600"><rect/></svg>')


CITYGML_ARCHIVE_REVISION = "2012-03-09"
CITYGML_GML_REVISION = "2026-11-03"
CITYGML_RESOURCE = "catalog:pyxsd-catalog/resource/"
CITYGML_SAMPLE_PATHS = (
    "citygml/examples/2.0/building/Building_LOD0-EPSG25832.gml",
    "citygml/examples/2.0/building/Building_LOD1-EPSG25832.gml",
    "citygml/examples/2.0/building/Building_LOD1-LocalEngineeringCRS.gml",
    "citygml/examples/2.0/building/Building_LOD2-EPSG25832.gml",
    "citygml/examples/2.0/building/Building_LOD3-EPSG25832.gml",
    "citygml/examples/2.0/building/Building_LOD4-EPSG25832.gml",
    "citygml/examples/2.0/building/Building_and_garage_LOD2-EPSG25832.gml",
)


def test_citygml_selects_only_verified_catalog_resources():
    root = Path(__file__).resolve().parents[2]
    selection = tomllib.loads(
        (root / "examples" / "citygml" / "sources.toml").read_text(encoding="utf-8")
    )
    assert set(selection) == {"citygml-schema", "citygml-samples"}
    for spec in selection.values():
        assert set(spec) == {"entry", "files"}
        assert spec["files"]
        for item in spec["files"]:
            assert set(item) == {"path", "resource"}
            assert item["path"].isascii()
            assert not Path(item["path"]).is_absolute()
            assert ".." not in Path(item["path"]).parts
            assert item["resource"].startswith(CITYGML_RESOURCE)
    assert selection["citygml-schema"]["entry"] == "citygml/building/2.0/building.xsd"
    assert selection["citygml-samples"]["entry"] == (
        "citygml/examples/2.0/building/Building_LOD2-EPSG25832.gml"
    )
    schema_files = {item["path"]: item["resource"] for item in selection["citygml-schema"]["files"]}
    assert len(schema_files) == 54
    assert len(set(schema_files.values())) == 54
    assert "gml/3.1.1/base/gml.xsd" in schema_files
    assert "1999/xlink.xsd" in schema_files
    assert "election/external/xAL.xsd" in schema_files
    for path, resource in schema_files.items():
        revision = CITYGML_ARCHIVE_REVISION if path.startswith("citygml/") else CITYGML_GML_REVISION
        assert resource.startswith(CITYGML_RESOURCE)
        assert resource.endswith(f"@{revision}")
    sample_files = {
        item["path"]: item["resource"] for item in selection["citygml-samples"]["files"]
    }
    assert tuple(sample_files) == CITYGML_SAMPLE_PATHS
    for resource in sample_files.values():
        assert resource.startswith(CITYGML_RESOURCE)
        assert resource.endswith(f"@{CITYGML_ARCHIVE_REVISION}")

    sources = import_module("examples.citygml.common.sources")
    assert {name: spec["entry"] for name, spec in selection.items()} == sources.SECTION_ENTRIES
    assert {
        name: tuple((item["path"], item["resource"]) for item in spec["files"])
        for name, spec in selection.items()
    } == sources.SECTION_FILES
    assert {
        name: tuple(item["resource"] for item in spec["files"]) for name, spec in selection.items()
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
    assert "examples/citygml/download_sources.py" in sources.SETUP_HINT
    assert "--only citygml-schema --only citygml-samples" in sources.SETUP_HINT


@pytest.mark.parametrize(
    "relative",
    [
        "examples/citygml/common/sources.py",
        "examples/citygml/download_sources.py",
        "examples/citygml/common/schemas.py",
    ],
)
def test_citygml_family_has_no_legacy_cache_or_downloader_code(relative):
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
        "examples/citygml/server.py",
        "examples/citygml/plan_svg.py",
        "examples/citygml/plot_city3d.py",
        "examples/citygml/common/render.py",
    ],
)
def test_citygml_family_has_no_stale_cache_paths(relative):
    path = Path(__file__).resolve().parents[2] / relative
    text = path.read_text(encoding="utf-8")
    for forbidden in (".cache/", '".cache"', "citygml-schemas"):
        assert forbidden not in text, (relative, forbidden)
