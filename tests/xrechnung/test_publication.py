"""Real XRechnung proof: native validation, the ReportLab formula route, locks.

All runs use the installed catalog, the verified upstream archives, and the
real ReportLab renderer. This module never skips: a missing renderer or pinned
asset fails the shared fixtures outright. After the session store is provisioned
explicitly, every request is denied, so each route execution is offline against
verified bytes. One route execution re-runs the EN 16931 and XRechnung
Schematron rules and takes on the order of a minute; module fixtures share each
execution across tests. Every ReportLab PDF, in-process and through the real
prepared interpreter, must carry only the invoice's own title and subject and
no renderer information or comment in its metadata, raw bytes, or pages.

The formula returns the direct ReportLab edge and the discovered
UBL invoice -> XHTML -> package -> PDF candidates side by side. Shared
XHTML composition and WeasyPrint carry the invoice's embedded print
rules through to PDF.
"""

from __future__ import annotations

import base64
import importlib.util
import io
import json
import os
import runpy
import shutil
import socket
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from xml.etree import ElementTree as ET

import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader

from pyxsd import ExtensionPolicy, Extensions, HttpClientTransport, LexicalValue, Schema, operation
from pyxsd.catalog import (
    CatalogLock,
    CatalogResourcePolicy,
    FetchMode,
    FormulaPreflight,
    RequirementRecord,
    ResourceCache,
    ResourceLimits,
    VerifiedResourceStore,
    build_bundle,
    import_bundle,
    resolve_formula,
)
from pyxsd.pipeline import (
    AdapterContext,
    BindingView,
    DocumentProvenance,
    GateNode,
    GroupMode,
    GroupNode,
    SourceRef,
    TransformInput,
    TransformNode,
    ValidateNode,
    Validity,
)
from pyxsd.pipeline.documents import ValidatedXdmView
from pyxsd.pipeline.routes import RoutePlanningError
from pyxsd.pipeline.xslt import XsltProvider
from pyxsd.providers import ProviderRegistry
from pyxsd.resource_policy import ResourceData
from pyxsd.schematron.model import SchematronReport
from pyxsd.validation import ValidationReport as NativeDocumentReport
from pyxsd.xdm.nodes import XdmDocument
from pyxsd.xslt import SerializationParameters, encode_xdm
from pyxsd_catalog import release
from pyxsd_catalog.ubl.invoice import InvoiceMixin
from pyxsd_catalog.ubl.projections import invoice_facts, selected_invoice_facts
from pyxsd_catalog.xrechnung.adapters import reportlab as rl
from xrechnung.conftest import (
    EN16931_RESOURCE,
    FORMULA,
    NS,
    PDF_FORMAT,
    REPORTLAB_PROVIDER,
    REPORTLAB_TRANSFORM,
    SAMPLE_RESOURCE,
    STORE_LIMITS,
    UBL_FORMAT,
    UBL_SCHEMA,
    VALIDATION_ACTIONS,
    VALIDATION_RESOURCES,
    XHTML_RESOURCES_TRANSFORM,
    XHTML_TRANSFORM,
    XRECHNUNG_RESOURCE,
    XSL_RESOURCE,
    XSLT_PROVIDER,
    assert_document_owned_pdf,
    invalid_invoice,
    invoice_document,
    make_pipeline,
    offline_policy,
    pdf_bytes,
    pdf_text,
    remote_policy,
)

XHTML_PDF_TRANSFORM = f"{NS}/transform/xhtml-pdf@1"
DEFAULT_CSS_RESOURCE = f"{NS}/resource/xhtml-package-css@1"
ROOT = Path(__file__).resolve().parents[2]
# The KoSIT sample's ``cbc:ID`` is 123456XX, so the document owns this title.
SAMPLE_TITLE = "Invoice 123456XX"

CBC = "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"
CAC = "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
UBL_NS = "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
GATES = ("invoice-valid", "invoice-valid.2", "invoice-valid.3")
METHOD_NAMES = ("invoice_parties", "monetary_total", "tax_subtotals", "invoice_lines")


@pytest.fixture(scope="module", autouse=True)
def no_network(store: VerifiedResourceStore):
    def deny_fetch(self: object, url: str, *, limits: object) -> object:
        raise AssertionError(f"network fetch attempted: {url}")

    def deny_dns(*args: object, **kwargs: object) -> object:
        raise AssertionError("DNS resolution attempted")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(HttpClientTransport, "fetch", deny_fetch)
        patch.setattr(socket, "getaddrinfo", deny_dns)
        yield


def _chain(candidate):
    return [str(step.transform_id) for step in candidate.steps]


def reportlab_candidate(routes):
    """The one candidate whose single step is the ReportLab edge."""
    (candidate,) = [
        route
        for route in (*routes.available, *routes.blocked)
        if _chain(route) == [REPORTLAB_TRANSFORM]
    ]
    return candidate


def xhtml_candidates(routes):
    """The discovered UBL invoice -> XHTML -> package -> PDF candidates."""
    return [
        route
        for route in (*routes.available, *routes.blocked)
        if _chain(route)[-1] == XHTML_PDF_TRANSFORM
    ]


def assert_xhtml_candidates(routes):
    """Every XHTML candidate leaves through the XSLT edge and the shared PDF edge."""
    candidates = xhtml_candidates(routes)
    chains = {tuple(_chain(route)) for route in candidates}
    assert chains == {(XHTML_TRANSFORM, XHTML_RESOURCES_TRANSFORM, XHTML_PDF_TRANSFORM)}, chains
    # WeasyPrint availability is a property of the shared edge, not of this
    # family: its candidates are available when the extra is installed and
    # blocked with their own setup guidance otherwise.
    expected = "available" if importlib.util.find_spec("weasyprint") is not None else "blocked"
    assert all(route.status == expected for route in candidates), [
        (route.status, [item.summary for item in route.remediation]) for route in candidates
    ]
    for route in candidates:
        assert route.eligibility == "eligible"
        if route.status == "blocked":
            assert any("weasyprint" in item.summary.lower() for item in route.remediation)
    return candidates


