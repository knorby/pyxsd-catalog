"""Selected UBL invoice methods reach the independent ReportLab @2 PDF route."""

from __future__ import annotations

import base64
import hashlib
import json
import sys
from importlib.metadata import entry_points
from importlib.resources import files as package_files
from io import BytesIO
from types import SimpleNamespace
from unittest import mock
from xml.etree import ElementTree as ET

import pytest
from pypdf import PdfReader

try:
    from conftest import (
        CHAINED_IMPLEMENTATION,
        CHAINED_IMPLEMENTATION_V2,
        DIRECT_IMPLEMENTATION,
        FORMULA,
        NS,
        PDF_FORMAT,
        UBL_FORMAT,
        invoice_document,
        make_pipeline,
        pdf_bytes,
        pdf_text,
    )
except ImportError:  # pragma: no cover - alternate checkout layout
    from catalog.tests.conftest import (  # type: ignore[no-redef]
        CHAINED_IMPLEMENTATION,
        CHAINED_IMPLEMENTATION_V2,
        DIRECT_IMPLEMENTATION,
        FORMULA,
        NS,
        PDF_FORMAT,
        UBL_FORMAT,
        invoice_document,
        make_pipeline,
        pdf_bytes,
        pdf_text,
    )

from pyxsd import Extensions, Schema, operation
from pyxsd.catalog import (
    Catalog,
    CatalogLock,
    CatalogLockError,
    CatalogResourcePolicy,
    ExtensionGrant,
    FetchMode,
    ManifestOffer,
    PackageCatalogSource,
)
from pyxsd.operations import LexicalValue
from pyxsd.pipeline import (
    AdapterContext,
    AdapterExecutionError,
    BindingView,
    DocumentProvenance,
    GateNode,
    GroupMode,
    GroupNode,
    SourceRef,
    TransformInput,
    ValidateNode,
    Validity,
)
from pyxsd.pipeline.documents import ValidatedXdmView
from pyxsd.pipeline.providers import ProviderExecutionContext
from pyxsd.pipeline.routes import RoutePlanningError
from pyxsd.pipeline.xslt import XsltProvider
from pyxsd.providers import ProviderRegistry
from pyxsd.remote import RemoteResourcePolicy
from pyxsd.validation import ValidationReport
from pyxsd.xdm.nodes import XdmDocument
from pyxsd_catalog import ubl
from pyxsd_catalog.adapters import xrechnung_reportlab as adapter_pkg
from pyxsd_catalog.adapters.xrechnung_reportlab import adapter as reportlab_adapter_mod
from pyxsd_catalog.adapters.xrechnung_reportlab import binding as binding_mod
from pyxsd_catalog.adapters.xrechnung_reportlab import runner as runner_mod
from pyxsd_catalog.adapters.xrechnung_reportlab.adapter import ReportLabTransform
from pyxsd_catalog.adapters.xrechnung_reportlab.runner import ReportLabRunnerTransform
from pyxsd_catalog.ubl.invoice import InvoiceMixin
from pyxsd_catalog.ubl.projections import selected_invoice_facts

IMPL_V2 = f"{NS}/implementation/xrechnung-reportlab@2"
TRANSFORM_V2 = f"{NS}/transform/xrechnung-reportlab-pdf@2"
SCHEMA_REF = "catalog:pyxsd.official/schema/ubl-invoice-2.3@1"
COLLECTION_KEY = "pyxsd.official:ubl@1"
ENTRY_VALUE = "pyxsd_catalog.ubl.extensions:ubl_extensions"
REPORTLAB_PROVIDER_ID = f"{NS}/provider/xrechnung-reportlab@adapter-1"
VALIDATION_ACTIONS = ("ubl-xsd", "en16931", "xrechnung-rules")
METHOD_NAMES = ("invoice_parties", "monetary_total", "tax_subtotals", "invoice_lines")
CBC = "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"
CAC = "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"


def _runner_providers(catalog: Catalog, python: str) -> ProviderRegistry:
    providers = ProviderRegistry(catalog=catalog)
    providers.register(catalog.get(f"{NS}/provider/xslt@builtin-1"), XsltProvider)
    providers.configure(REPORTLAB_PROVIDER_ID, paths={"runner-python": python})
    return providers


def _run_impl(catalog, store, sample_xml, implementation, *, providers=None):
    pipeline = make_pipeline(catalog, store, providers=providers)
    document = invoice_document(sample_xml)
    listed = pipeline.routes(
        document,
        PDF_FORMAT,
        source=UBL_FORMAT,
        formula=FORMULA,
        implementation=implementation,
    )
    assert listed.available, [item.remediation for item in listed.blocked]
    (candidate,) = listed.available
    return SimpleNamespace(
        candidate=candidate,
        result=pipeline.run_route(candidate, document),
        document=document,
        pipeline=pipeline,
    )


@pytest.fixture(scope="module")
def granted_catalog() -> Catalog:
    base = Catalog.discover()
    grant = ExtensionGrant(base, COLLECTION_KEY, entry_point_value=ENTRY_VALUE)
    return Catalog.discover(extension_grants=(grant,))


@pytest.fixture(scope="module")
def v2_inprocess(granted_catalog, assets):
    return _run_impl(granted_catalog, assets.store, assets.sample_xml, IMPL_V2)


