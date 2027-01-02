"""Data-only families are shipped without Python scaffolding."""

import importlib.metadata
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("family", ["bpmn", "citygml", "musicxml", "opendrive"])
def test_data_only_families_have_no_initializer(family):
    package = Path(__file__).resolve().parents[2] / "src" / "pyxsd_catalog"
    assert (package / family / "manifests" / "schema.toml").is_file()
    assert not (package / family / "__init__.py").exists()


def test_data_only_family_from_built_wheel(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    shutil.copytree(ROOT / "src", project / "src", ignore=shutil.ignore_patterns("__pycache__"))
    for filename in ("pyproject.toml", "README.md", "LICENSE", "NOTICE"):
        shutil.copy2(ROOT / filename, project / filename)
    manifests = project / "src" / "pyxsd_catalog"
    for family, filename, content in (
        (
            "widget",
            "format.toml",
            """[formats.widget]
revision = "1"
representation = "xdm-document"
media_type = "application/xml"
""",
        ),
        (
            "sample",
            "schema.toml",
            """[resources.probe-xsd]
revision = "1"
url = "https://example.invalid/probe.xsd"
sha256 = "0000000000000000000000000000000000000000000000000000000000000000"
media_type = "application/xml"
[schemas.probe]
revision = "1"
language = "xsd"
resource = "resource/probe-xsd@1"
namespaces = ["urn:example:probe"]
closure = ["resource/probe-xsd@1"]
""",
        ),
    ):
        directory = manifests / family / "manifests"
        directory.mkdir(parents=True)
        identity = filename.removesuffix(".toml")
        (directory / filename).write_text(
            f'catalog_version = 1\nmanifest_id = "{family}/{identity}"\n'
            f'namespace = "pyxsd-catalog"\nmanifest_revision = "1"\n\n{content}',
            encoding="utf-8",
        )
    subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(tmp_path / "dist")],
        cwd=project,
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    )
    (wheel,) = (tmp_path / "dist").glob("*.whl")
    site = tmp_path / "site"
    with zipfile.ZipFile(wheel) as archive:
        for family in ("widget", "sample"):
            assert f"pyxsd_catalog/{family}/__init__.py" not in archive.namelist()
            assert f"pyxsd_catalog/{family}/schemas.py" not in archive.namelist()
        (entry_points,) = [
            name for name in archive.namelist() if name.endswith(".dist-info/entry_points.txt")
        ]
        assert archive.read(entry_points).decode() == importlib.metadata.distribution(
            "pyxsd-catalog"
        ).read_text("entry_points.txt")
        archive.extractall(site)
    code = """
import socket
import sys
sys.path.insert(0, sys.argv[1])
import pyxsd_catalog
from pyxsd import HttpClientTransport
from pyxsd.catalog import Catalog, PackageCatalogSource, core_catalog_source
def forbidden(*args, **kwargs):
    raise AssertionError("discovery attempted network access")
socket.socket.connect = forbidden
HttpClientTransport.fetch = forbidden
assert pyxsd_catalog.__file__.startswith(sys.argv[1])
catalog = Catalog.discover(sources=[core_catalog_source(), PackageCatalogSource("pyxsd_catalog", recursive=True)], installed=False)
for identity, path in (
    ("catalog:pyxsd-catalog/format/widget@1", "widget/manifests/format.toml"),
    ("catalog:pyxsd-catalog/schema/probe@1", "sample/manifests/schema.toml"),
    ("catalog:pyxsd-catalog/profile/svg-tiny-1.2@1", "svg/manifests/profiles/svg-tiny-1.2.toml"),
):
    assert catalog.get(identity).provenance.manifest_path == path
assert "pyxsd_catalog.widget" not in sys.modules
assert "pyxsd_catalog.sample" not in sys.modules
"""
    for anchor in (wheel, site):
        child = subprocess.run(
            [sys.executable, "-I", "-c", code, str(anchor)],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert child.returncode == 0, child.stdout + child.stderr
