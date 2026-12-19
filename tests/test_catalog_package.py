"""Distribution contracts for the standalone official catalog."""

from __future__ import annotations

import configparser
import json
import os
import re
import subprocess
import sys
import tarfile
import textwrap
import tomllib
import zipfile
from email import message_from_bytes
from pathlib import Path, PurePosixPath

import pytest

from pyxsd.catalog import Catalog

NS = "catalog:pyxsd.official"
ROOT = Path(__file__).resolve().parents[1]
EXTRAS = {
    "html5lib": ["html5lib>=1.1"],
    "reportlab": ["reportlab>=5,<6"],
    "weasyprint": ["weasyprint>=70,<71"],
    "xrechnung": ["reportlab>=5,<6", "weasyprint>=70,<71"],
}
PROVIDER_ENTRY_POINTS = {
    "html5lib": "pyxsd_catalog.adapters.html5lib:provider",
    "pandoc": "pyxsd_catalog.adapters.pandoc:provider",
    "xhtml-resources": "pyxsd_catalog.adapters.xhtml:provider",
    "weasyprint": "pyxsd_catalog.adapters.weasyprint:provider",
    "xrechnung-reportlab": "pyxsd_catalog.adapters.xrechnung_reportlab:provider",
}
ENTRY_POINTS = {
    "pyxsd.catalog": {"official": "pyxsd_catalog.manifests"},
    "pyxsd.providers": PROVIDER_ENTRY_POINTS,
}
MANIFESTS = {
    "bpmn",
    "citygml",
    "core",
    "formats",
    "formulas",
    "html5lib",
    "musicxml",
    "opendrive",
    "pandoc-xml",
    "pandoc",
    "profiles",
    "providers",
    "transforms",
    "ubl",
    "xhtml-publication",
    "xrechnung",
}
RESOURCES = {
    "citygml/catalog.xml",
    "musicxml/catalog.xml",
    "pandoc/pandoc-xml-validation.rnc",
    "pandoc/pandoc-xml.rnc",
    "ubl/catalog.xml",
    "xrechnung/invoice-xhtml.xsl",
    "xrechnung/invoice.css",
}
LICENSES = {"LICENSE", "NOTICE", "licenses/BSD-3-Clause.txt", "licenses/GPL-2.0.txt"}
LICENSE_EXPRESSION = "Apache-2.0 AND BSD-3-Clause AND GPL-2.0-or-later"
PACKAGE_CONTENT = {
    *(f"pyxsd_catalog/manifests/{name}.toml" for name in MANIFESTS),
    *(f"pyxsd_catalog/manifests/resources/{name}" for name in RESOURCES),
}
LOCAL_PATH = re.compile(
    rb"(?:file://(?:/|localhost/)|/(?:Users|home|Volumes|private/var/folders)/|[A-Za-z]:\\Users\\)"
)


def test_project_metadata_and_ruff():
    metadata_path = ROOT / "pyproject.toml"
    assert metadata_path.is_file(), "the standalone catalog must define a buildable project"
    config = tomllib.loads(metadata_path.read_text(encoding="utf-8"))
    project = config["project"]
    assert project["name"] == "pyxsd-catalog"
    assert project["version"] == "0.1.0"
    assert project["requires-python"] == ">=3.11"
    assert project["dependencies"] == []
    assert project["optional-dependencies"] == EXTRAS
    assert project["entry-points"] == ENTRY_POINTS
    assert project["license"] == LICENSE_EXPRESSION
    assert set(project["license-files"]) == LICENSES
    assert {
        item.removeprefix("Programming Language :: Python :: ")
        for item in project["classifiers"]
        if item.startswith("Programming Language :: Python :: 3.")
    } == {"3.11", "3.12", "3.13", "3.14", "3.15"}
    ruff = config["tool"]["ruff"]
    assert ruff["target-version"] == "py311"
    assert ruff["line-length"] == 100
    assert ruff["src"] == ["src", "tests"]
    assert set(ruff["lint"]["select"]) == {"E", "W", "F", "I", "B", "C4", "UP", "SIM", "RUF"}
    assert ruff["lint"]["ignore"] == ["E501"]
    assert not config["tool"].get("uv", {}).get("sources")


@pytest.fixture(scope="module")
def distributions(tmp_path_factory):
    out = tmp_path_factory.mktemp("catalog-distributions")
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


def _assert_archive_is_clean(names):
    for name in names:
        path = PurePosixPath(name)
        assert not path.is_absolute() and ".." not in path.parts, name
        assert not {
            ".venv",
            ".cache",
            "__pycache__",
            ".pytest_cache",
            ".ruff_cache",
            ".github",
        }.intersection(path.parts), name
        assert path.suffix not in {".gz", ".whl", ".zip", ".tgz", ".xz", ".bz2", ".pyc"}, name


