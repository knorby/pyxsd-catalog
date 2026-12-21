"""The installed Pandoc XML formula, its grammar pins and its real CLI route."""

from __future__ import annotations

import json
import os
from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile

import pytest

from pandoc_fixtures import (
    PANDOC_COMPONENT_ENV,
    PANDOC_COMPONENT_ID,
    PANDOC_COMPONENT_SHA256,
    PANDOC_COMPONENT_SIZE,
    PANDOC_COMPONENT_URL,
    PANDOC_GRAMMAR_ENTRY,
    PANDOC_GRAMMAR_SHA256,
    PANDOC_GRAMMAR_SIZE,
    cached_pandoc_grammar,
    local_component_archive,
    seed_pandoc_component,
)
from pandoc_fixtures import fake_pandoc as fake_pandoc
from pyxsd.catalog import (
    Catalog,
    CatalogLock,
    CatalogResourcePolicy,
    FetchMode,
    ResourceCache,
    VerifiedResourceStore,
    resolve_formula,
)
from pyxsd.pipeline import DocumentProvenance, FormatRef, Pipeline, PipelineDocument, SourceRef
from pyxsd.providers import ProviderRegistry
from pyxsd.relaxng import compile as compile_relaxng
from pyxsd.remote import RemoteResourcePolicy, RemoteResponse
from pyxsd.xdm import XdmDocument
from pyxsd_catalog.adapters.pandoc import provider as pandoc_provider
from pyxsd_catalog.pandoc import PandocXmlValidator

NS = "catalog:pyxsd.official"
FORMULA = f"{NS}/formula/xhtml-docx@2"
IMPLEMENTATION = f"{NS}/implementation/xhtml-docx-pandoc@2"
AST_MEDIA = "application/vnd.pandoc.ast+xml"
DOCX_MEDIA = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
UPSTREAM = "resource/pandoc-xml-rnc@3.8"
VALIDATION = "resource/pandoc-xml-validation-rnc@2"
UPSTREAM_URL = "https://raw.githubusercontent.com/jgm/pandoc/3.8/tools/pandoc-xml.rnc"
UPSTREAM_SHA256 = "294e5160e2f2eed05f5bbab53b872ccb8509137522df1fc43b6c4c333af697ae"
PROVIDER = f"{NS}/provider/pandoc@adapter-1"


class _Transport:
    def __init__(self, responses):
        self.responses = dict(responses)
        self.requests = []

    def fetch(self, url, *, limits):
        self.requests.append(url)
        return RemoteResponse(url, 200, {}, self.responses[url])


def _resolver(_host, _port):
    return ["93.184.216.34"]


