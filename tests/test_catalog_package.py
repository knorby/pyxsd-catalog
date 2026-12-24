"""Distribution contracts for the standalone official catalog."""

from __future__ import annotations

import configparser
import hashlib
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

from conftest import (
    COMPONENT_COMMIT,
    COMPONENT_FILES,
    component_url,
    seed_components,
)
from pandoc_fixtures import (
    PANDOC_COMPONENT_ID,
    PANDOC_COMPONENT_SHA256,
    PANDOC_COMPONENT_SIZE,
    PANDOC_COMPONENT_URL,
    PANDOC_GRAMMAR_ENTRY,
    PANDOC_GRAMMAR_SHA256,
    PANDOC_GRAMMAR_SIZE,
    cached_pandoc_grammar,
    seed_pandoc_component,
)
from pyxsd.catalog import Catalog

NS = "catalog:pyxsd.official"
ROOT = Path(__file__).resolve().parents[1]
COMPONENT_ROOT = ROOT / "components"
EXTRAS = {
    "html5lib": ["html5lib>=1.1"],
    "reportlab": ["reportlab>=5,<6"],
    "weasyprint": ["weasyprint>=70,<71"],
    "xrechnung": ["reportlab>=5,<6", "weasyprint>=70,<71"],
}
PROVIDER_ENTRY_POINTS = {
    "html5lib": "pyxsd_catalog.adapters.html5lib:provider",
    "pandoc": "pyxsd_catalog.adapters.pandoc:provider",
    "resvg": "pyxsd_catalog.adapters.resvg:provider",
    "svg-xhtml": "pyxsd_catalog.adapters.svg_xhtml:provider",
    "xhtml-resources": "pyxsd_catalog.adapters.xhtml:provider",
    "weasyprint": "pyxsd_catalog.adapters.weasyprint:provider",
    "xrechnung-reportlab": "pyxsd_catalog.adapters.xrechnung_reportlab:provider",
}
ENTRY_POINTS = {
    "pyxsd.catalog": {"official": "pyxsd_catalog.manifests"},
    "pyxsd.providers": PROVIDER_ENTRY_POINTS,
    "pyxsd.bindings": {
        "pandoc": "pyxsd_catalog.pandoc.extensions:pandoc_extensions",
        "svg": "pyxsd_catalog.svg.extensions:svg_extensions",
        "ubl": "pyxsd_catalog.ubl.extensions:ubl_extensions",
    },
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
    "pandoc-extensions",
    "pandoc-xml",
    "pandoc",
    "profiles",
    "providers",
    "svg-publication",
    "svg",
    "transforms",
    "ubl",
    "ubl-extensions",
    "ubl-methods",
    "xhtml-publication",
    "xrechnung",
}
RESOURCES: set[str] = set()
COMPONENTS = {
    "citygml-oasis-catalog": (
        "citygml/catalog.xml",
        "61429ece6d881b9cad87a01c419ff847b39a45fc9ab2d7bc99b97c720ba7091d",
        12984,
    ),
    "musicxml-oasis-catalog": (
        "musicxml/catalog.xml",
        "4b27c759b1de17415148c0c65293092a74f1bad8576ca5f4fb59305526143937",
        1164,
    ),
    "ubl-invoice-xhtml-xsl": (
        "xrechnung/invoice-xhtml.xsl",
        "c5546bea0c4135cf210d8aac7507666bbe57acfa6487364d0f7e145dca2efb6b",
        11563,
    ),
    "ubl-oasis-catalog": (
        "ubl/catalog.xml",
        "bb65097d633c44f4a39b603de638c7e657b68fe2793f94b33ea69b81b13bdca8",
        814,
    ),
    "xrechnung-invoice-css": (
        "xrechnung/invoice.css",
        "2de569a6f3e2bc5ccf30a1a570a4a83b3ffe6b4f2cfbd99a9f0f7913a2afade7",
        3074,
    ),
}
MOVED_SOURCE_PATHS = {
    "src/pyxsd_catalog/manifests/resources/citygml/catalog.xml",
    "src/pyxsd_catalog/manifests/resources/musicxml/catalog.xml",
    "src/pyxsd_catalog/manifests/resources/ubl/catalog.xml",
    "src/pyxsd_catalog/manifests/resources/xrechnung/invoice-xhtml.xsl",
    "src/pyxsd_catalog/manifests/resources/xrechnung/invoice.css",
    "src/pyxsd_catalog/manifests/resources/pandoc/pandoc-xml.rnc",
    "src/pyxsd_catalog/manifests/resources/pandoc/pandoc-xml-validation.rnc",
}
LICENSES = {"LICENSE", "NOTICE"}
LICENSE_EXPRESSION = "Apache-2.0"
UPSTREAM_PANDOC_URL = "https://raw.githubusercontent.com/jgm/pandoc/3.8/tools/pandoc-xml.rnc"
UPSTREAM_PANDOC_SHA256 = "294e5160e2f2eed05f5bbab53b872ccb8509137522df1fc43b6c4c333af697ae"
PACKAGE_CONTENT = {
    "pyxsd_catalog/__init__.py",
    "pyxsd_catalog/_schemas.py",
    "pyxsd_catalog/adapters/__init__.py",
    "pyxsd_catalog/adapters/_cli.py",
    "pyxsd_catalog/adapters/_cli_hook.py",
    "pyxsd_catalog/adapters/_pdf.py",
    "pyxsd_catalog/adapters/html5lib/__init__.py",
    "pyxsd_catalog/adapters/html5lib/adapter.py",
    "pyxsd_catalog/adapters/pandoc/__init__.py",
    "pyxsd_catalog/adapters/pandoc/adapter.py",
    "pyxsd_catalog/adapters/pandoc/conversion.py",
    "pyxsd_catalog/adapters/resvg/__init__.py",
    "pyxsd_catalog/adapters/resvg/adapter.py",
    "pyxsd_catalog/adapters/resvg/cli.py",
    "pyxsd_catalog/adapters/svg_xhtml/__init__.py",
    "pyxsd_catalog/adapters/svg_xhtml/adapter.py",
    "pyxsd_catalog/adapters/weasyprint/__init__.py",
    "pyxsd_catalog/adapters/weasyprint/adapter.py",
    "pyxsd_catalog/adapters/weasyprint/fetch.py",
    "pyxsd_catalog/adapters/weasyprint/runner.py",
    "pyxsd_catalog/adapters/xhtml/__init__.py",
    "pyxsd_catalog/adapters/xhtml/adapter.py",
    "pyxsd_catalog/adapters/xhtml/composition.py",
    "pyxsd_catalog/adapters/xrechnung_reportlab/__init__.py",
    "pyxsd_catalog/adapters/xrechnung_reportlab/adapter.py",
    "pyxsd_catalog/adapters/xrechnung_reportlab/binding.py",
    "pyxsd_catalog/adapters/xrechnung_reportlab/runner.py",
    "pyxsd_catalog/bpmn/__init__.py",
    "pyxsd_catalog/bpmn/schemas.py",
    "pyxsd_catalog/citygml/__init__.py",
    "pyxsd_catalog/citygml/schemas.py",
    "pyxsd_catalog/html/__init__.py",
    "pyxsd_catalog/html/recovery.py",
    "pyxsd_catalog/manifests/__init__.py",
    "pyxsd_catalog/musicxml/__init__.py",
    "pyxsd_catalog/musicxml/schemas.py",
    "pyxsd_catalog/opendrive/__init__.py",
    "pyxsd_catalog/opendrive/schemas.py",
    "pyxsd_catalog/pandoc/__init__.py",
    "pyxsd_catalog/pandoc/ast.py",
    "pyxsd_catalog/pandoc/conversion.py",
    "pyxsd_catalog/pandoc/extensions.py",
    "pyxsd_catalog/pandoc/schemas.py",
    "pyxsd_catalog/release.py",
    "pyxsd_catalog/runners/__init__.py",
    "pyxsd_catalog/runners/_protocol.py",
    "pyxsd_catalog/runners/reportlab.py",
    "pyxsd_catalog/runners/weasyprint.py",
    "pyxsd_catalog/svg/__init__.py",
    "pyxsd_catalog/svg/extensions.py",
    "pyxsd_catalog/svg/geometry.py",
    "pyxsd_catalog/svg/publication.py",
    "pyxsd_catalog/svg/references.py",
    "pyxsd_catalog/svg/schemas.py",
    "pyxsd_catalog/svg/validation.py",
    "pyxsd_catalog/ubl/__init__.py",
    "pyxsd_catalog/ubl/extensions.py",
    "pyxsd_catalog/ubl/invoice.py",
    "pyxsd_catalog/ubl/projections.py",
    "pyxsd_catalog/ubl/schemas.py",
    "pyxsd_catalog/xrechnung/__init__.py",
    "pyxsd_catalog/xrechnung/reportlab.py",
    "pyxsd_catalog/xrechnung/schemas.py",
    *(f"pyxsd_catalog/manifests/{name}.toml" for name in MANIFESTS),
    *(f"pyxsd_catalog/manifests/resources/{name}" for name in RESOURCES),
}
SOURCE_ROOT = ROOT / "src" / "pyxsd_catalog"
SOURCE_FILES = {
    path.relative_to(ROOT / "src").as_posix()
    for path in SOURCE_ROOT.rglob("*")
    if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc"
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
    assert project["license"] == LICENSE_EXPRESSION == "Apache-2.0"
    assert "BSD" not in project["license"] and "GPL" not in project["license"]
    assert project["license-files"] == ["LICENSE", "NOTICE"]
    assert not (ROOT / "licenses").exists()
    notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
    assert "BSD" not in notice and "GPL" not in notice
    for family in ("citygml", "musicxml", "ubl", "xrechnung"):
        assert f"components/{family}/" in notice
    # The completed SVG whole-archive audit records the document terms, the
    # stylesheet's software-rules notice, and the CC BY-SA example disposition.
    assert "copyright-documents" in notice
    assert "copyright-software" in notice
    assert "ipr-notice#Legal_Disclaimer" in notice
    assert "ipr-notice#W3C_Trademarks" in notice
    assert "by-sa/3.0" in notice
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


def test_source_package_contains_only_python_and_toml():
    assert SOURCE_FILES == PACKAGE_CONTENT
    assert all(Path(name).suffix in {".py", ".toml"} for name in SOURCE_FILES)
    assert not (SOURCE_ROOT / "manifests" / "resources").exists()
    assert not any(
        name.endswith((".rnc", ".txt", ".xml", ".xsl", ".css", ".zip")) for name in SOURCE_FILES
    )
    assert not (ROOT / "licenses").exists()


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
            "components",
        }.intersection(path.parts), name
        assert path.suffix not in {".gz", ".whl", ".zip", ".tgz", ".xz", ".bz2", ".pyc", ".rnc"}, (
            name
        )
        assert "BSD-3-Clause" not in name, name
        assert "GPL-2.0" not in name, name