@pytest.fixture(scope="module")
def v2_runner(granted_catalog, assets):
    providers = _runner_providers(granted_catalog, sys.executable)
    with mock.patch.object(reportlab_adapter_mod, "find_spec", lambda name: None):
        return _run_impl(
            granted_catalog,
            assets.store,
            assets.sample_xml,
            IMPL_V2,
            providers=providers,
        )


def _invalid_xml(sample_xml: bytes) -> bytes:
    mutated = sample_xml.replace(b">336.9<", b">999.9<")
    assert mutated != sample_xml and mutated.count(b"999.9") == 2
    return mutated


@pytest.fixture(scope="module")
def v2_invalid_inprocess(granted_catalog, assets):
    pipeline = make_pipeline(granted_catalog, assets.store)
    document = invoice_document(_invalid_xml(assets.sample_xml))
    with (
        mock.patch.object(
            binding_mod, "_bind_document", side_effect=AssertionError("reparse attempted")
        ),
        mock.patch.object(
            reportlab_adapter_mod,
            "_render_facts_pdf_bytes",
            side_effect=AssertionError("rendered invalid"),
        ),
    ):
        listed = pipeline.routes(
            document,
            PDF_FORMAT,
            source=UBL_FORMAT,
            formula=FORMULA,
            implementation=IMPL_V2,
        )
        assert listed.available
        (candidate,) = listed.available
        result = pipeline.run_route(candidate, document)
    return SimpleNamespace(candidate=candidate, result=result, document=document)


@pytest.fixture(scope="module")
def v2_invalid_runner(granted_catalog, assets):
    providers = _runner_providers(granted_catalog, sys.executable)
    pipeline = make_pipeline(granted_catalog, assets.store, providers=providers)
    document = invoice_document(_invalid_xml(assets.sample_xml))
    real_invoke = runner_mod._invoke_runner
    conversion_calls: list[bytes] = []

    def guard_invoke(python, argv, payload, timeout):
        if "--probe" in argv:
            return real_invoke(python, argv, payload, timeout)
        conversion_calls.append(payload)
        raise AssertionError("runner conversion invoked for invalid invoice")

    with (
        mock.patch.object(reportlab_adapter_mod, "find_spec", lambda name: None),
        mock.patch.object(runner_mod, "_invoke_runner", side_effect=guard_invoke),
    ):
        listed = pipeline.routes(
            document,
            PDF_FORMAT,
            source=UBL_FORMAT,
            formula=FORMULA,
            implementation=IMPL_V2,
        )
        details = [(b.transport, [r.summary for r in b.remediation]) for b in listed.blocked]
        assert listed.available, details
        (candidate,) = listed.available
        assert candidate.transport == "runner"
        result = pipeline.run_route(candidate, document)
    assert conversion_calls == []
    return SimpleNamespace(candidate=candidate, result=result, document=document)


def _b64(doc) -> bytes:
    return base64.b64decode(doc.xdm[0].lexical)


def _assert_clean_pdf(pdf: bytes) -> str:
    assert pdf.startswith(b"%PDF") and len(pdf) > 1000
    reader = PdfReader(BytesIO(pdf))
    metadata_text = str(reader.metadata or {})
    text = pdf_text(pdf)
    assert "pyxsd" not in metadata_text.lower()
    assert "pyxsd" not in text.lower()
    for page in reader.pages:
        contents = page.get_contents()
        if contents is not None:
            assert b"pyxsd" not in contents.get_data().lower()
    return text


def test_v2_records_preserve_old_ids_guarantees_and_locks(granted_catalog):
    catalog = granted_catalog
    v1_transform = catalog.get(f"{NS}/transform/xrechnung-reportlab-pdf@1")
    v2_transform = catalog.get(TRANSFORM_V2)
    assert v2_transform.revision == "2"
    assert v2_transform.input == v1_transform.input
    assert v2_transform.output == v1_transform.output
    assert v2_transform.provider == v1_transform.provider
    assert v2_transform.capability == v1_transform.capability
    assert v2_transform.required_bindings == v1_transform.required_bindings

    v1 = catalog.get(DIRECT_IMPLEMENTATION)
    v2 = catalog.get(IMPL_V2)
    assert str(catalog.resolve(v2.formula).id) == FORMULA
    assert [str(step.to_id()) for step in v2.steps] == [TRANSFORM_V2]
    assert v2.guarantees == v1.guarantees == ("valid-invoice", "preserves-lexical-values")
    assert [(m.transport, tuple(m.requirements)) for m in v2.modes] == [
        (m.transport, tuple(m.requirements)) for m in v1.modes
    ]

    selections = catalog.extension_index.selections_for(v2.id)
    (selection,) = selections
    assert selection.binding == "ubl"
    assert selection.action is None
    assert selection.policy.collections == (COLLECTION_KEY,)
    assert selection.policy.operations == "auto"
    assert selection.policy.extension_validation == "off"
    for owner_id in (
        catalog.get(DIRECT_IMPLEMENTATION).id,
        catalog.get(CHAINED_IMPLEMENTATION).id,
        catalog.get(CHAINED_IMPLEMENTATION_V2).id,
        catalog.get(f"{NS}/profile/xrechnung-invoice@1").id,
    ):
        assert catalog.extension_index.selections_for(owner_id) == ()

    # Unextended @1 lock stays byte-identical to an ungranted catalog's @1 lock.
    v1_lock = CatalogLock.create(catalog, FORMULA, implementation=DIRECT_IMPLEMENTATION)
    base_v1_lock = CatalogLock.create(
        Catalog.discover(), FORMULA, implementation=DIRECT_IMPLEMENTATION
    )
    assert v1_lock.to_json() == base_v1_lock.to_json()

    v2_lock = CatalogLock.create(catalog, FORMULA, implementation=IMPL_V2)
    assert v2_lock.to_json() != v1_lock.to_json()
    assert COLLECTION_KEY in v2_lock.to_json()
    # Same content resource closure: no XHTML-only resources join @2.
    v1_resources = set(json.loads(v1_lock.to_json())["resources"])
    v2_resources = set(json.loads(v2_lock.to_json())["resources"])
    assert v2_resources == v1_resources
    assert f"{NS}/resource/ubl-invoice-xhtml-xsl@1" not in v2_resources
    assert f"{NS}/resource/xrechnung-invoice-css@1" not in v2_resources


