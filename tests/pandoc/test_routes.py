"""Discovered Pandoc conversion routes and display-only setup guidance.

The installed Pandoc family is a neutral graph: readers converge on the
validated XML AST node, writers diverge from it, and explicit XML/JSON AST
conversion edges keep the two AST representations distinct. A synthetic Foo
family proves that one ``Foo -> Pandoc AST`` edge fans out to every compatible
writer and composes with an independent direct Foo-to-DocBook edge. Missing
tools produce display-only setup notes and block only dependent routes.
"""

from __future__ import annotations

import os
import subprocess

import pytest

from pandoc_fixtures import AST_BYTES, seed_pandoc_component
from pandoc_fixtures import fake_pandoc as fake_pandoc
from pyxsd.catalog import (
    Catalog,
    CatalogResourcePolicy,
    FetchMode,
    FileCatalogSource,
    FormulaPreflight,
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
from pyxsd.providers import ProviderProbe, ProviderRegistry
from pyxsd.remote import RemoteResourcePolicy
from pyxsd.xdm import as_xdm

NS = "catalog:pyxsd-catalog"
XML_AST_ID = f"{NS}/format/pandoc-ast@1"
JSON_AST_ID = f"{NS}/format/pandoc-json@1"
DOCX_ID = f"{NS}/format/docx@1"
DOCBOOK_ID = f"{NS}/format/docbook@1"
XHTML_ID = f"{NS}/format/xhtml@1"
PDF_ID = f"{NS}/format/pdf@1"
LATEX_ID = f"{NS}/format/latex@1"
FOO_ID = "catalog:foo-catalog/format/foo@1"
FOO_PROVIDER_ID = "catalog:foo-catalog/provider/foo@1"
PANDOC_PROVIDER_ID = f"{NS}/provider/pandoc@1"
FORMULA = f"{NS}/formula/xhtml-docx@1"
SCHEMA_RESOURCE = f"{NS}/resource/pandoc-xml-validation-rnc@2"

XML_AST_FORMAT = FormatRef(
    "application/vnd.pandoc.ast+xml",
    catalog_id=XML_AST_ID,
    representation="xdm-document",
)
JSON_AST_FORMAT = FormatRef(
    "application/vnd.pandoc.ast+json",
    catalog_id=JSON_AST_ID,
    representation="xdm-map",
)
XHTML_FORMAT = FormatRef(
    "application/xhtml+xml", catalog_id=XHTML_ID, representation="xdm-document"
)
DOCX_FORMAT = FormatRef(
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    catalog_id=DOCX_ID,
    representation="binary",
)
DOCBOOK_FORMAT = FormatRef(
    "application/docbook+xml", catalog_id=DOCBOOK_ID, representation="xdm-document"
)
PDF_FORMAT = FormatRef("application/pdf", catalog_id=PDF_ID, representation="binary")
LATEX_FORMAT = FormatRef("application/x-latex", catalog_id=LATEX_ID, representation="xdm-sequence")
FOO_FORMAT = FormatRef("text/markdown", catalog_id=FOO_ID, representation="xdm-sequence")

FOO_MANIFEST = f"""\
catalog_version = 1
manifest_id = "foo/conversion"
namespace = "foo-catalog"
manifest_revision = "1"

[formats.foo]
revision = "1"
representation = "xdm-sequence"
media_type = "text/markdown"

[providers.foo]
revision = "1"
kind = "python"
distribution = "foo-catalog"
entry_point = "foo"
capabilities = ["transform.foo"]

[transforms.foo-pandoc-ast]
revision = "1"
description = "Read Foo text into the validated Pandoc XML AST."
input = "format/foo@1"
output = "{XML_AST_ID}"
provider = "{PANDOC_PROVIDER_ID}"
capability = "transform.pandoc"
resources = {{ schema = "{SCHEMA_RESOURCE}" }}
settings = {{ from = "markdown", to = "xml", schema = "{SCHEMA_RESOURCE}" }}
modes = [{{ transport = "cli", requirements = ["{NS}/requirement/pandoc-xml@1"] }}]

[transforms.foo-docbook]
revision = "1"
description = "Direct Foo-to-DocBook edge independent of the Pandoc writer."
input = "format/foo@1"
output = "{DOCBOOK_ID}"
provider = "provider/foo@1"
capability = "transform.foo"
"""


class FooProvider:
    """An in-process synthetic provider used only for route selection."""

    def probe(self, context):
        return ProviderProbe(
            context.provider_id, True, frozenset({"transform.foo"}), None, None, {}, None
        )

    def supports_transport(self, transport, policy, context=None):
        return transport == "in-process"

    def transform(self, record, *, resources, context):
        pytest.fail("route discovery must never execute a transform")


class _Commands:
    """Collect every executable invocation while delegating to the real launcher."""

    def __init__(self):
        self.argv: list[list[str]] = []
        self._run = subprocess.run
        self._popen = subprocess.Popen

    def run(self, args, *pargs, **kwargs):
        self.argv.append([str(item) for item in args])
        return self._run(args, *pargs, **kwargs)

    def popen(self, args, *pargs, **kwargs):
        self.argv.append([str(item) for item in args])
        return self._popen(args, *pargs, **kwargs)


@pytest.fixture
def fake_pandoc_tools(tmp_path, fake_pandoc, monkeypatch):
    """Install deterministic Pandoc and PDF-engine executables on PATH."""
    tectonic = tmp_path / "tectonic"
    tectonic.write_text("#!/bin/sh\nprintf 'tectonic 0.15.0\\n'\n", encoding="utf-8")
    tectonic.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    fake_pandoc.respond(
        **{
            "--version": {"stdout": b"pandoc 3.14\n".hex()},
            "--list-input-formats": {"stdout": b"markdown\nhtml\ndocx\ndocbook\njson\nxml\n".hex()},
            "--list-output-formats": {
                "stdout": b"docx\ndocbook\nhtml\njson\nlatex\npdf\nxml\n".hex()
            },
        }
    )
    return fake_pandoc


@pytest.fixture
def foo_catalog(tmp_path):
    manifest = tmp_path / "foo.toml"
    manifest.write_text(FOO_MANIFEST, encoding="utf-8")
    catalog = Catalog.discover(sources=[FileCatalogSource(manifest)])
    registry = ProviderRegistry(catalog=catalog)
    registry.register(catalog.get(FOO_PROVIDER_ID), FooProvider)
    return catalog, registry


@pytest.fixture
def seeded_store(tmp_path):
    catalog = Catalog.discover()
    store = VerifiedResourceStore(ResourceCache(tmp_path / "cache"))
    seed_pandoc_component(catalog, store)
    return catalog, store


def _pipeline(catalog, registry, store):
    policy = CatalogResourcePolicy(
        catalog,
        RemoteResourcePolicy(),
        store=store,
        fetch_mode=FetchMode.OFFLINE,
    )
    return Pipeline(catalog=catalog, providers=registry, resource_policy=policy)


def _xhtml_document():
    from pyxsd.xdm import XdmDocument

    return PipelineDocument(
        (
            XdmDocument.parse(
                b'<html xmlns="http://www.w3.org/1999/xhtml"><body><p>Hello</p></body></html>'
            ),
        ),
        XHTML_FORMAT,
        provenance=DocumentProvenance(SourceRef("example.xhtml")),
    )


def _foo_document():
    return PipelineDocument(
        as_xdm("# Example"),
        FOO_FORMAT,
        provenance=DocumentProvenance(SourceRef("example.md")),
    )


def _chain(route):
    return tuple(step.transform_id.name for step in route.steps)


def test_foo_reader_fans_out_to_every_compatible_pandoc_writer(
    foo_catalog, fake_pandoc_tools, seeded_store
):
    _, store = seeded_store
    catalog, registry = foo_catalog
    pipeline = _pipeline(catalog, registry, store)
    document = _foo_document()
    targets = (
        (DOCX_FORMAT, ("foo-pandoc-ast", "pandoc-ast-docx")),
        (DOCBOOK_FORMAT, ("foo-pandoc-ast", "pandoc-ast-docbook")),
        (XHTML_FORMAT, ("foo-pandoc-ast", "pandoc-ast-xhtml")),
        (LATEX_FORMAT, ("foo-pandoc-ast", "pandoc-ast-latex")),
        (PDF_FORMAT, ("foo-pandoc-ast", "pandoc-ast-pdf")),
        (JSON_AST_FORMAT, ("foo-pandoc-ast", "pandoc-ast-pandoc-json")),
    )
    for target, expected in targets:
        routes = pipeline.routes(document, target, source=FOO_FORMAT)
        chains = {_chain(route) for route in routes.available}
        assert expected in chains, (target, chains, [r.remediation for r in routes.blocked])
        (candidate,) = [route for route in routes.available if _chain(route) == expected]
        assert candidate.steps[-1].output_format.catalog_id == target.catalog_id
        assert candidate.step_transports == ("cli", "cli")


def test_direct_and_indirect_docbook_routes_are_both_returned(
    foo_catalog, fake_pandoc_tools, seeded_store
):
    _, store = seeded_store
    catalog, registry = foo_catalog
    pipeline = _pipeline(catalog, registry, store)
    routes = pipeline.routes(_foo_document(), DOCBOOK_FORMAT, source=FOO_FORMAT)
    chains = {_chain(route) for route in routes.available}
    assert ("foo-docbook",) in chains
    assert ("foo-pandoc-ast", "pandoc-ast-docbook") in chains
    assert len(routes.available) == 2
    direct = next(route for route in routes.available if _chain(route) == ("foo-docbook",))
    indirect = next(
        route
        for route in routes.available
        if _chain(route) == ("foo-pandoc-ast", "pandoc-ast-docbook")
    )
    assert direct.step_transports == ("in-process",)
    assert indirect.step_transports == ("cli", "cli")
    assert [
        (str(step.transform_id), str(step.output_format.catalog_id)) for step in indirect.steps
    ] == [
        ("catalog:foo-catalog/transform/foo-pandoc-ast@1", XML_AST_ID),
        (f"{NS}/transform/pandoc-ast-docbook@1", DOCBOOK_ID),
    ]


def test_json_and_xml_ast_formats_remain_distinct_with_explicit_conversion_edges(
    fake_pandoc_tools, seeded_store, tmp_path
):
    catalog, store = seeded_store
    registry = ProviderRegistry(catalog=catalog)
    pipeline = _pipeline(catalog, registry, store)
    xml_ast = _pipeline_document(
        '<Pandoc api-version="1,23"><meta/><blocks><Para>Hello</Para></blocks></Pandoc>',
        XML_AST_FORMAT,
        xml=True,
    )
    json_ast = _pipeline_document(AST_BYTES, JSON_AST_FORMAT, json_ast=True)

    assert XML_AST_FORMAT.catalog_id != JSON_AST_FORMAT.catalog_id
    assert XML_AST_FORMAT.media_type != JSON_AST_FORMAT.media_type
    assert catalog.get(XML_AST_ID).suggested_schemas[0].name == "pandoc-xml"
    assert catalog.get(JSON_AST_ID).suggested_schemas == ()

    to_json = pipeline.routes(xml_ast, JSON_AST_FORMAT, source=XML_AST_FORMAT)
    assert [_chain(route) for route in to_json.available] == [("pandoc-ast-pandoc-json",)]
    to_xml = pipeline.routes(json_ast, XML_AST_FORMAT, source=JSON_AST_FORMAT)
    to_xml_chains = {_chain(route) for route in to_xml.available}
    assert ("pandoc-json-pandoc-ast",) in to_xml_chains
    # The parallel indirect path through XHTML remains visible alongside the direct edge.
    assert ("pandoc-json-xhtml", "xhtml-pandoc-ast") in to_xml_chains
    json_routes = pipeline.routes(_xhtml_document(), JSON_AST_FORMAT, source=XHTML_FORMAT)
    assert ("xhtml-pandoc-ast", "pandoc-ast-pandoc-json") in {
        _chain(route) for route in json_routes.available
    }

    # The explicit edges execute through the bounded CLI and validate the XML AST.
    formats = {
        "--list-input-formats": {"stdout": b"markdown\nhtml\ndocx\ndocbook\njson\nxml\n".hex()},
        "--list-output-formats": {"stdout": b"docx\ndocbook\nhtml\njson\nlatex\npdf\nxml\n".hex()},
    }
    fake_pandoc_tools.respond(conversion={"stdout": AST_BYTES.hex()}, **formats)
    converted_json = pipeline.run_route(to_json.available[0], xml_ast).final_document
    assert converted_json.format == FormatRef(
        JSON_AST_FORMAT.media_type,
        catalog_id=JSON_AST_FORMAT.catalog_id,
        representation=JSON_AST_FORMAT.representation,
        version="1.23",
    )
    fake_pandoc_tools.respond(
        conversion={
            "stdout": b'<Pandoc api-version="1,23"><meta/><blocks><Para>Hello</Para></blocks></Pandoc>'.hex()
        },
        **formats,
    )
    direct_xml_route = next(
        route for route in to_xml.available if _chain(route) == ("pandoc-json-pandoc-ast",)
    )
    converted_xml = pipeline.run_route(direct_xml_route, json_ast).final_document
    assert converted_xml.format.catalog_id == XML_AST_FORMAT.catalog_id
    assert converted_xml.tree.root_element.name == "Pandoc"


def _pipeline_document(payload, format_ref, *, xml=False, json_ast=False):
    if xml:
        from pyxsd.xdm import XdmDocument

        return PipelineDocument(
            (XdmDocument.parse(payload.encode()),),
            format_ref,
            provenance=DocumentProvenance(SourceRef("source.xml")),
        )
    from pyxsd.schemaless import from_json

    data = from_json(payload if isinstance(payload, bytes) else payload.encode()).to_xdm()
    return PipelineDocument(
        data, format_ref, provenance=DocumentProvenance(SourceRef("source.json"))
    )


def test_missing_pandoc_setup_notes_are_display_only_and_block_only_dependent_routes(
    fake_pandoc_tools, seeded_store, tmp_path, monkeypatch
):
    catalog, store = seeded_store
    commands = _Commands()
    monkeypatch.setattr(subprocess, "run", commands.run)
    monkeypatch.setattr(subprocess, "Popen", commands.popen)
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))

    registry = ProviderRegistry(catalog=catalog)
    preflight = FormulaPreflight(catalog, store, providers=registry)
    report = preflight.check(FORMULA)
    commands_text = [
        instruction.command for route in report.routes for instruction in route.instructions
    ] + [
        instruction.command
        for candidate in report.candidates
        for instruction in candidate.instructions
    ]
    assert any("Install Pandoc 3.8" in command for command in commands_text), commands_text
    assert any("brew install pandoc" in command for command in commands_text), commands_text
    assert all(route.state == "blocked" for route in report.routes)

    pipeline = _pipeline(catalog, registry, store)
    routes = pipeline.routes(_xhtml_document(), DOCX_FORMAT, source=XHTML_FORMAT, formula=FORMULA)
    assert routes.available == ()
    (blocked,) = routes.blocked
    remediation = [item.summary for item in blocked.remediation]
    assert any("pandoc" in text.lower() for text in remediation), remediation
    assert any("brew install pandoc" in text for text in remediation), remediation
    # Display-only guidance: planning and preflight spawn no installer or process at all.
    assert commands.argv == []


