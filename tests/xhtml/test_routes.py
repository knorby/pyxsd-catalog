"""Discovered shared XHTML publication routes over the installed catalog.

The package format is an ordinary graph node: a direct
``format/xhtml-package@1 -> format/pdf@1`` query needs no formula, and an
XHTML source composes into the package port through whichever atomic
``format/xhtml@1 -> format/xhtml-package@1`` edge applies. Every candidate
keeps its own steps, transports, requirements, and availability; a missing
renderer blocks only the routes that need it.
"""

from __future__ import annotations

import base64
import importlib.util
import io
import subprocess
import sys

import pytest
from pypdf import PdfReader

from host_channels import WEASYPRINT_CLI_CHANNELS, host_command
from pyxsd.catalog import (
    Catalog,
    CatalogId,
    CatalogIdentityError,
    CatalogLock,
    CatalogResourcePolicy,
    FetchMode,
    FileCatalogSource,
    FormulaPreflight,
    ResourceCache,
    VerifiedResourceStore,
)
from pyxsd.formats.xhtml import compose_xhtml
from pyxsd.pipeline import (
    DocumentProvenance,
    FormatRef,
    Pipeline,
    PipelineDocument,
    PipelineExecutionError,
    PipelineResource,
    SourceRef,
)
from pyxsd.providers import ProviderProbe, ProviderRegistry
from pyxsd.remote import RemoteResourcePolicy
from pyxsd.xdm import XdmDocument, as_xdm
from pyxsd_catalog.xhtml.adapters import _cli as cli_adapter
from pyxsd_catalog.xhtml.adapters import runner as runner_transport
from pyxsd_catalog.xhtml.adapters import weasyprint as weasy_module
from xhtml.fakes import (
    NS,
    PACKAGE_FORMAT,
    PDF_FORMAT,
    PDF_FORMAT_ID,
    XHTML_FORMAT,
    XHTML_FORMAT_ID,
    XHTML_PACKAGE_FORMAT_ID,
    XHTML_PDF_TRANSFORM_ID,
    XHTML_RESOURCES_PROVIDER_ID,
    XHTML_RESOURCES_TRANSFORM_ID,
    xhtml_source,
)

WEASY_PROVIDER_ID = f"{NS}/provider/weasyprint@1"
SIMPLE_XHTML = (
    b'<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Notes</title></head>'
    b"<body><h1>Clouds</h1><p>Look for <em>thin layers</em> above the horizon.</p></body></html>"
)
SIMPLE_CSS = b"p { color: #004488; }\n"
FOO_ID = "catalog:foo-catalog/format/foo@1"
FOO_PROVIDER_ID = "catalog:foo-catalog/provider/foo@1"
FOO_FORMAT = FormatRef("text/markdown", catalog_id=FOO_ID, representation="xdm-sequence")
FOO_MANIFEST = f"""\
catalog_version = 1
manifest_id = "foo/publication"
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

[transforms.foo-xhtml]
revision = "1"
description = "Synthetic Foo-to-XHTML edge."
input = "format/foo@1"
output = "{XHTML_FORMAT_ID}"
provider = "provider/foo@1"
capability = "transform.foo"
"""
FOO_DIRECT_MANIFEST = (
    FOO_MANIFEST
    + f"""
[transforms.foo-pdf]
revision = "1"
description = "Synthetic direct Foo-to-PDF edge."
input = "format/foo@1"
output = "{PDF_FORMAT_ID}"
provider = "provider/foo@1"
capability = "transform.foo"
"""
)
SYNTHETIC_FORMULA = "catalog:xhtml-test/formula/xhtml-pdf@1"
SYNTHETIC_FORMULA_MANIFEST = f"""\
catalog_version = 1
manifest_id = "xhtml-test/formula"
namespace = "xhtml-test"
manifest_revision = "1"

[formulas.xhtml-pdf]
revision = "1"
description = "Synthetic formula over the installed shared XHTML PDF edge."
input = "{XHTML_FORMAT_ID}"
output = "{PDF_FORMAT_ID}"
preserves = ["resources", "lexical-values"]
"""