_PRE_T20_UBL_TOML = """catalog_version = 2
namespace = "pyxsd.official"
manifest_revision = "2026-12-13"

[resources."ubl-invoice-2.3-xsd"]
revision = "2021-06-15"
description = "OASIS UBL 2.3 Invoice schema closure."
url = "https://docs.oasis-open.org/ubl/os-UBL-2.3/UBL-2.3.zip"
sha256 = "623bef8310db4d979ff28000a96bcc56dbcdda4f6206cf094c0aa79b75817970"
archive_entry = "xsd/maindoc/UBL-Invoice-2.3.xsd"
entry_sha256 = "17be67538966292a3e8e7bd6404c9017b38919184cb7d4c8dc12f0937358e1a4"
media_type = "application/zip"
license = "OASIS copyright notice; unmodified redistribution permitted with the notice retained"
role = "UBL 2.3 Invoice schema closure"

[resources.ubl-invoice-xhtml-xsl]
revision = "1"
description = "Authored UBL invoice to XHTML stylesheet."
url = "https://raw.githubusercontent.com/knorby/pyxsd-catalog/98afd6ee12ccef42e876458d0ec609eacf8bcae5/components/xrechnung/invoice-xhtml.xsl"
sha256 = "c5546bea0c4135cf210d8aac7507666bbe57acfa6487364d0f7e145dca2efb6b"
byte_size = 11563
media_type = "application/xslt+xml"
license = "Apache-2.0"
role = "XHTML presentation stylesheet"

[resources.ubl-oasis-catalog]
revision = "1"
description = "OASIS catalog mapping the standard UBL Invoice schema URL to the pinned resource."
url = "https://raw.githubusercontent.com/knorby/pyxsd-catalog/98afd6ee12ccef42e876458d0ec609eacf8bcae5/components/ubl/catalog.xml"
sha256 = "bb65097d633c44f4a39b603de638c7e657b68fe2793f94b33ea69b81b13bdca8"
byte_size = 814
media_type = "application/xml"
license = "Apache-2.0"
role = "OASIS XML catalog"

[schemas."ubl-invoice-2.3"]
revision = "1"
language = "xsd"
resource = "resource/ubl-invoice-2.3-xsd@2021-06-15"
namespaces = ["urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"]
"""


class _PreT20Source:
    overrides = ()

    def __init__(self, offers):
        self._offers = tuple(offers)

    def manifests(self):
        return iter(self._offers)


def _pre_t20_catalog() -> Catalog:
    points = [
        point
        for point in entry_points(group="pyxsd.catalog")
        if point.name == "official"
        and point.dist is not None
        and point.dist.name == "pyxsd-catalog"
    ]
    (point,) = points
    base_source = PackageCatalogSource(
        "pyxsd_catalog.manifests",
        distribution=point.dist.name,
        distribution_version=point.dist.version,
        entry_point=point.name,
    )
    pre_ubl_bytes = _PRE_T20_UBL_TOML.encode("utf-8")
    offers = []
    for item in base_source.manifests():
        if item.manifest_path in ("ubl-methods.toml", "ubl-extensions.toml"):
            continue
        with item.opener() as stream:
            data = stream.read()
        if item.manifest_path == "ubl.toml":
            data = pre_ubl_bytes
        offers.append(
            ManifestOffer(
                data,
                item.source_id,
                base_directory=item.base_directory,
                package=item.package,
                distribution=item.distribution,
                distribution_version=item.distribution_version,
                entry_point=item.entry_point,
                manifest_path=item.manifest_path,
            )
        )
    return Catalog.load([_PreT20Source(offers)])


