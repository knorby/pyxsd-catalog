"""Installed artifact contents for the recursive catalog source and family migrations."""

from __future__ import annotations

import configparser
import hashlib
import subprocess
import tarfile
import tomllib
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DIST_INFO = "pyxsd_catalog-0.1.0.dist-info"
MIGRATED_MANIFESTS = (
    "pyxsd_catalog/bpmn/manifests/schema.toml",
    "pyxsd_catalog/citygml/manifests/schema.toml",
    "pyxsd_catalog/musicxml/manifests/schema.toml",
    "pyxsd_catalog/opendrive/manifests/schema.toml",
    "pyxsd_catalog/pandoc/manifests/xml.toml",
    "pyxsd_catalog/pandoc/manifests/conversion.toml",
    "pyxsd_catalog/pandoc/manifests/operations.toml",
    "pyxsd_catalog/svg/manifests/schema.toml",
    "pyxsd_catalog/svg/manifests/operations.toml",
    "pyxsd_catalog/svg/manifests/publication.toml",
    "pyxsd_catalog/png/manifests/format.toml",
    "pyxsd_catalog/ubl/manifests/schema.toml",
    "pyxsd_catalog/ubl/manifests/operations.toml",
    "pyxsd_catalog/xrechnung/manifests/validation.toml",
    "pyxsd_catalog/xrechnung/manifests/publication.toml",
    "pyxsd_catalog/xslt/manifests/provider.toml",
    "pyxsd_catalog/xhtml/manifests/format.toml",
    "pyxsd_catalog/xhtml/manifests/publication.toml",
    "pyxsd_catalog/pdf/manifests/format.toml",
)
# Shared XHTML family modules: composition, the family-local resources and
# WeasyPrint adapters with their transports, and the prepared runner.
XHTML_MODULES = (
    "xhtml/composition.py",
    "xhtml/adapters/__init__.py",
    "xhtml/adapters/resources.py",
    "xhtml/adapters/weasyprint.py",
    "xhtml/adapters/fetch.py",
    "xhtml/adapters/runner.py",
    "xhtml/adapters/_cli.py",
    "xhtml/adapters/_cli_hook.py",
    "xhtml/adapters/_pdf.py",
    "xhtml/runners/__init__.py",
    "xhtml/runners/weasyprint.py",
)
# SVG family modules: the import-free adapters package and its two
# family-local provider modules.
SVG_MODULES = (
    "svg/adapters/__init__.py",
    "svg/adapters/resvg.py",
    "svg/adapters/xhtml.py",
    "png/__init__.py",
)
# Retired flat layout of the SVG and resvg adapters and publication manifest.
RETIRED_SVG_PREFIXES = (
    "pyxsd_catalog/adapters/resvg/",
    "pyxsd_catalog/adapters/svg_xhtml/",
)
RETIRED_SVG_MODULES = (
    "pyxsd_catalog.adapters.resvg",
    "pyxsd_catalog.adapters.svg_xhtml",
)
# Retired flat layout of the shared XHTML and WeasyPrint code.
RETIRED_XHTML_PREFIXES = (
    "pyxsd_catalog/adapters/xhtml/",
    "pyxsd_catalog/adapters/weasyprint/",
)
RETIRED_XHTML_FILES = (
    "pyxsd_catalog/adapters/_cli.py",
    "pyxsd_catalog/adapters/_cli_hook.py",
    "pyxsd_catalog/adapters/_pdf.py",
    "pyxsd_catalog/runners/weasyprint.py",
)
RETIRED_XHTML_MODULES = (
    "pyxsd_catalog.adapters.xhtml",
    "pyxsd_catalog.adapters.weasyprint",
    "pyxsd_catalog.runners.weasyprint",
)
MIGRATED_SCHEMAS = (
    "bpmn",
    "citygml",
    "musicxml",
    "opendrive",
    "pandoc",
    "svg",
    "ubl",
    "xrechnung",
)
# Package-embedded assets: exactly the files the family's resource records
# declare by package-relative ``path``, pinned by digest in its publication
# manifest.
EMBEDDED_ASSETS = {
    "pyxsd_catalog/xrechnung/assets/invoice-xhtml.xsl": (
        "c5546bea0c4135cf210d8aac7507666bbe57acfa6487364d0f7e145dca2efb6b"
    ),
    "pyxsd_catalog/xrechnung/assets/invoice.css": (
        "2de569a6f3e2bc5ccf30a1a570a4a83b3ffe6b4f2cfbd99a9f0f7913a2afade7"
    ),
    "pyxsd_catalog/xhtml/assets/package.css": (
        "32e7cf101b62f644a6113ae15d86ae130ff645d3e890476e3a4050e6182d0cbb"
    ),
}
BACKEND_EXTRAS = {"html5lib", "reportlab", "weasyprint"}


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


