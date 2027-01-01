from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier, Event
from types import SimpleNamespace

import pytest

from commonmark.test_routes import COMMONMARK, MARKDOWN, PREFIX
from pyxsd.catalog import Catalog
from pyxsd.pipeline import DocumentProvenance, PipelineDocument, SourceRef
from pyxsd.pipeline.adapters import AdapterContext, TransformInput
from pyxsd.pipeline.errors import AdapterExecutionError, CapabilityUnavailable
from pyxsd.pipeline.providers import ProviderExecutionContext
from pyxsd.providers import ProviderContext
from pyxsd.xdm import XdmDocument, as_xdm
from pyxsd_catalog.commonmark.adapters import MarkdownItProvider
from pyxsd_catalog.commonmark.adapters import adapter as implementation
from pyxsd_catalog.commonmark.ast import CommonMarkUnavailableError, parse_commonmark


@pytest.fixture
def preparation():
    catalog = Catalog.discover()
    record = catalog.get(f"{PREFIX}/transform/markdown-commonmark@1")
    schema_source = catalog.schema_source(f"{PREFIX}/schema/commonmark-gfm@1")
    (resource,) = schema_source.fetch()
    return record, {"schema": resource}, ProviderExecutionContext(output_format=COMMONMARK)


def transform(prepared, xdm, format=MARKDOWN):
    origin = DocumentProvenance(SourceRef("example.md"))
    document = PipelineDocument(xdm, format, provenance=origin)
    return prepared.transform(TransformInput(document, {}, {}), AdapterContext("parse"))


@pytest.mark.parametrize("node", [False, True])
def test_transform_preserves_provenance_for_markdown_strings_and_text_nodes(preparation, node):
    record, resources, context = preparation
    prepared = MarkdownItProvider().transform(record, resources=resources, context=context)
    xdm = (
        (XdmDocument.parse(b"<input># Example</input>").root_element.children[0],)
        if node
        else as_xdm("# Example")
    )
    result = transform(prepared, xdm)
    assert result.format == COMMONMARK
    assert result.xdm[0].root_element.children[0].string_value == "Example"
    assert result.provenance.parents == (DocumentProvenance(SourceRef("example.md")),)
    assert result.provenance.action_id == "parse"
    assert result.provenance.details == {
        "markdown-it-py": parse_commonmark("").markdown_it_version,
        "linkify-it-py": parse_commonmark("").linkify_it_version,
        "preset": "gfm-like",
        "schema": str(resources["schema"].record_id),
        "schema-sha256": resources["schema"].digest,
    }


@pytest.mark.parametrize(
    ("case", "message"),
    [
        ("transport", "in-process only"),
        ("target", "document target"),
        ("preset", "preset setting"),
        ("missing", "one schema resource"),
        ("extra", "one schema resource"),
        ("grammar", "compile CommonMark grammar"),
    ],
)
def test_preparation_rejects_incompatible_inputs(preparation, case, message):
    record, resources, context = preparation
    if case == "transport":
        context = replace(context, transport="cli")
    elif case == "target":
        context = replace(context, output_format=MARKDOWN)
    elif case == "preset":
        record = replace(record, settings={"preset": "commonmark"})
    elif case == "missing":
        resources = {}
    elif case == "extra":
        resources["unused"] = resources["schema"]
    else:
        resources["schema"] = SimpleNamespace(read_bytes=lambda: b"start =")
    error = CapabilityUnavailable if case == "transport" else AdapterExecutionError
    with pytest.raises(error, match=message):
        MarkdownItProvider().transform(record, resources=resources, context=context)