def test_v1_lock_is_byte_identical_to_pre_t20_lock_and_verifies(granted_catalog):
    pre_ubl_bytes = _PRE_T20_UBL_TOML.encode("utf-8")
    assert hashlib.sha256(pre_ubl_bytes).hexdigest() == (
        "ead51b645ccc2011bac416cbd81a2353e156cd168c6d987ea9b0ea28414f4d1c"
    )
    shipped_ubl = package_files("pyxsd_catalog.manifests").joinpath("ubl.toml").read_bytes()
    assert shipped_ubl == pre_ubl_bytes

    pre_catalog = _pre_t20_catalog()
    assert pre_catalog.get(f"{NS}/resource/ubl-invoice-2.3-xsd@2021-06-15") is not None
    pre_lock = CatalogLock.create(pre_catalog, FORMULA, implementation=DIRECT_IMPLEMENTATION)
    head_plain = Catalog.discover()
    head_lock = CatalogLock.create(head_plain, FORMULA, implementation=DIRECT_IMPLEMENTATION)
    head_granted_lock = CatalogLock.create(
        granted_catalog, FORMULA, implementation=DIRECT_IMPLEMENTATION
    )

    assert pre_lock.version == head_lock.version == head_granted_lock.version == 2
    assert pre_lock.to_json() == head_lock.to_json() == head_granted_lock.to_json()
    assert hashlib.sha256(pre_lock.to_json().encode("utf-8")).hexdigest() == (
        "2c5947fbd9d907ec2ee505254d9546205aa62860f53f8bd9ced5ae0031a76c6f"
    )
    assert CatalogLock.from_json(pre_lock.to_json()).to_json() == pre_lock.to_json()
    for old_text in (pre_lock.to_json(), CatalogLock.from_json(pre_lock.to_json()).to_json()):
        restored = CatalogLock.from_json(old_text)
        assert restored.verify(head_plain) == ()
        assert restored.verify(granted_catalog) == ()


def test_v2_v3_lock_round_trips_and_enforces_grants_and_policy(granted_catalog, assets):
    v1_lock = CatalogLock.create(granted_catalog, FORMULA, implementation=DIRECT_IMPLEMENTATION)
    v2_lock = CatalogLock.create(granted_catalog, FORMULA, implementation=IMPL_V2)

    # Neither lock needed resource views: the archive without entry_sha256 has member_sha256 null.
    assert v1_lock.version == 2 and v2_lock.version == 3
    v1_doc = json.loads(v1_lock.to_json())
    assert v1_doc["lock_version"] == 2
    v2_doc = json.loads(v2_lock.to_json())
    validation_entry = v2_doc["resources"][f"{NS}/resource/xrechnung-ubl-validation@2.6.0"]
    assert validation_entry["archive_entry"] == "schematron/ubl/XRechnung-UBL-validation.sch"
    assert validation_entry["member_sha256"] is None

    assert CatalogLock.from_json(v1_lock.to_json()).to_json() == v1_lock.to_json()
    assert v1_lock.verify(Catalog.discover()) == ()

    rt = CatalogLock.from_json(v2_lock.to_json())
    assert rt.to_json() == v2_lock.to_json()
    assert v2_lock.to_json() != v1_lock.to_json()
    assert COLLECTION_KEY in v2_lock.to_json()
    assert v2_lock.verify(granted_catalog) == ()
    assert rt.verify(granted_catalog) == ()

    ungranted = Catalog.discover()
    ungranted_policy = CatalogResourcePolicy(
        ungranted,
        RemoteResourcePolicy(),
        store=assets.store,
        fetch_mode=FetchMode.OFFLINE,
    )
    for candidate in (v2_lock, rt):
        with pytest.raises(CatalogLockError):
            candidate.verify(ungranted)
        with pytest.raises(CatalogLockError):
            candidate.verify(ungranted, extension_policy="off")
        with pytest.raises(CatalogLockError):
            candidate.verify(granted_catalog, extension_policy="off")
        with pytest.raises(CatalogLockError):
            candidate.resolve(ungranted)
        with pytest.raises(CatalogLockError):
            candidate.resolve(ungranted, policy=ungranted_policy)

    granted_policy = CatalogResourcePolicy(
        granted_catalog,
        RemoteResourcePolicy(),
        store=assets.store,
        fetch_mode=FetchMode.OFFLINE,
    )
    for candidate in (v2_lock, rt):
        resolved = candidate.resolve(granted_catalog, policy=granted_policy)
        assert resolved.implementation == granted_catalog.get(IMPL_V2)
        assert resolved.resources
        assert all(view.source_digest for view in resolved.resources)
        changes = candidate.verify(granted_catalog, resources=resolved.resources)
        assert all(not change.pointer.endswith("/member_sha256") for change in changes)


def test_ungranted_v2_is_blocked_while_v1_remains_available(granted_catalog, assets):
    plain_catalog = Catalog.discover()
    pipeline = make_pipeline(plain_catalog, assets.store)
    document = invoice_document(assets.sample_xml)
    v1_listed = pipeline.routes(
        document,
        PDF_FORMAT,
        source=UBL_FORMAT,
        formula=FORMULA,
        implementation=DIRECT_IMPLEMENTATION,
    )
    assert v1_listed.available

    try:
        v2_listed = pipeline.routes(
            document, PDF_FORMAT, source=UBL_FORMAT, formula=FORMULA, implementation=IMPL_V2
        )
    except RoutePlanningError as exc:
        assert exc.code == "route-blocked"
    else:
        assert v2_listed.available == ()
        assert v2_listed.blocked and v2_listed.blocked[0].remediation
        with pytest.raises(RoutePlanningError) as caught:
            pipeline.run_route(v2_listed.blocked[0], document)
        assert caught.value.code == "route-blocked"


