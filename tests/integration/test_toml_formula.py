"""A TOML-only external formula runs verified and offline without Python code."""

from __future__ import annotations

import hashlib
import textwrap

import pytest

from pyxsd.catalog import (
    Catalog,
    CatalogResourcePolicy,
    FetchMode,
    FileCatalogSource,
    ResourceCache,
    VerifiedResourceStore,
    resolve_formula,
)
from pyxsd.pipeline import (
    DocumentProvenance,
    FormatRef,
    Pipeline,
    PipelineDocument,
    SourceRef,
)
from pyxsd.pipeline.routes import RoutePlanningError
from pyxsd.pipeline.xslt import XsltProvider
from pyxsd.providers import ProviderRegistry
from pyxsd.remote import RemoteResourcePolicy, RemoteResponse
from pyxsd.xdm import XdmDocument

NS = "catalog:pyxsd-catalog"
XSLT_PROVIDER = "catalog:pyxsd/provider/xslt@1"
STYLESHEET_URL = "https://example.invalid/components/external.xsl"
XSL = (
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
RESOURCE_ID = "catalog:example.external/resource/external-xsl@1"
TRANSFORM_ID = "catalog:example.external/transform/source-xhtml@1"
FORMULA_ID = "catalog:example.external/formula/source-xhtml@1"
SOURCE_FORMAT = FormatRef(
    "application/xml",
    catalog_id="catalog:example.external/format/source@1",
    representation="xdm-document",
)
TARGET_FORMAT = FormatRef(
    "application/xhtml+xml",
    catalog_id=f"{NS}/format/xhtml@1",
    representation="xdm-document",
)


class Transport:
    def __init__(self, responses):
        self.responses = dict(responses)
        self.requests = []

    def fetch(self, url, *, limits):
        self.requests.append(url)
        return RemoteResponse(url, 200, {}, self.responses[url])


def _resolver(_host, _port):
    return ["93.184.216.34"]


@pytest.fixture
def project(tmp_path):
    directory = tmp_path / "toml-only"
    directory.mkdir()
    digest = hashlib.sha256(XSL).hexdigest()
    (directory / "catalog.toml").write_text(
        textwrap.dedent(
            f"""\
            catalog_version = 1
            manifest_id = "external/catalog"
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
            url = "{STYLESHEET_URL}"
            sha256 = "{digest}"
            media_type = "application/xslt+xml"
            license = "Apache-2.0"

            [transforms.source-xhtml]
            revision = "1"
            input = "format/source@1"
            output = "{NS}/format/xhtml@1"
            provider = "{XSLT_PROVIDER}"
            capability = "transform.xslt"
            settings = {{ stylesheet = "resource/external-xsl@1" }}

            [formulas.source-xhtml]
            revision = "1"
            input = "format/source@1"
            output = "{NS}/format/xhtml@1"
            """
        ),
        encoding="utf-8",
    )
    assert sorted(path.name for path in directory.iterdir()) == ["catalog.toml"]
    catalog = Catalog.discover(sources=[FileCatalogSource(directory / "catalog.toml")])
    resolved = resolve_formula(catalog, FORMULA_ID)
    assert str(resolved.formula.id) == FORMULA_ID
    assert catalog.get(TRANSFORM_ID).settings["stylesheet"] == "resource/external-xsl@1"
    return directory, catalog


@pytest.fixture
def source():
    return PipelineDocument(
        (XdmDocument.parse(b'<Source xmlns="urn:example:external"><Text>Hello</Text></Source>'),),
        SOURCE_FORMAT,
        provenance=DocumentProvenance(SourceRef("source.xml")),
    )


def _pipeline(catalog, store, transport, mode):
    providers = ProviderRegistry(catalog=catalog, entry_points=lambda: [])
    providers.register(catalog.get(XSLT_PROVIDER), XsltProvider)
    policy = CatalogResourcePolicy(
        catalog,
        RemoteResourcePolicy(transport=transport, resolver=_resolver),
        store=store,
        fetch_mode=mode,
    )
    return Pipeline(catalog=catalog, providers=providers, resource_policy=policy)


def _assert_xhtml(result):
    document = result.final_document
    assert document.format == TARGET_FORMAT
    assert "Hello" in document.tree.root_element.string_value


def test_toml_only_formula_runs_verified_and_offline(project, source, tmp_path):
    _directory, catalog = project

    # Ahead-of-time: explicit fetch verifies the external stylesheet bytes,
    # and later route listing and execution are offline with zero requests.
    ahead_store = VerifiedResourceStore(ResourceCache(tmp_path / "ahead-cache"))
    ahead_transport = Transport({STYLESHEET_URL: XSL})
    ahead_policy = CatalogResourcePolicy(
        catalog,
        RemoteResourcePolicy(transport=ahead_transport, resolver=_resolver),
        store=ahead_store,
        fetch_mode=FetchMode.OFFLINE,
    )
    (fetched,) = catalog.fetch([RESOURCE_ID], ahead_store, ahead_policy)
    assert ahead_transport.requests == [STYLESHEET_URL]
    assert fetched.digest == hashlib.sha256(XSL).hexdigest()
    offline_transport = Transport({})
    ahead_pipeline = _pipeline(catalog, ahead_store, offline_transport, FetchMode.OFFLINE)
    ahead_routes = ahead_pipeline.routes(
        source, TARGET_FORMAT, source=SOURCE_FORMAT, formula=FORMULA_ID
    )
    assert ahead_routes.available, ahead_routes.blocked
    (ahead_route,) = ahead_routes.available
    assert ahead_transport.requests == [STYLESHEET_URL]
    ahead_result = ahead_pipeline.run_route(ahead_route, source)
    _assert_xhtml(ahead_result)
    assert offline_transport.requests == []

    # On-demand: listing and execution make no requests; the caller explicitly
    # fetches the selected closure once and later execution stays offline.
    demand_store = VerifiedResourceStore(ResourceCache(tmp_path / "demand-cache"))
    demand_transport = Transport({STYLESHEET_URL: XSL})
    demand_pipeline = _pipeline(catalog, demand_store, demand_transport, FetchMode.ON_DEMAND)
    listing = demand_pipeline.routes(
        source, TARGET_FORMAT, source=SOURCE_FORMAT, formula=FORMULA_ID
    )
    assert listing.available == ()
    (blocked,) = listing.blocked
    assert demand_transport.requests == []
    with pytest.raises(RoutePlanningError) as error:
        demand_pipeline.run_route(blocked, source)
    assert "run Catalog.fetch to retrieve it deliberately" in str(error.value)
    assert error.value.remediation is not None
    assert demand_transport.requests == []

    (demand_fetched,) = catalog.fetch(
        [RESOURCE_ID],
        demand_store,
        CatalogResourcePolicy(
            catalog,
            RemoteResourcePolicy(transport=demand_transport, resolver=_resolver),
            store=demand_store,
            fetch_mode=FetchMode.ON_DEMAND,
        ),
    )
    assert isinstance(demand_fetched.read_bytes(), bytes)
    assert demand_transport.requests == [STYLESHEET_URL]
    demand_result = demand_pipeline.run_route(blocked, source)
    _assert_xhtml(demand_result)
    assert demand_transport.requests == [STYLESHEET_URL]
    provenance = demand_result.provenance
    assert str(provenance.formula_id) == FORMULA_ID
    assert provenance.transform_ids == (TRANSFORM_ID,)
    assert not hasattr(provenance, "implementation_id")
    assert any(
        item[1] == RESOURCE_ID and item[2] == hashlib.sha256(XSL).hexdigest()
        for item in provenance.formula_resources
    )
    offline_after = _pipeline(catalog, demand_store, Transport({}), FetchMode.OFFLINE)
    offline_listing = offline_after.routes(
        source, TARGET_FORMAT, source=SOURCE_FORMAT, formula=FORMULA_ID
    )
    assert offline_listing.available, offline_listing.blocked
    (offline_route,) = offline_listing.available
    _assert_xhtml(offline_after.run_route(offline_route, source))
    assert demand_transport.requests == [STYLESHEET_URL]
