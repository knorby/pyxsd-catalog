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
from importlib.util import find_spec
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
    "pyxsd_catalog/__init__.py",
    "pyxsd_catalog/_schemas.py",
    "pyxsd_catalog/adapters/__init__.py",
    "pyxsd_catalog/adapters/_cli.py",
    "pyxsd_catalog/adapters/_cli_hook.py",
    "pyxsd_catalog/adapters/_pdf.py",
    "pyxsd_catalog/adapters/html5lib.py",
    "pyxsd_catalog/adapters/pandoc.py",
    "pyxsd_catalog/adapters/weasyprint.py",
    "pyxsd_catalog/adapters/xhtml.py",
    "pyxsd_catalog/adapters/xrechnung_reportlab.py",
    "pyxsd_catalog/bpmn/__init__.py",
    "pyxsd_catalog/bpmn/schemas.py",
    "pyxsd_catalog/citygml/__init__.py",
    "pyxsd_catalog/citygml/schemas.py",
    "pyxsd_catalog/manifests/__init__.py",
    "pyxsd_catalog/musicxml/__init__.py",
    "pyxsd_catalog/musicxml/schemas.py",
    "pyxsd_catalog/opendrive/__init__.py",
    "pyxsd_catalog/opendrive/schemas.py",
    "pyxsd_catalog/release.py",
    "pyxsd_catalog/runners/__init__.py",
    "pyxsd_catalog/runners/_protocol.py",
    "pyxsd_catalog/runners/reportlab.py",
    "pyxsd_catalog/runners/weasyprint.py",
    "pyxsd_catalog/ubl/__init__.py",
    "pyxsd_catalog/ubl/invoice.py",
    "pyxsd_catalog/ubl/projections.py",
    "pyxsd_catalog/ubl/schemas.py",
    "pyxsd_catalog/xrechnung/__init__.py",
    "pyxsd_catalog/xrechnung/reportlab.py",
    "pyxsd_catalog/xrechnung/schemas.py",
    *(f"pyxsd_catalog/manifests/{name}.toml" for name in MANIFESTS),
    *(f"pyxsd_catalog/manifests/resources/{name}" for name in RESOURCES),
}
LOCAL_PATH = re.compile(
    rb"(?:/(?:Users|home|Volumes|private/var/folders)/|[A-Za-z]:[\\/]Users[\\/])"
)
FILE_URI = re.compile(rb"file:[/][/](?:/|localhost/)")
TEMPLATE_MARKERS = re.compile(rb"general-purpose\s+starter\s+template|repo[-]template", re.I)
RENDERER_MODULES = ("html5lib", "reportlab", "weasyprint")


def _assert_clean_content(name, data):
    assert not LOCAL_PATH.search(data), f"{name}: machine-specific path"
    assert not TEMPLATE_MARKERS.search(data), f"{name}: template text"
    if not name.startswith("tests/"):
        # Transport tests use synthetic file URIs to exercise local policy.
        assert not FILE_URI.search(data), f"{name}: file URI"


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
        assert {name for name in names if name.startswith("pyxsd_catalog/")} == PACKAGE_CONTENT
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
        for name in names:
            _assert_clean_content(name, archive.read(name))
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
        assert {name for name in files if name.startswith("src/pyxsd_catalog/")} == {
            f"src/{name}" for name in PACKAGE_CONTENT
        }
        assert files.keys() >= LICENSES
        assert {"README.md", "pyproject.toml", "tests/test_catalog_package.py"} <= files.keys()
        assert archive.extractfile(files["README.md"]).read().startswith(b"# pyxsd-catalog\n")
        for name in LICENSES | {f"src/{name}" for name in PACKAGE_CONTENT}:
            assert archive.extractfile(files[name]).read() == (ROOT / name).read_bytes()
        for name, member in files.items():
            _assert_clean_content(name, archive.extractfile(member).read())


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


