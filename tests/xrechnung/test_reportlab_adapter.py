"""ReportLab provider: probe scoping, binding evidence, in-process transport.

Renderer fakes exercise lazy loading, transport selection, the authoritative
bound document, and runtime error handling without ReportLab or a prepared
interpreter. The prepared-runner transport is covered in
``test_reportlab_runner.py`` and real rendering in ``test_publication.py``.
"""

from __future__ import annotations

import subprocess
import sys
from importlib.metadata import PackageNotFoundError, entry_points
from types import SimpleNamespace

import pytest

from pyxsd import Document
from pyxsd.catalog import Catalog
from pyxsd.pipeline import AdapterExecutionError, CapabilityUnavailable, FormatRef, Validity
from pyxsd.pipeline.documents import ValidatedXdmView
from pyxsd.pipeline.providers import ProviderExecutionContext
from pyxsd.providers import ProviderRegistry
from pyxsd.xdm import XdmDocument
from pyxsd_catalog.ubl.projections import invoice_facts, selected_invoice_facts
from pyxsd_catalog.xrechnung import presentation
from pyxsd_catalog.xrechnung.adapters import reportlab as rl
from xrechnung.conftest import REPORTLAB_UVX
from xrechnung.fakes import (
    ADAPTER_ID,
    BLANK_COMMENTS,
    BRANDED_COMMENTS,
    BRANDED_HEADER,
    BRANDED_TRAILER,
    CAPABILITY,
    CATALOG_PDF,
    FAKE_INFO,
    PDF_FORMAT,
    PROVIDER_ID,
    RUNNER_MODULE,
    FakeCanvas,
    FakeInfo,
    SupplierNameOverride,
    binding,
    bound_document,
    drop_reportlab,
    extended_schema,
    fake_pdf,
    fake_reportlab,
    grammar_only_schema,
    in_process_transform,
    invoice_root,
    pdf_of,
    provider_context,
    record_stub,
    rich_root,
    run_transform,
    single_root,
    texts_of,
    ubl_document,
)

# ---------------------------------------------------------------------------
# Lazy imports and probe scoping
# ---------------------------------------------------------------------------


def test_family_modules_import_without_optional_dependencies(tmp_path):
    completed = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            (
                "import importlib, sys\n"
                "optional = {'reportlab', 'weasyprint', 'html5lib'}\n"
                "for name in (\n"
                "    'pyxsd_catalog.xrechnung',\n"
                "    'pyxsd_catalog.xrechnung.presentation',\n"
                "    'pyxsd_catalog.xrechnung.adapters',\n"
                "    'pyxsd_catalog.xrechnung.adapters.reportlab',\n"
                "    'pyxsd_catalog.xrechnung.runners',\n"
                f"    {RUNNER_MODULE!r},\n"
                "):\n"
                "    importlib.import_module(name)\n"
                "rl = importlib.import_module('pyxsd_catalog.xrechnung.adapters.reportlab')\n"
                "rl.provider()\n"
                "loaded = optional & set(sys.modules)\n"
                "assert not loaded, loaded\n"
            ),
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr


def test_provider_is_loaded_from_the_installed_entry_point(catalog: Catalog):
    record = catalog.get(PROVIDER_ID)
    assert record.distribution == "pyxsd-catalog"
    assert record.entry_point == "xrechnung-reportlab"
    (point,) = [
        point
        for point in entry_points(group="pyxsd.providers")
        if point.dist is not None
        and point.dist.name == record.distribution
        and point.name == record.entry_point
    ]
    assert point.value == "pyxsd_catalog.xrechnung.adapters.reportlab:provider"
    assert point.load() is rl.provider is rl.ReportLabProvider
    registry = ProviderRegistry(catalog=catalog)
    discovered = [entry.name for entry in registry.discover()]
    assert discovered.count(record.entry_point) == 1
    adapter = registry.adapter(record)
    assert type(adapter) is rl.ReportLabProvider
    assert callable(adapter.transform)
    assert callable(adapter.probe)
    assert callable(adapter.supports_transport)
    assert rl.__all__ == [
        "ReportLabProvider",
        "ReportLabRunnerTransform",
        "ReportLabTransform",
        "provider",
    ]