def _assert_no_moved_component_payloads(names):
    for name in names:
        assert name not in MOVED_SOURCE_PATHS, name
        normalized = name.removeprefix("pyxsd_catalog-0.1.0/")
        assert normalized not in MOVED_SOURCE_PATHS, name


def test_wheel_metadata_and_contents(distributions):
    wheel, _ = distributions
    info = "pyxsd_catalog-0.1.0.dist-info"
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
        _assert_archive_is_clean(names)
        _assert_no_moved_component_payloads(names)
        assert not any(name.startswith("components/") for name in names)
        assert {name for name in names if name.startswith("pyxsd_catalog/")} == PACKAGE_CONTENT
        assert {f"{info}/licenses/{path}" for path in LICENSES} <= names
        assert not any(name.endswith("/licenses/GPL-2.0.txt") for name in names)
        assert {name.split("/")[0] for name in names} == {"pyxsd_catalog", info}
        points = configparser.ConfigParser()
        points.read_string(archive.read(f"{info}/entry_points.txt").decode())
        assert {group: dict(points[group]) for group in points.sections()} == ENTRY_POINTS
        metadata_bytes = archive.read(f"{info}/METADATA")
        metadata = message_from_bytes(metadata_bytes)
        assert metadata["Name"] == "pyxsd-catalog"
        assert metadata["Version"] == "0.1.0"
        assert metadata["Requires-Python"] == ">=3.11"
        assert metadata["License-Expression"] == LICENSE_EXPRESSION == "Apache-2.0"
        assert set(metadata.get_all("License-File")) == LICENSES
        assert b"GNU GENERAL PUBLIC LICENSE" not in metadata_bytes
        assert b"GPL" not in archive.read(f"{info}/licenses/NOTICE")
        assert b"GNU GENERAL PUBLIC LICENSE" not in archive.read(f"{info}/licenses/NOTICE")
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
            assert Path(name).suffix in {".py", ".toml"}
        for name in LICENSES:
            assert archive.read(f"{info}/licenses/{name}") == (ROOT / name).read_bytes()
        assert b"GNU GENERAL PUBLIC LICENSE" not in archive.read(info + "/licenses/LICENSE")