def test_wheel_metadata_and_contents(distributions):
    wheel, _ = distributions
    info = "pyxsd_catalog-0.1.0.dist-info"
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
        _assert_archive_is_clean(names)
        assert names >= PACKAGE_CONTENT
        assert {f"{info}/licenses/{path}" for path in LICENSES} <= names
        assert {name.split("/")[0] for name in names} == {"pyxsd_catalog", info}
        points = configparser.ConfigParser()
        points.read_string(archive.read(f"{info}/entry_points.txt").decode())
        assert {group: dict(points[group]) for group in points.sections()} == ENTRY_POINTS
        metadata_bytes = archive.read(f"{info}/METADATA")
        metadata = message_from_bytes(metadata_bytes)
        assert metadata["Name"] == "pyxsd-catalog"
        assert metadata["Version"] == "0.1.0"
        assert metadata["Requires-Python"] == ">=3.11"
        assert metadata["License-Expression"] == LICENSE_EXPRESSION
        assert set(metadata.get_all("License-File")) == LICENSES
        assert set(metadata.get_all("Provides-Extra")) == set(EXTRAS)
        assert set(metadata.get_all("Requires-Dist")) == {
            "html5lib>=1.1; extra == 'html5lib'",
            "reportlab<6,>=5; extra == 'reportlab'",
            "weasyprint<71,>=70; extra == 'weasyprint'",
            "reportlab<6,>=5; extra == 'xrechnung'",
            "weasyprint<71,>=70; extra == 'xrechnung'",
        }
        assert not LOCAL_PATH.search(metadata_bytes)
        assert b"general-purpose starter template" not in metadata_bytes
        for name in PACKAGE_CONTENT:
            assert archive.read(name) == (ROOT / "src" / name).read_bytes()
        for name in LICENSES:
            assert archive.read(f"{info}/licenses/{name}") == (ROOT / name).read_bytes()


def test_sdist_contents(distributions):
    _, sdist = distributions
    with tarfile.open(sdist, "r:gz") as archive:
        files = {
            member.name.removeprefix("pyxsd_catalog-0.1.0/"): member
            for member in archive.getmembers()
            if member.isfile()
        }
        _assert_archive_is_clean(files)
        assert {f"src/{name}" for name in PACKAGE_CONTENT} <= files.keys()
        assert files.keys() >= LICENSES
        assert {"README.md", "pyproject.toml", "tests/test_catalog_package.py"} <= files.keys()
        assert archive.extractfile(files["README.md"]).read().startswith(b"# pyxsd-catalog\n")
        for name in LICENSES | {f"src/{name}" for name in PACKAGE_CONTENT}:
            assert archive.extractfile(files[name]).read() == (ROOT / name).read_bytes()
        for name in ("pyproject.toml", "PKG-INFO", "README.md"):
            assert not LOCAL_PATH.search(archive.extractfile(files[name]).read())


def _run(script: str) -> dict:
    result = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(script)],
        cwd=os.getcwd(),
        env=os.environ.copy(),
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_entry_points_and_distribution_metadata():
    import importlib.metadata as metadata

    points = {
        point.name: point.value
        for point in metadata.entry_points(group="pyxsd.providers")
        if point.dist is not None and point.dist.name == "pyxsd-catalog"
    }
    assert points == PROVIDER_ENTRY_POINTS

    distribution = metadata.distribution("pyxsd-catalog")
    assert distribution.metadata["Name"] == "pyxsd-catalog"
    extras = distribution.metadata.get_all("Provides-Extra") or []
    assert set(extras) == {"reportlab", "weasyprint", "xrechnung", "html5lib"}
    assert "html5lib" in extras
    requires = distribution.requires or []
    # Every requirement is behind an extra marker: the base is dependency-free.
    assert requires, "expected extra-gated requirements"
    assert all("extra ==" in requirement for requirement in requires)


def test_discover_loads_official_records_and_sentinel():
    catalog = Catalog.discover()
    record_ids = {str(record_id) for record_id in catalog.records}
    assert f"{NS}/formula/xrechnung-invoice-pdf@1" in record_ids
    assert f"{NS}/profile/xrechnung-invoice@1" in record_ids
    assert f"{NS}/format/html@1" in record_ids
    assert f"{NS}/requirement/html5lib-python@1" in record_ids
    assert f"{NS}/format/pandoc-ast@1" in record_ids
    assert f"{NS}/requirement/pandoc@1" in record_ids
    assert f"{NS}/schema/musicxml-4.0@1" in record_ids
    assert f"{NS}/schema/musicxml-container-4.0@1" in record_ids
    assert f"{NS}/schema/citygml-2.0@1" in record_ids
    assert f"{NS}/schema/opendrive-1.4@1" in record_ids
    assert f"{NS}/schema/opendrive-1.5@1" in record_ids
    assert f"{NS}/schema/opendrive-1.7@1" in record_ids
    assert f"{NS}/format/citygml@1" in record_ids
    assert f"{NS}/format/opendrive@1" in record_ids
    assert f"{NS}/format/musicxml@1" in record_ids
    assert f"{NS}/format/mxl@1" in record_ids
    assert f"{NS}/resource/citygml-oasis-catalog@1" in record_ids
    assert f"{NS}/resource/musicxml-oasis-catalog@1" in record_ids
    for name in PROVIDER_ENTRY_POINTS:
        assert any(
            str(record_id).startswith(f"{NS}/provider/{name}@") for record_id in record_ids
        ), name
    sentinel = catalog.get(f"{NS}/provider/xslt@builtin-1")
    assert sentinel.entry_point == "pyxsd.pipeline.xslt:XsltProvider"