def test_probe_scopes_to_reportlab_and_never_imports_other_renderers(catalog: Catalog):
    registry = ProviderRegistry(catalog=catalog)
    for name in [
        item
        for item in sys.modules
        if item.split(".")[0] in ("reportlab", "weasyprint", "html5lib")
    ]:
        sys.modules.pop(name, None)
    before = set(sys.modules)
    probe = registry.probe(PROVIDER_ID)
    added = set(sys.modules) - before
    assert probe.provider_id == catalog.get(PROVIDER_ID).id
    assert probe.available
    assert probe.capabilities == frozenset({CAPABILITY})
    assert probe.observed_name == "ReportLab"
    assert probe.observed_version
    assert probe.details["reason"] == "available"
    assert probe.details["entry_point"].startswith("xrechnung-reportlab = ")
    assert probe.remediation is None
    assert "reportlab" in added
    # Probing loads ReportLab (and the standard library it needs) and no other
    # optional backend or unrelated catalog adapter.
    for name in added:
        assert name.split(".")[0] not in ("weasyprint", "html5lib"), name
        if name.startswith("pyxsd_catalog."):
            assert name.startswith("pyxsd_catalog.xrechnung"), name


def test_unavailable_probe_names_the_extra_and_blocks_in_process(monkeypatch):
    drop_reportlab(monkeypatch)
    provider = rl.provider()
    probe = provider.probe(provider_context())
    assert not probe.available
    assert not probe.capabilities
    assert probe.observed_name is None
    assert probe.observed_version is None
    assert probe.remediation is not None
    assert probe.remediation.adapter_id == ADAPTER_ID
    assert probe.remediation.capabilities == (CAPABILITY,)
    assert "pyxsd-catalog[reportlab]" in probe.remediation.summary
    assert REPORTLAB_UVX in probe.remediation.summary
    assert "ModuleNotFoundError" in probe.details["error"]
    assert provider.supports_transport("in-process", None) is False
    with pytest.raises(CapabilityUnavailable) as caught:
        provider.transform(record_stub(), resources={}, context=ProviderExecutionContext())
    assert caught.value.capabilities == (CAPABILITY,)
    assert caught.value.remediation.adapter_id == ADAPTER_ID
    assert "pyxsd-catalog[reportlab]" in str(caught.value)
    assert isinstance(caught.value.__cause__, ImportError)


def test_unavailable_probe_reports_a_broken_native_library(monkeypatch):
    error = OSError("native library missing")

    def load():
        raise error

    monkeypatch.setattr(rl, "_load_reportlab", load)
    provider = rl.provider()
    probe = provider.probe(provider_context())
    assert not probe.available
    assert "OSError: native library missing" in probe.details["error"]
    assert "pyxsd-catalog[reportlab]" in probe.remediation.summary
    with pytest.raises(CapabilityUnavailable) as caught:
        provider.transform(record_stub(), resources={}, context=ProviderExecutionContext())
    assert caught.value.__cause__ is error


def test_available_probe_reads_the_distribution_version(monkeypatch):
    renderer, _state = fake_reportlab()
    monkeypatch.setattr(rl, "_load_reportlab", lambda: renderer)
    seen = []

    def fake_version(name):
        seen.append(name)
        return "4.2.5"

    monkeypatch.setattr(rl, "version", fake_version)
    probe = rl.provider().probe(provider_context())
    assert probe.available
    assert probe.capabilities == {CAPABILITY}
    assert (probe.observed_name, probe.observed_version) == ("ReportLab", "4.2.5")
    assert probe.remediation is None
    assert seen == ["reportlab"]

    def missing_version(name):
        raise PackageNotFoundError(name)

    monkeypatch.setattr(rl, "version", missing_version)
    probe = rl.provider().probe(provider_context())
    assert probe.available
    assert (probe.observed_name, probe.observed_version) == ("ReportLab", None)