def test_sdist_contents(distributions):
    _, sdist = distributions
    with tarfile.open(sdist, "r:gz") as archive:
        files = {
            member.name.removeprefix("pyxsd_catalog-0.1.0/"): member
            for member in archive.getmembers()
            if member.isfile()
        }
        _assert_archive_is_clean(files)
        _assert_no_moved_component_payloads(files)
        assert not any(
            PurePosixPath(name).parts[1] == "components"
            for name in files
            if name.startswith("pyxsd_catalog-0.1.0/")
        )
        assert {name for name in files if name.startswith("src/pyxsd_catalog/")} == {
            f"src/{name}" for name in PACKAGE_CONTENT
        }
        assert files.keys() >= LICENSES
        for relative in MOVED_SOURCE_PATHS:
            assert relative not in files
            assert f"pyxsd_catalog-0.1.0/{relative}" not in files
        assert not any(name.endswith("licenses/BSD-3-Clause.txt") for name in files)
        assert not any(name.startswith("licenses/") for name in files)
        assert not any(name.endswith("licenses/GPL-2.0.txt") for name in files)
        assert not any(name.endswith(".rnc") for name in files)
        assert {
            "README.md",
            "pyproject.toml",
            "tests/test_catalog_package.py",
            "scripts/generate_extension_inventory.py",
        } <= files.keys()
        assert (
            archive.extractfile(files["scripts/generate_extension_inventory.py"]).read()
            == (ROOT / "scripts/generate_extension_inventory.py").read_bytes()
        )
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