def test_pandoc_ast_contract_is_rnc_backed_xml(catalog, tmp_path):
    ast = catalog.get(f"{NS}/format/pandoc-ast@2")
    assert ast.media_type == AST_MEDIA
    assert ast.representation == "xdm-document"
    assert ast.root_local_names == ("Pandoc",)
    assert ast.root_namespaces == ()
    json_ast = catalog.get(f"{NS}/format/pandoc-ast@1")
    assert json_ast.media_type == "application/vnd.pandoc.ast+json"
    assert json_ast.representation == "xdm-map"
    docx = catalog.get(f"{NS}/format/docx@1")
    assert (docx.media_type, docx.representation, docx.extensions) == (
        DOCX_MEDIA,
        "binary",
        ("docx",),
    )

    archive = local_component_archive()
    with ZipFile(BytesIO(archive)) as zip_file:
        assert zip_file.namelist() == ["COPYING", "NOTICE", "pandoc-xml-validation.rnc"]
        assert sha256(zip_file.read(PANDOC_GRAMMAR_ENTRY)).hexdigest() == PANDOC_GRAMMAR_SHA256
        assert b"GNU GENERAL PUBLIC LICENSE" in zip_file.read("COPYING")
        notice = zip_file.read("NOTICE")
        assert b"Massimiliano Farinella" in notice
        assert b"Modifications" in notice
        assert PANDOC_GRAMMAR_SHA256.encode() in notice

    upstream = catalog.get(f"{NS}/{UPSTREAM}")
    assert upstream.url == UPSTREAM_URL
    assert upstream.path is None
    assert upstream.archive_entry is None
    assert upstream.entry_sha256 is None
    assert upstream.media_type == "application/relax-ng-compact-syntax"
    assert upstream.license == "GPL-2.0-or-later"
    assert (upstream.sha256, upstream.byte_size) == (UPSTREAM_SHA256, 8586)

    validation = catalog.get(f"{NS}/{VALIDATION}")
    assert validation.url == PANDOC_COMPONENT_URL
    assert validation.path is None
    assert validation.media_type == "application/zip"
    assert UPSTREAM_URL in validation.description
    assert validation.license == "GPL-2.0-or-later"
    assert (
        validation.sha256,
        validation.byte_size,
        validation.archive_entry,
        validation.entry_sha256,
    ) == (
        PANDOC_COMPONENT_SHA256,
        PANDOC_COMPONENT_SIZE,
        PANDOC_GRAMMAR_ENTRY,
        PANDOC_GRAMMAR_SHA256,
    )
    with pytest.raises(KeyError):
        catalog.get(f"{NS}/resource/pandoc-xml-validation-rnc@1")

    store = VerifiedResourceStore(ResourceCache(tmp_path / "cache"))
    seed_pandoc_component(catalog, store)
    data = cached_pandoc_grammar(catalog, store)
    assert (sha256(data).hexdigest(), len(data)) == (PANDOC_GRAMMAR_SHA256, PANDOC_GRAMMAR_SIZE)
    assert b"License     : GNU GPL, version 2 or above" in data
    schema = compile_relaxng(BytesIO(data), syntax="compact")
    assert not schema.report
    assert schema.parse(BytesIO(b'<Pandoc api-version="1,23"><meta/><blocks/></Pandoc>')).is_valid
    assert not schema.parse(
        BytesIO(b'<Pandoc xmlns="urn:wrong" api-version="1,23"><meta/><blocks/></Pandoc>')
    ).is_valid
    assert not schema.parse(BytesIO(b"<Pandoc><meta/><blocks/></Pandoc>")).is_valid
    assert schema.parse(
        BytesIO(
            b'<Pandoc api-version="1,23"><meta/><blocks><Div level="note">'
            b'<Header level="2"><Link href="https://example.test">Link</Link></Header>'
            b"</Div></blocks></Pandoc>"
        )
    ).is_valid
    assert not schema.parse(
        BytesIO(
            b'<Pandoc api-version="1,23"><meta/><blocks><Header level="bad">Heading</Header>'
            b"</blocks></Pandoc>"
        )
    ).is_valid

    for name, reader, writer in (
        ("xhtml-to-pandoc-ast", "html", "xml"),
        ("pandoc-ast-to-docx", "xml", "docx"),
    ):
        transform = catalog.get(f"{NS}/transform/{name}@2")
        assert transform.settings == {"from": reader, "to": writer, "schema": VALIDATION}
        with pytest.raises(KeyError):
            catalog.get(f"{NS}/transform/{name}@1")
    requirement = catalog.get(f"{NS}/requirement/pandoc-xml@1")
    assert requirement.requires == {"executable": "pandoc", "version": ">=3.8"}
    assert "package" not in requirement.setup
    assert "executable" in requirement.setup["summary"]
    assert (
        "xml" in requirement.setup["summary"]
        and "reader and writer" in requirement.setup["summary"]
    )
    assert dict(requirement.setup["channels"]) == {
        "brew": "brew install pandoc",
        "apt": "apt-get install pandoc",
        "manual": "https://pandoc.org/installing.html",
    }
    implementation = catalog.get(IMPLEMENTATION)
    assert str(implementation.formula.to_id()) == FORMULA
    assert [str(ref.to_id()) for ref in implementation.steps] == [
        f"{NS}/transform/xhtml-to-pandoc-ast@2",
        f"{NS}/transform/pandoc-ast-to-docx@2",
    ]
    (mode,) = implementation.modes
    assert mode.transport == "cli"
    assert [str(ref.to_id()) for ref in mode.requirements] == [f"{NS}/requirement/pandoc-xml@1"]

    lock = CatalogLock.create(catalog, FORMULA, implementation=IMPLEMENTATION)
    assert lock.verify(catalog) == ()
    locked = json.loads(lock.to_json())
    assert locked["resource_refs"] == {"schema": f"{NS}/{VALIDATION}"}
    resource = locked["resources"][f"{NS}/{VALIDATION}"]
    assert resource["url"] == PANDOC_COMPONENT_URL
    assert resource["archive_entry"] == PANDOC_GRAMMAR_ENTRY
    assert resource["sha256"] == PANDOC_COMPONENT_SHA256
    assert resource["member_sha256"] == PANDOC_GRAMMAR_SHA256