def test_missing_pdf_engine_blocks_only_pdf_writer(
    fake_pandoc_tools, seeded_store, tmp_path, monkeypatch
):
    catalog, store = seeded_store
    # Pandoc is present, but the declared PDF engine is not on PATH.
    empty_engine_bin = tmp_path / "engine-bin"
    empty_engine_bin.mkdir()
    pandoc_link = empty_engine_bin / "pandoc"
    os.symlink(fake_pandoc_tools.executable, pandoc_link)
    monkeypatch.setenv("PATH", str(empty_engine_bin))

    registry = ProviderRegistry(catalog=catalog)
    pipeline = _pipeline(catalog, registry, store)
    document = _xhtml_document()
    pdf_routes = pipeline.routes(document, PDF_FORMAT, source=XHTML_FORMAT)
    assert pdf_routes.available == ()
    assert any(
        "pandoc-pdf-engine" in item.summary and "tectonic" in item.summary
        for route in pdf_routes.blocked
        for item in route.remediation
    ), [item.summary for route in pdf_routes.blocked for item in route.remediation]
    docx_routes = pipeline.routes(document, DOCX_FORMAT, source=XHTML_FORMAT)
    assert [_chain(route) for route in docx_routes.available] == [
        ("xhtml-pandoc-ast", "pandoc-ast-docx")
    ]
    # The PDF route is available again once an engine executable is present.
    fake_engine_bin = tmp_path / "with-engine"
    fake_engine_bin.mkdir()
    os.symlink(fake_pandoc_tools.executable, fake_engine_bin / "pandoc")
    engine = fake_engine_bin / "tectonic"
    engine.write_text("#!/bin/sh\nprintf 'tectonic 0.15.0\\n'\n", encoding="utf-8")
    engine.chmod(0o755)
    monkeypatch.setenv("PATH", str(fake_engine_bin))
    restored = pipeline.routes(document, PDF_FORMAT, source=XHTML_FORMAT)
    assert ("xhtml-pandoc-ast", "pandoc-ast-pdf") in {_chain(route) for route in restored.available}