def run_formula(pipeline, document, **options):
    """List the formula routes and execute the available ReportLab candidate."""
    routes = pipeline.routes(document, PDF_FORMAT, source=UBL_FORMAT, formula=FORMULA, **options)
    candidate = reportlab_candidate(routes)
    assert candidate.eligibility == "eligible"
    assert len(routes.available) + len(routes.blocked) == 2
    assert candidate.status == "available", [item.remediation for item in candidate.remediation]
    assert len(candidate.steps) == 1
    for other in assert_xhtml_candidates(routes):
        assert other.formula_id == FORMULA
        assert other.gates == GATES
    result = pipeline.run_route(candidate, document)
    return SimpleNamespace(
        pipeline=pipeline, document=document, candidate=candidate, result=result, routes=routes
    )


@pytest.fixture(scope="module")
def direct_run(catalog, store, sample_xml, no_network):
    """One real in-process ReportLab route execution over the validated sample."""
    return run_formula(make_pipeline(catalog, store), invoice_document(sample_xml))


@pytest.fixture(scope="module")
def invalid_run(catalog, store, sample_xml, no_network):
    """The same route over an invoice that breaks an EN 16931 calculation rule."""
    invoice = invoice_document(invalid_invoice(sample_xml))
    with (
        mock.patch.object(
            rl, "invoice_facts", side_effect=AssertionError("projected an invalid invoice")
        ),
        mock.patch.object(
            rl, "_render_facts_pdf_bytes", side_effect=AssertionError("rendered an invalid invoice")
        ),
    ):
        return run_formula(make_pipeline(catalog, store), invoice)


@pytest.fixture(scope="module")
def selected_run(granted_catalog, store, sample_xml, no_network):
    """The route with the declared UBL methods selected under a host grant."""
    return run_formula(
        make_pipeline(granted_catalog, store),
        invoice_document(sample_xml),
        extension_policy=ExtensionPolicy(collections="defaults"),
    )


@pytest.fixture(scope="module")
def runner_run(catalog, store, sample_xml, no_network):
    """The route through the real prepared interpreter.

    ReportLab is forced unavailable in this process so transport selection
    picks the configured runner; the profile still validates in-process.
    """
    providers = ProviderRegistry(catalog=catalog)
    providers.register(catalog.get(XSLT_PROVIDER), XsltProvider)
    providers.configure(REPORTLAB_PROVIDER, paths={"runner-python": sys.executable})
    with mock.patch.object(rl, "find_spec", lambda name: None):
        run = run_formula(
            make_pipeline(catalog, store, providers=providers), invoice_document(sample_xml)
        )
    assert run.candidate.transport == "runner"
    return run


# ---------------------------------------------------------------------------
# 1. Pinned validation sources and the selected closure
# ---------------------------------------------------------------------------


def test_en16931_resource_uses_native_five_include_source(catalog, store):
    record = catalog.get(EN16931_RESOURCE)
    assert record.archive_entry == "schematron/EN16931-UBL-validation.sch"
    assert record.entry_sha256 == "210bcd857ff342841e341b6e27ab9b0bb806e2a2ae4235451d57bc8ab541f75a"
    source = store.cached(record, provenance=record.provenance, authorize=lambda _r, _o: None)
    assert source is not None and source.digest == record.entry_sha256
    assert [origin.chain[0] for origin in source.origins] == [record.url]
    assert source.final_url == source.origins[0].chain[-1]
    root = ET.fromstring(source.read_bytes())
    assert [
        include.attrib["href"]
        for include in root.findall("{http://purl.oclc.org/dsdl/schematron}include")
    ] == [
        "abstract/EN16931-model.sch",
        "abstract/EN16931-syntax.sch",
        "UBL/EN16931-UBL-model.sch",
        "UBL/EN16931-UBL-syntax.sch",
        "codelist/EN16931-UBL-codes.sch",
    ]
    rules = catalog.get(XRECHNUNG_RESOURCE)
    view = store.cached(rules, provenance=rules.provenance, authorize=lambda _r, _o: None)
    assert view is not None and view.digest == rules.entry_sha256
    assert [origin.chain[0] for origin in view.origins] == [rules.url]
    assert view.final_url == view.origins[0].chain[-1]


def test_session_store_holds_exactly_the_selected_closure(catalog, store):
    for ref in VALIDATION_RESOURCES | {SAMPLE_RESOURCE}:
        assert store.contains(catalog.get(ref)), ref
    for ref in (XSL_RESOURCE, DEFAULT_CSS_RESOURCE):
        assert not store.contains(catalog.get(ref)), ref


# ---------------------------------------------------------------------------
# 1b. The validation members are one direct resource closure
# ---------------------------------------------------------------------------