class FooProvider:
    """An in-process synthetic provider for graph fan-out only."""

    def probe(self, context):
        return ProviderProbe(
            context.provider_id, True, frozenset({"transform.foo"}), None, None, {}, None
        )

    def supports_transport(self, transport, policy, context=None):
        return transport == "in-process"

    def transform(self, record, *, resources, context):
        pytest.fail("route discovery must never execute a transform")


def _pipeline(catalog, tmp_path):
    store = VerifiedResourceStore(ResourceCache(tmp_path / "cache"))
    policy = CatalogResourcePolicy(
        catalog, RemoteResourcePolicy(), store=store, fetch_mode=FetchMode.OFFLINE
    )
    return Pipeline(
        catalog=catalog, providers=ProviderRegistry(catalog=catalog), resource_policy=policy
    )


def _chain(route):
    return tuple(step.transform_id.name for step in route.steps)


def _package_document() -> PipelineDocument:
    source = SourceRef("notes.xhtml")
    document = PipelineDocument(
        (XdmDocument.parse(SIMPLE_XHTML),),
        FormatRef("application/xhtml+xml", representation="xdm-document"),
        provenance=DocumentProvenance(source),
    )
    stylesheet = PipelineResource.from_bytes(
        "styles/notes.css", SIMPLE_CSS, media_type="text/css", origin=SourceRef("notes.css")
    )
    return compose_xhtml(
        document,
        document_uri="notes.xhtml",
        stylesheet=stylesheet,
        output_format=PACKAGE_FORMAT,
    )


def _pdf_text(pdf: bytes) -> str:
    reader = PdfReader(io.BytesIO(pdf))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


# ---------------------------------------------------------------------------
# Direct and indirect discovery
# ---------------------------------------------------------------------------


def test_direct_package_to_pdf_route_needs_no_formula(catalog: Catalog, tmp_path):
    pipeline = _pipeline(catalog, tmp_path)
    package = _package_document()
    routes = pipeline.routes(package, PDF_FORMAT, source=PACKAGE_FORMAT)
    assert [route.status for route in routes.available] == ["available"], [
        item.summary for item in routes.blocked
    ]
    (candidate,) = routes.available
    assert _chain(candidate) == ("xhtml-pdf",)
    assert candidate.formula_id is None
    assert candidate.gates == ()
    assert candidate.transport == "in-process"
    assert candidate.step_transports == ("in-process",)
    assert routes.blocked == ()
    # The PDF edge names the family-local WeasyPrint provider and the shared
    # package port; no formula or implementation record is involved.
    assert candidate.steps[0].provider_id == CatalogId.parse(WEASY_PROVIDER_ID)
    assert candidate.steps[0].input_format.catalog_id == XHTML_PACKAGE_FORMAT_ID
    assert candidate.steps[0].output_format.catalog_id == PDF_FORMAT_ID
    assert candidate.steps[0].requirement_ids == (f"{NS}/requirement/weasyprint-python@1",)

    result = pipeline.run_route(candidate, package)
    pdf = base64.b64decode(result.final_document.xdm[0].lexical)
    assert pdf.startswith(b"%PDF") and len(pdf) > 1000
    text = _pdf_text(pdf)
    assert "Clouds" in text and "thin layers" in text
    reader = PdfReader(io.BytesIO(pdf))
    assert "/Producer" not in (reader.metadata or {})
    assert b"weasyprint" not in pdf.lower() and b"pyxsd" not in pdf.lower()
    provenance = result.provenance
    assert provenance.formula_id is None
    assert provenance.transform_ids == (XHTML_PDF_TRANSFORM_ID,)
    assert provenance.step_transports == ("in-process",)
    assert tuple(str(ref.catalog_id) for ref in provenance.intermediate_formats) == (
        XHTML_PACKAGE_FORMAT_ID,
        PDF_FORMAT_ID,
    )


