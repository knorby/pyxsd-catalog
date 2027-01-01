"""Installed-catalog workflow for shared XHTML publication.

Runs against the installed ``pyxsd-catalog`` wheel through public catalog
interfaces: an XHTML document is composed into a resource package, and the
direct ``format/xhtml-package@1 -> format/pdf@1`` route renders it with real
WeasyPrint in each of its three declared transports. No formula is required
for the package port, and every rendered PDF carries the document's real
content rather than a blank page.
"""

from __future__ import annotations

import base64
import io
import os
import shutil
import sys
from pathlib import Path

import pytest
from pypdf import PdfReader

from pyxsd.catalog import (
    Catalog,
    CatalogResourcePolicy,
    FetchMode,
    ResourceCache,
    VerifiedResourceStore,
)
from pyxsd.pipeline import (
    DocumentProvenance,
    FormatRef,
    Pipeline,
    PipelineDocument,
    SourceRef,
)
from pyxsd.providers import ProviderRegistry
from pyxsd.remote import RemoteResourcePolicy
from pyxsd.xdm import XdmDocument
from pyxsd_catalog.xhtml.adapters import weasyprint as weasy_module

NS = "catalog:pyxsd-catalog"
XHTML_FORMAT = FormatRef(
    "application/xhtml+xml", catalog_id=f"{NS}/format/xhtml@1", representation="xdm-document"
)
PACKAGE_FORMAT = FormatRef(
    "application/vnd.pyxsd.xhtml-package",
    catalog_id=f"{NS}/format/xhtml-package@1",
    representation="resource-package",
)
PDF_FORMAT = FormatRef("application/pdf", catalog_id=f"{NS}/format/pdf@1", representation="binary")
WEASY_PROVIDER_ID = f"{NS}/provider/weasyprint@1"
XHTML_RESOURCES_TRANSFORM = f"{NS}/transform/xhtml-resources@1"
XHTML_PDF_TRANSFORM = f"{NS}/transform/xhtml-pdf@1"
DOCUMENT = (
    b'<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Field notes</title></head>'
    b"<body><h1>Clouds</h1><p>Look for <em>thin layers</em> above the horizon.</p></body></html>"
)
CONFINEMENT = (sys.platform == "darwin" and Path("/usr/bin/sandbox-exec").exists()) or (
    sys.platform == "linux" and shutil.which("bwrap") is not None
)
needs_confinement = pytest.mark.skipif(
    not CONFINEMENT, reason="real confined CLI needs darwin sandbox-exec or linux bwrap"
)


@pytest.fixture(scope="module")
def catalog() -> Catalog:
    return Catalog.discover()


@pytest.fixture
def registry(catalog: Catalog) -> ProviderRegistry:
    return ProviderRegistry(catalog=catalog)


@pytest.fixture
def pipeline(catalog: Catalog, registry: ProviderRegistry, tmp_path: Path) -> Pipeline:
    policy = CatalogResourcePolicy(
        catalog,
        RemoteResourcePolicy(),
        store=VerifiedResourceStore(ResourceCache(tmp_path / "cache")),
        fetch_mode=FetchMode.OFFLINE,
    )
    return Pipeline(catalog=catalog, providers=registry, resource_policy=policy)


def _xhtml_document() -> PipelineDocument:
    return PipelineDocument(
        (XdmDocument.parse(DOCUMENT),),
        XHTML_FORMAT,
        provenance=DocumentProvenance(SourceRef("field-notes.xhtml")),
    )


def _pdf_of(result) -> bytes:
    return base64.b64decode(result.final_document.xdm[0].lexical)


def _assert_pdf(pdf: bytes) -> None:
    assert pdf.startswith(b"%PDF") and len(pdf) > 1000
    reader = PdfReader(io.BytesIO(pdf))
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert "Clouds" in text and "thin layers" in text
    assert "/Producer" not in (reader.metadata or {})
    assert b"weasyprint" not in pdf.lower() and b"pyxsd" not in pdf.lower()


def _compose_document(pipeline: Pipeline):
    result = pipeline.run_transforms(
        _xhtml_document(), [XHTML_RESOURCES_TRANSFORM], source=XHTML_FORMAT
    )
    return result.final_document


