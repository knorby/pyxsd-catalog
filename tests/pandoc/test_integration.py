"""Exercise the installed catalog's discovered Pandoc routes with a real binary."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from base64 import b64decode
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

import pytest

from pandoc.fixtures import (
    PANDOC_UPSTREAM_ID,
    PANDOC_UPSTREAM_SHA256,
    PANDOC_UPSTREAM_SIZE,
    cached_pandoc_grammar,
    stored_pandoc_grammar,
)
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
from pyxsd.xdm import XdmDocument, as_xdm
from pyxsd_catalog.pandoc import PandocXmlValidator, convert
from pyxsd_catalog.pandoc.adapters import PANDOC_XML_AST_FORMAT

NS = "catalog:pyxsd-catalog"
XHTML_ID = f"{NS}/format/xhtml@1"
DOCX_ID = f"{NS}/format/docx@1"
FORMULA = f"{NS}/formula/xhtml-docx@1"
PROVIDER = f"{NS}/provider/pandoc@1"
XHTML_FORMAT = FormatRef(
    "application/xhtml+xml", catalog_id=XHTML_ID, representation="xdm-document"
)
DOCX_FORMAT = FormatRef(
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    catalog_id=DOCX_ID,
    representation="binary",
)
WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
CONVERSIONS = [
    ("--from=html", "--to=xml"),
    ("--from=xml", "--to=docx"),
]


def pandoc_command(executable: str, option: str) -> str:
    return subprocess.check_output([executable, option], text=True, timeout=15)


@pytest.fixture(scope="module")
def real_pandoc(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, str]:
    executable = shutil.which("pandoc")
    match = (
        re.match(r"pandoc (\d+)\.(\d+)(?:\.\d+)*", pandoc_command(executable, "--version"))
        if executable
        else None
    )
    if match is None or tuple(map(int, match.groups())) < (3, 8):
        reason = "Pandoc 3.8 or later is required for the real XML AST proof"
    elif not all(
        "xml" in pandoc_command(executable, option).splitlines()
        for option in ("--list-input-formats", "--list-output-formats")
    ):
        reason = f"{match[0]} must provide both the xml reader and writer"
    else:
        return Path(executable).resolve(), match[0].removeprefix("pandoc ")
    if os.environ.get("PYXSD_REQUIRE_PANDOC") == "1":
        pytest.fail(reason)
    pytest.skip(reason)


def _xhtml_document() -> PipelineDocument:
    tree = XdmDocument.parse(
        b'<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Example</title></head>'
        b'<body><h1 id="heading">Heading</h1><p>From XHTML to <em>Word</em>.</p></body></html>',
        source_name="example.xhtml",
    )
    return PipelineDocument(
        (tree,),
        XHTML_FORMAT,
        provenance=DocumentProvenance(SourceRef("example.xhtml")),
    )


def _assert_docx(data: bytes) -> None:
    assert data.startswith(b"PK\x03\x04")
    with ZipFile(BytesIO(data)) as docx:
        root = ElementTree.fromstring(docx.read("word/document.xml"))
    paragraphs = ["".join(part.itertext()) for part in root.iter(f"{WORD_NS}p")]
    assert "Heading From XHTML to Word." in " ".join(" ".join(paragraphs).split())


def test_real_xhtml_docx_formula(real_pandoc, tmp_path, record_property, monkeypatch):
    _executable, release = real_pandoc
    catalog = Catalog.discover()
    store = VerifiedResourceStore(ResourceCache(tmp_path / "cache"))
    stored = stored_pandoc_grammar(catalog, store)
    assert len(stored) == PANDOC_UPSTREAM_SIZE
    registry = ProviderRegistry(catalog=catalog)
    probe = registry.probe(PROVIDER)
    if not probe.available or any(
        "xml" not in probe.details[key].split() for key in ("input_formats", "output_formats")
    ):
        pytest.skip("requires Pandoc with the XML reader and writer")
    policy = CatalogResourcePolicy(
        catalog, RemoteResourcePolicy(), store=store, fetch_mode=FetchMode.OFFLINE
    )
    pipeline = Pipeline(catalog=catalog, providers=registry, resource_policy=policy)
    document = _xhtml_document()

    conversions: list[tuple[str, ...]] = []
    popen = subprocess.Popen

    def observe(argv, *args, **kwargs):
        if len(argv) > 1 and argv[1] == "--sandbox":
            conversions.append(tuple(argv[2:4]))
        return popen(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", observe)

    # Route discovery happens without starting Pandoc.
    routes = pipeline.routes(document, DOCX_FORMAT, source=XHTML_FORMAT, formula=FORMULA)
    assert routes.available, routes.blocked
    (candidate,) = routes.available
    assert [str(step.transform_id) for step in candidate.steps] == [
        f"{NS}/transform/xhtml-pandoc-xml-ast@1",
        f"{NS}/transform/pandoc-xml-ast-docx@1",
    ]
    result = pipeline.run_route(candidate, document)
    assert conversions == CONVERSIONS

    final = result.final_document
    assert final.format == DOCX_FORMAT
    assert final.provenance.parents[0].parents == (document.provenance,)
    assert final.provenance.details["pandoc-version"] == release
    assert final.provenance.details["schema"] == PANDOC_UPSTREAM_ID
    assert final.provenance.details["schema-sha256"] == PANDOC_UPSTREAM_SHA256
    assert re.fullmatch(r"\d+(?:,\d+)+", final.provenance.details["pandoc-api-version"])
    _assert_docx(b64decode(final.xdm[0].lexical))
    record_property("pandoc-version", release)
    record_property("pandoc-api-version", final.provenance.details["pandoc-api-version"])
    record_property("schema", final.provenance.details["schema"])
    record_property("schema-sha256", final.provenance.details["schema-sha256"])


def test_real_markdown_pandoc_xml_ast_formula(real_pandoc, tmp_path, monkeypatch):
    _, release = real_pandoc
    catalog = Catalog.discover()
    store = VerifiedResourceStore(ResourceCache(tmp_path / "cache"))
    stored_pandoc_grammar(catalog, store)
    pipeline = Pipeline(
        catalog=catalog,
        providers=ProviderRegistry(catalog=catalog),
        resource_policy=CatalogResourcePolicy(
            catalog, RemoteResourcePolicy(), store=store, fetch_mode=FetchMode.OFFLINE
        ),
    )
    markdown = FormatRef(
        "text/markdown", catalog_id=f"{NS}/format/markdown@1", representation="xdm-sequence"
    )
    document = PipelineDocument(
        as_xdm("# Heading"), markdown, provenance=DocumentProvenance(SourceRef("heading.md"))
    )
    conversions = []
    popen = subprocess.Popen

    def observe(argv, *args, **kwargs):
        if len(argv) > 1 and argv[1] == "--sandbox":
            conversions.append(tuple(argv[2:4]))
        return popen(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", observe)
    routes = pipeline.routes(
        document, PANDOC_XML_AST_FORMAT, source=markdown, formula=f"{NS}/formula/pandoc-xml-ast@1"
    )
    direct = next(
        route
        for route in routes.available
        if [step.transform_id.name for step in route.steps] == ["markdown-pandoc-xml-ast"]
    )
    final = pipeline.run_route(direct, document).final_document
    assert conversions == [("--from=markdown", "--to=xml")]
    assert final.xdm[0].root_element.name == "Pandoc"
    assert final.provenance.details["pandoc-version"] == release
    assert final.provenance.details["schema"] == PANDOC_UPSTREAM_ID
    assert final.provenance.details["schema-sha256"] == PANDOC_UPSTREAM_SHA256
    assert re.fullmatch(r"\d+(?:,\d+)+", final.provenance.details["pandoc-api-version"])


def test_real_markdown_json_xhtml_route_is_explicit(real_pandoc, tmp_path):
    catalog = Catalog.discover()
    store = VerifiedResourceStore(ResourceCache(tmp_path / "cache"))
    pipeline = Pipeline(
        catalog=catalog,
        providers=ProviderRegistry(catalog=catalog),
        resource_policy=CatalogResourcePolicy(
            catalog, RemoteResourcePolicy(), store=store, fetch_mode=FetchMode.OFFLINE
        ),
    )
    markdown = FormatRef(
        "text/markdown", catalog_id=f"{NS}/format/markdown@1", representation="xdm-sequence"
    )
    document = PipelineDocument(
        as_xdm("# Heading"), markdown, provenance=DocumentProvenance(SourceRef("heading.md"))
    )
    routes = pipeline.routes(document, XHTML_FORMAT, source=markdown)
    expected = (
        f"{NS}/transform/markdown-pandoc-json-ast@1",
        f"{NS}/transform/pandoc-json-ast-xhtml@1",
    )
    (candidate,) = [
        route
        for route in routes.available
        if tuple(str(step.transform_id) for step in route.steps) == expected
        and route.step_transports == ("cli", "cli")
    ]
    result = pipeline.run_route(candidate, document).final_document
    assert result.format.catalog_id == XHTML_ID
    assert "Heading" in result.tree.root_element.string_value


def test_real_pandoc_direct_conversion_and_xml_validation(real_pandoc, tmp_path):
    executable, release = real_pandoc
    catalog = Catalog.discover()
    store = VerifiedResourceStore(ResourceCache(tmp_path / "cache"))
    grammar = stored_pandoc_grammar(catalog, store)
    assert catalog.get(f"{NS}/resource/pandoc-xml-rnc@3.8").url is not None
    validator = PandocXmlValidator.from_upstream(stored_pandoc_grammar(catalog, store))
    assert cached_pandoc_grammar(catalog, store) == grammar

    result = convert(
        b"<p>Hello</p>",
        reader="html",
        writer="xml",
        executable=str(executable),
        extensions=("-raw_html",),
    )

    assert result.pandoc_version == release
    tree = XdmDocument.parse(result.content, source_name="<Pandoc output>")
    api_version, version = validator.validate(tree)
    assert tree.root_element.name == "Pandoc"
    assert api_version.replace(",", ".") == version
    assert re.fullmatch(r"\d+(?:\.\d+)+", version)