def test_xhtml_source_composes_into_the_package_port_then_pdf(catalog: Catalog, tmp_path):
    pipeline = _pipeline(catalog, tmp_path)
    document = xhtml_source(SIMPLE_XHTML, "notes.xhtml")
    routes = pipeline.routes(document, PDF_FORMAT, source=XHTML_FORMAT)
    candidates = {_chain(route): route for route in routes.available}
    assert set(candidates) == {("xhtml-resources", "xhtml-pdf")}
    assert routes.blocked == ()
    assert all(route.step_transports == ("in-process", "in-process") for route in routes.available)
    assert all(route.formula_id is None and route.gates == () for route in routes.available)

    generic = candidates[("xhtml-resources", "xhtml-pdf")]
    assert generic.steps[0].provider_id == CatalogId.parse(XHTML_RESOURCES_PROVIDER_ID)
    assert [step.transform_id for step in generic.steps] == [
        CatalogId.parse(XHTML_RESOURCES_TRANSFORM_ID),
        CatalogId.parse(XHTML_PDF_TRANSFORM_ID),
    ]
    result = pipeline.run_route(generic, document)
    package, _pdf = [
        action.document for action in result.actions.values() if action.document is not None
    ]
    page = package.resources.get("document.xhtml").read_bytes()
    assert b'href="styles/package.css"' in page
    assert b"<style" not in page and b"styles/invoice.css" not in page
    assert b"Clouds" in page and b"<em>thin layers</em>" in page
    pdf = base64.b64decode(result.final_document.xdm[0].lexical)
    assert pdf.startswith(b"%PDF") and len(pdf) > 1000
    text = _pdf_text(pdf)
    assert "Clouds" in text and "thin layers" in text
    assert "Page 1 of" not in text
    reader = PdfReader(io.BytesIO(pdf))
    assert "/Producer" not in (reader.metadata or {})
    assert b"pyxsd" not in pdf.lower() and b"styles/invoice.css" not in pdf
    assert result.provenance.transform_ids == (
        XHTML_RESOURCES_TRANSFORM_ID,
        XHTML_PDF_TRANSFORM_ID,
    )
    assert tuple(str(ref.catalog_id) for ref in result.provenance.intermediate_formats) == (
        XHTML_FORMAT_ID,
        XHTML_PACKAGE_FORMAT_ID,
        PDF_FORMAT_ID,
    )
    assert result.provenance.step_transports == ("in-process", "in-process")


def test_generic_publication_rejects_an_unresolved_stylesheet(catalog: Catalog, tmp_path):
    pipeline = _pipeline(catalog, tmp_path)
    xml = SIMPLE_XHTML.replace(
        b"</head>", b'<link rel="stylesheet" href="styles/missing.css"/></head>'
    )
    document = xhtml_source(xml, "notes.xhtml")
    (candidate,) = pipeline.routes(document, PDF_FORMAT, source=XHTML_FORMAT).available
    assert _chain(candidate) == ("xhtml-resources", "xhtml-pdf")
    with pytest.raises(
        PipelineExecutionError, match=r"missing package reference 'styles/missing\.css'"
    ):
        pipeline.run_route(candidate, document)


def test_the_two_shared_ports_are_not_interchangeable(catalog: Catalog, tmp_path):
    pipeline = _pipeline(catalog, tmp_path)
    package = _package_document()
    # A package is not an XHTML document, and no edge writes XHTML from a package.
    for source, target, document in (
        (PACKAGE_FORMAT, XHTML_FORMAT, package),
        (PACKAGE_FORMAT, XHTML_FORMAT, xhtml_source(SIMPLE_XHTML)),
        (XHTML_FORMAT, XHTML_FORMAT, xhtml_source(SIMPLE_XHTML)),
    ):
        routes = pipeline.routes(document, target, source=source)
        assert routes.available == () and routes.blocked == ()
    assert XHTML_FORMAT.catalog_id != PACKAGE_FORMAT.catalog_id
    assert XHTML_FORMAT.media_type != PACKAGE_FORMAT.media_type


def test_shared_edges_are_the_only_pdf_route_from_xhtml(catalog: Catalog, tmp_path):
    pipeline = _pipeline(catalog, tmp_path)
    document = xhtml_source(SIMPLE_XHTML, "notes.xhtml")
    routes = pipeline.routes(document, PDF_FORMAT, source=XHTML_FORMAT)
    for route in (*routes.available, *routes.blocked):
        steps = _chain(route)
        assert steps == ("xhtml-resources", "xhtml-pdf")
        assert route.eligibility == "eligible"
    # No package edge or PDF edge is authored as a full chain.
    for name in ("svg-pdf-weasyprint", "xhtml-pdf-weasyprint", "xrechnung-xhtml-weasyprint"):
        with pytest.raises(CatalogIdentityError):
            catalog.get(f"{NS}/implementation/{name}@1")


