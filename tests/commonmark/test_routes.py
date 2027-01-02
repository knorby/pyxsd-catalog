import socket
import subprocess

import pytest

from pyxsd.catalog import (
    Catalog,
    CatalogResourcePolicy,
    FetchMode,
    ResourceCache,
    VerifiedResourceStore,
)
from pyxsd.pipeline import DocumentProvenance, FormatRef, Pipeline, PipelineDocument, SourceRef
from pyxsd.remote import RemoteResourcePolicy
from pyxsd.xdm import as_xdm

PREFIX = "catalog:pyxsd-catalog"
FORMULA = f"{PREFIX}/formula/commonmark@1"
MARKDOWN = FormatRef(
    "text/markdown", catalog_id=f"{PREFIX}/format/markdown@1", representation="xdm-sequence"
)
COMMONMARK = FormatRef(
    "application/vnd.pyxsd.commonmark+xml",
    catalog_id=f"{PREFIX}/format/commonmark@1",
    representation="xdm-document",
)


def test_commonmark_selection_has_independent_sources():
    catalog = Catalog.discover()
    for kind, name, role in (
        ("provider", "markdown-it", "providers"),
        ("transform", "markdown-commonmark", "transforms"),
        ("formula", "commonmark", "formulas"),
    ):
        record = catalog.get(f"{PREFIX}/{kind}/{name}@1")
        assert record.provenance.manifest_id == f"commonmark/{role}/{name}"
        assert record.provenance.manifest_path == f"commonmark/manifests/{role}/{name}.toml"


def test_html_provider_move_keeps_logical_identity():
    catalog = Catalog.discover()
    provider = catalog.get(f"{PREFIX}/provider/html5lib@1")
    assert provider.provenance.manifest_id == "html/provider"
    assert provider.provenance.manifest_path == "html/manifests/providers/html5lib.toml"


def test_commonmark_formula_discovers_native_route_without_backend_io(monkeypatch, tmp_path):
    def forbid(*args, **kwargs):
        pytest.fail("native Markdown routes must not use subprocesses or network")

    monkeypatch.setattr(socket, "create_connection", forbid)
    monkeypatch.setattr(subprocess, "Popen", forbid)
    catalog = Catalog.discover()
    assert str(catalog.get(FORMULA).id) == FORMULA
    store = VerifiedResourceStore(ResourceCache(tmp_path / "cache"))
    pipeline = Pipeline(
        catalog=catalog,
        resource_policy=CatalogResourcePolicy(
            catalog, RemoteResourcePolicy(), store=store, fetch_mode=FetchMode.OFFLINE
        ),
    )
    document = PipelineDocument(
        as_xdm("# Test"), MARKDOWN, provenance=DocumentProvenance(SourceRef("example.md"))
    )
    routes = pipeline.routes(document, COMMONMARK, source=MARKDOWN, formula=FORMULA)
    (candidate,) = [
        route
        for route in routes.available
        if tuple(str(step.transform_id) for step in route.steps)
        == (f"{PREFIX}/transform/markdown-commonmark@1",)
        and route.step_transports == ("in-process",)
    ]
    final = pipeline.run_route(candidate, document).final_document
    assert final.format == COMMONMARK
    assert final.provenance.parents == (document.provenance,)
    assert str(final.provenance.details["schema"]) == f"{PREFIX}/resource/commonmark-gfm-rnc@1"