def test_validation_members_are_reported_as_direct_resources(catalog, store, tmp_path):
    """Preflight names every pinned validation member as a resource.

    No requirement record wraps a resource member. ``describe`` reads nothing
    and (under this module's network denial) performs no network access, each
    route carries its exact closure, and ``check`` verifies the members once
    against the offline store.
    """
    requirements = [
        record for record in catalog.records.values() if isinstance(record, RequirementRecord)
    ]
    assert requirements
    assert {record.kind for record in requirements} == {"executable", "extra", "runner"}
    for removed in (
        f"{NS}/requirement/ubl-invoice-xsd@1",
        f"{NS}/requirement/en16931-validation@1",
        f"{NS}/requirement/xrechnung-validation@1",
    ):
        with pytest.raises(KeyError):
            catalog.get(removed)
    manifests = ROOT / "src" / "pyxsd_catalog" / "xrechnung" / "manifests"
    for path in sorted(manifests.rglob("*.toml")):
        text = path.read_text(encoding="utf-8")
        assert 'kind = "resource"' not in text and 'kind = "data"' not in text, path
    assert "requirements" not in tomllib.loads((manifests / "schema.toml").read_text("utf-8"))
    formula = catalog.get(FORMULA)
    assert formula.requirements == () and dict(formula.resources) == {}
    assert resolve_formula(catalog, FORMULA).requirements == {}

    closure = VALIDATION_RESOURCES
    shared = closure | {XSL_RESOURCE, DEFAULT_CSS_RESOURCE}
    cache = tmp_path / "describe-cache"
    preflight = FormulaPreflight(catalog, VerifiedResourceStore(ResourceCache(cache), STORE_LIMITS))
    described = preflight.describe(FORMULA)
    assert [item.resource_id for item in described.resources] == sorted(shared)
    assert all(
        item.state == "declared" and not item.evidence and not item.instructions
        for item in described.resources
    )
    assert {
        tuple(step.transform_id for step in route.steps): route.resource_ids
        for route in described.routes
    } == {
        (REPORTLAB_TRANSFORM,): tuple(sorted(closure)),
        (XHTML_TRANSFORM, XHTML_RESOURCES_TRANSFORM, XHTML_PDF_TRANSFORM): tuple(sorted(shared)),
    }
    assert all(route.state == "declared" for route in described.routes)
    assert {candidate.requirement_id for candidate in described.candidates} == {
        f"{NS}/requirement/{name}@1"
        for name in (
            "reportlab-python",
            "reportlab-runner",
            "weasyprint-cli",
            "weasyprint-python",
            "weasyprint-runner",
        )
    }
    # ``describe`` reads nothing: the store stays empty.
    assert not [path for path in cache.rglob("*") if path.is_file()]

    checked = FormulaPreflight(catalog, store, policy=offline_policy(catalog, store)).check(FORMULA)
    assert [item.resource_id for item in checked.resources] == sorted(shared)
    assert all(item.state == "available" for item in checked.resources), [
        (item.resource_id, item.state, item.evidence) for item in checked.resources
    ]
    assert {
        tuple(step.transform_id for step in route.steps): route.resource_ids
        for route in checked.routes
    } == {
        (REPORTLAB_TRANSFORM,): tuple(sorted(closure)),
        (XHTML_TRANSFORM, XHTML_RESOURCES_TRANSFORM, XHTML_PDF_TRANSFORM): tuple(sorted(shared)),
    }


# ---------------------------------------------------------------------------
# 2. The formula route is a gated, discovered candidate
# ---------------------------------------------------------------------------


@pytest.mark.ci_group_b
def test_formula_reportlab_route_is_gated_without_an_implementation(direct_run):
    pipeline, document, candidate, _result = (
        direct_run.pipeline,
        direct_run.document,
        direct_run.candidate,
        direct_run.result,
    )
    assert candidate.id.startswith("formula-route-")
    assert candidate.formula_id == FORMULA
    assert [str(step.transform_id) for step in candidate.steps] == [REPORTLAB_TRANSFORM]
    assert [str(step.provider_id) for step in candidate.steps] == [REPORTLAB_PROVIDER]
    assert [str(step.input_format.catalog_id) for step in candidate.steps] == [
        f"{NS}/format/ubl-invoice@1"
    ]
    assert [str(step.output_format.catalog_id) for step in candidate.steps] == [
        f"{NS}/format/pdf@1"
    ]
    assert candidate.step_transports == ("in-process",)
    assert candidate.transport == "in-process"
    assert candidate.gates == GATES
    assert not hasattr(candidate, "implementation_id")
    first = candidate.plan.nodes["route.transform.0"]
    assert isinstance(first, TransformNode)
    assert first.gates == GATES
    nodes = candidate.plan.nodes.values()
    assert tuple(node.action for node in nodes if isinstance(node, GateNode)) == VALIDATION_ACTIONS
    assert {node.id for node in nodes if isinstance(node, ValidateNode)} == set(VALIDATION_ACTIONS)
    assert all(node.mode == GroupMode.ALL for node in nodes if isinstance(node, GroupNode))
    listed = pipeline.routes(document, PDF_FORMAT, source=UBL_FORMAT, formula=FORMULA)
    assert candidate.id in [route.id for route in listed.available]
    for other in assert_xhtml_candidates(listed):
        assert other.id != candidate.id
        assert other.gates == GATES
        assert not hasattr(other, "implementation_id")


@pytest.mark.ci_group_b
def test_the_formula_profile_supplies_the_binding_the_edge_requires(direct_run):
    pipeline, document, candidate, _result = (
        direct_run.pipeline,
        direct_run.document,
        direct_run.candidate,
        direct_run.result,
    )
    # Without the formula's validation profile nothing binds ``ubl``, so the
    # same edge is listed as a blocked candidate with its reason.
    ordinary = pipeline.routes(document, PDF_FORMAT, source=UBL_FORMAT)
    route = reportlab_candidate(ordinary)
    assert route.status == "blocked"
    assert route.formula_id is None
    assert [str(step.transform_id) for step in route.steps] == [REPORTLAB_TRANSFORM]
    assert route.id != candidate.id
    assert route.gates == ()
    assert any("missing required bindings: ubl" in item.summary for item in route.remediation), [
        item.summary for item in route.remediation
    ]
    # The ordinary XHTML candidates need no binding and carry no validation
    # gates: only the formula's profile validates and binds the invoice.
    assert xhtml_candidates(ordinary) and all(
        other.gates == () and other.formula_id is None for other in xhtml_candidates(ordinary)
    )