def test_loader_imports_the_reportlab_submodules(monkeypatch):
    renderer, _state = fake_reportlab()
    modules = {
        "reportlab.lib.colors": SimpleNamespace(HexColor=renderer.colors.HexColor),
        "reportlab.lib.enums": SimpleNamespace(TA_LEFT=renderer.ta_left),
        "reportlab.lib.pagesizes": SimpleNamespace(A4=renderer.a4),
        "reportlab.lib.styles": SimpleNamespace(
            ParagraphStyle=renderer.paragraph_style, getSampleStyleSheet=renderer.sample_styles
        ),
        "reportlab.platypus": SimpleNamespace(
            Paragraph=renderer.paragraph,
            SimpleDocTemplate=renderer.simple_doc_template,
            Spacer=renderer.spacer,
            Table=renderer.table,
            TableStyle=renderer.table_style,
        ),
        "reportlab.lib.units": SimpleNamespace(mm=renderer.mm),
        "reportlab.pdfgen.canvas": SimpleNamespace(Canvas=renderer.canvas),
        "reportlab.pdfbase.pdfdoc": renderer.pdfdoc,
    }
    seen = []
    monkeypatch.setattr(
        presentation, "import_module", lambda name: seen.append(name) or modules[name]
    )
    loaded = presentation._load_reportlab()
    assert rl._load_reportlab is presentation._load_reportlab
    assert loaded.colors is modules["reportlab.lib.colors"]
    assert (loaded.ta_left, loaded.a4, loaded.mm) == ("LEFT", "A4", 2)
    assert loaded.paragraph_style is renderer.paragraph_style
    assert loaded.sample_styles is renderer.sample_styles
    assert loaded.paragraph is renderer.paragraph
    assert loaded.simple_doc_template is renderer.simple_doc_template
    assert loaded.spacer is renderer.spacer
    assert loaded.table is renderer.table
    assert loaded.table_style is renderer.table_style
    assert loaded.canvas is renderer.canvas
    assert issubclass(loaded.canvas, FakeCanvas)
    assert loaded.pdfdoc is renderer.pdfdoc
    assert loaded.pdfdoc.PDFInfo is FakeInfo
    assert seen == [
        "reportlab.lib.colors",
        "reportlab.lib.enums",
        "reportlab.lib.pagesizes",
        "reportlab.lib.styles",
        "reportlab.platypus",
        "reportlab.lib.units",
        "reportlab.pdfgen.canvas",
        "reportlab.pdfbase.pdfdoc",
    ]


@pytest.mark.parametrize(
    ("transport", "supported"),
    [
        ("in-process", True),
        ("cli", False),
        ("runner", False),
        ("http", False),
        ("", False),
        ("runner ", False),
    ],
)
def test_supports_transport_matrix(monkeypatch, transport, supported):
    monkeypatch.setattr(rl, "find_spec", lambda name: object())
    provider = rl.provider()
    assert provider.supports_transport(transport, None) is supported
    assert provider.supports_transport(transport, object()) is supported
    monkeypatch.setattr(rl, "find_spec", lambda name: None)
    assert provider.supports_transport(transport, None) is False


def test_supports_in_process_tolerates_a_broken_find_spec(monkeypatch):
    def broken(name):
        raise ValueError("spec is None")

    monkeypatch.setattr(rl, "find_spec", broken)
    assert rl.provider().supports_transport("in-process", None) is False

    def missing(name):
        raise ImportError(name)

    monkeypatch.setattr(rl, "find_spec", missing)
    assert rl.provider().supports_transport("in-process", None) is False


