"""Installed artifact contents for the recursive catalog source and BPMN move."""

from __future__ import annotations

import configparser
import subprocess
import tarfile
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DIST_INFO = "pyxsd_catalog-0.1.0.dist-info"


@pytest.fixture(scope="module")
def distributions(tmp_path_factory):
    out = tmp_path_factory.mktemp("catalog-wheel-contents")
    result = subprocess.run(
        ["uv", "build", "--out-dir", str(out)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    (wheel,) = out.glob("pyxsd_catalog-0.1.0-*.whl")
    (sdist,) = out.glob("pyxsd_catalog-0.1.0.tar.gz")
    return wheel, sdist


def test_wheel_contains_generic_catalog_source_and_bpmn_family_manifest(distributions):
    wheel, _ = distributions
    source_root = ROOT / "src"
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
        assert "pyxsd_catalog/catalog.py" in names
        assert "pyxsd_catalog/bpmn/manifests/schema.toml" in names
        assert "pyxsd_catalog/bpmn/schemas.py" not in names
        assert "pyxsd_catalog/manifests/bpmn.toml" not in names
        assert not {
            name
            for name in names
            if name.startswith("pyxsd_catalog/manifests/") and name.endswith(".toml")
        }
        for name in (
            "pyxsd_catalog/catalog.py",
            "pyxsd_catalog/bpmn/manifests/schema.toml",
        ):
            assert archive.read(name) == (source_root / name).read_bytes()

        points = configparser.ConfigParser()
        points.read_string(archive.read(f"{DIST_INFO}/entry_points.txt").decode("utf-8"))
        catalog_points = dict(points["pyxsd.catalog"])
        assert catalog_points == {"pyxsd-catalog": "pyxsd_catalog.catalog:source"}
        assert "official" not in catalog_points


def test_sdist_contains_new_bpmn_manifest_and_preserves_unmigrated_families(distributions):
    _, sdist = distributions
    prefix = "pyxsd_catalog-0.1.0/"
    with tarfile.open(sdist, "r:gz") as archive:
        files = {
            member.name.removeprefix(prefix): member
            for member in archive.getmembers()
            if member.isfile()
        }
        assert "src/pyxsd_catalog/catalog.py" in files
        assert "src/pyxsd_catalog/bpmn/manifests/schema.toml" in files
        assert "src/pyxsd_catalog/bpmn/schemas.py" not in files
        assert "src/pyxsd_catalog/manifests/bpmn.toml" not in files
        assert "src/pyxsd_catalog/manifests/citygml.toml" in files
        for name in (
            "src/pyxsd_catalog/catalog.py",
            "src/pyxsd_catalog/bpmn/manifests/schema.toml",
        ):
            member = files[name]
            assert archive.extractfile(member).read() == (ROOT / name).read_bytes()