def test_a_synthetic_foo_edge_fans_out_through_the_shared_xhtml_node(catalog: Catalog, tmp_path):
    manifest = tmp_path / "foo.toml"
    manifest.write_text(FOO_MANIFEST, encoding="utf-8")
    extended = Catalog.discover(sources=[FileCatalogSource(manifest)])
    registry = ProviderRegistry(catalog=extended)
    registry.register(extended.get(FOO_PROVIDER_ID), FooProvider)
    policy = CatalogResourcePolicy(
        extended,
        RemoteResourcePolicy(),
        store=VerifiedResourceStore(ResourceCache(tmp_path / "cache")),
        fetch_mode=FetchMode.OFFLINE,
    )
    pipeline = Pipeline(catalog=extended, providers=registry, resource_policy=policy)

    class FooResult:
        def transform(self, input, context):
            return input.document.replace_xdm(
                (XdmDocument.parse(SIMPLE_XHTML),),
                action_id=context.action_id,
                format=XHTML_FORMAT,
            )

    class RenderingFooProvider(FooProvider):
        def transform(self, record, *, resources, context):
            return FooResult()

    registry.register(extended.get(FOO_PROVIDER_ID), RenderingFooProvider)
    document = PipelineDocument(
        as_xdm(b"# Notes"),
        FOO_FORMAT,
        provenance=DocumentProvenance(SourceRef("notes.md")),
    )
    routes = pipeline.routes(document, PDF_FORMAT, source=FOO_FORMAT)
    chains = {_chain(route) for route in routes.available}
    assert chains == {("foo-xhtml", "xhtml-resources", "xhtml-pdf")}
    result = pipeline.run_route(
        next(route for route in routes.available if _chain(route)[1] == "xhtml-resources"),
        document,
    )
    pdf = base64.b64decode(result.final_document.xdm[0].lexical)
    assert "Clouds" in _pdf_text(pdf)
    assert result.provenance.transform_ids[-1] == XHTML_PDF_TRANSFORM_ID


def test_a_direct_foo_pdf_edge_and_the_xhtml_route_coexist(tmp_path):
    manifest = tmp_path / "foo.toml"
    manifest.write_text(FOO_DIRECT_MANIFEST, encoding="utf-8")
    extended = Catalog.discover(sources=[FileCatalogSource(manifest)])
    registry = ProviderRegistry(catalog=extended)
    registry.register(extended.get(FOO_PROVIDER_ID), FooProvider)
    policy = CatalogResourcePolicy(
        extended,
        RemoteResourcePolicy(),
        store=VerifiedResourceStore(ResourceCache(tmp_path / "cache")),
        fetch_mode=FetchMode.OFFLINE,
    )
    pipeline = Pipeline(catalog=extended, providers=registry, resource_policy=policy)
    document = PipelineDocument(
        as_xdm(b"# Notes"),
        FOO_FORMAT,
        provenance=DocumentProvenance(SourceRef("notes.md")),
    )
    routes = pipeline.routes(document, PDF_FORMAT, source=FOO_FORMAT)
    chains = {_chain(route) for route in (*routes.available, *routes.blocked)}
    assert ("foo-pdf",) in chains
    assert ("foo-xhtml", "xhtml-resources", "xhtml-pdf") in chains
    # Both the direct and the indirect route remain candidates.
    assert (
        len(
            [
                route
                for route in (*routes.available, *routes.blocked)
                if _chain(route) == ("foo-pdf",)
            ]
        )
        == 1
    )


# ---------------------------------------------------------------------------
# Availability is per edge and setup guidance is display-only
# ---------------------------------------------------------------------------


