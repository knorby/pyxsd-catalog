"""Discovered Pandoc conversion routes and display-only setup guidance.

The installed Pandoc family is a neutral graph: readers converge on the
validated XML AST node, writers diverge from it, and explicit XML/JSON AST
conversion edges keep the two AST representations distinct. Every XML AST edge
pins its validation grammar directly as the transform's ``schema`` resource;
no schema setting and no unused official requirement record exists. A
synthetic Foo family proves that one ``Foo -> Pandoc AST`` edge fans out to
every compatible writer and composes with an independent direct Foo-to-DocBook
edge. Missing tools produce display-only setup notes and block only dependent
routes.
"""

from __future__ import annotations

import shutil
import socket
import subprocess
import tomllib
from importlib.util import find_spec
from pathlib import Path

import pytest

from host_channels import PANDOC_CHANNELS, host_command
from pandoc.fixtures import AST_BYTES, seed_pandoc_grammar
from pandoc.fixtures import fake_pandoc as fake_pandoc
from pyxsd import HttpClientTransport
from pyxsd.catalog import (
    Catalog,
    CatalogLock,
    CatalogLockError,
    CatalogResourcePolicy,
    FetchMode,
    FileCatalogSource,
    FormulaPreflight,
    PackageCatalogSource,
    ResourceCache,
    TransformRecord,
    VerifiedResourceStore,
    core_catalog_source,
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
from source_inventory import manifest_revisions

ROOT = Path(__file__).resolve().parents[2]
PANDOC_MANIFESTS = ROOT / "src" / "pyxsd_catalog" / "pandoc" / "manifests"
PANDOC_PROVIDER = PANDOC_MANIFESTS / "providers" / "pandoc.toml"
NS = "catalog:pyxsd-catalog"
XML_AST_ID = f"{NS}/format/pandoc-xml-ast@1"
JSON_AST_ID = f"{NS}/format/pandoc-json-ast@1"
DOCX_ID = f"{NS}/format/docx@1"
DOCBOOK_ID = f"{NS}/format/docbook@1"
XHTML_ID = f"{NS}/format/xhtml@1"
PDF_ID = f"{NS}/format/pdf@1"
LATEX_ID = f"{NS}/format/latex@1"
FOO_ID = "catalog:foo-catalog/format/foo@1"
FOO_PROVIDER_ID = "catalog:foo-catalog/provider/foo@1"
PANDOC_PROVIDER_ID = f"{NS}/provider/pandoc@1"
FORMULA = f"{NS}/formula/xhtml-docx@1"
SCHEMA_RESOURCE = f"{NS}/resource/pandoc-xml-rnc@3.8"
SCHEMA_REF = "resource/pandoc-xml-rnc@3.8"
XHTML_PDF_TRANSFORM = f"{NS}/transform/xhtml-pdf@1"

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

[transforms.foo-pandoc-xml-ast]
revision = "1"
description = "Read Foo text into the validated Pandoc XML AST."
input = "format/foo@1"
output = "{XML_AST_ID}"
provider = "{PANDOC_PROVIDER_ID}"
capability = "transform.pandoc"
resources = {{ schema = "{SCHEMA_RESOURCE}" }}
settings = {{ from = "markdown", to = "xml" }}
modes = [{{ transport = "cli", requirements = ["{NS}/requirement/pandoc-xml@1"] }}]

[transforms.foo-docbook]
revision = "1"
description = "Direct Foo-to-DocBook edge independent of the Pandoc writer."
input = "format/foo@1"
output = "{DOCBOOK_ID}"
provider = "provider/foo@1"
capability = "transform.foo"
"""

SYNTHETIC_PDF_FORMULA = "catalog:pandoc-test/formula/synthetic-pandoc-xml-ast-pdf@1"
SYNTHETIC_PDF_TRANSFORM = "catalog:pandoc-test/transform/synthetic-pandoc-xml-ast-pdf@1"
SYNTHETIC_PDF_REQUIREMENT = "catalog:pandoc-test/requirement/synthetic-pdf-engine@1"
# The synthetic edge declares its own local PDF-engine requirement: the
# installed catalog ships no PDF writer edge and therefore no such record.
SYNTHETIC_PDF_MANIFEST = f"""\
catalog_version = 1
manifest_id = "pandoc-test/pdf-dependency"
namespace = "pandoc-test"
manifest_revision = "1"

[requirements.synthetic-pdf-engine]
revision = "1"
description = "PDF engine executable invoked by the synthetic test edge."
layer = "non-python"
kind = "executable"
requires = {{ executable = "tectonic" }}
setup = {{ summary = "Install a PDF engine as a system executable; synthetic Pandoc PDF routes are blocked without a PDF engine.", package = "tectonic", channels = {{ brew = "brew install tectonic", manual = "https://pandoc.org/MANUAL.html#option--pdf-engine" }} }}

[transforms.synthetic-pandoc-xml-ast-pdf]
revision = "1"
description = "Synthetic dependent edge used only to inspect display-only PDF-engine setup."
input = "{XML_AST_ID}"
output = "{PDF_ID}"
provider = "{PANDOC_PROVIDER_ID}"
capability = "transform.pandoc"
resources = {{ schema = "{SCHEMA_RESOURCE}" }}
settings = {{ from = "xml", to = "pdf" }}
modes = [{{ transport = "cli", requirements = ["{NS}/requirement/pandoc-xml@1", "{SYNTHETIC_PDF_REQUIREMENT}"] }}]

[formulas.synthetic-pandoc-xml-ast-pdf]
revision = "1"
input = "{XML_AST_ID}"
output = "{PDF_ID}"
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
    """Install the deterministic Pandoc executable on PATH."""
    monkeypatch.setenv("PATH", str(tmp_path))
    fake_pandoc.respond(
        **{
            "--version": {"stdout": b"pandoc 3.14\n".hex()},
            "--list-input-formats": {"stdout": b"markdown\nhtml\ndocx\ndocbook\njson\nxml\n".hex()},
            "--list-output-formats": {"stdout": b"docx\ndocbook\nhtml\njson\nlatex\nxml\n".hex()},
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
    seed_pandoc_grammar(catalog, store)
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


def _string_values(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _string_values(item)
    elif isinstance(value, list):
        for item in value:
            yield from _string_values(item)


def test_pandoc_edges_have_separate_lock_inputs(tmp_path, monkeypatch):
    package = tmp_path / "catalog_copy"
    shutil.copytree(ROOT / "src" / "pyxsd_catalog", package)
    monkeypatch.syspath_prepend(str(tmp_path))
    source = PackageCatalogSource("catalog_copy", recursive=True)
    catalog = Catalog.discover(sources=[core_catalog_source(), source], installed=False)
    formula = f"{NS}/formula/pandoc-xml-ast@1"
    direct = (f"{NS}/transform/markdown-pandoc-xml-ast@1",)
    indirect = (
        f"{NS}/transform/markdown-pandoc-json-ast@1",
        f"{NS}/transform/pandoc-json-ast-pandoc-xml-ast@1",
    )
    direct_lock = CatalogLock.create(catalog, formula, transforms=direct)
    indirect_lock = CatalogLock.create(catalog, formula, transforms=indirect)
    manifest = package / "pandoc/manifests/transforms/markdown-pandoc-json-ast.toml"
    text = manifest.read_text(encoding="utf-8")
    manifest.write_text(
        text.replace('manifest_revision = "1"', 'manifest_revision = "2"').replace(
            "description = ", 'description = "Updated alternative." # ', 1
        ),
        encoding="utf-8",
    )
    updated = Catalog.discover(sources=[core_catalog_source(), source], installed=False)
    assert direct_lock.verify(updated) == ()
    with pytest.raises(CatalogLockError, match=r"manifest .* changed"):
        indirect_lock.verify(updated)


def test_installed_catalog_discovers_bare_formats_from_shared_manifest():
    catalog = Catalog.discover()
    expected = {
        "pdf": ("application/pdf", ("pdf",)),
        "png": ("image/png", ("png",)),
        "docx": (
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ("docx",),
        ),
        "docbook": ("application/docbook+xml", ("dbk", "docbook")),
        "latex": ("application/x-latex", ("tex", "latex")),
        "markdown": ("text/markdown", ("md", "markdown")),
    }
    for name, (media_type, extensions) in expected.items():
        record = catalog.get(f"{NS}/format/{name}@1")
        assert record.media_type == media_type
        assert record.extensions == extensions
        assert record.provenance is not None
        assert record.provenance.manifest_id == f"{name}/format"
        assert record.provenance.manifest_path == f"{name}/manifests/format.toml"
        assert (
            record.provenance.manifest_revision
            == manifest_revisions(ROOT / "src" / "pyxsd_catalog")[f"{name}/format"]
        )
        assert record.provenance.source_id == f"installed:pyxsd-catalog:pyxsd-catalog:{name}/format"
    assert catalog.get(XML_AST_ID).provenance.manifest_id == "pandoc/format"
    json_ast = catalog.get(JSON_AST_ID)
    assert json_ast.provenance.manifest_id == "pandoc/format"
    assert (
        json_ast.provenance.manifest_revision
        == manifest_revisions(ROOT / "src" / "pyxsd_catalog")["pandoc/format"]
    )


def test_installed_pandoc_svg_xhtml_format_references_resolve():
    catalog = Catalog.discover()
    referenced = set()
    source = ROOT / "src" / "pyxsd_catalog"
    for family in ("pandoc", "svg", "xhtml"):
        for path in sorted((source / family / "manifests").rglob("*.toml")):
            raw = tomllib.loads(path.read_text(encoding="utf-8"))
            for value in _string_values(raw):
                if value.startswith("format/") and "@" in value:
                    catalog.get(f"{NS}/{value}")
                    referenced.add(value)
    assert {
        "format/pdf@1",
        "format/png@1",
        "format/docx@1",
        "format/docbook@1",
        "format/latex@1",
        "format/markdown@1",
    } <= referenced


def _source_transforms():
    """Every Pandoc transform declared in the source TOML, read independently."""
    transforms = {}
    for path in sorted(PANDOC_MANIFESTS.rglob("*.toml")):
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
        transforms.update(raw.get("transforms", {}))
    return transforms


def _xml_ast_edges():
    """The source TOML edges with one ``xml`` endpoint, derived from settings."""
    return {
        name: transform
        for name, transform in _source_transforms().items()
        if "xml" in (transform["settings"]["from"], transform["settings"]["to"])
    }


def test_every_xml_ast_edge_declares_only_the_schema_resource():
    edges = _xml_ast_edges()
    assert {
        "xhtml-pandoc-xml-ast",
        "docbook-pandoc-xml-ast",
        "docx-pandoc-xml-ast",
        "markdown-pandoc-xml-ast",
        "pandoc-xml-ast-docx",
        "pandoc-xml-ast-docbook",
        "pandoc-xml-ast-xhtml",
        "pandoc-xml-ast-latex",
        "pandoc-xml-ast-pandoc-json-ast",
        "pandoc-json-ast-pandoc-xml-ast",
    } <= set(edges)
    assert edges["markdown-pandoc-xml-ast"]["settings"] == {"from": "markdown", "to": "xml"}
    # The remaining edges are the two JSON-only Markdown and XHTML edges.
    assert {
        "markdown-pandoc-json-ast",
        "pandoc-json-ast-xhtml",
    } <= set(_source_transforms()) - set(edges)
    for name, transform in edges.items():
        assert transform["resources"] == {"schema": SCHEMA_REF}, name
        assert transform["modes"] == [
            {"transport": "cli", "requirements": ["requirement/pandoc-xml@1"]}
        ], name
        assert "schema" not in transform["settings"], name
    # The installed records carry exactly the declared resource mapping.
    catalog = Catalog.discover()
    for name in edges:
        record = catalog.get(f"{NS}/transform/{name}@1")
        assert isinstance(record, TransformRecord)
        assert list(record.resources) == ["schema"], name
        assert [str(ref.to_id()) for ref in record.resources.values()] == [SCHEMA_RESOURCE], name
        assert "schema" not in record.settings, name
    for name in set(_source_transforms()) - set(edges):
        record = catalog.get(f"{NS}/transform/{name}@1")
        assert dict(record.resources) == {}, name
        assert "schema" not in record.settings, name


def test_unused_pdf_engine_requirement_is_gone_and_every_requirement_is_used():
    raw = tomllib.loads(PANDOC_PROVIDER.read_text(encoding="utf-8"))
    assert set(raw["requirements"]) == {"pandoc", "pandoc-xml"}
    used = {
        ref
        for transform in _source_transforms().values()
        for mode in transform.get("modes", [])
        for ref in mode.get("requirements", [])
    }
    # No official requirement record is declared without a transform using it.
    assert used == {f"requirement/{name}@1" for name in raw["requirements"]}
    for path in sorted(PANDOC_MANIFESTS.rglob("*.toml")):
        assert "pandoc-pdf-engine" not in path.read_text(encoding="utf-8"), path
    catalog = Catalog.discover()
    with pytest.raises(KeyError):
        catalog.get(f"{NS}/requirement/pandoc-pdf-engine@1")
    assert not any("pdf-engine" in str(record_id) for record_id in catalog.records)


def test_pandoc_formula_reports_the_grammar_once_as_a_direct_resource(
    fake_pandoc_tools, seeded_store, monkeypatch
):
    catalog, store = seeded_store

    def deny(*args, **kwargs):
        raise AssertionError("network access during describe or check")

    monkeypatch.setattr(HttpClientTransport, "fetch", deny)
    monkeypatch.setattr(socket, "getaddrinfo", deny)
    preflight = FormulaPreflight(
        catalog,
        store,
        policy=CatalogResourcePolicy(
            catalog, RemoteResourcePolicy(), store=store, fetch_mode=FetchMode.OFFLINE
        ),
    )
    described = preflight.describe(FORMULA)
    assert [(item.resource_id, item.state) for item in described.resources] == [
        (SCHEMA_RESOURCE, "declared")
    ]
    assert described.routes
    xml_edges = {f"{NS}/transform/{name}@1" for name in _xml_ast_edges()}
    for route in described.routes:
        assert route.resource_ids == (SCHEMA_RESOURCE,)
        assert route.state == "declared"
        assert [step.transform_id for step in route.steps] == [
            f"{NS}/transform/xhtml-pandoc-xml-ast@1",
            f"{NS}/transform/pandoc-xml-ast-docx@1",
        ]
        assert all(step.transform_id in xml_edges for step in route.steps)
        assert all(
            requirement == f"{NS}/requirement/pandoc-xml@1"
            for step in route.steps
            for requirement in step.requirement_ids
        )
    assert {candidate.requirement_id for candidate in described.candidates} == {
        f"{NS}/requirement/pandoc-xml@1"
    }
    # The verified store holds the grammar: one resource, verified once.
    checked = preflight.check(FORMULA)
    assert [(item.resource_id, item.state) for item in checked.resources] == [
        (SCHEMA_RESOURCE, "available")
    ]
    assert [route.resource_ids for route in checked.routes] == [(SCHEMA_RESOURCE,)]


def test_foo_reader_fans_out_to_every_compatible_pandoc_writer(
    foo_catalog, fake_pandoc_tools, seeded_store
):
    _, store = seeded_store
    catalog, registry = foo_catalog
    pipeline = _pipeline(catalog, registry, store)
    document = _foo_document()
    targets = (
        (DOCX_FORMAT, ("foo-pandoc-xml-ast", "pandoc-xml-ast-docx")),
        (DOCBOOK_FORMAT, ("foo-pandoc-xml-ast", "pandoc-xml-ast-docbook")),
        (XHTML_FORMAT, ("foo-pandoc-xml-ast", "pandoc-xml-ast-xhtml")),
        (LATEX_FORMAT, ("foo-pandoc-xml-ast", "pandoc-xml-ast-latex")),
        (JSON_AST_FORMAT, ("foo-pandoc-xml-ast", "pandoc-xml-ast-pandoc-json-ast")),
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
    assert ("foo-pandoc-xml-ast", "pandoc-xml-ast-docbook") in chains
    assert len(routes.available) == 2
    direct = next(route for route in routes.available if _chain(route) == ("foo-docbook",))
    indirect = next(
        route
        for route in routes.available
        if _chain(route) == ("foo-pandoc-xml-ast", "pandoc-xml-ast-docbook")
    )
    assert direct.step_transports == ("in-process",)
    assert indirect.step_transports == ("cli", "cli")
    assert [
        (str(step.transform_id), str(step.output_format.catalog_id)) for step in indirect.steps
    ] == [
        ("catalog:foo-catalog/transform/foo-pandoc-xml-ast@1", XML_AST_ID),
        (f"{NS}/transform/pandoc-xml-ast-docbook@1", DOCBOOK_ID),
    ]


def test_markdown_pandoc_xml_ast_formula_preserves_direct_and_json_mediated_routes(
    fake_pandoc_tools, seeded_store
):
    catalog, store = seeded_store
    pipeline = _pipeline(catalog, ProviderRegistry(catalog=catalog), store)
    markdown = FormatRef(
        "text/markdown", catalog_id=f"{NS}/format/markdown@1", representation="xdm-sequence"
    )
    document = PipelineDocument(
        as_xdm("# Example"), markdown, provenance=DocumentProvenance(SourceRef("example.md"))
    )
    target = FormatRef(
        "application/vnd.pandoc.ast+xml",
        catalog_id=f"{NS}/format/pandoc-xml-ast@1",
        representation="xdm-document",
    )
    routes = pipeline.routes(
        document, target, source=markdown, formula=f"{NS}/formula/pandoc-xml-ast@1"
    )
    chains = {_chain(route) for route in routes.available}
    assert ("markdown-pandoc-xml-ast",) in chains
    assert ("markdown-pandoc-json-ast", "pandoc-json-ast-pandoc-xml-ast") in chains
    for name in ("pandoc-ast", "pandoc-json"):
        with pytest.raises(KeyError):
            catalog.get(f"{NS}/format/{name}@1")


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
    # No schema record is declared: the validation grammar is derived in memory.
    assert catalog.get(XML_AST_ID).suggested_schemas == ()
    assert catalog.get(JSON_AST_ID).suggested_schemas == ()

    to_json = pipeline.routes(xml_ast, JSON_AST_FORMAT, source=XML_AST_FORMAT)
    assert [_chain(route) for route in to_json.available] == [("pandoc-xml-ast-pandoc-json-ast",)]
    to_xml = pipeline.routes(json_ast, XML_AST_FORMAT, source=JSON_AST_FORMAT)
    to_xml_chains = {_chain(route) for route in to_xml.available}
    assert ("pandoc-json-ast-pandoc-xml-ast",) in to_xml_chains
    # The parallel indirect path through XHTML remains visible alongside the direct edge.
    assert ("pandoc-json-ast-xhtml", "xhtml-pandoc-xml-ast") in to_xml_chains
    json_routes = pipeline.routes(_xhtml_document(), JSON_AST_FORMAT, source=XHTML_FORMAT)
    assert ("xhtml-pandoc-xml-ast", "pandoc-xml-ast-pandoc-json-ast") in {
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
        route for route in to_xml.available if _chain(route) == ("pandoc-json-ast-pandoc-xml-ast",)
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
    assert any(host_command(PANDOC_CHANNELS) in command for command in commands_text), commands_text
    assert all(route.state == "blocked" for route in report.routes)

    pipeline = _pipeline(catalog, registry, store)
    routes = pipeline.routes(_xhtml_document(), DOCX_FORMAT, source=XHTML_FORMAT, formula=FORMULA)
    assert routes.available == ()
    (blocked,) = routes.blocked
    remediation = [item.summary for item in blocked.remediation]
    assert any("pandoc" in text.lower() for text in remediation), remediation
    assert any(host_command(PANDOC_CHANNELS) in text for text in remediation), remediation
    # Display-only guidance: planning and preflight spawn no installer or process at all.
    assert commands.argv == []


def test_missing_pdf_engine_setup_is_display_only_and_blocks_only_synthetic_edge(
    fake_pandoc_tools, seeded_store, tmp_path, monkeypatch
):
    _catalog, store = seeded_store
    manifest = tmp_path / "pdf-dependency.toml"
    manifest.write_text(SYNTHETIC_PDF_MANIFEST, encoding="utf-8")
    synthetic_catalog = Catalog.discover(sources=[FileCatalogSource(manifest)])
    commands = _Commands()
    monkeypatch.setattr(subprocess, "run", commands.run)
    monkeypatch.setattr(subprocess, "Popen", commands.popen)

    registry = ProviderRegistry(catalog=synthetic_catalog)
    policy = CatalogResourcePolicy(
        synthetic_catalog,
        RemoteResourcePolicy(),
        store=store,
        fetch_mode=FetchMode.OFFLINE,
    )
    # The synthetic record declares only the Homebrew channel, so its guidance
    # is rendered for the platform that declares it.
    preflight = FormulaPreflight(
        synthetic_catalog, store, providers=registry, policy=policy, platform="darwin"
    )
    report = preflight.check(SYNTHETIC_PDF_FORMULA)
    assert report.routes
    # Only the synthetic Pandoc PDF edge needs the engine, so only routes
    # through it are blocked; the PDF goal stays reachable through the shared
    # XHTML composition and WeasyPrint edges, which name no PDF engine.
    dependent = [
        route
        for route in report.routes
        if any(step.transform_id == SYNTHETIC_PDF_TRANSFORM for step in route.steps)
    ]
    shared = [route for route in report.routes if route not in dependent]
    assert dependent
    assert all(route.state == "blocked" for route in dependent)
    assert shared
    expected = "available" if find_spec("weasyprint") is not None else "blocked"
    assert all(route.state == expected for route in shared), [
        (route.state, [item.command for item in route.instructions]) for route in shared
    ]
    assert all(route.steps[-1].transform_id == XHTML_PDF_TRANSFORM for route in shared)
    shared_text = [instruction.command for route in shared for instruction in route.instructions]
    assert not any("tectonic" in command for command in shared_text), shared_text
    commands_text = [
        instruction.command for route in dependent for instruction in route.instructions
    ] + [
        instruction.command
        for candidate in report.candidates
        for instruction in candidate.instructions
    ]
    assert any("PDF engine" in command for command in commands_text), commands_text
    assert any("tectonic" in command for command in commands_text), commands_text
    assert any("brew install tectonic" in command for command in commands_text), commands_text

    # Missing-engine remediation is display-only: no installer, package
    # manager, uvx, pip, PDF engine, or renderer process is started.
    forbidden = {"brew", "apt-get", "dnf", "winget", "uv", "uvx", "pip", "tectonic", "weasyprint"}
    for argv in commands.argv:
        assert Path(argv[0]).name not in forbidden, argv
        assert not any(token in forbidden for token in argv[1:]), argv
    assert all(
        Path(argv[0]).resolve() == fake_pandoc_tools.executable.resolve() for argv in commands.argv
    )

    # An unrelated installed DOCX formula remains available in the same setup.
    docx_report = preflight.check(FORMULA)
    docx_routes = [
        (route.state, [step.transform_id for step in route.steps], route.instructions)
        for route in docx_report.routes
    ]
    assert any(
        route.state == "available"
        and tuple(step.transform_id for step in route.steps)
        == (
            f"{NS}/transform/xhtml-pandoc-xml-ast@1",
            f"{NS}/transform/pandoc-xml-ast-docx@1",
        )
        for route in docx_report.routes
    ), docx_routes


def test_installed_catalog_never_advertises_a_pandoc_pdf_route(fake_pandoc_tools, seeded_store):
    catalog, store = seeded_store
    registry = ProviderRegistry(catalog=catalog)
    pipeline = _pipeline(catalog, registry, store)
    xml_ast = _pipeline_document(
        '<Pandoc api-version="1,23"><meta/><blocks><Para>Hello</Para></blocks></Pandoc>',
        XML_AST_FORMAT,
        xml=True,
    )
    routes = pipeline.routes(xml_ast, PDF_FORMAT, source=XML_AST_FORMAT)
    # No Pandoc transform writes PDF. Every discovered PDF route leaves Pandoc
    # at the shared XHTML node and finishes through the shared WeasyPrint edge,
    # through the generic XHTML composition edge.
    for route in (*routes.available, *routes.blocked):
        steps = [str(step.transform_id) for step in route.steps]
        assert steps[-1] == XHTML_PDF_TRANSFORM, steps
        assert steps[-2] == f"{NS}/transform/xhtml-resources@1", steps
        assert any(name.endswith("-xhtml@1") for name in steps[:-2]), steps
        assert not any(step.endswith("/transform/pandoc-xml-ast-pdf@1") for step in steps), steps
    assert routes.available or routes.blocked
    with pytest.raises(KeyError):
        catalog.get(f"{NS}/transform/pandoc-xml-ast-pdf@1")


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

    for name in ("xhtml-to-pandoc-xml-ast", "pandoc-xml-ast-to-docx"):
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