# ---------------------------------------------------------------------------
# 3. Native validation
# ---------------------------------------------------------------------------


@pytest.mark.ci_group_b
def test_native_validation_runs_all_three_schemas_and_preserves_original(
    direct_run, catalog, sample_xml
):
    document, result = direct_run.document, direct_run.result
    for action_id in VALIDATION_ACTIONS:
        action = result.actions[action_id]
        assert action.status.value == "executed", action_id
        assert action.validity is Validity.VALID, action_id
        assert [r for r in result.native_reports[action_id] if r is not None]
    (xsd_report,) = [r for r in result.native_reports["ubl-xsd"] if r is not None]
    assert isinstance(xsd_report, NativeDocumentReport)
    for action_id in ("en16931", "xrechnung-rules"):
        (report,) = [r for r in result.native_reports[action_id] if r is not None]
        assert isinstance(report, SchematronReport), action_id
    assert result.native_reports["en16931"][0].is_valid is True
    # Strict native verdict retained: the sample trips only the advisory
    # BR-DE-TMP-32 information rule, so the native report is invalid while
    # the profile's explicit advisory policy keeps the action valid.
    xrechnung_report = result.native_reports["xrechnung-rules"][0]
    assert xrechnung_report.is_valid is False
    assert xrechnung_report.failed_assertions
    assert all(
        outcome.flags and all(token in ("warning", "information") for token in outcome.flags)
        for outcome in xrechnung_report.failed_assertions
    )
    assert result.actions["ubl"].status.value == "executed"
    assert result.provenance.adapter_ids.count("pyxsd.schematron") >= 1
    assert result.original_document.xdm is document.xdm
    assert result.final_document.format == PDF_FORMAT
    assert result.validity is Validity.VALID

    root = ET.fromstring(sample_xml)
    payable = root.find(f".//{{{CAC}}}LegalMonetaryTotal/{{{CBC}}}PayableAmount")
    assert payable is not None and payable.text == "336.9"
    assert catalog.get(SAMPLE_RESOURCE).entry_sha256 == (
        "74fb09c609d5fba15a8c543060998d3b92858f56a81fb5b0ed244d6794e498d1"
    )


# ---------------------------------------------------------------------------
# 4. The ReportLab route
# ---------------------------------------------------------------------------


def _assert_clean_pdf(pdf: bytes) -> str:
    assert pdf.startswith(b"%PDF") and len(pdf) > 1000
    reader = PdfReader(io.BytesIO(pdf))
    text = pdf_text(pdf)
    assert "pyxsd" not in str(reader.metadata or {}).lower()
    assert "pyxsd" not in text.lower()
    for page in reader.pages:
        contents = page.get_contents()
        if contents is not None:
            assert b"pyxsd" not in contents.get_data().lower()
    return text


@pytest.mark.ci_group_b
def test_direct_reportlab_route_renders_exact_lexical_values(direct_run):
    result = direct_run.result
    # The in-process render carries only the invoice's own information.
    text = assert_document_owned_pdf(pdf_bytes(result), SAMPLE_TITLE)
    # ReportLab formats the exact lexical "336.9" to two decimals at render time.
    assert "336.90" in text
    assert "[Seller trading name]" in text
    assert "[Buyer name]" in text
    assert "123456XX" in text
    provenance = result.provenance
    assert provenance.formula_id == FORMULA
    assert not hasattr(provenance, "implementation_id")
    assert provenance.transform_ids == (REPORTLAB_TRANSFORM,)
    assert provenance.transport == "in-process"
    assert provenance.step_transports == ("in-process",)
    assert REPORTLAB_TRANSFORM in provenance.adapter_ids
    assert result.final_document.format == PDF_FORMAT
    assert base64.b64decode(result.final_document.xdm[0].lexical) == pdf_bytes(result)
    binding = result.bindings["ubl"]
    assert binding.name == "ubl"
    assert binding.source_action == "ubl-xsd"
    assert binding.bound_document is not None
    assert binding.value is binding.bound_document.root
    assert not hasattr(binding.bound_document.root, "invoice_parties")
    assert binding.validity is Validity.VALID
    assert invoice_facts(binding.bound_document)["totals"]["payable"] == "336.9"


@pytest.mark.ci_group_b
def test_resource_evidence_scopes_to_the_selected_route(direct_run):
    result = direct_run.result
    # The ReportLab edge names no resources of its own: the validation content
    # is pinned by the lock (see below), and nothing from the XHTML path leaks
    # into this route's evidence.
    assert result.provenance.formula_resources == ()
    assert result.provenance.resource_hashes == ()


@pytest.mark.ci_group_c
def test_invalid_invoice_blocks_the_render_without_a_partial_result(invalid_run, catalog):
    document, result = invalid_run.document, invalid_run.result
    assert result.validity is Validity.INVALID
    assert result.actions["en16931"].validity is Validity.INVALID
    assert result.actions["ubl-xsd"].validity is Validity.VALID
    for action_id in VALIDATION_ACTIONS:
        assert result.actions[action_id].status.value == "executed"
        assert result.native_reports[action_id]
    transform_actions = [key for key in result.actions if key.startswith("route.transform")]
    assert transform_actions
    for action_id in transform_actions:
        assert result.actions[action_id].status.value == "blocked", action_id
    # No PDF: the final document is still the original UBL invoice.
    assert result.final_document is document
    assert result.final_document.format == UBL_FORMAT
    assert result.outputs == {}