def test_runner_availability_needs_a_configured_absolute_interpreter(monkeypatch, tmp_path):
    probed = []
    monkeypatch.setattr(rl, "_probe_runner", lambda python: probed.append(python) or True)
    monkeypatch.delenv("PYXSD_RUNNER_PYTHON", raising=False)
    provider = rl.provider()
    for context in (None, object(), {}, SimpleNamespace(paths=None, environment=None)):
        assert provider.supports_transport("runner", None, context) is False
    assert probed == []
    relative = tmp_path / "relative" / "python"
    for context in (
        {"paths": {"runner-python": "relative/python"}},
        {"paths": {"runner-python": 7}},
        {"paths": {"runner-python": ""}},
        {"paths": {"runner-python": None}, "environment": {}},
        {"environment": {"PYXSD_RUNNER_PYTHON": "relative/python"}},
        {"environment": {"PYXSD_RUNNER_PYTHON": ""}},
        {"environment": {"PYXSD_RUNNER_PYTHON": relative}},
    ):
        assert provider.supports_transport("runner", None, context) is False
    assert probed == []

    assert (
        provider.supports_transport("runner", None, {"paths": {"runner-python": sys.executable}})
        is True
    )
    assert probed == [sys.executable]
    assert (
        provider.supports_transport(
            "runner", None, {"environment": {"PYXSD_RUNNER_PYTHON": sys.executable}}
        )
        is True
    )
    assert (
        provider.supports_transport(
            "runner",
            None,
            SimpleNamespace(paths={"runner-python": sys.executable}, environment={}),
        )
        is True
    )
    assert (
        provider.supports_transport(
            "runner", None, provider_context(paths={"runner-python": sys.executable})
        )
        is True
    )

    monkeypatch.setenv("PYXSD_RUNNER_PYTHON", sys.executable)
    assert provider.supports_transport("runner", None) is True
    assert provider.supports_transport("runner", None, {"environment": {}}) is True
    assert provider.supports_transport("runner", None, ProviderExecutionContext()) is True
    # A configured path wins over the environment, even when it is unusable.
    assert (
        provider.supports_transport(
            "runner",
            None,
            {
                "paths": {"runner-python": "relative/python"},
                "environment": {"PYXSD_RUNNER_PYTHON": sys.executable},
            },
        )
        is False
    )
    assert (
        provider.supports_transport(
            "runner",
            None,
            {
                "paths": {"runner-python": sys.executable},
                "environment": {"PYXSD_RUNNER_PYTHON": str(tmp_path / "other")},
            },
        )
        is True
    )
    assert probed.count(sys.executable) == 8
    assert str(tmp_path / "other") not in probed


# ---------------------------------------------------------------------------
# The authoritative bound document and the in-process transport
# ---------------------------------------------------------------------------


def test_renders_a_rich_invoice_to_pdf_bytes(monkeypatch):
    renderer, state = fake_reportlab()
    transform = in_process_transform(monkeypatch, renderer=renderer)
    document = ubl_document()
    result = run_transform(
        transform,
        document,
        bindings={"ubl": binding(bound_document(rich_root(), schema=grammar_only_schema()))},
        action_id="render",
    )
    assert pdf_of(result) == fake_pdf()
    assert result.format == PDF_FORMAT
    assert result.provenance.parents == (document.provenance,)
    assert result.provenance.action_id == "render"
    assert transform.adapter_id == ADAPTER_ID
    assert transform.config_digest is None
    (template,) = state["templates"]
    assert template.kwargs["title"] == "Invoice INV-42"
    assert template.kwargs["pagesize"] == "A4"
    assert template.kwargs["subject"] == "Server-side invoice rendering"
    cells = [cell for table in state["tables"] for row in table.rows for cell in row]
    assert "336.90 EUR" in cells
    text = texts_of(state)
    assert "Invoice INV-42" in text
    assert "Supplier GmbH" in text
    assert "Customer AG" in text
    assert "first note" in text
    assert len(state["tables"]) == 5


def test_renders_a_minimal_invoice(monkeypatch):
    renderer, state = fake_reportlab()
    transform = in_process_transform(monkeypatch, renderer=renderer)
    run_transform(transform, ubl_document(), bindings={"ubl": binding(bound_document({}))})
    (template,) = state["templates"]
    assert template.kwargs["title"] == "Invoice"
    assert "Invoice" in texts_of(state)
    line_tables = [table for table in state["tables"] if table.rows and table.rows[0][0] == "Line"]
    assert len(line_tables) == 1
    assert line_tables[0].rows[-1][1] == "No invoice lines in this document."
    assert len(state["tables"]) == 3


def test_renders_single_form_invoice_cells(monkeypatch):
    renderer, state = fake_reportlab()
    transform = in_process_transform(monkeypatch, renderer=renderer)
    run_transform(
        transform, ubl_document(), bindings={"ubl": binding(bound_document(single_root()))}
    )
    assert "only note" in texts_of(state)
    cells = [cell for table in state["tables"] for row in table.rows for cell in row]
    assert "\u2014 HUR" in cells