def test_catalog_owned_components_are_published_outside_the_package(catalog, tmp_path):
    assert COMPONENT_COMMIT != "0" * 40, "set the component publication commit"
    for name, (relative, digest, size) in COMPONENTS.items():
        resource_id = f"{NS}/resource/{name}@1"
        assert COMPONENT_FILES[resource_id] == relative
        path = COMPONENT_ROOT / relative
        assert path.is_file(), relative
        data = path.read_bytes()
        assert (hashlib.sha256(data).hexdigest(), len(data)) == (digest, size)
        record = catalog.get(resource_id)
        assert record.revision == "1"
        assert record.path is None
        assert record.url == component_url(relative)
        assert record.url == (
            f"https://raw.githubusercontent.com/knorby/pyxsd-catalog/"
            f"{COMPONENT_COMMIT}/components/{relative}"
        )
        assert record.sha256 == digest
        assert record.byte_size == size
        assert record.license == "Apache-2.0"
        assert not (ROOT / "src" / "pyxsd_catalog" / "manifests" / "resources" / relative).exists()
    for relative in MOVED_SOURCE_PATHS:
        assert not (ROOT / relative).exists(), relative
    for family in ("citygml", "musicxml", "ubl", "xrechnung"):
        readme = (COMPONENT_ROOT / family / "README.md").read_text(encoding="utf-8")
        assert "independent" in readme.lower()
        assert "Apache-2.0" in readme
        assert "publication" in readme.lower()
    for relative in COMPONENT_FILES.values():
        assert (COMPONENT_ROOT / relative).is_file()
    # The local bytes seed the verified store under the canonical URLs.
    from pyxsd.catalog import ResourceCache, VerifiedResourceStore

    store = VerifiedResourceStore(ResourceCache(tmp_path / "component-seed"))
    seed_components(catalog, store)
    for resource_id in COMPONENT_FILES:
        record = catalog.get(resource_id)
        view = store.cached(record, provenance=record.provenance, authorize=lambda _r, _o: None)
        assert view is not None and view.source == record.url
        assert hashlib.sha256(view.read_bytes()).hexdigest() == record.sha256


