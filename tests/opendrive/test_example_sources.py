"""Offline tests for opendrive example sources and formatting."""

from __future__ import annotations

import tomllib
from importlib import import_module
from pathlib import Path

import pytest


def test_render_helpers_escape_and_wrap():
    render = import_module("examples.opendrive.common.render")
    assert render.esc('<a href="x">&amp;</a>') == "&lt;a href=&quot;x&quot;&gt;&amp;amp;&lt;/a&gt;"
    assert render.num(1.0) == "1"
    assert render.num(-0.0001) == "0"
    assert render.num(2.567) == "2.57"
    out = render.svg("<rect/>", width=800, height=600)
    assert out.startswith('<svg xmlns="http://www.w3.org/2000/svg" width="800" height="600"')
    assert out.endswith('viewBox="0 0 800 600"><rect/></svg>')


OPENDRIVE_SCHEMA_COMMIT = "8baf0a5ccd8d7867427d66c874d713af1d8e3491"
OPENDRIVE_CARLA_COMMIT = "5929b67cc414b611b701ad251fe1e6d30f465bba"
OPENDRIVE_ESMINI_COMMIT = "d1d4423bf1104473840f59855a3b12bd6618a170"
OPENDRIVE_RESOURCE = "catalog:pyxsd-catalog/resource/"
OPENDRIVE_SCHEMA_FILES = (
    ("OpenDRIVE_1.4H.xsd", f"{OPENDRIVE_RESOURCE}opendrive-1.4h-xsd@{OPENDRIVE_SCHEMA_COMMIT}"),
    ("OpenDRIVE_1.5M.xsd", f"{OPENDRIVE_RESOURCE}opendrive-1.5m-xsd@{OPENDRIVE_SCHEMA_COMMIT}"),
    (
        "opendrive_17_core.xsd",
        f"{OPENDRIVE_RESOURCE}opendrive-1.7-core-xsd@{OPENDRIVE_SCHEMA_COMMIT}",
    ),
    (
        "opendrive_17_junction.xsd",
        f"{OPENDRIVE_RESOURCE}opendrive-1.7-junction-xsd@{OPENDRIVE_SCHEMA_COMMIT}",
    ),
    (
        "opendrive_17_lane.xsd",
        f"{OPENDRIVE_RESOURCE}opendrive-1.7-lane-xsd@{OPENDRIVE_SCHEMA_COMMIT}",
    ),
    (
        "opendrive_17_object.xsd",
        f"{OPENDRIVE_RESOURCE}opendrive-1.7-object-xsd@{OPENDRIVE_SCHEMA_COMMIT}",
    ),
    (
        "opendrive_17_railroad.xsd",
        f"{OPENDRIVE_RESOURCE}opendrive-1.7-railroad-xsd@{OPENDRIVE_SCHEMA_COMMIT}",
    ),
    (
        "opendrive_17_road.xsd",
        f"{OPENDRIVE_RESOURCE}opendrive-1.7-road-xsd@{OPENDRIVE_SCHEMA_COMMIT}",
    ),
    (
        "opendrive_17_signal.xsd",
        f"{OPENDRIVE_RESOURCE}opendrive-1.7-signal-xsd@{OPENDRIVE_SCHEMA_COMMIT}",
    ),
)
OPENDRIVE_DATA_FILES = (
    ("Town01.xodr", f"{OPENDRIVE_RESOURCE}opendrive-carla-town01-xodr@{OPENDRIVE_CARLA_COMMIT}"),
    ("Town02.xodr", f"{OPENDRIVE_RESOURCE}opendrive-carla-town02-xodr@{OPENDRIVE_CARLA_COMMIT}"),
    (
        "curves_elevation.xodr",
        f"{OPENDRIVE_RESOURCE}opendrive-esmini-curves-elevation-xodr@{OPENDRIVE_ESMINI_COMMIT}",
    ),
    (
        "fabriksgatan.xodr",
        f"{OPENDRIVE_RESOURCE}opendrive-esmini-fabriksgatan-xodr@{OPENDRIVE_ESMINI_COMMIT}",
    ),
    (
        "soderleden.xodr",
        f"{OPENDRIVE_RESOURCE}opendrive-esmini-soderleden-xodr@{OPENDRIVE_ESMINI_COMMIT}",
    ),
)


def test_opendrive_selects_only_verified_catalog_resources():
    root = Path(__file__).resolve().parents[2]
    selection = tomllib.loads(
        (root / "examples" / "opendrive" / "sources.toml").read_text(encoding="utf-8")
    )
    expected = {
        "opendrive-schema": {
            "entry": "OpenDRIVE_1.4H.xsd",
            "files": [
                {"path": path, "resource": resource} for path, resource in OPENDRIVE_SCHEMA_FILES
            ],
        },
        "opendrive-data": {
            "entry": "Town01.xodr",
            "files": [
                {"path": path, "resource": resource} for path, resource in OPENDRIVE_DATA_FILES
            ],
        },
    }
    assert selection == expected
    for spec in selection.values():
        assert set(spec) == {"entry", "files"}
        assert spec["files"]
        for item in spec["files"]:
            assert set(item) == {"path", "resource"}
            assert item["path"].isascii()
            assert not Path(item["path"]).is_absolute()
            assert ".." not in Path(item["path"]).parts
            assert item["resource"].startswith(OPENDRIVE_RESOURCE)
    assert len({resource for _, resource in OPENDRIVE_SCHEMA_FILES}) == 9
    assert len({resource for _, resource in OPENDRIVE_DATA_FILES}) == 5

    sources = import_module("examples.opendrive.common.sources")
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
    assert "examples/opendrive/download_sources.py" in sources.SETUP_HINT
    assert "--only opendrive-schema --only opendrive-data" in sources.SETUP_HINT


@pytest.mark.parametrize(
    "relative",
    [
        "examples/opendrive/common/sources.py",
        "examples/opendrive/download_sources.py",
        "examples/opendrive/common/schemas.py",
    ],
)
def test_opendrive_family_has_no_legacy_cache_or_downloader_code(relative):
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
        "examples/opendrive/server.py",
        "examples/opendrive/render_map.py",
        "examples/opendrive/plot_profiles.py",
        "examples/opendrive/common/render.py",
    ],
)
def test_opendrive_family_has_no_stale_cache_paths(relative):
    path = Path(__file__).resolve().parents[2] / relative
    text = path.read_text(encoding="utf-8")
    for forbidden in (".cache/", '".cache"', "opendrive-schemas", "require_cache", "cache_path"):
        assert forbidden not in text, (relative, forbidden)