# ---------------------------------------------------------------------------
# 5. Selected UBL methods
# ---------------------------------------------------------------------------


@pytest.mark.ci_group_c
def test_declared_ubl_methods_reach_the_reportlab_edge(selected_run):
    candidate, result = selected_run.candidate, selected_run.result
    assert candidate.step_transports == ("in-process",)
    assert result.validity is Validity.VALID
    assert result.provenance.transform_ids == (REPORTLAB_TRANSFORM,)
    binding = result.bindings["ubl"]
    document = binding.bound_document
    assert document is not None
    for name in METHOD_NAMES:
        assert callable(getattr(document.root, name, None)), name
    total = document.root.monetary_total()
    assert total[f"{{{CBC}}}PayableAmount"]["$"] == "336.9"
    assert total[f"{{{CBC}}}TaxInclusiveAmount"]["$"] == "336.9"
    facts = selected_invoice_facts(document)
    assert facts["supplier"]["name"] == "[Seller trading name]"
    assert facts["customer"]["name"] == "[Buyer name]"
    assert len(facts["lines"]) == 2
    text = assert_document_owned_pdf(pdf_bytes(result), SAMPLE_TITLE)
    assert "336.90" in text
    assert "[Seller trading name]" in text
    assert "[Buyer name]" in text


class _SupplierNameOverride(InvoiceMixin):
    """A compatible private override of one selected method."""

    __slots__ = ()

    @operation
    def invoice_parties(self) -> LexicalValue:
        parties = {role: dict(subtree) for role, subtree in super().invoice_parties().items()}
        supplier = dict(parties["supplier"])
        party = dict(supplier[f"{{{CAC}}}Party"])
        party[f"{{{CAC}}}PartyName"] = {f"{{{CBC}}}Name": "Overridden Seller"}
        supplier[f"{{{CAC}}}Party"] = party
        parties["supplier"] = supplier
        return parties


def test_private_override_changes_one_fact_only_through_selected_methods(
    granted_catalog, store, sample_xml
):
    assert importlib.util.find_spec("reportlab") is not None
    private = Extensions()
    private.for_type(f"{{{UBL_NS}}}InvoiceType", mixin=_SupplierNameOverride)
    combined = granted_catalog.extensions_for(UBL_SCHEMA, extensions=private)
    source = granted_catalog.schema_source(
        UBL_SCHEMA, resource_policy=offline_policy(granted_catalog, store)
    )
    schema = source.compile(extensions=combined, fresh=True)
    document = schema.parse(io.BytesIO(sample_xml))
    assert document.report.error_count == 0
    spec = next(item for item in combined.describe().operations if item.name == "invoice_parties")
    spec.validate_result(document.root.invoice_parties())

    base = source.compile(extensions="declared", fresh=True).parse(io.BytesIO(sample_xml))
    base_facts = selected_invoice_facts(base)
    overridden = selected_invoice_facts(document)
    assert [key for key in base_facts if overridden[key] != base_facts[key]] == ["supplier"]
    assert overridden["supplier"]["name"] == "Overridden Seller"
    assert base_facts["supplier"]["name"] == "[Seller trading name]"

    tree = XdmDocument.parse(sample_xml)
    provenance = DocumentProvenance(SourceRef("01.01a-INVOICE_ubl.xml"))
    view = ValidatedXdmView(
        "ubl-xsd", tree, provenance, schema_pool=schema, checked_document=document
    )
    binding = BindingView(
        "ubl",
        document.root,
        Validity.VALID,
        "ubl-xsd",
        validated_view=view,
        bound_document=document,
    )
    input_document = invoice_document(sample_xml)
    with mock.patch.object(Schema, "parse", side_effect=AssertionError("reparse forbidden")):
        rendered = rl.ReportLabTransform(renderer=rl._load_reportlab()).transform(
            TransformInput(input_document, {"ubl": binding}, {}), AdapterContext("override")
        )
        runner_rendered = rl.ReportLabRunnerTransform(python=sys.executable).transform(
            TransformInput(input_document, {"ubl": binding}, {}), AdapterContext("override-runner")
        )
    for output in (rendered, runner_rendered):
        text = assert_document_owned_pdf(base64.b64decode(output.xdm[0].lexical), SAMPLE_TITLE)
        assert "Overridden Seller" in text
        assert "[Seller trading name]" not in text
        assert "336.90" in text
    # A grammar-only document binds no methods: canonical facts win.
    grammar = source.compile(fresh=True)
    assert not hasattr(grammar.parse(io.BytesIO(sample_xml)).root, "invoice_parties")
    canonical = grammar.parse(io.BytesIO(sample_xml))
    canonical_view = ValidatedXdmView(
        "ubl-xsd", tree, provenance, schema_pool=grammar, checked_document=canonical
    )
    grammar_binding = BindingView(
        "ubl",
        canonical.root,
        Validity.VALID,
        "ubl-xsd",
        validated_view=canonical_view,
        bound_document=canonical,
    )
    text = pdf_text(
        base64.b64decode(
            rl.ReportLabTransform(renderer=rl._load_reportlab())
            .transform(
                TransformInput(input_document, {"ubl": grammar_binding}, {}),
                AdapterContext("canonical"),
            )
            .xdm[0]
            .lexical
        )
    )
    assert "[Seller trading name]" in text
    assert "Overridden Seller" not in text


# ---------------------------------------------------------------------------
# 6. Prepared runner transport
# ---------------------------------------------------------------------------