def test_pandoc_components_are_url_backed_and_archive_entry_pinned(catalog, tmp_path):
    upstream = catalog.get(f"{NS}/resource/pandoc-xml-rnc@3.8")
    assert upstream.path is None
    assert upstream.url == UPSTREAM_PANDOC_URL
    assert upstream.sha256 == UPSTREAM_PANDOC_SHA256
    assert upstream.byte_size == 8586
    assert upstream.archive_entry is None and upstream.entry_sha256 is None
    assert upstream.license == "GPL-2.0-or-later"
    validation = catalog.get(PANDOC_COMPONENT_ID)
    assert validation.path is None
    assert validation.url == PANDOC_COMPONENT_URL
    assert validation.sha256 == PANDOC_COMPONENT_SHA256
    assert validation.byte_size == PANDOC_COMPONENT_SIZE
    assert validation.archive_entry == PANDOC_GRAMMAR_ENTRY
    assert validation.entry_sha256 == PANDOC_GRAMMAR_SHA256
    assert validation.license == "GPL-2.0-or-later"
    assert UPSTREAM_PANDOC_URL in validation.description
    with pytest.raises(KeyError):
        catalog.get(f"{NS}/resource/pandoc-xml-validation-rnc@1")
    assert not (SOURCE_ROOT / "manifests" / "resources" / "pandoc").exists()
    from pyxsd.catalog import ResourceCache, VerifiedResourceStore

    store = VerifiedResourceStore(ResourceCache(tmp_path / "pandoc-component"))
    assert not store.contains(validation)
    seed_pandoc_component(catalog, store)
    assert store.contains(validation)
    grammar = cached_pandoc_grammar(catalog, store)
    assert len(grammar) == PANDOC_GRAMMAR_SIZE