def test_v2_route_stages_and_schematron_flags(v2_inprocess, v2_runner):
    for run, transport, impl in (
        (v2_inprocess, "in-process", IMPL_V2),
        (v2_runner, "runner", IMPL_V2),
    ):
        result = run.result
        assert result.validity is Validity.VALID
        assert result.provenance.implementation_id == impl
        assert result.provenance.transform_ids == (TRANSFORM_V2,)
        assert result.provenance.transport == transport
        assert result.provenance.step_transports == (transport,)
        assert run.candidate.transport == transport
        assert run.candidate.gates == v2_inprocess.candidate.gates

        nodes = run.candidate.plan.nodes.values()
        assert tuple(node.action for node in nodes if isinstance(node, GateNode)) == (
            "ubl-xsd",
            "en16931",
            "xrechnung-rules",
        )
        assert {node.id for node in nodes if isinstance(node, ValidateNode)} == set(
            VALIDATION_ACTIONS
        )
        assert all(node.mode == GroupMode.ALL for node in nodes if isinstance(node, GroupNode))

        for action_id in VALIDATION_ACTIONS:
            assert result.actions[action_id].validity is Validity.VALID, action_id
            (report,) = [r for r in result.native_reports[action_id] if r is not None]
            assert report is not None
        en16931 = result.native_reports["en16931"][0]
        xrechnung = result.native_reports["xrechnung-rules"][0]
        assert en16931.is_valid is True
        assert xrechnung.is_valid is False
        assert all(
            outcome.flags and all(token in ("warning", "information") for token in outcome.flags)
            for outcome in xrechnung.failed_assertions
        )
        assert result.actions["ubl"].status.value == "executed"
        transform_actions = [
            action_id for action_id in result.actions if action_id.startswith("route.transform")
        ]
        assert transform_actions
        assert all(
            result.actions[action_id].status.value == "executed" for action_id in transform_actions
        )

        binding = result.bindings["ubl"]
        assert binding.source_action == "ubl-xsd"
        assert binding.bound_document is not None
        assert binding.value is binding.bound_document.root
        for name in METHOD_NAMES:
            assert callable(getattr(binding.bound_document.root, name, None)), name
        _assert_clean_pdf(pdf_bytes(result))


def _assert_plain_json(value: object) -> None:
    if isinstance(value, dict):
        assert all(type(key) is str for key in value)
        for item in value.values():
            _assert_plain_json(item)
    elif isinstance(value, list):
        for item in value:
            _assert_plain_json(item)
    else:
        assert type(value) in (str, int, float, bool) or value is None


def test_invoice_selection_reaches_projection(v2_inprocess, v2_runner, assets):
    run = v2_inprocess
    binding = run.result.bindings["ubl"]
    bound_document = binding.bound_document
    assert bound_document is not None
    root = bound_document.root

    # Canonical selected methods preserve exact lexical values and structure.
    total = root.monetary_total()
    payable = total[f"{{{CBC}}}PayableAmount"]
    inclusive = total[f"{{{CBC}}}TaxInclusiveAmount"]
    assert payable["$"] == "336.9" and inclusive["$"] == "336.9"
    assert type(payable["$"]) is str and type(inclusive["$"]) is str

    lines = root.invoice_lines()
    et_root = ET.fromstring(assets.sample_xml)
    expected_ids = [
        line.find(f"{{{CBC}}}ID").text for line in et_root.findall(f"{{{CAC}}}InvoiceLine")
    ]
    assert len(expected_ids) >= 2
    assert [line[f"{{{CBC}}}ID"] for line in lines] == expected_ids

    parties = root.invoice_parties()
    supplier = parties["supplier"]
    nested_party = supplier[f"{{{CAC}}}Party"]
    assert f"{{{CAC}}}PostalAddress" in nested_party
    assert f"{{{CAC}}}PartyLegalEntity" in nested_party
    assert "address" not in supplier

    facts = selected_invoice_facts(bound_document)
    assert facts["totals"]["payable"] == "336.9"
    assert [line["id"] for line in facts["lines"]] == expected_ids
    assert facts["supplier"]["name"] == "[Seller trading name]"
    assert facts["customer"]["name"] == "[Buyer name]"

    # Exact ("336.9", "336.90") pair through both selected methods and selected projection.
    old_tag = b'<cbc:TaxInclusiveAmount currencyID="EUR">336.9</cbc:TaxInclusiveAmount>'
    new_tag = b'<cbc:TaxInclusiveAmount currencyID="EUR">336.90</cbc:TaxInclusiveAmount>'
    assert assets.sample_xml.count(old_tag) == 1
    variant_xml = assets.sample_xml.replace(old_tag, new_tag)
    variant_doc = ubl.compile_schema(fresh=True).parse(BytesIO(variant_xml))
    assert variant_doc.report.error_count == 0
    variant_total = variant_doc.root.monetary_total()
    variant_payable = variant_total[f"{{{CBC}}}PayableAmount"]
    variant_inclusive = variant_total[f"{{{CBC}}}TaxInclusiveAmount"]
    assert (variant_payable["$"], variant_inclusive["$"]) == ("336.9", "336.90")
    variant_facts = selected_invoice_facts(variant_doc)
    assert (variant_facts["totals"]["payable"], variant_facts["totals"]["tax_inclusive"]) == (
        "336.9",
        "336.90",
    )

    # Both real pipeline routes carry the same lexical and line order evidence.
    for route_run in (v2_inprocess, v2_runner):
        route_root = route_run.result.bindings["ubl"].bound_document.root
        assert route_root.monetary_total()[f"{{{CBC}}}PayableAmount"]["$"] == "336.9"
        assert [line[f"{{{CBC}}}ID"] for line in route_root.invoice_lines()] == expected_ids

    transform_input = TransformInput(run.document, {"ubl": binding}, {})
    with (
        mock.patch.object(
            Schema, "parse", side_effect=AssertionError("reparse forbidden")
        ) as parse,
        mock.patch.object(
            binding_mod, "_bind_document", side_effect=AssertionError("reparse")
        ) as reparse,
    ):
        v2_out = ReportLabTransform(
            renderer=reportlab_adapter_mod._load_reportlab(), selected_methods=True
        ).transform(transform_input, AdapterContext("v2-inprocess"))
        assert parse.call_count == 0 and reparse.call_count == 0
    v2_text = _assert_clean_pdf(_b64(v2_out))
    assert "336.90" in v2_text and "123456XX" in v2_text

    # @1 keeps its historical reconstruction/projection contract unchanged.
    v1_out = ReportLabTransform(renderer=reportlab_adapter_mod._load_reportlab()).transform(
        transform_input, AdapterContext("v1-inprocess")
    )
    assert "336.90" in pdf_text(_b64(v1_out))

    # Runner boundary carries only facts data, never methods, with zero reparses.
    captured: list[bytes] = []
    real_invoke = runner_mod._invoke_runner

    def spy_invoke(python, argv, payload, timeout):
        captured.append(payload)
        return real_invoke(python, argv, payload, timeout)

    with (
        mock.patch.object(runner_mod, "_invoke_runner", side_effect=spy_invoke) as invoke,
        mock.patch.object(
            Schema, "parse", side_effect=AssertionError("reparse forbidden")
        ) as parse,
    ):
        runner_transform = ReportLabRunnerTransform(python=sys.executable, selected_methods=True)
        runner_out = runner_transform.transform(transform_input, AdapterContext("v2-runner-direct"))
        assert parse.call_count == 0
        assert invoke.call_count == 1
    assert len(captured) == 1
    request = json.loads(captured[0].decode("utf-8"))
    assert set(request) == {"protocol", "capability", "input"}
    assert set(request["input"]) == {"facts"}
    facts_payload = request["input"]["facts"]
    assert facts_payload == facts
    _assert_plain_json(facts_payload)
    runner_text = _assert_clean_pdf(_b64(runner_out))
    assert "336.90" in runner_text and "123456XX" in runner_text