def test_weasyprint_cli_supports_display_only_setup_guidance(
    catalog: Catalog, tmp_path, monkeypatch
):
    # The CLI requirement is a system executable with display-only guidance.
    requirement = catalog.get(f"{NS}/requirement/weasyprint-cli@1")
    assert requirement.layer == "non-python" and requirement.kind == "executable"
    assert "brew install weasyprint" in requirement.setup["channels"]["homebrew"]
    assert "apt-get install weasyprint" in requirement.setup["channels"]["apt"]
    assert requirement.setup["channels"]["manual"] == (
        "https://doc.courtbouillon.org/weasyprint/stable/first_steps.html"
    )
    runner = catalog.get(f"{NS}/requirement/weasyprint-runner@1")
    assert runner.layer == "python" and runner.kind == "runner"
    assert "pyxsd-catalog[weasyprint]" in runner.setup["uvx"]

    manifest = tmp_path / "formula.toml"
    manifest.write_text(SYNTHETIC_FORMULA_MANIFEST, encoding="utf-8")
    extended = Catalog.discover(sources=[FileCatalogSource(manifest)])
    store = VerifiedResourceStore(ResourceCache(tmp_path / "cache"))
    registry = ProviderRegistry(catalog=extended)
    preflight = FormulaPreflight(extended, store, providers=registry)
    # This environment has WeasyPrint installed, so the formula is available.
    assert importlib.util.find_spec("weasyprint") is not None
    available = preflight.check(SYNTHETIC_FORMULA)
    assert available.routes and all(route.state == "available" for route in available.routes), [
        (route.state, route.instructions) for route in available.routes
    ]


def test_missing_weasyprint_blocks_only_the_pdf_edge_with_setup_notes(
    catalog: Catalog, tmp_path, monkeypatch
):
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    monkeypatch.delenv("PYXSD_WEASYPRINT_CLI", raising=False)
    monkeypatch.delenv("PYXSD_WEASYPRINT_SANDBOX_PROFILE", raising=False)
    monkeypatch.delenv("PYXSD_RUNNER_PYTHON", raising=False)
    # No mode of the PDF edge can run: the in-process renderer is not
    # importable, no runner is prepared, and no CLI resolves.
    monkeypatch.setattr(weasy_module, "find_spec", lambda name: None)
    monkeypatch.setattr(weasy_module, "_load_renderer", _raise_import_error)

    def forbidden(*args, **kwargs):
        raise AssertionError("discovery or preflight started a process")

    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(cli_adapter, "run_local", forbidden)
    monkeypatch.setattr(runner_transport, "_invoke_runner", forbidden)

    manifest = tmp_path / "formula.toml"
    manifest.write_text(SYNTHETIC_FORMULA_MANIFEST, encoding="utf-8")
    extended = Catalog.discover(sources=[FileCatalogSource(manifest)])
    store = VerifiedResourceStore(ResourceCache(tmp_path / "cache"))
    policy = CatalogResourcePolicy(
        extended, RemoteResourcePolicy(), store=store, fetch_mode=FetchMode.OFFLINE
    )
    pipeline = Pipeline(
        catalog=extended, providers=ProviderRegistry(catalog=extended), resource_policy=policy
    )
    document = xhtml_source(SIMPLE_XHTML, "notes.xhtml")
    # The composition edge does not need WeasyPrint and stays available.
    composition = pipeline.routes(document, PACKAGE_FORMAT, source=XHTML_FORMAT)
    assert ("xhtml-resources",) in {_chain(route) for route in composition.available}
    # The PDF goal is blocked with display-only setup guidance for every mode.
    pdf_routes = pipeline.routes(document, PDF_FORMAT, source=XHTML_FORMAT)
    assert pdf_routes.available == ()
    assert pdf_routes.blocked
    summaries = " ".join(item.summary for route in pdf_routes.blocked for item in route.remediation)
    assert "Use a Python environment with WeasyPrint" in summaries

    preflight = FormulaPreflight(
        extended, store, providers=ProviderRegistry(catalog=extended), policy=policy
    )
    report = preflight.check(SYNTHETIC_FORMULA)
    assert report.routes and all(route.state == "blocked" for route in report.routes)
    (route,) = pipeline.routes(
        document, PDF_FORMAT, source=XHTML_FORMAT, formula=SYNTHETIC_FORMULA
    ).blocked
    assert route.eligibility == "eligible" and route.structural_remediation == ()
    lock = CatalogLock.create(
        extended,
        SYNTHETIC_FORMULA,
        transforms=[XHTML_RESOURCES_TRANSFORM_ID, XHTML_PDF_TRANSFORM_ID],
    )
    assert lock.verify(extended) == ()
    commands = [
        instruction.command for route in report.routes for instruction in route.instructions
    ] + [
        instruction.command
        for candidate in report.candidates
        for instruction in candidate.instructions
    ]
    assert any(host_command(WEASYPRINT_CLI_CHANNELS) in command for command in commands)
    assert any(
        "uvx --with 'pyxsd[mcp]' --with 'pyxsd-catalog[weasyprint]' pyxsd-mcp" in command
        for command in commands
    )
    # The guided commands are display data only; nothing installed anything.
    for argv in report.routes:
        assert argv.instructions