@pytest.mark.parametrize(
    ("xdm", "format", "message"),
    [
        ((), MARKDOWN, "one Markdown item"),
        (as_xdm(42), MARKDOWN, "string atomic or text node"),
        ((XdmDocument.parse(b"<input/>").root_element,), MARKDOWN, "string atomic or text node"),
        (as_xdm("text"), COMMONMARK, "one Markdown item"),
    ],
)
def test_transform_rejects_wrong_input_shape(preparation, xdm, format, message):
    record, resources, context = preparation
    prepared = MarkdownItProvider().transform(record, resources=resources, context=context)
    with pytest.raises(AdapterExecutionError, match=message):
        transform(prepared, xdm, format)


@pytest.mark.parametrize("missing", ["markdown_it", "linkify_it", None])
def test_probe_reports_install_guidance_only_when_backend_is_missing(
    preparation, monkeypatch, missing
):
    import sys

    record, _, _ = preparation
    context = ProviderContext(record.provider.to_id(), {}, (), {}, 2, "test")
    provider = MarkdownItProvider()
    if missing:
        monkeypatch.setitem(sys.modules, missing, None)
    probe = provider.probe(context)
    assert probe.available == (missing is None)
    assert provider.supports_transport("in-process")
    assert not provider.supports_transport("cli")
    if missing:
        assert "pyxsd-catalog[markdown-it]" in probe.remediation.summary
    else:
        assert probe.observed_version and probe.details["linkify-it-py"]


def test_transform_maps_missing_backend_to_capability_unavailable(preparation, monkeypatch):
    record, resources, context = preparation
    prepared = MarkdownItProvider().transform(record, resources=resources, context=context)

    def unavailable(*args, **kwargs):
        raise CommonMarkUnavailableError("missing")

    monkeypatch.setattr(implementation, "parse_commonmark", unavailable)
    with pytest.raises(CapabilityUnavailable, match="Install the markdown-it extra"):
        transform(prepared, as_xdm("text"))


def test_transform_maps_parser_and_schema_failures(preparation, monkeypatch):
    record, resources, context = preparation
    prepared = MarkdownItProvider().transform(record, resources=resources, context=context)
    with pytest.raises(AdapterExecutionError, match=r"example\.md"):
        transform(prepared, as_xdm("\x00"))
    result = parse_commonmark("text")
    monkeypatch.setattr(
        implementation, "parse_commonmark", lambda *a, **kw: replace(result, xml=b"<wrong/>")
    )
    with pytest.raises(AdapterExecutionError, match="grammar validation"):
        transform(prepared, as_xdm("text"))
    monkeypatch.setattr(
        implementation, "parse_commonmark", lambda *a, **kw: replace(result, xml=b"<unclosed>")
    )
    with pytest.raises(AdapterExecutionError, match="AST validation failed"):
        transform(prepared, as_xdm("text"))


def test_prepared_transform_compiles_once_and_serializes_validation(preparation, monkeypatch):
    record, resources, context = preparation
    real_compile = implementation.relaxng.compile
    first_entered, second_entered, finish = Event(), Event(), Event()
    start_second = Barrier(2)
    seen = []
    compilations = []

    def compile_grammar(*args, **kwargs):
        schema = real_compile(*args, **kwargs)
        compilations.append(schema)

        def validate(source):
            seen.append(source.getvalue())
            if len(seen) == 1:
                first_entered.set()
                assert finish.wait(5)
            else:
                second_entered.set()
            return schema.parse(source)

        return SimpleNamespace(parse=validate)

    def second():
        start_second.wait(5)
        return transform(prepared, as_xdm("second"))

    monkeypatch.setattr(implementation.relaxng, "compile", compile_grammar)
    prepared = MarkdownItProvider().transform(record, resources=resources, context=context)
    with ThreadPoolExecutor(2) as threads:
        first_result = threads.submit(transform, prepared, as_xdm("first"))
        assert first_entered.wait(5)
        second_result = threads.submit(second)
        start_second.wait(5)
        try:
            assert not second_entered.wait(0.1)
        finally:
            finish.set()
        assert first_result.result().xdm[0].root_element.string_value == "first"
        assert second_result.result().xdm[0].root_element.string_value == "second"
    assert len(compilations) == 1