@pytest.mark.skipif(
    not all(map(find_spec, RENDERER_MODULES)), reason="requires the HTML and PDF provider extras"
)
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
        optional = {"html5lib", "reportlab", "weasyprint"}
        assert optional.isdisjoint(sys.modules)
        probes = {}
        after = []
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
            after.append(sorted(optional.intersection(sys.modules)))
        print(json.dumps({"before": before, "after": after, "probes": probes}))
        """
    )
    assert payload["before"] == [False, False, False]
    assert payload["after"] == [
        ["html5lib"],
        ["html5lib", "weasyprint"],
        ["html5lib", "reportlab", "weasyprint"],
    ]
    html5lib = payload["probes"]["catalog:pyxsd.official/provider/html5lib@adapter-1"]
    weasy = payload["probes"]["catalog:pyxsd.official/provider/weasyprint@adapter-1"]
    reportlab = payload["probes"]["catalog:pyxsd.official/provider/xrechnung-reportlab@adapter-1"]
    assert html5lib["available"] is True and "parse.html5.xdm" in html5lib["capabilities"]
    assert weasy["available"] is True and "render.xhtml.pdf" in weasy["capabilities"]
    assert reportlab["available"] is True and "render.xrechnung.pdf" in reportlab["capabilities"]


@pytest.mark.skipif(not os.environ.get("PYXSD_WHEEL"), reason="requires an explicit core wheel")
def test_installed_base_wheel_discovers_catalog_and_reports_missing_extras(distributions, tmp_path):
    wheel, _ = distributions
    core = Path(os.environ["PYXSD_WHEEL"]).resolve(strict=True)
    assert core.suffix == ".whl" and core.is_file(), "PYXSD_WHEEL must name a core wheel"
    venv = tmp_path / "base"

    def run(*args):
        completed = subprocess.run(
            args, cwd=tmp_path, capture_output=True, text=True, timeout=120, check=False
        )
        assert completed.returncode == 0, completed.stdout + completed.stderr

    run("uv", "--no-config", "venv", "--python", sys.executable, str(venv))
    python = str(venv / "bin" / "python")
    run("uv", "--no-config", "pip", "install", "--python", python, str(core), str(wheel))
    run(
        python,
        "-I",
        "-c",
        textwrap.dedent(
            """
        import json
        import sys
        from importlib.metadata import distribution
        from importlib.util import find_spec
        from pathlib import Path

        import pyxsd
        import pyxsd_catalog
        from pyxsd.catalog import Catalog
        from pyxsd.providers import ProviderRegistry

        for package in (pyxsd, pyxsd_catalog):
            assert Path(package.__file__).resolve().is_relative_to(Path(sys.prefix))
        optional = {"reportlab", "weasyprint", "html5lib"}
        assert all(find_spec(name) is None for name in optional)
        points = {}
        for point in distribution("pyxsd-catalog").entry_points:
            points.setdefault(point.group, {})[point.name] = point.value
        assert points == json.loads(sys.argv[1])

        catalog = Catalog.discover()
        assert "installed:pyxsd-catalog:official:core.toml" in catalog.sources
        catalog.get("catalog:pyxsd.official/formula/xhtml-pdf@1")
        assert not any(name.startswith("pyxsd_catalog.adapters") for name in sys.modules)
        assert optional.isdisjoint(sys.modules)

        registry = ProviderRegistry(catalog=catalog)
        for provider, advice in (
            ("html5lib", "pyxsd-catalog[html5lib]"),
            ("weasyprint", "WeasyPrint and its native libraries"),
            ("xrechnung-reportlab", "pyxsd-catalog[reportlab]"),
        ):
            provider_id = f"catalog:pyxsd.official/provider/{provider}@adapter-1"
            probe = registry.probe(provider_id)
            assert not probe.available, provider_id
            assert probe.remediation is not None, provider_id
            assert advice in probe.remediation.summary, probe.remediation
        assert optional.isdisjoint(sys.modules)
        """
        ),
        json.dumps(ENTRY_POINTS),
    )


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


def test_family_modules_import_without_optional_renderers():
    payload = _run(
        """
        import json
        import sys

        import pyxsd_catalog.bpmn
        import pyxsd_catalog.bpmn.schemas
        import pyxsd_catalog.citygml
        import pyxsd_catalog.citygml.schemas
        import pyxsd_catalog.musicxml
        import pyxsd_catalog.musicxml.schemas
        import pyxsd_catalog.opendrive
        import pyxsd_catalog.opendrive.schemas
        import pyxsd_catalog.ubl
        import pyxsd_catalog.ubl.invoice
        import pyxsd_catalog.ubl.projections
        import pyxsd_catalog.ubl.schemas
        import pyxsd_catalog.xrechnung
        import pyxsd_catalog.xrechnung.reportlab
        import pyxsd_catalog.xrechnung.schemas
        import pyxsd_catalog.runners.reportlab

        loaded = sorted(
            name
            for name in sys.modules
            if name.split(".")[0] in {"reportlab", "weasyprint", "html5lib"}
        )
        print(json.dumps({"loaded": loaded}))
        """
    )
    assert payload["loaded"] == []


@pytest.mark.skipif(find_spec("html5lib") is None, reason="requires the html5lib extra")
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