def test_no_authored_conversion_chains_or_implementation_records(foo_catalog):
    catalog, _ = foo_catalog
    for record in catalog.records.values():
        assert record.id.kind.value != "implementation"
        assert "implementation" not in str(record.id)
    formula = catalog.get(FORMULA)
    assert formula.resources == {}
    assert formula.requirements == ()
    assert formula.guarantees == ()
    from pyxsd.catalog import CatalogIdentityError

    for name in ("xhtml-to-pandoc-ast", "pandoc-ast-to-docx"):
        with pytest.raises(KeyError):
            catalog.get(f"{NS}/transform/{name}@2")
    with pytest.raises(CatalogIdentityError):
        catalog.get(f"{NS}/implementation/xhtml-docx-pandoc@2")


def test_provider_entry_point_is_family_local():
    import importlib
    import importlib.metadata

    import pyxsd_catalog.pandoc.adapters as adapters

    points = {
        point.name: point
        for point in importlib.metadata.entry_points(group="pyxsd.providers")
        if point.dist is not None and point.dist.name == "pyxsd-catalog"
    }
    assert points["pandoc"].value == "pyxsd_catalog.pandoc.adapters:provider"
    assert points["pandoc"].load() is adapters.provider
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("pyxsd_catalog.adapters.pandoc")