class _SupplierNameOverride(InvoiceMixin):
    __slots__ = ()

    @operation
    def invoice_parties(self) -> LexicalValue:
        parties = {role: dict(subtree) for role, subtree in super().invoice_parties().items()}
        supplier = dict(parties["supplier"])
        party = dict(supplier[f"{{{CAC}}}Party"])
        party[f"{{{CAC}}}PartyName"] = [{f"{{{CBC}}}Name": "Overridden Seller"}]
        supplier[f"{{{CAC}}}Party"] = party
        parties["supplier"] = supplier
        return parties


def _binding_for_document(document, schema, xml: bytes) -> BindingView:
    view = ValidatedXdmView(
        "ubl-xsd",
        XdmDocument.parse(BytesIO(xml)),
        DocumentProvenance(SourceRef("invoice.xml")),
        schema_pool=schema,
        checked_document=document,
    )
    return BindingView(
        "ubl",
        document.root,
        Validity.VALID,
        "ubl-xsd",
        validated_view=view,
        bound_document=document,
    )


def test_compatible_private_override_changes_one_fact_only_in_v2(granted_catalog, assets):
    private = Extensions()
    private.for_type(
        "{urn:oasis:names:specification:ubl:schema:xsd:Invoice-2}InvoiceType",
        mixin=_SupplierNameOverride,
    )
    combined = granted_catalog.extensions_for(SCHEMA_REF, extensions=private)
    schema = ubl.compile_schema(extensions=combined, fresh=True)
    document = schema.parse(BytesIO(assets.sample_xml))
    assert document.report.error_count == 0

    # Result contract of the override is still compatible with checked lexical results.
    spec = next(
        item
        for item in ubl.ubl_extensions().describe().operations
        if item.name == "invoice_parties"
    )
    spec.validate_result(document.root.invoice_parties())

    base_schema = ubl.compile_schema(fresh=True)
    base_doc = base_schema.parse(BytesIO(assets.sample_xml))
    base_facts = selected_invoice_facts(base_doc)
    overridden_facts = selected_invoice_facts(document)
    changed_keys = [key for key in base_facts if overridden_facts[key] != base_facts[key]]
    assert changed_keys == ["supplier"]
    supplier_changes = [
        key
        for key in base_facts["supplier"]
        if overridden_facts["supplier"][key] != base_facts["supplier"][key]
    ]
    assert supplier_changes == ["name"]
    assert overridden_facts["supplier"]["name"] == "Overridden Seller"

    input_doc = invoice_document(assets.sample_xml)
    transform_input = TransformInput(
        input_doc, {"ubl": _binding_for_document(document, schema, assets.sample_xml)}, {}
    )
    renderer = reportlab_adapter_mod._load_reportlab()
    with mock.patch.object(Schema, "parse", side_effect=AssertionError("no reparse")):
        v2_pdf = _b64(
            ReportLabTransform(renderer=renderer, selected_methods=True).transform(
                transform_input, AdapterContext("override-v2")
            )
        )
        v2_runner_pdf = _b64(
            ReportLabRunnerTransform(python=sys.executable, selected_methods=True).transform(
                transform_input, AdapterContext("override-v2-runner")
            )
        )
    v1_pdf = _b64(
        ReportLabTransform(renderer=renderer, selected_methods=False).transform(
            transform_input, AdapterContext("override-v1")
        )
    )

    v2_text = pdf_text(v2_pdf)
    assert "Overridden Seller" in v2_text and "[Seller trading name]" not in v2_text
    assert "Overridden Seller" in pdf_text(v2_runner_pdf)
    v1_text = pdf_text(v1_pdf)
    assert "Overridden Seller" not in v1_text and "[Seller trading name]" in v1_text