@pytest.mark.ci_group_b
def test_prepared_runner_route(direct_run, runner_run):
    inprocess, result = direct_run.candidate, runner_run.result
    candidate = runner_run.candidate
    assert candidate.transport == "runner"
    assert candidate.step_transports == ("runner",)
    assert candidate.gates == inprocess.gates
    assert candidate.formula_id == FORMULA
    assert result.validity is Validity.VALID
    assert result.provenance.transport == "runner"
    assert result.provenance.step_transports == ("runner",)
    assert result.provenance.transform_ids == (REPORTLAB_TRANSFORM,)
    # The prepared interpreter applies the same document-owned information
    # policy as the in-process render.
    text = assert_document_owned_pdf(pdf_bytes(result), SAMPLE_TITLE)
    assert "336.90" in text
    assert pdf_text(pdf_bytes(direct_run.result)) == text


# ---------------------------------------------------------------------------
# 6b. The discovered XHTML route carries the family's print stylesheet
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def xhtml_run(catalog, store, sample_xml, no_network):
    """Execute the independently selected generic XHTML candidate."""
    assert importlib.util.find_spec("weasyprint") is not None, (
        "the real discovered XHTML route needs the WeasyPrint extra in the test environment"
    )
    pipeline = make_pipeline(catalog, store)
    document = invoice_document(sample_xml)
    routes = pipeline.routes(document, PDF_FORMAT, source=UBL_FORMAT, formula=FORMULA)
    (candidate,) = assert_xhtml_candidates(routes)
    result = pipeline.run_route(candidate, document)
    return SimpleNamespace(pipeline=pipeline, document=document, candidate=candidate, result=result)


def test_invoice_formula_requires_lexical_preservation_on_every_edge(catalog):
    assert catalog.get(FORMULA).guarantees == ("valid-invoice",)
    assert catalog.get(FORMULA).preserves == ("lexical-values",)
    for edge in (
        REPORTLAB_TRANSFORM,
        XHTML_TRANSFORM,
        XHTML_RESOURCES_TRANSFORM,
        XHTML_PDF_TRANSFORM,
    ):
        assert "lexical-values" in catalog.get(edge).preserves, edge


def test_discovered_xhtml_route_renders_the_invoice_with_its_print_stylesheet(xhtml_run):
    candidate, result = xhtml_run.candidate, xhtml_run.result
    assert candidate.formula_id == FORMULA
    assert candidate.gates == GATES
    provenance = result.provenance
    assert provenance.transform_ids == (
        XHTML_TRANSFORM,
        XHTML_RESOURCES_TRANSFORM,
        XHTML_PDF_TRANSFORM,
    )
    assert provenance.step_transports == ("in-process", "in-process", "in-process")
    assert XHTML_RESOURCES_TRANSFORM in provenance.adapter_ids
    named = {identity for _name, identity, _digest in provenance.formula_resources}
    assert named == {XSL_RESOURCE, DEFAULT_CSS_RESOURCE}
    assert result.validity is Validity.VALID
    assert result.final_document.format == PDF_FORMAT
    xhtml, package, rendered = [
        action.document for action in result.actions.values() if action.document is not None
    ]
    assert rendered is result.final_document
    parameters = SerializationParameters(method="xml", encoding="UTF-8")
    xhtml_bytes = encode_xdm(xhtml.xdm, parameters)
    packaged_bytes = encode_xdm(package.xdm, parameters)
    ns = {"h": "http://www.w3.org/1999/xhtml"}
    before, after = ET.fromstring(xhtml_bytes), ET.fromstring(packaged_bytes)
    style = before.find("./h:head/h:style", ns)
    assert style is not None and style.text is not None
    assert "@page" in style.text and "#b00020" in style.text
    assert before.findall(".//h:link", ns) == []
    assert after.findtext("./h:head/h:style", namespaces=ns) == style.text
    before_body, after_body = before.find("h:body", ns), after.find("h:body", ns)
    assert before_body is not None and after_body is not None
    assert ET.tostring(before_body) == ET.tostring(after_body)
    assert before.findtext(".//h:tr[@class='grand']/h:td", namespaces=ns) == "336.9 EUR"
    (link,) = after.findall("./h:head/h:link", ns)
    assert link.get("href") == "styles/package.css"
    assert {member.uri for member in package.resources.resources} == {
        "document.xhtml",
        "styles/package.css",
    }
    assert package.resources.get("styles/package.css").media_type == "text/css"
    for data in (xhtml_bytes, packaged_bytes):
        assert b"123456XX" in data
        assert b"styles/invoice.css" not in data and b"pyxsd" not in data.lower()

    pdf = pdf_bytes(result)
    text = _assert_clean_pdf(pdf)
    assert "336.9" in text.split() and "336.90" not in text
    assert "123456XX" in text and "[Buyer name]" in text
    assert "Page 1 of" in text
    assert b"styles/invoice.css" not in pdf
    assert all(marker not in pdf.lower() for marker in (b"weasyprint", b"pyxsd", b"/producer"))
    reader = PdfReader(io.BytesIO(pdf))
    assert set(reader.metadata) == {"/Title"}
    assert reader.metadata.title == SAMPLE_TITLE
    assert float(reader.pages[0].mediabox.width) == pytest.approx(595.28, abs=0.2)
    # Rasterize the styled heading. The color must reach the visible page,
    # not just occur in an unused CSS declaration or invisible PDF stream.
    with pdfium.PdfDocument(pdf) as raster:
        bitmap = raster[0].render(scale=96 / 72, rev_byteorder=True)
        pixels = bytes(bitmap.buffer)
        heading = pixels[: 150 * bitmap.stride]
        assert (
            sum(
                heading[offset : offset + 3] == b"\xb0\x00\x20"
                for row in range(0, len(heading), bitmap.stride)
                for offset in range(row, row + bitmap.width * bitmap.n_channels, bitmap.n_channels)
            )
            > 30
        )