def test_toml_only_external_stylesheet_formula_runs_verified_and_offline(tmp_path):
    from pyxsd.catalog import (
        CatalogResourcePolicy,
        FetchMode,
        FileCatalogSource,
        ResourceCache,
        VerifiedResourceStore,
    )
    from pyxsd.pipeline import (
        DocumentProvenance,
        FormatRef,
        Pipeline,
        PipelineDocument,
        SourceRef,
        XsltProvider,
    )
    from pyxsd.providers import ProviderRegistry
    from pyxsd.remote import RemoteResourcePolicy, RemoteResponse
    from pyxsd.xdm import XdmDocument

    project = tmp_path / "toml-only"
    project.mkdir()
    xsl = (
        b'<?xml version="1.0" encoding="UTF-8"?>\n'
        b'<xsl:stylesheet version="1.0" xmlns:xsl="http://www.w3.org/1999/XSL/Transform" '
        b'xmlns:e="urn:example:external" xmlns="http://www.w3.org/1999/xhtml" '
        b'exclude-result-prefixes="e">\n'
        b'  <xsl:output method="xml" encoding="UTF-8" indent="no"/>\n'
        b'  <xsl:template match="/e:Source"><html><head><title>'
        b'<xsl:value-of select="e:Text"/></title></head><body><p>'
        b'<xsl:value-of select="e:Text"/></p></body></html></xsl:template>\n'
        b"</xsl:stylesheet>\n"
    )
    stylesheet_url = "https://example.invalid/components/external.xsl"
    digest = hashlib.sha256(xsl).hexdigest()
    (project / "catalog.toml").write_text(
        textwrap.dedent(
            f"""\
            catalog_version = 2
            namespace = "example.external"
            manifest_revision = "1"

            [formats.source]
            revision = "1"
            representation = "xdm-document"
            media_type = "application/xml"
            root_namespaces = ["urn:example:external"]
            root_local_names = ["Source"]

            [resources.external-xsl]
            revision = "1"
            url = "{stylesheet_url}"
            sha256 = "{digest}"
            media_type = "application/xslt+xml"
            license = "Apache-2.0"

            [transforms.source-xhtml]
            revision = "1"
            input = "format/source@1"
            output = "catalog:pyxsd.official/format/xhtml@1"
            provider = "catalog:pyxsd.official/provider/xslt@builtin-1"
            capability = "transform.xslt"
            settings = {{ stylesheet = "resource/external-xsl@1" }}

            [formulas.source-xhtml]
            revision = "1"
            input = "format/source@1"
            output = "catalog:pyxsd.official/format/xhtml@1"

            [implementations.source-xhtml-xslt]
            revision = "1"
            formula = "formula/source-xhtml@1"
            steps = ["transform/source-xhtml@1"]
            modes = [{{ transport = "in-process" }}]
            """
        ),
        encoding="utf-8",
    )
    assert sorted(path.name for path in project.iterdir()) == ["catalog.toml"]
    catalog = Catalog.discover(sources=[FileCatalogSource(project / "catalog.toml")])
    resource_id = "catalog:example.external/resource/external-xsl@1"
    transform_id = "catalog:example.external/transform/source-xhtml@1"
    formula_id = "catalog:example.external/formula/source-xhtml@1"
    implementation_id = "catalog:example.external/implementation/source-xhtml-xslt@1"
    source_format = FormatRef(
        "application/xml",
        catalog_id="catalog:example.external/format/source@1",
        representation="xdm-document",
    )
    target = FormatRef(
        "application/xhtml+xml",
        catalog_id=f"{NS}/format/xhtml@1",
        representation="xdm-document",
    )
    source = PipelineDocument(
        (XdmDocument.parse(b'<Source xmlns="urn:example:external"><Text>Hello</Text></Source>'),),
        source_format,
        provenance=DocumentProvenance(SourceRef("source.xml")),
    )

    class Transport:
        def __init__(self, responses):
            self.responses = dict(responses)
            self.requests = []

        def fetch(self, url, *, limits):
            self.requests.append(url)
            return RemoteResponse(url, 200, {}, self.responses[url])

    def resolver(_host, _port):
        return ["93.184.216.34"]

    def pipeline_for(store, transport, mode):
        providers = ProviderRegistry(catalog=catalog, entry_points=lambda: [])
        providers.register(
            catalog.get(f"{NS}/provider/xslt@builtin-1"),
            XsltProvider,
        )
        policy = CatalogResourcePolicy(
            catalog,
            RemoteResourcePolicy(transport=transport, resolver=resolver),
            store=store,
            fetch_mode=mode,
        )
        return Pipeline(catalog=catalog, providers=providers, resource_policy=policy)

    def assert_xhtml(result):
        document = result.final_document
        assert document.format == target
        assert "Hello" in document.tree.root_element.string_value

    # Ahead-of-time: explicit fetch verifies the external stylesheet bytes,
    # and later route listing and execution are offline with zero requests.
    ahead_store = VerifiedResourceStore(ResourceCache(tmp_path / "ahead-cache"))
    ahead_transport = Transport({stylesheet_url: xsl})
    ahead_policy = CatalogResourcePolicy(
        catalog,
        RemoteResourcePolicy(transport=ahead_transport, resolver=resolver),
        store=ahead_store,
        fetch_mode=FetchMode.OFFLINE,
    )
    (fetched,) = catalog.fetch([resource_id], ahead_store, ahead_policy)
    assert ahead_transport.requests == [stylesheet_url]
    assert fetched.digest == digest
    offline_transport = Transport({})
    ahead_pipeline = pipeline_for(ahead_store, offline_transport, FetchMode.OFFLINE)
    ahead_routes = ahead_pipeline.routes(
        source,
        target,
        source=source_format,
        formula=formula_id,
        implementation=implementation_id,
    )
    assert ahead_routes.available, ahead_routes.blocked
    (ahead_route,) = ahead_routes.available
    assert ahead_transport.requests == [stylesheet_url]
    ahead_result = ahead_pipeline.run_route(ahead_route, source)
    assert_xhtml(ahead_result)
    assert offline_transport.requests == []

    # On-demand: inspection makes no requests, one authorized execution
    # fetches the selected stylesheet once, and a later offline execution
    # reuses the verified cache without any provider or module change.
    demand_store = VerifiedResourceStore(ResourceCache(tmp_path / "demand-cache"))
    demand_transport = Transport({stylesheet_url: xsl})
    demand_pipeline = pipeline_for(demand_store, demand_transport, FetchMode.ON_DEMAND)
    listing = demand_pipeline.routes(
        source,
        target,
        source=source_format,
        formula=formula_id,
        implementation=implementation_id,
    )
    assert listing.available == ()
    (blocked,) = listing.blocked
    assert demand_transport.requests == []
    demand_result = demand_pipeline.run_route(blocked, source)
    assert_xhtml(demand_result)
    assert demand_transport.requests == [stylesheet_url]
    assert (formula_id, implementation_id) == (
        str(demand_result.provenance.formula_id),
        str(demand_result.provenance.implementation_id),
    )
    assert (transform_id,) == demand_result.provenance.transform_ids
    assert any(
        item[1] == resource_id and item[2] == digest
        for item in demand_result.provenance.formula_resources
    )
    offline_after = pipeline_for(demand_store, Transport({}), FetchMode.OFFLINE)
    offline_listing = offline_after.routes(
        source,
        target,
        source=source_format,
        formula=formula_id,
        implementation=implementation_id,
    )
    assert offline_listing.available, offline_listing.blocked
    (offline_route,) = offline_listing.available
    assert_xhtml(offline_after.run_route(offline_route, source))
    assert demand_transport.requests == [stylesheet_url]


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
    assert f"{NS}/schema/svg-tiny-1.2@1" in record_ids
    assert f"{NS}/format/citygml@1" in record_ids
    assert f"{NS}/format/opendrive@1" in record_ids
    assert f"{NS}/format/svg@1" in record_ids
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
        import pyxsd_catalog.html
        import pyxsd_catalog.html.recovery
        import pyxsd_catalog.musicxml
        import pyxsd_catalog.musicxml.schemas
        import pyxsd_catalog.opendrive
        import pyxsd_catalog.opendrive.schemas
        import pyxsd_catalog.pandoc
        import pyxsd_catalog.pandoc.ast
        import pyxsd_catalog.pandoc.conversion
        import pyxsd_catalog.svg
        import pyxsd_catalog.svg.schemas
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