def test_pandoc_component_ahead_of_time_acquisition_and_offline_validation(tmp_path):
    catalog = Catalog.discover()
    record = catalog.get(f"{NS}/{VALIDATION}")
    archive = local_component_archive()
    store = VerifiedResourceStore(ResourceCache(tmp_path / "ahead"))
    transport = _Transport({PANDOC_COMPONENT_URL: archive})
    policy = CatalogResourcePolicy(
        catalog,
        RemoteResourcePolicy(transport=transport, resolver=_resolver),
        store=store,
        fetch_mode=FetchMode.OFFLINE,
    )
    (fetched,) = catalog.fetch([str(record.id)], store, policy)
    assert transport.requests == [PANDOC_COMPONENT_URL]
    assert fetched.source == PANDOC_COMPONENT_URL
    assert fetched.archive_entry == PANDOC_GRAMMAR_ENTRY
    assert fetched.digest == PANDOC_GRAMMAR_SHA256
    assert fetched.source_digest == PANDOC_COMPONENT_SHA256
    grammar = fetched.read_bytes()
    assert (sha256(grammar).hexdigest(), len(grammar)) == (
        PANDOC_GRAMMAR_SHA256,
        PANDOC_GRAMMAR_SIZE,
    )

    offline_transport = _Transport({})
    offline_policy = CatalogResourcePolicy(
        catalog,
        RemoteResourcePolicy(transport=offline_transport, resolver=_resolver),
        store=store,
        fetch_mode=FetchMode.OFFLINE,
    )
    offline = resolve_formula(catalog, FORMULA)
    assert offline.formula.id == catalog.get(FORMULA).id
    assert catalog.fetch([str(record.id)], store, offline_policy)[0].digest == PANDOC_GRAMMAR_SHA256
    validator = PandocXmlValidator.from_bytes(cached_pandoc_grammar(catalog, store))
    tree = XdmDocument.parse(b'<Pandoc api-version="1,23"><meta/><blocks/></Pandoc>')
    assert validator.validate(tree, "1.23") == ("1,23", "1.23")
    assert offline_transport.requests == []


def test_pandoc_component_fresh_discovery_and_on_demand_acquisition(
    catalog, tmp_path, fake_pandoc, monkeypatch
):
    configured = os.environ.get(PANDOC_COMPONENT_ENV)
    archive = local_component_archive()
    if configured is not None:
        monkeypatch.setenv(PANDOC_COMPONENT_ENV, str(tmp_path / "missing-component.zip"))
    fake_pandoc.respond(
        **{
            "--version": {"stdout": b"pandoc 3.14\n".hex()},
            "--list-input-formats": {"stdout": b"html\njson\nxml\n".hex()},
            "--list-output-formats": {"stdout": b"docx\njson\nxml\n".hex()},
            "conversion": {"stdout": b'<Pandoc api-version="1,23"><meta/><blocks/></Pandoc>'.hex()},
        }
    )
    source_format = FormatRef(
        "application/xhtml+xml", catalog_id=f"{NS}/format/xhtml@1", representation="xdm-document"
    )
    target = FormatRef(DOCX_MEDIA, catalog_id=f"{NS}/format/docx@1", representation="binary")
    tree = XdmDocument.parse(
        b'<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Example</title></head>'
        b'<body><h1 id="heading">Heading</h1><p>From XHTML to <em>Word</em>.</p></body></html>',
        source_name="example.xhtml",
    )
    document = PipelineDocument(
        (tree,), source_format, provenance=DocumentProvenance(SourceRef("example.xhtml"))
    )

    def pipeline_for(store, transport, mode):
        providers = ProviderRegistry(
            catalog=catalog,
            entry_points=lambda: (),
            paths={PROVIDER: {"pandoc": str(fake_pandoc.executable)}},
        )
        providers.register(catalog.get(PROVIDER), pandoc_provider)
        policy = CatalogResourcePolicy(
            catalog,
            RemoteResourcePolicy(transport=transport, resolver=_resolver),
            store=store,
            fetch_mode=mode,
        )
        return Pipeline(catalog=catalog, providers=providers, resource_policy=policy)

    # Discovery and inspection need no payload and make no request.
    fresh_store = VerifiedResourceStore(ResourceCache(tmp_path / "fresh"))
    fresh_transport = _Transport({})
    fresh = pipeline_for(fresh_store, fresh_transport, FetchMode.ON_DEMAND)
    fresh_catalog = Catalog.discover()
    assert fresh_catalog.get(PANDOC_COMPONENT_ID).url == PANDOC_COMPONENT_URL
    resolve_formula(fresh_catalog, FORMULA)
    listing = fresh.routes(
        document,
        target,
        source=source_format,
        formula=FORMULA,
        implementation=IMPLEMENTATION,
    )
    assert listing.available == ()
    assert fresh_transport.requests == []
    assert not fresh_store.contains(fresh_catalog.get(PANDOC_COMPONENT_ID))
    if configured is not None:
        monkeypatch.setenv(PANDOC_COMPONENT_ENV, configured)

    # Explicit ON_DEMAND execution fetches the selected archive once, then
    # validation and execution reuse the verified store offline.
    demand_store = VerifiedResourceStore(ResourceCache(tmp_path / "demand"))
    demand_transport = _Transport({PANDOC_COMPONENT_URL: archive})
    demand = pipeline_for(demand_store, demand_transport, FetchMode.ON_DEMAND)
    demand_listing = demand.routes(
        document,
        target,
        source=source_format,
        formula=FORMULA,
        implementation=IMPLEMENTATION,
    )
    assert demand_listing.available == ()
    (blocked,) = demand_listing.blocked
    assert demand_transport.requests == []
    result = demand.run_route(blocked, document).final_document
    assert demand_transport.requests == [PANDOC_COMPONENT_URL]
    assert result.format == target
    assert result.provenance.details["schema"] == f"{NS}/{VALIDATION}"
    assert result.provenance.details["schema-sha256"] == PANDOC_GRAMMAR_SHA256
    assert result.provenance.details["pandoc-api-version"] == "1,23"
    reference_store = VerifiedResourceStore(ResourceCache(tmp_path / "reference"))
    seed_pandoc_component(catalog, reference_store)
    assert cached_pandoc_grammar(catalog, demand_store) == cached_pandoc_grammar(
        catalog, reference_store
    )

    offline_transport = _Transport({})
    offline = pipeline_for(demand_store, offline_transport, FetchMode.OFFLINE)
    offline_listing = offline.routes(
        document,
        target,
        source=source_format,
        formula=FORMULA,
        implementation=IMPLEMENTATION,
    )
    assert offline_listing.available, offline_listing.blocked
    (offline_route,) = offline_listing.available
    offline_result = offline.run_route(offline_route, document).final_document
    assert offline_transport.requests == []
    assert offline_result.format == target
    assert offline_result.provenance.details["schema-sha256"] == PANDOC_GRAMMAR_SHA256