def test_binding_evidence_must_be_the_bound_invoice_document(monkeypatch):
    transform = in_process_transform(monkeypatch)
    document = ubl_document()
    for bindings in ({}, {"ubl": binding("not a document")}, {"ubl": binding(None)}):
        with pytest.raises(AdapterExecutionError) as caught:
            run_transform(transform, document, bindings=bindings)
        assert "'ubl'" in str(caught.value)
        assert caught.value.reason == "view"
        assert caught.value.adapter_id == ADAPTER_ID

    checked = bound_document(invoice_root(), schema=grammar_only_schema())
    other = bound_document(invoice_root(), schema=grammar_only_schema())
    tree = XdmDocument.parse(b"<Invoice/>").root_element
    for view in (
        None,
        ValidatedXdmView("ubl-xsd", tree, document.provenance),
        ValidatedXdmView(
            "ubl-xsd", tree, document.provenance, schema_pool=checked.schema, checked_document=other
        ),
        ValidatedXdmView(
            "ubl-xsd", tree, document.provenance, schema_pool=other.schema, checked_document=checked
        ),
    ):
        with pytest.raises(
            AdapterExecutionError, match="foreign to the ubl binding view"
        ) as caught:
            run_transform(
                transform,
                document,
                bindings={
                    "ubl": binding(checked.root, validated_view=view, bound_document=checked)
                },
            )
        assert caught.value.reason == "view"

    # Evidence that belongs to the binding's own view renders without a reparse.
    view = ValidatedXdmView(
        "ubl-xsd", tree, document.provenance, schema_pool=checked.schema, checked_document=checked
    )
    result = run_transform(
        transform,
        document,
        bindings={"ubl": binding(checked.root, validated_view=view, bound_document=checked)},
    )
    assert pdf_of(result) == fake_pdf()

    # The binding's own validity and the document's report are both checked.
    with pytest.raises(AdapterExecutionError, match="cannot render an invalid invoice") as caught:
        run_transform(
            transform, document, bindings={"ubl": binding(checked, validity=Validity.INVALID)}
        )
    assert caught.value.reason == "conversion"
    monkeypatch.setattr(Document, "is_valid", property(lambda self: False))
    with pytest.raises(AdapterExecutionError, match="cannot render an invalid invoice") as caught:
        run_transform(transform, document, bindings={"ubl": binding(checked)})
    assert caught.value.reason == "conversion"


def test_projection_failures_are_operational_errors(monkeypatch):
    transform = in_process_transform(monkeypatch)
    broken = bound_document(invoice_root())

    def explode(typed=False, _root=None):
        raise RuntimeError("facts exploded")

    broken.to_dict = explode  # type: ignore[method-assign]
    with pytest.raises(AdapterExecutionError, match="ReportLab could not render PDF") as caught:
        run_transform(transform, ubl_document(), bindings={"ubl": binding(broken)})
    assert caught.value.reason == "conversion"
    assert isinstance(caught.value.__cause__, RuntimeError)


def test_selected_methods_win_when_the_schema_binds_them(monkeypatch):
    renderer, state = fake_reportlab()
    transform = in_process_transform(monkeypatch, renderer=renderer)
    overridden = bound_document(
        rich_root(), schema=extended_schema(SupplierNameOverride), root_type=SupplierNameOverride
    )
    result = run_transform(transform, ubl_document(), bindings={"ubl": binding(overridden)})
    assert pdf_of(result) == fake_pdf()
    assert overridden.root.calls == [
        "invoice_parties",
        "monetary_total",
        "tax_subtotals",
        "invoice_lines",
    ]
    assert invoice_facts(overridden)["supplier"]["name"] == "Supplier GmbH"
    assert selected_invoice_facts(overridden)["supplier"]["name"] == "Overridden Seller"
    text = texts_of(state)
    assert "Overridden Seller" in text
    assert "Supplier GmbH" not in text
    assert "Customer AG" in text

    renderer, state = fake_reportlab()
    transform = in_process_transform(monkeypatch, renderer=renderer)
    grammar_only = bound_document(
        rich_root(), schema=grammar_only_schema(), root_type=SupplierNameOverride
    )
    run_transform(transform, ubl_document(), bindings={"ubl": binding(grammar_only)})
    assert grammar_only.root.calls == []
    assert "Supplier GmbH" in texts_of(state)
    assert "Overridden Seller" not in texts_of(state)

    # An unrelated mixin in the snapshot never selects the methods.
    renderer, state = fake_reportlab()
    transform = in_process_transform(monkeypatch, renderer=renderer)
    unrelated = bound_document(rich_root(), schema=extended_schema(type("Unrelated", (), {})))
    run_transform(transform, ubl_document(), bindings={"ubl": binding(unrelated)})
    assert "Supplier GmbH" in texts_of(state)