def test_wheel_contains_generic_source_and_migrated_family_manifests(distributions):
    wheel, _ = distributions
    source_root = ROOT / "src"
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
        assert "pyxsd_catalog/catalog.py" in names
        for manifest in MIGRATED_MANIFESTS:
            assert manifest in names
        for family in MIGRATED_SCHEMAS:
            assert f"pyxsd_catalog/{family}/schemas.py" not in names
            assert f"pyxsd_catalog/manifests/{family}.toml" not in names
        assert not {
            name
            for name in names
            if name.startswith("pyxsd_catalog/manifests/") and name.endswith(".toml")
        }
        assert "pyxsd_catalog/_schemas.py" not in names
        assert not {name for name in names if "pyxsd_catalog/adapters/pandoc/" in name}
        for name in (
            "pyxsd_catalog/pandoc/adapters/__init__.py",
            "pyxsd_catalog/pandoc/adapters/adapter.py",
            "pyxsd_catalog/pandoc/adapters/conversion.py",
        ):
            assert archive.read(name) == (source_root / name).read_bytes()
        for name in ("pyxsd_catalog/catalog.py", *MIGRATED_MANIFESTS):
            assert archive.read(name) == (source_root / name).read_bytes()
        # The shared XHTML family owns its composition, adapters, transports,
        # and runner; none of them ship from the retired flat layout.
        for name in XHTML_MODULES:
            assert (
                archive.read(f"pyxsd_catalog/{name}")
                == (source_root / "pyxsd_catalog" / name).read_bytes()
            )
        for name in SVG_MODULES:
            assert (
                archive.read(f"pyxsd_catalog/{name}")
                == (source_root / "pyxsd_catalog" / name).read_bytes()
            )
        assert "pyxsd_catalog/runners/_protocol.py" in names
        assert not {
            name
            for name in names
            if name.startswith((*RETIRED_XHTML_PREFIXES, *RETIRED_SVG_PREFIXES))
            or name in RETIRED_XHTML_FILES
        }

        points = configparser.ConfigParser()
        points.read_string(archive.read(f"{DIST_INFO}/entry_points.txt").decode("utf-8"))
        catalog_points = dict(points["pyxsd.catalog"])
        assert catalog_points == {"pyxsd-catalog": "pyxsd_catalog.catalog:source"}
        assert "official" not in catalog_points
        assert points["pyxsd.providers"]["pandoc"] == ("pyxsd_catalog.pandoc.adapters:provider")
        assert points["pyxsd.providers"]["xhtml-resources"] == (
            "pyxsd_catalog.xhtml.adapters.resources:provider"
        )
        assert points["pyxsd.providers"]["weasyprint"] == (
            "pyxsd_catalog.xhtml.adapters.weasyprint:provider"
        )
        assert points["pyxsd.providers"]["resvg"] == ("pyxsd_catalog.svg.adapters.resvg:provider")
        assert points["pyxsd.providers"]["svg-xhtml"] == (
            "pyxsd_catalog.svg.adapters.xhtml:provider"
        )
        providers = dict(points["pyxsd.providers"])
        assert not [
            value
            for value in providers.values()
            if value.startswith((*RETIRED_XHTML_MODULES, *RETIRED_SVG_MODULES))
        ]


def test_wheel_and_sdist_ship_exactly_the_embedded_assets(distributions):
    wheel, sdist = distributions
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
        embedded = {name for name in names if "/assets/" in name}
        assert embedded == set(EMBEDDED_ASSETS)
        for name, digest in EMBEDDED_ASSETS.items():
            assert hashlib.sha256(archive.read(name)).hexdigest() == digest
        for name in (
            "pyxsd_catalog/xrechnung/adapters/reportlab.py",
            "pyxsd_catalog/xrechnung/runners/reportlab.py",
            "pyxsd_catalog/xrechnung/presentation.py",
        ):
            assert archive.read(name) == (ROOT / "src" / name).read_bytes()
        assert not {name for name in names if "xrechnung_reportlab" in name}
        assert "pyxsd_catalog/runners/reportlab.py" not in names
        assert "pyxsd_catalog/xrechnung/schemas.py" not in names
        assert "pyxsd_catalog/xrechnung/reportlab.py" not in names
        metadata = archive.read(f"{DIST_INFO}/METADATA").decode("utf-8")
        assert {
            line.removeprefix("Provides-Extra: ")
            for line in metadata.splitlines()
            if line.startswith("Provides-Extra: ")
        } == BACKEND_EXTRAS
        assert "extra == 'xrechnung'" not in metadata
        points = configparser.ConfigParser()
        points.read_string(archive.read(f"{DIST_INFO}/entry_points.txt").decode("utf-8"))
        assert points["pyxsd.providers"]["xrechnung-reportlab"] == (
            "pyxsd_catalog.xrechnung.adapters.reportlab:provider"
        )
        assert not [
            value
            for value in dict(points["pyxsd.providers"]).values()
            if "xrechnung_reportlab" in value
        ]
    with tarfile.open(sdist, "r:gz") as archive:
        files = {
            member.name.removeprefix("pyxsd_catalog-0.1.0/"): member
            for member in archive.getmembers()
            if member.isfile()
        }
        assert {name for name in files if "/assets/" in name} == {
            f"src/{name}" for name in EMBEDDED_ASSETS
        }
        for name in EMBEDDED_ASSETS:
            assert (
                archive.extractfile(files[f"src/{name}"]).read()
                == (ROOT / "src" / name).read_bytes()
            )
        assert "components/xrechnung" not in files
        assert not any(name.startswith("components/xrechnung/") for name in files)
        assert "src/pyxsd_catalog/manifests/xrechnung.toml" not in files
        assert "src/pyxsd_catalog/manifests/profiles.toml" not in files