def _view_for(document, schema, xml: bytes, *, checked=None) -> BindingView:
    view = ValidatedXdmView(
        "ubl-xsd",
        XdmDocument.parse(BytesIO(xml)),
        DocumentProvenance(SourceRef("invoice.xml")),
        schema_pool=schema,
        checked_document=checked if checked is not None else document,
    )
    return BindingView(
        "ubl",
        document.root,
        Validity.VALID,
        "ubl-xsd",
        validated_view=view,
        bound_document=document,
    )


def _binding_with_value(binding: BindingView, value: object) -> BindingView:
    object.__setattr__(binding, "value", value)
    return binding


def test_v2_rejects_missing_or_foreign_evidence(assets):
    schema = ubl.compile_schema(extensions=ubl.ubl_extensions(), fresh=True)
    document = schema.parse(BytesIO(assets.sample_xml))
    good_binding = _binding_for_document(document, schema, assets.sample_xml)
    input_doc = invoice_document(assets.sample_xml)

    # A schema carrying an unrelated extension snapshot (no InvoiceMixin).
    class _Dummy:
        __slots__ = ()

    other_ext = Extensions(collection="pyxsd.test:other", revision="1")
    other_ext.for_type(
        "{urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2}IDType",
        mixin=_Dummy,
    )
    other_schema = ubl.compile_schema(extensions=other_ext, fresh=True)
    other_doc = other_schema.parse(BytesIO(assets.sample_xml))

    bare_schema = ubl.compile_schema(extension_policy="off", fresh=True)
    bare_doc = bare_schema.parse(BytesIO(assets.sample_xml))
    invalid_xml = assets.sample_xml.replace(b">336.9<", b">not-a-decimal<")
    invalid_doc = schema.parse(BytesIO(invalid_xml))
    assert invalid_doc.root is not None and not invalid_doc.is_valid
    other_document = schema.parse(BytesIO(assets.sample_xml))

    cases = {
        "missing-binding": {},
        "missing-bound-document": {"ubl": BindingView("ubl", object(), Validity.VALID, "ubl-xsd")},
        "no-validated-view": {
            "ubl": BindingView(
                "ubl", document.root, Validity.VALID, "ubl-xsd", bound_document=document
            )
        },
        "binding-root-mismatch": {
            "ubl": _binding_with_value(
                _binding_for_document(document, schema, assets.sample_xml), other_document.root
            )
        },
        "binding-value-document-mismatch": {
            "ubl": _binding_with_value(
                _binding_for_document(document, schema, assets.sample_xml), document
            )
        },
        "checked-mismatch": {
            "ubl": _view_for(document, schema, assets.sample_xml, checked=other_document)
        },
        "schema-mismatch": {
            "ubl": BindingView(
                "ubl",
                document.root,
                Validity.VALID,
                "ubl-xsd",
                validated_view=ValidatedXdmView(
                    "ubl-xsd",
                    XdmDocument.parse(BytesIO(assets.sample_xml)),
                    DocumentProvenance(SourceRef("invoice.xml")),
                    schema_pool=bare_schema,
                    checked_document=document,
                ),
                bound_document=document,
            )
        },
        "bare-unextended": {"ubl": _binding_for_document(bare_doc, bare_schema, assets.sample_xml)},
        "other-snapshot": {
            "ubl": _binding_for_document(other_doc, other_schema, assets.sample_xml)
        },
        "invalid-document": {"ubl": _binding_for_document(invalid_doc, schema, invalid_xml)},
        "invalid-binding-validity": {
            "ubl": BindingView(
                "ubl",
                document.root,
                Validity.INVALID,
                "ubl-xsd",
                validated_view=good_binding.validated_view,
                bound_document=document,
            )
        },
    }

    renderer = reportlab_adapter_mod._load_reportlab()
    for label, bindings in cases.items():
        transform_input = TransformInput(input_doc, bindings, {})
        for transform in (
            ReportLabTransform(renderer=renderer, selected_methods=True),
            ReportLabRunnerTransform(python=sys.executable, selected_methods=True),
        ):
            with (
                mock.patch.object(
                    runner_mod, "_invoke_runner", side_effect=AssertionError("runner called")
                ) as invoked,
                mock.patch.object(
                    binding_mod, "_bind_document", side_effect=AssertionError("reparsed")
                ),
            ):
                with pytest.raises(AdapterExecutionError):
                    transform.transform(transform_input, AdapterContext(f"reject-{label}"))
                assert invoked.call_count == 0

    # A Document without an owning Schema is also rejected as foreign evidence.
    from pyxsd import Document

    doc_no_schema = Document(None, document.root, None, ValidationReport())
    fake_view = ValidatedXdmView(
        "ubl-xsd",
        XdmDocument.parse(BytesIO(assets.sample_xml)),
        DocumentProvenance(SourceRef("invoice.xml")),
        schema_pool=None,
        checked_document=doc_no_schema,
    )
    no_schema_binding = BindingView(
        "ubl",
        doc_no_schema.root,
        Validity.VALID,
        "ubl-xsd",
        validated_view=fake_view,
        bound_document=doc_no_schema,
    )
    with pytest.raises(AdapterExecutionError):
        ReportLabTransform(renderer=renderer, selected_methods=True).transform(
            TransformInput(input_doc, {"ubl": no_schema_binding}, {}), AdapterContext("none-schema")
        )