def test_installed_workflow_composes_and_renders_a_package_without_a_formula(
    catalog: Catalog, pipeline: Pipeline
):
    package = _compose_document(pipeline)
    assert package.format.catalog_id == PACKAGE_FORMAT.catalog_id
    assert package.resources.get("styles/package.css").media_type == "text/css"

    routes = pipeline.routes(package, PDF_FORMAT, source=PACKAGE_FORMAT)
    assert [route.status for route in routes.available] == ["available"]
    (candidate,) = routes.available
    assert [str(step.transform_id) for step in candidate.steps] == [XHTML_PDF_TRANSFORM]
    assert candidate.formula_id is None
    assert candidate.step_transports == ("in-process",)
    result = pipeline.run_route(candidate, package)
    _assert_pdf(_pdf_of(result))
    assert result.provenance.transform_ids == (XHTML_PDF_TRANSFORM,)
    assert result.provenance.transport == "in-process"


def test_installed_workflow_discovers_the_xhtml_source_route(catalog: Catalog, pipeline: Pipeline):
    document = _xhtml_document()
    routes = pipeline.routes(document, PDF_FORMAT, source=XHTML_FORMAT)
    candidates = {
        tuple(str(step.transform_id) for step in route.steps): route for route in routes.available
    }
    chain = (XHTML_RESOURCES_TRANSFORM, XHTML_PDF_TRANSFORM)
    assert chain in candidates
    assert candidates[chain].step_transports == ("in-process", "in-process")
    result = pipeline.run_route(candidates[chain], document)
    _assert_pdf(_pdf_of(result))
    assert result.provenance.transform_ids == chain


def test_installed_workflow_renders_through_a_prepared_runner(
    catalog: Catalog, pipeline: Pipeline, registry: ProviderRegistry, monkeypatch
):
    # The in-process renderer is unavailable; only the configured runner mode
    # of the same edge can run.
    monkeypatch.delenv("PYXSD_RUNNER_PYTHON", raising=False)
    monkeypatch.setattr(weasy_module, "find_spec", lambda name: None)
    monkeypatch.setattr(
        weasy_module.WeasyPrintProvider,
        "supports_transport",
        lambda self, transport, policy=None, context=None: transport == "runner",
    )
    registry.configure(WEASY_PROVIDER_ID, paths={"runner-python": sys.executable})
    package = _compose_document(pipeline)
    routes = pipeline.routes(package, PDF_FORMAT, source=PACKAGE_FORMAT)
    (candidate,) = routes.available
    assert candidate.step_transports == ("runner",)
    assert candidate.steps[0].requirement_ids == (f"{NS}/requirement/weasyprint-runner@1",)
    result = pipeline.run_route(candidate, package)
    _assert_pdf(_pdf_of(result))
    assert result.provenance.transport == "runner"
    assert result.provenance.step_transports == ("runner",)


@needs_confinement
def test_installed_workflow_renders_through_the_confined_cli(
    catalog: Catalog, pipeline: Pipeline, registry: ProviderRegistry, monkeypatch
):
    cli = shutil.which("weasyprint") or str(Path(sys.executable).with_name("weasyprint"))
    assert Path(cli).is_file()
    tools = Path(cli).resolve().parent
    path = str(tools)
    if sys.platform == "linux":
        bwrap = shutil.which("bwrap")
        assert bwrap, "the confined CLI test requires bwrap on Linux"
        path = f"{path}{os.pathsep}{Path(bwrap).parent}"
    monkeypatch.setenv("PATH", path)
    monkeypatch.delenv("PYXSD_WEASYPRINT_CLI", raising=False)
    monkeypatch.delenv("PYXSD_RUNNER_PYTHON", raising=False)
    monkeypatch.setattr(weasy_module, "find_spec", lambda name: None)
    monkeypatch.setattr(
        weasy_module.WeasyPrintProvider,
        "supports_transport",
        lambda self, transport, policy=None, context=None: transport == "cli",
    )
    registry.configure(
        WEASY_PROVIDER_ID,
        paths={"weasyprint-cli": str(cli)},
        environment={"PATH": path},
    )
    package = _compose_document(pipeline)
    routes = pipeline.routes(package, PDF_FORMAT, source=PACKAGE_FORMAT)
    (candidate,) = routes.available
    assert candidate.step_transports == ("cli",)
    assert candidate.steps[0].requirement_ids == (f"{NS}/requirement/weasyprint-cli@1",)
    result = pipeline.run_route(candidate, package)
    _assert_pdf(_pdf_of(result))
    assert result.provenance.transport == "cli"
    assert result.provenance.step_transports == ("cli",)