def test_presentation_helpers_format_exact_lexical_values():
    assert presentation.money(None) == "\u2014"
    assert presentation.money("336.9") == "336.90"
    assert presentation.percent(None) == "\u2014"
    assert presentation.percent("19.0") == "19"
    assert presentation.percent("7.5") == "7.5"
    assert presentation.__all__ == [
        "money",
        "percent",
        "render_facts_pdf_bytes",
        "render_pdf_bytes",
    ]


def test_public_render_helpers_share_the_transform_layout(monkeypatch):
    renderer, _state = fake_reportlab()
    monkeypatch.setattr(presentation, "_load_reportlab", lambda: renderer)
    document = bound_document(invoice_root())
    direct = presentation.render_pdf_bytes(document)
    assert direct == fake_pdf()
    facts = invoice_facts(document)
    assert facts["totals"]["payable"] == "336.9"
    assert presentation.render_facts_pdf_bytes(facts) == direct
    transform = rl.ReportLabTransform(renderer=renderer)
    result = run_transform(transform, ubl_document(), bindings={"ubl": binding(document)})
    assert pdf_of(result) == direct
    assert result.format == PDF_FORMAT
    assert transform.output_format == PDF_FORMAT
    assert rl._render_facts_pdf_bytes is presentation._render_facts_pdf_bytes


def test_render_failure_is_an_adapter_error(monkeypatch):
    error = RuntimeError("platypus boom")
    renderer, _state = fake_reportlab(build_error=error)
    transform = in_process_transform(monkeypatch, renderer=renderer)
    with pytest.raises(AdapterExecutionError, match="platypus boom") as caught:
        run_transform(
            transform, ubl_document(), bindings={"ubl": binding(bound_document(rich_root()))}
        )
    assert caught.value.reason == "conversion"
    assert caught.value.__cause__ is error
    assert caught.value.adapter_id == ADAPTER_ID


# ---------------------------------------------------------------------------
# The output belongs to the document, not to the renderer
# ---------------------------------------------------------------------------


def test_layout_hands_the_template_a_document_owned_canvas_maker(monkeypatch):
    renderer, state = fake_reportlab()
    transform = in_process_transform(monkeypatch, renderer=renderer)
    run_transform(transform, ubl_document(), bindings={"ubl": binding(bound_document(rich_root()))})
    (template,) = state["templates"]
    (canvas,) = state["canvases"]
    # The template received a canvas maker of the renderer's own canvas class
    # and built the document on the canvas it made.
    assert issubclass(template.canvasmaker, renderer.canvas)
    assert template.canvasmaker is not renderer.canvas
    assert template.canvas is canvas
    assert canvas.filename is template.filename
    assert canvas.kwargs == {"pagesize": "A4"}
    # The template applied its document arguments through the ordinary
    # setters; the renderer's own information dictionary would then carry
    # every default entry, while the document's dictionary keeps only the
    # title and subject the layout set.
    info = canvas._doc.info
    assert isinstance(info, renderer.pdfdoc.PDFInfo)
    assert type(info) is not renderer.pdfdoc.PDFInfo
    # The template's document arguments arrived through the ordinary setters
    # together with the renderer's placeholder defaults, yet only the
    # document's own title and subject are written.
    assert (info.title, info.subject) == ("Invoice INV-42", "Server-side invoice rendering")
    assert info.author == "(anonymous)"
    assert info.creator == "(unspecified)"
    assert info.producer == "ReportLab PDF Library - (opensource)"
    assert info.keywords == ""
    assert info.format(None) == FAKE_INFO