@pytest.mark.parametrize("fixture_name", ["v2_invalid_inprocess", "v2_invalid_runner"])
def test_invalid_invoices_never_reach_v2_sinks(request, fixture_name):
    run = request.getfixturevalue(fixture_name)
    result = run.result
    assert result.validity is Validity.INVALID
    assert result.final_document is run.document
    assert result.final_document.format.catalog_id == f"{NS}/format/ubl-invoice@1"
    assert result.actions["ubl-xsd"].validity is Validity.VALID
    for action_id in VALIDATION_ACTIONS:
        assert result.actions[action_id].status.value == "executed"
    transform_actions = [
        action_id for action_id in result.actions if action_id.startswith("route.transform")
    ]
    assert transform_actions
    for action_id in transform_actions:
        assert result.actions[action_id].status.value == "blocked", action_id

    input_doc = invoice_document(b"<broken/>")
    binding = BindingView("ubl", object(), Validity.INVALID, "ubl-xsd")
    with pytest.raises(AdapterExecutionError):
        ReportLabTransform(
            renderer=reportlab_adapter_mod._load_reportlab(), selected_methods=True
        ).transform(TransformInput(input_doc, {"ubl": binding}, {}), AdapterContext("bad-direct"))


def test_adapter_provider_selects_v2_transform_records(assets, granted_catalog, monkeypatch):
    provider = adapter_pkg.provider()
    v1_record = granted_catalog.get(f"{NS}/transform/xrechnung-reportlab-pdf@1")
    v2_record = granted_catalog.get(TRANSFORM_V2)

    context = ProviderExecutionContext(output_format=PDF_FORMAT)
    with mock.patch.object(reportlab_adapter_mod, "_load_reportlab", return_value=object()):
        t1 = provider.transform(v1_record, resources={}, context=context)
        t2 = provider.transform(v2_record, resources={}, context=context)
    assert isinstance(t1, ReportLabTransform) and t1.selected_methods is False
    assert isinstance(t2, ReportLabTransform) and t2.selected_methods is True

    runner_context = ProviderExecutionContext(
        transport="runner",
        paths={"runner-python": sys.executable},
        output_format=PDF_FORMAT,
    )
    monkeypatch.setattr(reportlab_adapter_mod, "_runner_python", lambda context: sys.executable)
    monkeypatch.setattr(reportlab_adapter_mod, "_probe_runner", lambda python: True)
    r1 = provider.transform(v1_record, resources={}, context=runner_context)
    r2 = provider.transform(v2_record, resources={}, context=runner_context)
    assert isinstance(r1, ReportLabRunnerTransform) and r1.selected_methods is False
    assert isinstance(r2, ReportLabRunnerTransform) and r2.selected_methods is True

    # v2 selected transform propagates renderer failures as conversion errors.
    doc = ubl.compile_schema(extensions=ubl.ubl_extensions(), fresh=True).parse(
        BytesIO(assets.sample_xml)
    )
    binding = _binding_for_document(doc, doc.schema, assets.sample_xml)

    def explode(facts, renderer):
        raise RuntimeError("boom")

    monkeypatch.setattr(reportlab_adapter_mod, "_render_facts_pdf_bytes", explode)
    with pytest.raises(AdapterExecutionError) as caught:
        ReportLabTransform(renderer=object(), selected_methods=True).transform(
            TransformInput(invoice_document(assets.sample_xml), {"ubl": binding}, {}),
            AdapterContext("render-fail"),
        )
    assert caught.value.reason == "conversion"

    # v2 runner wraps unexpected facts/projection failures as AdapterExecutionError.
    def explode_facts(document):
        raise RuntimeError("facts boom")

    monkeypatch.setattr(runner_mod, "_selected_invoice_facts", explode_facts)
    with pytest.raises(AdapterExecutionError) as caught_runner:
        ReportLabRunnerTransform(python=sys.executable, selected_methods=True).transform(
            TransformInput(invoice_document(assets.sample_xml), {"ubl": binding}, {}),
            AdapterContext("runner-fail"),
        )
    assert caught_runner.value.reason == "conversion"