def test_installed_pandoc_direct_operations(tmp_path):
    from pyxsd.catalog import Catalog, ResourceCache, VerifiedResourceStore
    from pyxsd.xdm import XdmDocument
    from pyxsd_catalog.adapters.pandoc import PandocLimits as AdapterPandocLimits
    from pyxsd_catalog.pandoc import (
        PandocLimits,
        PandocResult,
        PandocXmlValidator,
        convert,
        validate_ast_version,
    )

    assert AdapterPandocLimits is PandocLimits
    assert validate_ast_version({"pandoc-api-version": [1, 23], "meta": {}, "blocks": []}) == "1.23"
    catalog = Catalog.discover()
    record = catalog.get(PANDOC_COMPONENT_ID)
    store = VerifiedResourceStore(ResourceCache(tmp_path / "resources"))
    seed_pandoc_component(catalog, store)
    grammar = cached_pandoc_grammar(catalog, store)
    assert record.url == PANDOC_COMPONENT_URL and record.path is None
    validator = PandocXmlValidator.from_bytes(grammar)
    tree = XdmDocument.parse(b'<Pandoc api-version="1,23"><meta/><blocks/></Pandoc>')
    assert validator.validate(tree) == ("1,23", "1.23")
    with pytest.raises(ValueError, match="Pandoc"):
        convert(b"", reader="bad;format", writer="json")
    assert PandocResult(b"bytes", "3.14").content == b"bytes"


@pytest.mark.skipif(find_spec("html5lib") is None, reason="requires the html5lib extra")
def test_installed_html5lib_adapter_parses_html():
    from pyxsd.pipeline import AdapterContext, DocumentProvenance, Occurrence, SourceRef
    from pyxsd.xdm import as_xdm
    from pyxsd_catalog.adapters.html5lib import HtmlImportAdapter
    from pyxsd_catalog.html import recover_html

    html = "<!DOCTYPE html><p>Installed <b>HTML<i>broken</b>"
    (item,) = as_xdm(html)
    occurrence = Occurrence(
        item, "select", DocumentProvenance(SourceRef("page.html")), 0, None, None
    )
    result = HtmlImportAdapter().import_occurrence(occurrence, AdapterContext("import"))
    document, report = recover_html(html, source_name="page.html")
    assert result.document.format.media_type == "text/html"
    assert result.document.tree.root_element.name == "{http://www.w3.org/1999/xhtml}html"
    assert document.root_element.name == result.document.tree.root_element.name
    assert "Installed" in document.string_value
    assert "Installed" in result.document.tree.string_value
    assert report == result.native
    assert result.native.encoding == "utf-8"
    assert result.native.issues
    assert result.native.parser_version