def test_layout_blanks_the_renderer_comment_lines_without_moving_a_byte(monkeypatch):
    renderer, _state = fake_reportlab()
    transform = in_process_transform(monkeypatch, renderer=renderer)
    result = run_transform(
        transform, ubl_document(), bindings={"ubl": binding(bound_document(rich_root()))}
    )
    pdf = pdf_of(result)
    assert pdf == fake_pdf()
    assert b"reportlab" not in pdf.lower()
    # The document the fake template wrote, with its branded comments, has the
    # same length: comment text was replaced in place, so no offset after the
    # header comment moved.
    branded = fake_pdf(FAKE_INFO, BRANDED_COMMENTS)
    assert len(pdf) == len(branded)
    assert pdf.splitlines()[1:] == [*BLANK_COMMENTS, *FAKE_INFO.splitlines(), b"trailer", b"%%EOF"]


@pytest.mark.parametrize(
    "comments",
    [
        (),
        (BRANDED_HEADER,),
        (BRANDED_TRAILER,),
        (BRANDED_HEADER, BRANDED_HEADER, BRANDED_TRAILER),
        (BRANDED_HEADER, BRANDED_TRAILER, BRANDED_TRAILER),
    ],
    ids=["none", "no-trailer", "no-header", "repeated-header", "repeated-trailer"],
)
def test_layout_fails_closed_unless_each_renderer_comment_appears_once(monkeypatch, comments):
    renderer, _state = fake_reportlab(comments=comments)
    transform = in_process_transform(monkeypatch, renderer=renderer)
    with pytest.raises(AdapterExecutionError, match="ReportLab could not render PDF") as caught:
        run_transform(
            transform, ubl_document(), bindings={"ubl": binding(bound_document(rich_root()))}
        )
    assert caught.value.reason == "conversion"
    assert caught.value.adapter_id == ADAPTER_ID
    assert isinstance(caught.value.__cause__, RuntimeError)
    assert "comment" in str(caught.value.__cause__)


@pytest.mark.parametrize(
    "target",
    [
        FormatRef("application/zip", representation="binary"),
        FormatRef("application/pdf", representation="xdm-document"),
    ],
    ids=["other-media-type", "other-representation"],
)
def test_rejects_a_non_pdf_target(monkeypatch, target):
    renderer, _state = fake_reportlab()
    monkeypatch.setattr(rl, "_load_reportlab", lambda: renderer)
    with pytest.raises(AdapterExecutionError, match="PDF output format") as caught:
        rl.provider().transform(
            record_stub(), resources={}, context=ProviderExecutionContext(output_format=target)
        )
    assert caught.value.reason == "shape"
    assert caught.value.adapter_id == ADAPTER_ID


def test_honours_a_custom_pdf_target(monkeypatch):
    transform = in_process_transform(
        monkeypatch, context=ProviderExecutionContext(output_format=CATALOG_PDF)
    )
    result = run_transform(transform, ubl_document(), bindings={"ubl": binding(bound_document({}))})
    assert result.format is CATALOG_PDF


@pytest.mark.parametrize("transport", ["cli", "http", "bogus"])
def test_rejects_unsupported_transport_without_conversion(monkeypatch, transport):
    renderer, _state = fake_reportlab()
    monkeypatch.setattr(rl, "_load_reportlab", lambda: renderer)
    context = ProviderExecutionContext(transport=transport)
    with pytest.raises(CapabilityUnavailable) as caught:
        rl.provider().transform(record_stub(), resources={}, context=context)
    assert caught.value.capabilities == (CAPABILITY,)
    assert f"transport {transport!r} is unavailable for ReportLab" in str(caught.value)
    assert "pyxsd-catalog[reportlab]" in caught.value.remediation.summary


def test_rejects_runner_transport_without_a_configured_interpreter(monkeypatch):
    renderer, _state = fake_reportlab()
    monkeypatch.setattr(rl, "_load_reportlab", lambda: renderer)
    for context in (
        ProviderExecutionContext(transport="runner"),
        ProviderExecutionContext(transport="runner", paths={"runner-python": "relative/python"}),
        ProviderExecutionContext(transport="runner", environment={"PYXSD_RUNNER_PYTHON": ""}),
    ):
        with pytest.raises(CapabilityUnavailable) as caught:
            rl.provider().transform(record_stub(), resources={}, context=context)
        assert "Configure a prepared Python interpreter" in str(caught.value)
        assert REPORTLAB_UVX in str(caught.value)
        assert caught.value.remediation.configuration_keys == ("provider_paths", "environment")