# ---------------------------------------------------------------------------
# 7. Missing, changed, and over-budget resources
# ---------------------------------------------------------------------------


def _blocked(catalog, store, sample_xml, policy=None):
    pipeline = make_pipeline(catalog, store, policy=policy)
    document = invoice_document(sample_xml)
    routes = pipeline.routes(document, PDF_FORMAT, source=UBL_FORMAT, formula=FORMULA)
    assert routes.available == ()
    assert {tuple(_chain(route)) for route in routes.blocked} == {
        (REPORTLAB_TRANSFORM,),
        (XHTML_TRANSFORM, XHTML_RESOURCES_TRANSFORM, XHTML_PDF_TRANSFORM),
    }
    assert all(route.eligibility == "eligible" and route.remediation for route in routes.blocked)
    candidate = reportlab_candidate(routes)
    assert candidate.remediation
    with pytest.raises(RoutePlanningError) as caught:
        pipeline.run_route(candidate, document)
    assert caught.value.code == "route-blocked"
    return candidate


def test_missing_verified_resource_blocks_the_route(catalog, sample_xml, tmp_path):
    fresh = VerifiedResourceStore(ResourceCache(tmp_path / "empty-cache"), STORE_LIMITS)
    blocked = _blocked(catalog, fresh, sample_xml)
    summaries = [item.summary for item in blocked.remediation]
    assert any(
        EN16931_RESOURCE in summary or f"{NS}/resource/ubl-invoice-2.3-xsd@2021-06-15" in summary
        for summary in summaries
    ), summaries
    assert summaries and all("pyxsd catalog fetch" in summary for summary in summaries)