def test_sdist_pyproject_declares_backend_extras_only(distributions):
    _, sdist = distributions
    with tarfile.open(sdist, "r:gz") as archive:
        member = next(
            member
            for member in archive.getmembers()
            if member.name == "pyxsd_catalog-0.1.0/pyproject.toml"
        )
        config = tomllib.loads(archive.extractfile(member).read().decode("utf-8"))
    assert config["project"]["dependencies"] == []
    assert set(config["project"]["optional-dependencies"]) == BACKEND_EXTRAS
    assert (
        config["project"]["entry-points"]["pyxsd.providers"]["xrechnung-reportlab"]
        == "pyxsd_catalog.xrechnung.adapters.reportlab:provider"
    )
    providers = config["project"]["entry-points"]["pyxsd.providers"]
    assert providers["pandoc"] == "pyxsd_catalog.pandoc.adapters:provider"
    assert providers["xhtml-resources"] == "pyxsd_catalog.xhtml.adapters.resources:provider"
    assert providers["weasyprint"] == "pyxsd_catalog.xhtml.adapters.weasyprint:provider"
    assert providers["resvg"] == "pyxsd_catalog.svg.adapters.resvg:provider"
    assert providers["svg-xhtml"] == "pyxsd_catalog.svg.adapters.xhtml:provider"
    assert not [
        value
        for value in providers.values()
        if value.startswith((*RETIRED_XHTML_MODULES, *RETIRED_SVG_MODULES))
    ]


def test_sdist_contains_migrated_manifests_and_preserves_unmigrated_families(distributions):
    _, sdist = distributions
    prefix = "pyxsd_catalog-0.1.0/"
    with tarfile.open(sdist, "r:gz") as archive:
        files = {
            member.name.removeprefix(prefix): member
            for member in archive.getmembers()
            if member.isfile()
        }
        assert "src/pyxsd_catalog/catalog.py" in files
        for manifest in MIGRATED_MANIFESTS:
            assert f"src/{manifest}" in files
        for family in MIGRATED_SCHEMAS:
            assert f"src/pyxsd_catalog/{family}/schemas.py" not in files
            assert f"src/pyxsd_catalog/manifests/{family}.toml" not in files
        for old in (
            "pandoc.toml",
            "pandoc-xml.toml",
            "pandoc-extensions.toml",
            "ubl.toml",
            "ubl-extensions.toml",
            "ubl-methods.toml",
            "xrechnung.toml",
            "profiles.toml",
        ):
            assert f"src/pyxsd_catalog/manifests/{old}" not in files
        assert "src/pyxsd_catalog/_schemas.py" not in files
        assert not any("src/pyxsd_catalog/adapters/pandoc/" in name for name in files)
        assert "src/pyxsd_catalog/pandoc/schemas.py" not in files
        for old in (
            "formulas.toml",
            "providers.toml",
            "transforms.toml",
            "xhtml-publication.toml",
            "svg-publication.toml",
        ):
            assert f"src/pyxsd_catalog/manifests/{old}" not in files
        assert "src/pyxsd_catalog/manifests/xhtml-package.toml" not in files
        for name in XHTML_MODULES:
            assert f"src/pyxsd_catalog/{name}" in files
        for name in SVG_MODULES:
            assert f"src/pyxsd_catalog/{name}" in files
        assert not any(
            name.removeprefix("src/").startswith((*RETIRED_XHTML_PREFIXES, *RETIRED_SVG_PREFIXES))
            or name.removeprefix("src/") in RETIRED_XHTML_FILES
            for name in files
        )
        for name in (
            "src/pyxsd_catalog/pandoc/adapters/__init__.py",
            "src/pyxsd_catalog/pandoc/adapters/adapter.py",
            "src/pyxsd_catalog/pandoc/adapters/conversion.py",
        ):
            assert name in files
        for name in (
            "src/pyxsd_catalog/catalog.py",
            *(f"src/{manifest}" for manifest in MIGRATED_MANIFESTS),
        ):
            member = files[name]
            assert archive.extractfile(member).read() == (ROOT / name).read_bytes()
