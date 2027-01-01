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
    (candidate,) = routes.available
    (step,) = candidate.steps
    assert step.transform_id.name == "markdown-commonmark"
    assert candidate.step_transports == ("in-process",)
    final = pipeline.run_route(candidate, document).final_document
    assert final.format == COMMONMARK
    assert final.provenance.parents == (document.provenance,)
    assert str(final.provenance.details["schema"]) == f"{PREFIX}/resource/commonmark-gfm-rnc@1"