def test_base_import_loads_no_renderer_and_probes_available():
    payload = _run(
        """
        import json
        import sys

        import pyxsd_catalog
        from pyxsd.catalog import Catalog
        from pyxsd.providers import ProviderRegistry

        before = (
            "reportlab" in sys.modules,
            "weasyprint" in sys.modules,
            "html5lib" in sys.modules,
        )
        catalog = Catalog.discover()
        registry = ProviderRegistry(catalog=catalog)
        probes = {}
        for provider_id in (
            "catalog:pyxsd.official/provider/html5lib@adapter-1",
            "catalog:pyxsd.official/provider/weasyprint@adapter-1",
            "catalog:pyxsd.official/provider/xrechnung-reportlab@adapter-1",
        ):
            probe = registry.probe(provider_id)
            probes[provider_id] = {
                "available": probe.available,
                "capabilities": sorted(probe.capabilities),
            }
        print(json.dumps({"before": before, "probes": probes}))
        """
    )
    assert payload["before"] == [False, False, False]
    html5lib = payload["probes"]["catalog:pyxsd.official/provider/html5lib@adapter-1"]
    weasy = payload["probes"]["catalog:pyxsd.official/provider/weasyprint@adapter-1"]
    reportlab = payload["probes"]["catalog:pyxsd.official/provider/xrechnung-reportlab@adapter-1"]
    assert html5lib["available"] is True and "parse.html5.xdm" in html5lib["capabilities"]
    assert weasy["available"] is True and "render.xhtml.pdf" in weasy["capabilities"]
    assert reportlab["available"] is True and "render.xrechnung.pdf" in reportlab["capabilities"]


def test_probes_unavailable_with_remediation_when_renderers_blocked():
    payload = _run(
        """
        import json
        import sys

        class _Blocker:
            def find_spec(self, fullname, path=None, target=None):
                if fullname.split(".")[0] in {"reportlab", "weasyprint", "html5lib"}:
                    raise ImportError(f"blocked: {fullname}")
                return None

        sys.meta_path.insert(0, _Blocker())
        from pyxsd.catalog import Catalog
        from pyxsd.providers import ProviderRegistry

        catalog = Catalog.discover()
        registry = ProviderRegistry(catalog=catalog)
        probes = {}
        for provider_id in (
            "catalog:pyxsd.official/provider/html5lib@adapter-1",
            "catalog:pyxsd.official/provider/weasyprint@adapter-1",
            "catalog:pyxsd.official/provider/xrechnung-reportlab@adapter-1",
        ):
            probe = registry.probe(provider_id)
            probes[provider_id] = {
                "available": probe.available,
                "remediation": probe.remediation.summary if probe.remediation else None,
            }
        print(json.dumps(probes))
        """
    )
    html5lib = payload["catalog:pyxsd.official/provider/html5lib@adapter-1"]
    weasy = payload["catalog:pyxsd.official/provider/weasyprint@adapter-1"]
    reportlab = payload["catalog:pyxsd.official/provider/xrechnung-reportlab@adapter-1"]
    assert html5lib["available"] is False
    assert "pyxsd-catalog[html5lib]" in html5lib["remediation"]
    assert weasy["available"] is False
    assert "WeasyPrint" in weasy["remediation"]
    assert reportlab["available"] is False
    assert "pyxsd-catalog[reportlab]" in reportlab["remediation"]


def test_package_import_does_not_load_optional_adapters():
    payload = _run(
        """
        import json
        import sys

        import pyxsd_catalog
        import pyxsd_catalog.adapters

        loaded = sorted(
            name
            for name in sys.modules
            if name.startswith("pyxsd_catalog.adapters.")
            or name.split(".")[0] in {"reportlab", "weasyprint", "html5lib"}
        )
        print(json.dumps({"loaded": loaded}))
        """
    )
    assert payload["loaded"] == []


def test_installed_html5lib_adapter_parses_html():
    from pyxsd.pipeline import AdapterContext, DocumentProvenance, Occurrence, SourceRef
    from pyxsd.xdm import as_xdm
    from pyxsd_catalog.adapters.html5lib import HtmlImportAdapter

    (item,) = as_xdm("<!DOCTYPE html><p>Installed <b>HTML<i>broken</b>")
    occurrence = Occurrence(
        item, "select", DocumentProvenance(SourceRef("page.html")), 0, None, None
    )
    result = HtmlImportAdapter().import_occurrence(occurrence, AdapterContext("import"))
    assert result.document.format.media_type == "text/html"
    assert result.document.tree.root_element.name == "{http://www.w3.org/1999/xhtml}html"
    assert "Installed" in result.document.tree.string_value
    assert result.native.encoding == "utf-8"
    assert result.native.issues
    assert result.native.parser_version