def _raise_import_error():
    raise ImportError("No module named 'weasyprint'")


def test_configured_runner_and_cli_select_their_edge_modes(catalog: Catalog, tmp_path, monkeypatch):
    manifest = tmp_path / "formula.toml"
    manifest.write_text(SYNTHETIC_FORMULA_MANIFEST, encoding="utf-8")
    extended = Catalog.discover(sources=[FileCatalogSource(manifest)])
    store = VerifiedResourceStore(ResourceCache(tmp_path / "cache"))
    policy = CatalogResourcePolicy(
        extended, RemoteResourcePolicy(), store=store, fetch_mode=FetchMode.OFFLINE
    )
    registry = ProviderRegistry(catalog=extended)
    pipeline = Pipeline(catalog=extended, providers=registry, resource_policy=policy)
    document = xhtml_source(SIMPLE_XHTML, "notes.xhtml")
    monkeypatch.delenv("PYXSD_RUNNER_PYTHON", raising=False)
    monkeypatch.delenv("PYXSD_WEASYPRINT_CLI", raising=False)

    def routes_for(available):
        monkeypatch.setattr(
            weasy_module.WeasyPrintProvider, "supports_transport", _modes(available=available)
        )
        routes = pipeline.routes(document, PDF_FORMAT, source=XHTML_FORMAT)
        return {
            _chain(route): route
            for route in (*routes.available, *routes.blocked)
            if _chain(route) == ("xhtml-resources", "xhtml-pdf")
        }

    # With every mode available, the declaration order selects in-process.
    generic = routes_for({"in-process", "runner", "cli"})[("xhtml-resources", "xhtml-pdf")]
    assert generic.status == "available"
    assert generic.step_transports == ("in-process", "in-process")
    assert generic.steps[-1].requirement_ids == (f"{NS}/requirement/weasyprint-python@1",)

    # Without in-process and with no CLI executable on the path, the route is
    # blocked with the dependent mode's remediation only.
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    blocked = routes_for({"cli"})[("xhtml-resources", "xhtml-pdf")]
    assert blocked.status == "blocked"
    summaries = " ".join(item.summary for item in blocked.remediation)
    assert "in-process is unavailable" in summaries
    assert "weasyprint was not found" in summaries

    # A configured prepared runner selects the runner mode of the same edge.
    registry.configure(WEASY_PROVIDER_ID, paths={"runner-python": sys.executable})
    monkeypatch.setattr(runner_transport, "_probe_runner", lambda python: python == sys.executable)
    runner = routes_for({"cli", "runner"})[("xhtml-resources", "xhtml-pdf")]
    assert runner.status == "available"
    assert runner.step_transports == ("in-process", "runner")
    assert runner.steps[-1].requirement_ids == (f"{NS}/requirement/weasyprint-runner@1",)

    # A configured CLI selects the CLI mode of the same edge.
    tools = tmp_path / "tools"
    tools.mkdir()
    cli_tool = tools / "weasyprint"
    # The CLI requirement checks the version with a bounded ``--version`` run.
    cli_tool.write_text("#!/bin/sh\necho 'WeasyPrint version 70.0'\n", encoding="utf-8")
    cli_tool.chmod(0o755)
    monkeypatch.setenv("PATH", str(tools))
    registry.configure(WEASY_PROVIDER_ID, paths={"weasyprint-cli": str(cli_tool)})
    cli = routes_for({"cli"})[("xhtml-resources", "xhtml-pdf")]
    assert cli.status == "available", [item.summary for item in cli.remediation]
    assert cli.step_transports == ("in-process", "cli")
    assert cli.steps[-1].requirement_ids == (f"{NS}/requirement/weasyprint-cli@1",)


def _modes(*, available):
    def supports_transport(self, transport, policy=None, context=None):
        return transport in available

    return supports_transport