def test_changed_cached_bytes_block_the_route(catalog, store, sample_xml, tmp_path):
    record = catalog.get(EN16931_RESOURCE)
    original_path = store.cache.root / "objects" / "sha256" / record.sha256
    original = original_path.read_bytes()
    private_root = tmp_path / "copied-store"
    shutil.copytree(store.cache.root, private_root)
    private = VerifiedResourceStore(ResourceCache(private_root), STORE_LIMITS)
    object_path = private.cache.root / "objects" / "sha256" / record.sha256
    assert not os.path.samefile(original_path, object_path)
    tampered = bytearray(original)
    tampered[len(tampered) // 2] ^= 0xFF
    object_path.write_bytes(bytes(tampered))
    blocked = _blocked(catalog, private, sample_xml)
    assert original_path.read_bytes() == original
    assert any(
        EN16931_RESOURCE in item.summary and "SHA-256" in item.summary
        for item in blocked.remediation
    ), [item.summary for item in blocked.remediation]
    private.put(
        record,
        ResourceData(record.url, original),
        provenance=record.provenance,
        refresh=True,
    )
    assert object_path.read_bytes() == original
    assert private.cached(record, provenance=record.provenance, authorize=lambda _r, _o: None)
    assert original_path.read_bytes() == original


def test_over_budget_resource_blocks_the_route(catalog, store, sample_xml):
    limited = VerifiedResourceStore(
        store.cache,
        ResourceLimits(source_bytes=256 * 1024 * 1024, member_bytes=1024, total_bytes=2048),
    )
    policy = CatalogResourcePolicy(
        catalog, remote_policy(), store=limited, fetch_mode=FetchMode.OFFLINE
    )
    blocked = _blocked(catalog, store, sample_xml, policy=policy)
    assert any("member_bytes" in item.summary for item in blocked.remediation), [
        item.summary for item in blocked.remediation
    ]


# ---------------------------------------------------------------------------
# 8. Locks and bundles over the discovered route
# ---------------------------------------------------------------------------


def test_invoice_locks_exclude_the_unselected_presentation(catalog):
    direct = CatalogLock.create(catalog, FORMULA, transforms=[REPORTLAB_TRANSFORM])
    indirect = CatalogLock.create(
        catalog,
        FORMULA,
        transforms=[XHTML_TRANSFORM, XHTML_RESOURCES_TRANSFORM, XHTML_PDF_TRANSFORM],
    )
    direct_doc, indirect_doc = (json.loads(lock.to_json()) for lock in (direct, indirect))
    direct_manifests = {item["manifest_id"] for item in direct_doc["manifests"].values()}
    indirect_manifests = {item["manifest_id"] for item in indirect_doc["manifests"].values()}
    assert "xrechnung/transforms/ubl-invoice-xhtml" not in direct_manifests
    assert "xrechnung/transforms/xrechnung-reportlab-pdf" not in indirect_manifests
    assert "xrechnung/transforms/xrechnung-reportlab-pdf" in direct_manifests
    assert "xrechnung/transforms/ubl-invoice-xhtml" in indirect_manifests
    assert set(direct_doc["resources"]) == VALIDATION_RESOURCES
    assert set(indirect_doc["resources"]) == VALIDATION_RESOURCES | {
        XSL_RESOURCE,
        DEFAULT_CSS_RESOURCE,
    }
    for lock in (direct, indirect):
        assert CatalogLock.from_json(lock.to_json()).verify(catalog) == ()


def test_lock_pins_the_discovered_route_and_logical_manifests(catalog, granted_catalog):
    lock = CatalogLock.create(catalog, FORMULA, transforms=[REPORTLAB_TRANSFORM])
    document = json.loads(lock.to_json())
    assert document["lock_version"] == 1
    assert document["records"]["formula"] == FORMULA
    assert document["records"]["transforms"] == [REPORTLAB_TRANSFORM]
    assert f"{NS}/profile/xrechnung-invoice@1" in document["records"]["dependencies"]
    assert f"{NS}/format/pdf@1" in document["records"]["dependencies"]
    assert "implementation" not in json.dumps(document)
    assert {item["manifest_id"] for item in document["manifests"].values()} >= {
        "xrechnung/schema",
        "xrechnung/profiles/xrechnung-invoice",
        "xrechnung/formulas/xrechnung-invoice-pdf",
        "xrechnung/transforms/xrechnung-reportlab-pdf",
        "ubl/schema",
        "pdf/format",
    }
    assert set(document["resources"]) == VALIDATION_RESOURCES
    assert lock.verify(catalog) == ()
    assert CatalogLock.from_json(lock.to_json()).to_json() == lock.to_json()
    # The grammar-only route never depends on extension activation.
    granted_lock = CatalogLock.create(
        granted_catalog, FORMULA, transforms=[REPORTLAB_TRANSFORM]
    ).to_json()
    assert granted_lock == lock.to_json()


def test_release_bundle_references_the_installed_core_provider(
    tmp_path, catalog, store, monkeypatch
):
    root = Path(__file__).resolve().parents[2]
    builder = runpy.run_path(str(root / "scripts" / "build_release_assets.py"))
    build = builder["build_release_assets"]
    select = builder["_selected_bundles"]
    route = (XHTML_TRANSFORM, XHTML_RESOURCES_TRANSFORM, XHTML_PDF_TRANSFORM)

    def select_invoice(catalog, store):
        (selection,) = [
            item
            for item in select(catalog, store)
            if str(item.formula.id) == FORMULA and item.transforms == route
        ]
        return [selection]

    monkeypatch.setitem(build.__globals__, "_selected_bundles", select_invoice)
    directory = tmp_path / "release"
    document = build(directory, cache_root=store.cache.root)
    (entry,) = document["assets"]["bundles"].values()
    assert entry["transforms"] == list(route)
    assert entry["core_providers"] == [XSLT_PROVIDER]
    assert XSLT_PROVIDER not in entry["records"]
    assert XSLT_PROVIDER not in document["catalog_records"]
    assert XSLT_PROVIDER not in document["catalog_resources"]
    release.validate_release_index(document)
    assert release.verify_release_assets(directory, core_version="1.6.0")["bundles"] == [
        entry["route"]
    ]
    fresh = VerifiedResourceStore(ResourceCache(tmp_path / "release-import"), STORE_LIMITS)
    imported = import_bundle(directory / entry["name"], catalog=catalog, store=fresh)
    assert XSLT_PROVIDER in imported.records
    assert set(imported.resources) == (VALIDATION_RESOURCES | {XSL_RESOURCE, DEFAULT_CSS_RESOURCE})

    renderer = f"{NS}/provider/weasyprint@1"
    assert renderer in entry["records"]
    missing_owner = {
        **document,
        "catalog_records": [record for record in document["catalog_records"] if record != renderer],
    }
    with pytest.raises(release.ReleaseMetadataError, match=f"{renderer} is not in catalog_records"):
        release.validate_release_index(missing_owner)

    # Even with consistent outer checksums and the same version-1 projection,
    # the rich index cannot conceal the core provider declared in the bundle.
    entry["core_providers"] = []
    path = directory / release.RELEASE_INDEX_NAME
    path.write_bytes(release.canonical_json(document))
    sums = directory / release.CHECKSUMS_NAME
    sums.write_text(
        "".join(
            f"{builder['_digest_bytes'](file.read_bytes())}  {file.name}\n"
            for file in sorted(directory.iterdir())
            if file != sums
        ),
        encoding="utf-8",
    )
    with pytest.raises(release.ReleaseMetadataError, match=r"bundle\.json records"):
        release.verify_release_assets(directory, core_version="1.6.0")


def test_bundle_carries_the_url_pinned_closure_and_imports_offline(
    catalog, store, sample_xml, tmp_path
):
    resolved = resolve_formula(catalog, FORMULA)
    destination = tmp_path / "xrechnung-invoice-pdf.bundle.tar.zst"
    index = build_bundle(
        resolved,
        store,
        destination,
        catalog=catalog,
        transforms=[REPORTLAB_TRANSFORM],
        extension_policy="off",
    )
    bundled = {item.resource_id: item for item in index.resources}
    # Embedded assets ship with the package; only HTTPS-pinned content is bundled.
    assert set(bundled) == VALIDATION_RESOURCES
    assert all(item.source_url for item in bundled.values())
    assert destination.is_file()

    fresh = VerifiedResourceStore(ResourceCache(tmp_path / "fresh-cache"), STORE_LIMITS)
    lock = CatalogLock.create(
        catalog, FORMULA, transforms=[REPORTLAB_TRANSFORM], extension_policy="off"
    )
    report = import_bundle(destination, catalog=catalog, store=fresh, lock=lock)
    assert set(report.resources) == VALIDATION_RESOURCES
    assert set(report.imported) == VALIDATION_RESOURCES
    assert report.existing == ()
    for ref in VALIDATION_RESOURCES:
        record = catalog.get(ref)
        assert fresh.contains(record)
        view = fresh.cached(record, provenance=record.provenance, authorize=lambda _r, _o: None)
        assert view is not None and view.archive is not None
        assert len(view.archive.read_bytes()) > 0
    # The locked, freshly imported store plans the route fully offline; the
    # embedded stylesheet is still read from the package, never imported.
    pipeline = make_pipeline(catalog, fresh)
    routes = pipeline.routes(
        invoice_document(sample_xml), PDF_FORMAT, source=UBL_FORMAT, formula=FORMULA
    )
    direct = reportlab_candidate(routes)
    assert (direct.status, direct.step_transports) == ("available", ("in-process",))
    assert_xhtml_candidates(routes)
    assert not fresh.contains(catalog.get(XSL_RESOURCE))