def test_real_xhtml_docx_formula(catalog, tmp_path):
    registry = ProviderRegistry(catalog=catalog)
    probe = registry.probe(PROVIDER)
    if not probe.available or any(
        "xml" not in probe.details[key].split() for key in ("input_formats", "output_formats")
    ):
        pytest.skip("requires Pandoc with the XML reader and writer")
    store = VerifiedResourceStore(ResourceCache(tmp_path))
    seed_pandoc_component(catalog, store)
    policy = CatalogResourcePolicy(
        catalog, RemoteResourcePolicy(), store=store, fetch_mode=FetchMode.OFFLINE
    )
    pipeline = Pipeline(catalog=catalog, providers=registry, resource_policy=policy)
    source_format = FormatRef(
        "application/xhtml+xml", catalog_id=f"{NS}/format/xhtml@1", representation="xdm-document"
    )
    target = FormatRef(DOCX_MEDIA, catalog_id=f"{NS}/format/docx@1", representation="binary")
    tree = XdmDocument.parse(
        b'<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Example</title></head>'
        b'<body><h1 id="heading">Heading</h1><p>From XHTML to <em>Word</em>.</p></body></html>',
        source_name="example.xhtml",
    )
    document = PipelineDocument(
        (tree,), source_format, provenance=DocumentProvenance(SourceRef("example.xhtml"))
    )
    routes = pipeline.routes(
        document, target, source=source_format, formula=FORMULA, implementation=IMPLEMENTATION
    )
    assert routes.available, routes.blocked
    (candidate,) = routes.available
    result = pipeline.run_route(candidate, document).final_document
    assert result.format == target
    assert result.provenance.parents[0].parents == (document.provenance,)
    assert result.provenance.details["pandoc-version"] == probe.observed_version
    assert result.provenance.details["schema"] == f"{NS}/{VALIDATION}"
    assert result.provenance.details["schema-sha256"] == PANDOC_GRAMMAR_SHA256
    with ZipFile(BytesIO(result.xdm[0].value.to_bytes())) as archive:
        body = XdmDocument.parse(archive.read("word/document.xml"))
        assert "Heading From XHTML to Word." in " ".join(body.string_value.split())
