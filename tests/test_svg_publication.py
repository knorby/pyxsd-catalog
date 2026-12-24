"""Shared SVG Tiny 1.2 validation profile and static drawing boundary."""

from __future__ import annotations

import json
import socket
import tempfile
from io import BytesIO, StringIO
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urljoin
from xml.etree import ElementTree as ET

import pytest

from pyxsd import (
    ExtensionPolicy,
    ExtensionValidationIncompleteError,
    HttpClientTransport,
    ValidationError,
)
from pyxsd.catalog import (
    Catalog,
    CatalogId,
    CatalogLock,
    CatalogLockError,
    CatalogResourcePolicy,
    ExtensionGrant,
    ExtensionScope,
    FetchMode,
    FileCatalogSource,
    ResourceCache,
    ResourceLimits,
    ResourceUnavailable,
    VerifiedResourceStore,
)
from pyxsd.pipeline import (
    AdapterContext,
    AdapterExecutionError,
    BindingView,
    DocumentProvenance,
    FormatRef,
    GateNode,
    Pipeline,
    PipelineDocument,
    PlanDefinitionError,
    RoutePlanningError,
    SourceRef,
    TransformInput,
    Validity,
)
from pyxsd.pipeline.actions import ActionAdapterRegistry
from pyxsd.pipeline.documents import ValidatedXdmView
from pyxsd.pipeline.native import RelaxNgValidator
from pyxsd.providers import ProviderProbe, ProviderRegistry
from pyxsd.relaxng import RelaxNGDocument, RelaxNGElement, RelaxNGSchema
from pyxsd.remote import RemoteResourcePolicy
from pyxsd.resource_policy import ResourceData
from pyxsd.xdm import XdmDocument
from pyxsd_catalog import svg

NS = "catalog:pyxsd.official"
PROFILE_ID = f"{NS}/profile/svg-tiny-1.2@1"
REQUIREMENT_ID = f"{NS}/requirement/svg-tiny-1.2@1"
SCHEMA_ID = f"{NS}/schema/svg-tiny-1.2@1"
RESOURCE_ID = f"{NS}/resource/svg-tiny-1.2@2008-12-22"
ARCHIVE_URL = "https://www.w3.org/TR/2008/REC-SVGTiny12-20081222/REC-SVGTiny12-20081222.zip"
COLLECTION_KEY = "pyxsd.official:svg@1"
ENTRY_VALUE = "pyxsd_catalog.svg.extensions:svg_extensions"

PROVIDER_ID = f"{NS}/provider/svg-test-consumer@1"
FORMULA_ID = f"{NS}/formula/svg-test-drawing@1"
IMPLEMENTATION_ID = f"{NS}/implementation/svg-test-drawing@1"
PNG_FORMAT = FormatRef(
    "image/png", catalog_id=f"{NS}/format/svg-test-png@1", representation="binary"
)
SVG_FORMAT = FormatRef(
    "image/svg+xml", catalog_id=f"{NS}/format/svg@1", representation="xdm-document"
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "svg"
SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"

CONSUMER_TOML = """
catalog_version = 2
namespace = "pyxsd.official"
manifest_revision = "2026-12-24"

[providers.svg-test-consumer]
revision = "1"
kind = "python"
distribution = "pyxsd-catalog"
entry_point = "svg-test-consumer"
capabilities = ["render.svg-test"]

[formats.svg-test-png]
revision = "1"
representation = "binary"
media_type = "image/png"

[transforms.svg-test-consume]
revision = "1"
input = "format/svg@1"
output = "format/svg-test-png@1"
provider = "provider/svg-test-consumer@1"
capability = "render.svg-test"
required_bindings = ["svg"]

[formulas.svg-test-drawing]
revision = "1"
input = "format/svg@1"
output = "format/svg-test-png@1"
profile = "profile/svg-tiny-1.2@1"
required_bindings = ["svg"]
requirements = ["requirement/svg-tiny-1.2@1"]
guarantees = ["valid-svg"]

[implementations.svg-test-drawing]
revision = "1"
formula = "formula/svg-test-drawing@1"
steps = ["transform/svg-test-consume@1"]
guarantees = ["valid-svg"]
modes = [{ transport = "in-process" }]
"""


def _pub():
    from pyxsd_catalog.svg import publication

    return publication


@pytest.fixture(scope="session")
def svg_cache() -> Path:
    root = Path(tempfile.gettempdir()) / "pyxsd-catalog-svg-test-cache"
    svg.fetch_schema(cache_root=root)
    return root


@pytest.fixture
def svg_profile(catalog) -> object:
    return catalog.get(PROFILE_ID)


@pytest.fixture(autouse=True)
def deny_transport(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    attempts: list[str] = []

    def deny_fetch(self: object, url: str, *, limits: object) -> object:
        attempts.append(url)
        raise AssertionError(f"unexpected network fetch: {url}")

    def deny_dns(*args: object, **kwargs: object) -> object:
        attempts.append("dns")
        raise AssertionError("unexpected DNS resolution")

    monkeypatch.setattr(HttpClientTransport, "fetch", deny_fetch)
    monkeypatch.setattr(socket, "getaddrinfo", deny_dns)
    return attempts


@pytest.fixture(scope="session")
def bare_schema(svg_cache):
    return svg.compile_schema(cache_root=svg_cache, fresh=True, extension_policy="off")


@pytest.fixture(scope="session")
def enforce_schema(svg_cache):
    return svg.compile_schema(
        cache_root=svg_cache,
        fresh=True,
        extension_policy=ExtensionPolicy(
            collections=(COLLECTION_KEY,), extension_validation="enforce"
        ),
    )


def _parse(schema: object, xml: str | bytes) -> RelaxNGDocument:
    stream = StringIO(xml) if isinstance(xml, str) else BytesIO(xml)
    return schema.parse(stream)


class _Consumer:
    """Synthetic consumer counting checked drawings accepted by the boundary.

    ``attempts`` counts adapter invocations and ``calls`` counts drawings that
    passed the shared static boundary. Renderer-side subset rejections are
    recorded separately from pipeline gate decisions.
    """

    adapter_id = "test.svg-counting-consumer"
    config_digest = None

    def __init__(self) -> None:
        self.attempts = 0
        self.calls = 0
        self.drawings: list[bytes] = []
        self.rejections: list[str] = []

    def transform(self, input: TransformInput, context: AdapterContext) -> PipelineDocument:
        self.attempts += 1
        pub = _pub()
        try:
            data = pub.drawing_from_input(input)
        except ValueError as exc:
            self.rejections.append(str(exc))
        else:
            self.drawings.append(data)
            self.calls += 1
        return input.document.replace_xdm(
            input.document.xdm, action_id=context.action_id, format=PNG_FORMAT
        )


class _Provider:
    def __init__(self, consumer: _Consumer) -> None:
        self.consumer = consumer

    def probe(self, context: object) -> ProviderProbe:
        return ProviderProbe(
            context.provider_id, True, frozenset({"render.svg-test"}), "test", "1", {}, None
        )

    def supports_transport(self, transport: str, policy: object) -> bool:
        return transport == "in-process"

    def transform(self, record: object, *, resources: object, context: object) -> object:
        return self.consumer


def _store(svg_cache: Path) -> VerifiedResourceStore:
    return VerifiedResourceStore(
        ResourceCache(svg_cache), ResourceLimits(source_bytes=80 * 1024 * 1024)
    )


def _resource_policy(catalog: Catalog, store: VerifiedResourceStore) -> CatalogResourcePolicy:
    return CatalogResourcePolicy(
        catalog,
        RemoteResourcePolicy(),
        store=store,
        fetch_mode=FetchMode.OFFLINE,
    )


_SHARED_SCHEMAS: dict[tuple[str, bool], RelaxNGSchema] = {}


def _shared_rng_factory(
    *, resource, options, resource_policy, document, extensions=None, extension_policy=None
):
    key = (repr(extension_policy), extensions is not None)
    schema = _SHARED_SCHEMAS.get(key)
    if schema is None:
        validator = _pub().svg_rng_factory(
            resource=resource,
            options=options,
            resource_policy=resource_policy,
            document=document,
            extensions=extensions,
            extension_policy=extension_policy,
        )
        schema = validator.schema
        _SHARED_SCHEMAS[key] = schema
    return RelaxNgValidator(schema)


def _harness(
    tmp_path: Path,
    svg_cache: Path,
    *,
    granted: bool = True,
    consumer: _Consumer | None = None,
) -> SimpleNamespace:
    consumer = consumer if consumer is not None else _Consumer()
    path = tmp_path / "svg-publication-consumer.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(CONSUMER_TOML, encoding="utf-8")
    base = Catalog.discover(sources=[FileCatalogSource(path)])
    if granted:
        grant = ExtensionGrant(base, COLLECTION_KEY, entry_point_value=ENTRY_VALUE)
        catalog = Catalog.discover(sources=[FileCatalogSource(path)], extension_grants=(grant,))
    else:
        catalog = base
    store = _store(svg_cache)
    resource_policy = _resource_policy(catalog, store)
    providers = ProviderRegistry(catalog=catalog, entry_points=lambda: ())
    providers.register(catalog.get(PROVIDER_ID), lambda: _Provider(consumer))
    actions = ActionAdapterRegistry(schemas={"rng": _shared_rng_factory})
    pipeline = Pipeline(
        catalog=catalog,
        providers=providers,
        actions=actions,
        resource_policy=resource_policy,
    )
    return SimpleNamespace(
        catalog=catalog,
        pipeline=pipeline,
        consumer=consumer,
        resource_policy=resource_policy,
        store=store,
    )


def _document(xml: bytes, *, label: str = "drawing.svg") -> PipelineDocument:
    return PipelineDocument(
        (XdmDocument.parse(xml),),
        SVG_FORMAT,
        provenance=DocumentProvenance(SourceRef(label)),
    )


def _listed(h: SimpleNamespace, doc: PipelineDocument, policy: object = None):
    return h.pipeline.routes(
        doc,
        PNG_FORMAT,
        source=SVG_FORMAT,
        formula=FORMULA_ID,
        implementation=IMPLEMENTATION_ID,
        extension_policy=policy,
    )


def _run_route(h: SimpleNamespace, xml: bytes, policy: object = None) -> SimpleNamespace:
    doc = _document(xml)
    listed = _listed(h, doc, policy)
    assert listed.available, [item.remediation for item in listed.blocked]
    (candidate,) = listed.available
    result = h.pipeline.run_route(candidate, doc, extension_policy=policy)
    return SimpleNamespace(document=doc, candidate=candidate, result=result)


def _finding_codes(validation: object) -> list[str]:
    return [
        issue.code
        for issue in validation.report
        if issue.phase == "extension" and issue.details and issue.details.get("status") == "finding"
    ]


def _input_for(binding: BindingView) -> PipelineDocument:
    view = binding.validated_view
    return PipelineDocument(
        (view.xdm,),
        SVG_FORMAT,
        provenance=view.source,
    )


def test_publication_uses_the_validated_source(svg_profile, tmp_path, svg_cache, deny_transport):
    pub = _pub()
    shapes_bytes = (FIXTURES / "shapes.svg").read_bytes()
    changed_bytes = (FIXTURES / "changed.svg").read_bytes()
    cycle_bytes = (FIXTURES / "cycle.svg").read_bytes()

    # The fixture pair differs only by changing the solid red rectangle to green.
    root_el = ET.fromstring(shapes_bytes)
    rect_el = root_el.find(f".//{{{SVG_NS}}}rect")
    circle_el = root_el.find(f".//{{{SVG_NS}}}circle")
    assert rect_el is not None and circle_el is not None
    rx, ry = float(rect_el.attrib["x"]), float(rect_el.attrib["y"])
    rw, rh = float(rect_el.attrib["width"]), float(rect_el.attrib["height"])
    assert rx < 10 < rx + rw and ry < 10 < ry + rh
    cx, cy, cr = (float(circle_el.attrib[k]) for k in ("cx", "cy", "r"))
    assert cx - cr > rx + rw and 0 < cy - cr < cy + cr < 80
    assert root_el.attrib["width"] == "120" and root_el.attrib["height"] == "80"
    assert shapes_bytes.count(b'fill="#ff0000"') == 1
    assert changed_bytes == shapes_bytes.replace(b'fill="#ff0000"', b'fill="#00ff00"', 1)

    # Bare and off renders need neither a renderer nor a Python collection grant.
    for bare_label, bare_policy in (("bare", None), ("off", "off")):
        h = _harness(tmp_path / f"{bare_label}-shapes", svg_cache, granted=False)
        run = _run_route(h, shapes_bytes, bare_policy)
        assert run.result.validity is Validity.VALID
        assert run.candidate.gates == ("svg-valid",)
        assert h.consumer.attempts == 1 and h.consumer.calls == 1
        gate_nodes = [
            node for node in run.candidate.plan.nodes.values() if isinstance(node, GateNode)
        ]
        assert [(node.id, node.action) for node in gate_nodes] == [("svg-valid", "svg-rng")]
        validation = run.result.actions["svg-rng"].validations[0]
        assert validation.base_valid is True and validation.rules_valid is None
        binding = run.result.bindings["svg"]
        assert binding.name == "svg" and binding.source_action == "svg-rng"
        assert binding.validity is Validity.VALID
        assert isinstance(binding.bound_document, RelaxNGDocument)
        assert binding.value is binding.bound_document.root
        assert h.consumer.drawings[0] == pub.static_drawing(binding.bound_document)
        formula_lock = CatalogLock.create(h.catalog, FORMULA_ID, implementation=IMPLEMENTATION_ID)
        assert formula_lock.version == 2
        assert json.loads(formula_lock.to_json()).get("extensions", []) == []
        bare_lock = CatalogLock.create(h.catalog, PROFILE_ID)
        assert bare_lock.version == 1 and bare_lock.verify(h.catalog) == ()
        formula_record = h.catalog.get(FORMULA_ID)
        assert [str(ref) for ref in formula_record.requirements] == ["requirement/svg-tiny-1.2@1"]
        assert h.consumer.rejections == []

    # Authorized checks off/report/enforce on the two drawing inputs.
    off_h = _harness(tmp_path / "off-auth", svg_cache)
    off_run = _run_route(off_h, shapes_bytes, ExtensionPolicy(extension_validation="off"))
    assert off_run.result.validity is Validity.VALID and off_h.consumer.calls == 1

    for label, expected_fill in (("shapes", "#ff0000"), ("changed", "#00ff00")):
        payload = (FIXTURES / f"{label}.svg").read_bytes()
        h = _harness(tmp_path / f"enforce-{label}", svg_cache)
        run = _run_route(h, payload, ExtensionPolicy(extension_validation="enforce"))
        assert run.result.validity is Validity.VALID and h.consumer.calls == 1
        assert h.consumer.rejections == []
        (drawing,) = h.consumer.drawings
        assert expected_fill.encode("ascii") in drawing
        assert b'viewBox="0 0 120 80"' in drawing and b"preserveAspectRatio" in drawing
        assert b"pyxsd" not in drawing.lower()
        assert b'xmlns="http://www.w3.org/2000/svg"' in drawing
        assert b"<!--" not in drawing

    # A grammar-valid cycle reports without changing the grammar verdict in report
    # mode; the static boundary may still reject cyclic reference expansion.
    report_h = _harness(tmp_path / "report-cycle", svg_cache)
    report_run = _run_route(report_h, cycle_bytes, ExtensionPolicy(extension_validation="report"))
    assert report_run.result.validity is Validity.VALID
    report_val = report_run.result.actions["svg-rng"].validations[0]
    assert report_val.base_valid is True
    assert report_val.rules_valid is False
    assert report_val.effective_valid is True
    assert report_val.policy.extension_validation == "report"
    assert tuple(report_val.base_report) == ()
    assert _finding_codes(report_val) == ["circular-use"]
    report_issue = next(issue for issue in report_val.report if issue.code == "circular-use")
    assert report_issue.details["chain"] == ["#a", "#b", "#a"]
    assert report_run.result.bindings["svg"].bound_document.report.error_count == 0
    assert report_h.consumer.attempts == 1
    assert report_h.consumer.calls == 0 and len(report_h.consumer.rejections) == 1

    # Required (enforced) cycle failure blocks before any adapter or sink runs.
    enforce_h = _harness(tmp_path / "enforce-cycle", svg_cache)
    enforce_run = _run_route(
        enforce_h, cycle_bytes, ExtensionPolicy(extension_validation="enforce")
    )
    assert enforce_run.result.validity is Validity.INVALID
    assert enforce_h.consumer.calls == 0 and enforce_h.consumer.attempts == 0
    enforce_val = enforce_run.result.actions["svg-rng"].validations[0]
    assert enforce_val.base_valid is True
    assert enforce_val.rules_valid is False
    assert enforce_val.effective_valid is False
    assert _finding_codes(enforce_val) == ["circular-use"]
    enforce_issue = next(issue for issue in enforce_val.report if issue.code == "circular-use")
    assert enforce_issue.code == report_issue.code
    assert enforce_issue.location == report_issue.location
    assert enforce_issue.details["chain"] == report_issue.details["chain"]
    assert {k: v for k, v in enforce_issue.details.items() if k != "policy"} == {
        k: v for k, v in report_issue.details.items() if k != "policy"
    }

    # Wrong root and grammar failure are distinct from rule cycles.
    for label, payload in (
        ("wrong-root", f'<drawing xmlns="{SVG_NS}" width="120" height="80"/>'.encode()),
        ("grammar-fail", f'<svg xmlns="{SVG_NS}" width="120" height="80"><bogus/></svg>'.encode()),
    ):
        h = _harness(tmp_path / label, svg_cache)
        run = _run_route(h, payload, ExtensionPolicy(extension_validation="enforce"))
        assert run.result.actions["svg-rng"].validity is Validity.INVALID
        assert h.consumer.calls == 0 and h.consumer.attempts == 0

    # Malformed reference checks report warnings, never cycle violations, and the
    # static boundary rejects the malformed drawing independently.
    malformed_xml = (
        f'<svg xmlns="{SVG_NS}" xmlns:xlink="http://www.w3.org/1999/xlink" '
        f'width="120" height="80"><use xlink:href="#bad id"/></svg>'
    ).encode()
    malformed_h = _harness(tmp_path / "malformed-enforce", svg_cache)
    malformed_run = _run_route(
        malformed_h, malformed_xml, ExtensionPolicy(extension_validation="enforce")
    )
    assert malformed_run.result.validity is Validity.VALID
    malformed_val = malformed_run.result.actions["svg-rng"].validations[0]
    assert _finding_codes(malformed_val) == ["circular-use-malformed"]
    assert "circular-use" not in _finding_codes(malformed_val)
    assert malformed_val.rules_valid is True and malformed_val.violation_count == 0
    assert malformed_h.consumer.attempts == 1 and malformed_h.consumer.calls == 0

    # Denied host execution: explicit policy selection without a grant blocks at
    # planning and never calls the consumer; bare/off runs stay available.
    ungranted = _harness(tmp_path / "ungranted", svg_cache, granted=False)
    doc = _document(cycle_bytes)
    for mode in ("report", "enforce"):
        listed = _listed(ungranted, doc, ExtensionPolicy(extension_validation=mode))
        assert listed.available == ()
        assert listed.blocked
        assert any(
            "host grant" in item.summary
            for blocked in listed.blocked
            for item in blocked.remediation
        )
        assert ungranted.consumer.calls == 0 and ungranted.consumer.attempts == 0
    assert _listed(ungranted, doc, "off").available

    # Stale selection: a route planned under one policy refuses another policy at
    # run time before probing or invoking the consumer.
    stale_h = _harness(tmp_path / "stale", svg_cache)
    shapes_doc = _document(shapes_bytes)
    report_policy = ExtensionPolicy(extension_validation="report")
    enforced_policy = ExtensionPolicy(extension_validation="enforce")
    (route_report,) = _listed(stale_h, shapes_doc, report_policy).available
    with pytest.raises(RoutePlanningError):
        stale_h.pipeline.run_route(route_report, shapes_doc, extension_policy=enforced_policy)
    assert stale_h.consumer.calls == 0 and stale_h.consumer.attempts == 0

    plan = stale_h.pipeline.compile(
        svg_profile.id, document=shapes_doc, extension_policy=report_policy
    )
    with pytest.raises(PlanDefinitionError, match="differs"):
        stale_h.pipeline.run(plan, shapes_doc, extension_policy="off")
    assert stale_h.consumer.calls == 0 and stale_h.consumer.attempts == 0

    stale_lock = CatalogLock.create(stale_h.catalog, PROFILE_ID, extension_policy=report_policy)
    assert stale_lock.version == 3
    assert stale_lock.verify(stale_h.catalog, extension_policy=report_policy) == ()
    with pytest.raises(CatalogLockError, match="selection"):
        stale_lock.verify(stale_h.catalog, extension_policy="off")
    with pytest.raises(CatalogLockError, match="selection"):
        stale_lock.resolve(
            stale_h.catalog,
            policy=stale_h.resource_policy,
            extension_policy=enforced_policy,
        )
    assert stale_h.consumer.calls == 0

    # Foreign binding: a valid T14 binding from one drawing cannot be substituted
    # for another drawing's binding, nor pass the consumer boundary directly.
    foreign_h = _harness(tmp_path / "foreign", svg_cache)
    first_run = _run_route(foreign_h, shapes_bytes, report_policy)
    foreign_consumer = _Consumer()
    good_binding = first_run.result.bindings["svg"]
    other_doc = _document(changed_bytes, label="replacement.svg")
    foreign_input = TransformInput(other_doc, {"svg": good_binding}, {})
    with pytest.raises(AdapterExecutionError):
        foreign_consumer.transform(foreign_input, AdapterContext("foreign-check"))
    assert foreign_consumer.calls == 0 and foreign_consumer.attempts == 1
    with pytest.raises(AdapterExecutionError):
        pub.drawing_from_input(foreign_input)

    assert deny_transport == []


def test_t13_policy_selection_targets_svg_rng_and_data_closure(catalog, tmp_path):
    base = Catalog.discover()
    grant = ExtensionGrant(base, COLLECTION_KEY, entry_point_value=ENTRY_VALUE)
    granted = Catalog.discover(extension_grants=(grant,))
    scope = ExtensionScope(CatalogId.parse(PROFILE_ID), "svg-rng")
    report = granted.extension_selection(
        scope,
        extension_policy=ExtensionPolicy(
            collections=(COLLECTION_KEY,), extension_validation="report"
        ),
    )
    assert report.action == "svg-rng"
    assert str(report.target) == SCHEMA_ID
    assert report.policy.extension_validation == "report"
    assert [item.key for item in report.collections] == [COLLECTION_KEY]

    # A T13 selection naming the binding port normalizes to the same validate action.
    by_binding = granted.extension_selection(
        ExtensionScope(CatalogId.parse(PROFILE_ID), "svg"),
        extension_policy=ExtensionPolicy(
            collections=(COLLECTION_KEY,), extension_validation="enforce"
        ),
    )
    assert by_binding.action == "svg-rng"
    assert by_binding.policy.extension_validation == "enforce"

    off = granted.extension_selection(scope, extension_policy="off")
    assert off.collections == () and off.policy.extension_validation == "off"

    # The shared data requirement resolves the pinned archive record closure.
    requirement = catalog.get(REQUIREMENT_ID)
    assert str(requirement.requires["resource"]) == "resource/svg-tiny-1.2@2008-12-22"
    resource = catalog.get(RESOURCE_ID)
    assert resource.entry_sha256 == (
        "e9048dbaa193573d3244a3c652a9a13c2be551990577d28c08d53448115d10e7"
    )


def test_profile_standalone_compile_and_policy_selection(svg_profile, tmp_path, svg_cache):
    shapes_bytes = (FIXTURES / "shapes.svg").read_bytes()
    cycle_bytes = (FIXTURES / "cycle.svg").read_bytes()
    for label, payload, policy, expected_valid in (
        ("bare", shapes_bytes, None, True),
        ("off-cycle", cycle_bytes, "off", True),
        ("report-cycle", cycle_bytes, ExtensionPolicy(extension_validation="report"), True),
        ("enforce-cycle", cycle_bytes, ExtensionPolicy(extension_validation="enforce"), False),
    ):
        h = _harness(tmp_path / f"standalone-{label}", svg_cache)
        doc = _document(payload)
        plan = h.pipeline.compile(svg_profile.id, document=doc, extension_policy=policy)
        result = h.pipeline.run(plan, doc, extension_policy=policy)
        assert (result.validity is Validity.VALID) is expected_valid
        binding = result.bindings["svg"]
        assert isinstance(binding.bound_document, RelaxNGDocument)
        if label in ("bare", "off-cycle"):
            assert binding.bound_document.validation.rules_valid is None
        else:
            assert binding.bound_document.validation.policy.extension_validation == (
                "report" if label.startswith("report") else "enforce"
            )


def test_static_drawing_preserves_features_and_never_reopens_input(svg_profile, svg_cache):
    pub = _pub()
    schema = svg.compile_schema(cache_root=svg_cache, fresh=True, extension_policy="off")
    xml = f"""<svg xmlns="{SVG_NS}" xmlns:xlink="http://www.w3.org/1999/xlink"
  width="120px" height="80px" viewBox="0 0 120 80" preserveAspectRatio="none">
  <defs>
    <linearGradient id="grad" gradientUnits="userSpaceOnUse">
      <stop offset="0" stop-color="#ff0000"/><stop offset="1" stop-color="#0000ff"/>
    </linearGradient>
    <g id="unit"><rect x="0" y="0" width="6" height="4"/></g>
  </defs>
  <g id="layer" transform="translate(3 4)" fill="url(#grad)" stroke="#123456" stroke-width="1">
    <use xlink:href="#unit" x="2" y="2"/>
    <path d="M0 0 L10 10" fill="none"/>
    <ellipse cx="40" cy="20" rx="6" ry="3"/>
    <line x1="1" y1="2" x2="3" y2="4"/>
    <polyline points="0,0 4,4 8,0"/>
    <polygon points="1,1 5,1 5,5"/>
  </g>
</svg>"""
    # Parse from an in-memory stream whose source identity names no openable path.
    doc = schema.parse(BytesIO(xml.encode("utf-8")))
    assert doc.is_valid
    data = pub.static_drawing(doc)
    assert type(data) is bytes
    assert b"pyxsd" not in data.lower()
    root = ET.fromstring(data)
    assert root.tag == f"{{{SVG_NS}}}svg"
    assert root.attrib["viewBox"] == "0 0 120 80"
    assert root.attrib["preserveAspectRatio"] == "none"
    layer = root.find(f"{{{SVG_NS}}}g[@id='layer']")
    assert layer is not None
    assert layer.attrib["transform"] == "translate(3 4)"
    assert layer.attrib["fill"] == "url(#grad)"
    use = layer.find(f"{{{SVG_NS}}}use")
    assert use is not None and use.attrib[f"{{{XLINK_NS}}}href"] == "#unit"
    assert schema.parse(BytesIO(data)).is_valid

    shapes_bytes = (FIXTURES / "shapes.svg").read_bytes()
    assert pub.static_drawing(schema.parse(BytesIO(shapes_bytes))) == pub.static_drawing(
        schema.parse(BytesIO(shapes_bytes))
    )


def test_static_drawing_never_opens_document_source(svg_profile, svg_cache, tmp_path, monkeypatch):
    pub = _pub()
    schema = svg.compile_schema(cache_root=svg_cache, fresh=True, extension_policy="off")
    path = tmp_path / "input.svg"
    path.write_bytes((FIXTURES / "shapes.svg").read_bytes())
    doc = schema.parse(str(path))
    assert doc.is_valid
    expected = pub.static_drawing(doc)
    path.unlink()

    import builtins

    def no_open(*args: object, **kwargs: object) -> object:
        raise AssertionError("static_drawing attempted to open a file")

    monkeypatch.setattr(builtins, "open", no_open)
    assert pub.static_drawing(doc) == expected


def test_static_drawing_rejects_unsupported_grammar_valid_inputs(
    svg_profile, bare_schema, enforce_schema
):
    pub = _pub()

    def wrap(body: str) -> str:
        return (
            f'<svg xmlns="{SVG_NS}" xmlns:xlink="http://www.w3.org/1999/xlink" '
            f'width="120" height="80" viewBox="0 0 120 80">{body}</svg>'
        )

    cases = {
        "animate": wrap(
            '<rect width="5" height="5"><animate attributeName="x" from="1" to="5" dur="1s"/></rect>'
        ),
        "set": wrap(
            '<rect width="5" height="5"><set attributeName="fill" to="blue" begin="1s"/></rect>'
        ),
        "external-image": wrap(
            '<image xlink:href="https://evil.invalid/a.png" width="10" height="10"/>'
        ),
        "link": wrap('<a xlink:href="https://evil.invalid"><rect width="5" height="5"/></a>'),
        "use-absolute": wrap('<use xlink:href="https://evil.invalid/a.svg#x"/>'),
        "use-relative": wrap('<use xlink:href="other.svg#x"/>'),
        "use-scheme-relative": wrap('<use xlink:href="//evil.invalid/a.svg#x"/>'),
        "use-script-scheme": wrap('<use xlink:href="javascript:alert(1)"/>'),
        "use-malformed-frag": wrap('<use xlink:href="#bad id"/>'),
        "use-empty-frag": wrap('<use xlink:href="#"/>'),
        "use-unresolved": wrap('<use xlink:href="#missing"/>'),
        "use-ambiguous": wrap(
            '<g id="dup"><rect width="1" height="1"/></g>'
            '<g id="dup"><rect width="2" height="2"/></g><use xlink:href="#dup"/>'
        ),
        "paint-url-external": wrap(
            '<rect width="5" height="5" fill="url(https://evil.invalid/g)"/>'
        ),
        "paint-url-quoted-external": wrap(
            '<rect width="5" height="5" fill="url(\'https://evil.invalid/g\')"/>'
        ),
        "paint-url-dquoted-missing": wrap('<rect width="5" height="5" fill=\'url("#missing")\'/>'),
        "paint-url-missing": wrap('<rect width="5" height="5" fill="url(#missing)"/>'),
        "paint-url-nongradient": wrap(
            '<rect id="target" width="5" height="5"/><rect width="5" height="5" fill="url(#target)"/>'
        ),
        "paint-url-malformed": wrap(
            '<rect width="5" height="5" fill="url(http://evil.invalid/a(b)"/>'
        ),
        "root-percent-viewport": f'<svg xmlns="{SVG_NS}" width="100%" height="80"><rect width="5" height="5"/></svg>',
        "root-huge-viewport": f'<svg xmlns="{SVG_NS}" width="1e20" height="80"><rect width="5" height="5"/></svg>',
        "viewbox-huge": f'<svg xmlns="{SVG_NS}" width="120" height="80" viewBox="0 0 1e20 80"><rect width="5" height="5"/></svg>',
        "use-cycle": (FIXTURES / "cycle.svg").read_text(encoding="utf-8"),
    }
    for label, xml in cases.items():
        doc = _parse(bare_schema, xml)
        assert doc.is_valid, (
            f"{label} should pass pinned grammar: {[i.message for i in doc.report.issues]}"
        )
        with pytest.raises(ValueError):
            pub.static_drawing(doc)

    # Enforced checks alone pass warnings and non-rule geometry; static rendering refuses.
    for label in ("paint-url-external", "use-ambiguous", "animate", "root-percent-viewport"):
        edoc = _parse(enforce_schema, cases[label])
        assert edoc.is_valid
        edoc.validation.require_valid()
        with pytest.raises(ValueError):
            pub.static_drawing(edoc)

    # Quoted local gradient URLs and named/hex/rgb/currentColor paints succeed.
    good_paint = wrap(
        '<defs><linearGradient id="lg"><stop offset="0" stop-color="red"/>'
        '<stop offset="1" stop-color="rgb(0, 0, 255)"/></linearGradient></defs>'
        '<rect width="5" height="5" fill="url(\'#lg\')"/>'
        '<rect x="10" width="5" height="5" fill=\'url("#lg")\'/>'
        '<rect x="20" width="5" height="5" fill="#abc"/>'
        '<rect x="30" width="5" height="5" fill="rgb(10%, 20%, 30%)" color="blue"/>'
        '<rect x="40" width="5" height="5" fill="currentColor"/>'
        '<rect x="50" width="5" height="5" fill="none" stroke="#aabbcc"/>'
    )
    gdoc = _parse(bare_schema, good_paint)
    assert gdoc.is_valid, [i.message for i in gdoc.report.issues]
    out = pub.static_drawing(gdoc)
    assert b"url(" in out and b"#lg" in out

    # Numeric and viewport edge arms.
    with pytest.raises(ValueError):
        pub._viewport_length("9" * 400, "width")
    with pytest.raises(ValueError):
        pub._viewport_length("999999", "width")
    with pytest.raises(ValueError):
        pub._viewport_length("0", "width")
    with pytest.raises(ValueError):
        pub._viewport_length(None, "width")
    with pytest.raises(ValueError):
        pub._check_shape_number("9" * 400)
    with pytest.raises(ValueError):
        pub._check_shape_number("99999999")
    with pytest.raises(ValueError):
        pub._check_shape_number("not-a-number")
    vb_root = RelaxNGElement.from_etree(
        ET.fromstring(f'<svg xmlns="{SVG_NS}" width="10" height="10" viewBox="0 0 10"/>')
    )
    with pytest.raises(ValueError):
        pub._check_viewport(vb_root)
    for bad_vb in ("0 0 -5 10", "0 0 10 0", "0 0 10 1e999", "1e20 0 10 10"):
        bad_root = RelaxNGElement.from_etree(
            ET.fromstring(f'<svg xmlns="{SVG_NS}" width="10" height="10" viewBox="{bad_vb}"/>')
        )
        with pytest.raises(ValueError):
            pub._check_viewport(bad_root)
    no_vb_root = RelaxNGElement.from_etree(
        ET.fromstring(f'<svg xmlns="{SVG_NS}" width="10px" height="10px"/>')
    )
    pub._check_viewport(no_vb_root)
    pub._check_shape_number("12px")
    pub._check_shape_number("50%")


def test_static_drawing_rejects_nonallowlisted_and_event_content(svg_profile, monkeypatch):
    pub = _pub()

    def tree(xml: str) -> RelaxNGElement:
        return RelaxNGElement.from_etree(ET.fromstring(xml))

    bad_trees = [
        f'<svg xmlns="{SVG_NS}" width="10" height="10"><script/></svg>',
        f'<svg xmlns="{SVG_NS}" width="10" height="10"><style/></svg>',
        f'<svg xmlns="{SVG_NS}" width="10" height="10"><foreignObject/></svg>',
        f'<svg xmlns="{SVG_NS}" width="10" height="10"><metadata/></svg>',
        f'<svg xmlns="{SVG_NS}" width="10" height="10"><rect width="2" height="2" onload="x()"/></svg>',
        f'<svg xmlns="{SVG_NS}" width="10" height="10"><rect width="2" height="2" style="fill:red"/></svg>',
        f'<svg xmlns="{SVG_NS}" width="10" height="10" xmlns:h="http://evil.invalid"><h:div/></svg>',
        f'<svg xmlns="{SVG_NS}" width="10" height="10" xmlns:h="http://evil.invalid" h:a="1"/>',
        f'<svg xmlns="{SVG_NS}" width="10" height="10" xml:lang="en"/>',
        f'<svg xmlns="{SVG_NS}" width="10" height="10" xmlns:xlink="{XLINK_NS}"><rect width="2" height="2" xlink:href="#r"/></svg>',
        f'<svg xmlns="{SVG_NS}" width="10" height="10" xmlns:xlink="{XLINK_NS}" xlink:title="t"/>',
        f'<svg xmlns="{SVG_NS}" width="10" height="10"><use href="#a"/></svg>',
        f'<svg xmlns="{SVG_NS}" width="10" height="10"><rect width="2" height="2" fill="expression(alert(1))"/></svg>',
        f'<svg xmlns="{SVG_NS}" width="10" height="10"><rect width="2" height="2" fill="u\\72l(http://evil)"/></svg>',
        f'<svg xmlns="{SVG_NS}" width="10" height="10"><stop stop-color="url(http://evil)"/></svg>',
        f'<svg xmlns="{SVG_NS}" width="10" height="10"><rect width="2" height="2" fill="url( #bad id )"/></svg>',
        '<svg width="10" height="10"/>',
        f'<svg xmlns="{SVG_NS}" width="10" height="10" xmlns:xlink="{XLINK_NS}"><use xlink:href=" #bad"/></svg>',
        f'<svg xmlns="{SVG_NS}" width="10" height="10" xmlns:xlink="{XLINK_NS}"><use xlink:href="#unknown:colon"/></svg>',
    ]
    for xml in bad_trees:
        with pytest.raises(ValueError):
            pub._check_tree(tree(xml))

    ok = tree(
        f'<svg xmlns="{SVG_NS}" width="10" height="10" xml:space="preserve" display="inline">'
        f'<rect width="2" height="2" visibility="visible" fill="none" stroke="none"/></svg>'
    )
    pub._check_tree(ok)

    assert pub._local_fragment("#abc") == "abc"
    with pytest.raises(ValueError):
        pub._local_fragment(" #abc")
    with pytest.raises(ValueError):
        pub._local_fragment("?q=#abc")

    # Reference expansion budget guard covers blowup on a small tree.
    small = tree(
        f'<svg xmlns="{SVG_NS}" width="10" height="10"><g><rect width="1" height="1"/></g></svg>'
    )
    monkeypatch.setattr(pub, "_MAX_EXPANSIONS", 2)
    with pytest.raises(ValueError):
        pub._check_tree(small)


def test_static_drawing_budgets_and_document_contract(
    svg_profile, monkeypatch: pytest.MonkeyPatch, bare_schema
):
    pub = _pub()
    doc = _parse(bare_schema, (FIXTURES / "shapes.svg").read_bytes())
    path_doc = _parse(
        bare_schema, f'<svg xmlns="{SVG_NS}" width="10" height="10"><path d="M1 2 L3 4"/></svg>'
    )

    with monkeypatch.context() as m:
        m.setattr(pub, "_MAX_ELEMENTS", 1)
        with pytest.raises(ValueError):
            pub.static_drawing(doc)
    with monkeypatch.context() as m:
        m.setattr(pub, "_MAX_ATTR_TEXT", 2)
        with pytest.raises(ValueError):
            pub.static_drawing(path_doc)
    with monkeypatch.context() as m:
        m.setattr(pub, "_MAX_OUTPUT_BYTES", 8)
        with pytest.raises(ValueError):
            pub.static_drawing(doc)

    with pytest.raises(TypeError):
        pub.static_drawing(object())

    toy = (
        '<grammar xmlns="http://relaxng.org/ns/structure/1.0">'
        '<start><element name="other"><attribute name="width"/>'
        '<attribute name="height"/></element></start></grammar>'
    )
    toy_schema = RelaxNGSchema.compile(BytesIO(toy.encode("ascii")))
    toy_doc = toy_schema.parse(StringIO('<other width="10" height="10"/>'))
    assert toy_doc.is_valid
    with pytest.raises(ValueError, match="pinned"):
        pub.static_drawing(toy_doc)

    invalid_doc = _parse(bare_schema, f'<svg xmlns="{SVG_NS}" width="10" height="10"><nope/></svg>')
    with pytest.raises(ValidationError):
        pub.static_drawing(invalid_doc)
    stale_doc = _parse(bare_schema, (FIXTURES / "shapes.svg").read_bytes())
    stale_doc.root.set_attribute("width", "121")
    assert not stale_doc.interpretations_current
    with pytest.raises(ExtensionValidationIncompleteError):
        pub.static_drawing(stale_doc)


def test_drawing_from_input_binding_ownership(svg_profile, tmp_path, svg_cache):
    pub = _pub()
    h = _harness(tmp_path / "ownership", svg_cache)
    shapes_bytes = (FIXTURES / "shapes.svg").read_bytes()
    run = _run_route(h, shapes_bytes, ExtensionPolicy(extension_validation="report"))
    binding = run.result.bindings["svg"]
    doc = binding.bound_document
    view = binding.validated_view
    pipeline_doc = _input_for(binding)
    real_input = TransformInput(pipeline_doc, {"svg": binding}, {})
    assert pub.drawing_from_input(real_input) == pub.static_drawing(doc)

    with pytest.raises(TypeError):
        pub.drawing_from_input(object())
    with pytest.raises(AdapterExecutionError):
        pub.drawing_from_input(TransformInput(pipeline_doc, {}, {}))

    other_input_doc = _document((FIXTURES / "changed.svg").read_bytes(), label="other.svg")
    with pytest.raises(AdapterExecutionError):
        pub.drawing_from_input(TransformInput(other_input_doc, {"svg": binding}, {}))

    def reject(b: BindingView) -> None:
        with pytest.raises(AdapterExecutionError):
            pub.drawing_from_input(TransformInput(pipeline_doc, {"svg": b}, {}))

    reject(
        BindingView(
            "svg", doc.root, Validity.VALID, "other-rng", validated_view=view, bound_document=doc
        )
    )
    reject(
        BindingView(
            "svg", doc.root, Validity.INVALID, "svg-rng", validated_view=view, bound_document=doc
        )
    )
    reject(BindingView("svg", object(), Validity.VALID, "svg-rng"))
    reject(BindingView("svg", doc.root, Validity.VALID, "svg-rng", bound_document=doc))

    other_action_view = ValidatedXdmView(
        "other-action", view.xdm, view.source, schema_pool=view.schema_pool, checked_document=doc
    )
    reject(
        BindingView(
            "svg",
            doc.root,
            Validity.VALID,
            "svg-rng",
            validated_view=other_action_view,
            bound_document=doc,
        )
    )

    other_doc = _parse(doc.schema, (FIXTURES / "changed.svg").read_bytes())
    other_checked = ValidatedXdmView(
        view.action_id,
        view.xdm,
        view.source,
        schema_pool=view.schema_pool,
        checked_document=other_doc,
    )
    reject(
        BindingView(
            "svg",
            doc.root,
            Validity.VALID,
            "svg-rng",
            validated_view=other_checked,
            bound_document=doc,
        )
    )

    other_schema = svg.compile_schema(cache_root=svg_cache, fresh=True, extension_policy="off")
    other_pool = ValidatedXdmView(
        view.action_id, view.xdm, view.source, schema_pool=other_schema, checked_document=doc
    )
    reject(
        BindingView(
            "svg",
            doc.root,
            Validity.VALID,
            "svg-rng",
            validated_view=other_pool,
            bound_document=doc,
        )
    )

    fresh_xdm = XdmDocument.parse(shapes_bytes)
    assert fresh_xdm is not view.xdm
    other_xdm_view = ValidatedXdmView(
        view.action_id, fresh_xdm, view.source, schema_pool=view.schema_pool, checked_document=doc
    )
    reject(
        BindingView(
            "svg",
            doc.root,
            Validity.VALID,
            "svg-rng",
            validated_view=other_xdm_view,
            bound_document=doc,
        )
    )

    stale_h = _harness(tmp_path / "stale-bound", svg_cache)
    stale_binding = _run_route(stale_h, shapes_bytes).result.bindings["svg"]
    stale_doc = stale_binding.bound_document
    stale_doc.root.set_attribute("width", "130")
    with pytest.raises(AdapterExecutionError):
        pub.drawing_from_input(
            TransformInput(_input_for(stale_binding), {"svg": stale_binding}, {})
        )


def test_svg_rng_factory_contract_and_exports(svg_profile, svg_cache):
    pub = _pub()
    assert pub.__all__ == [
        "PROFILE_ID",
        "REQUIREMENT_ID",
        "drawing_from_input",
        "drawing_viewport",
        "static_drawing",
        "svg_rng_factory",
    ]
    assert pub.PROFILE_ID == PROFILE_ID
    assert pub.REQUIREMENT_ID == REQUIREMENT_ID
    for name in ("drawing_from_input", "drawing_viewport", "static_drawing", "svg_rng_factory"):
        doc = getattr(pub, name).__doc__
        assert doc and ":param" in doc and ":returns:" in doc

    cat = Catalog.discover()
    policy = _resource_policy(cat, _store(svg_cache))
    resource = policy.read(RESOURCE_ID, base=None, purpose="schema")
    assert isinstance(resource, ResourceData)
    doc = _document((FIXTURES / "shapes.svg").read_bytes())

    with pytest.raises(TypeError):
        pub.svg_rng_factory(
            resource=resource,
            options={},
            resource_policy=RemoteResourcePolicy(),
            document=doc,
        )
    with pytest.raises(PlanDefinitionError):
        pub.svg_rng_factory(
            resource=resource,
            options={"unsupported": True},
            resource_policy=policy,
            document=doc,
        )
    wrong = ResourceData(resource.source_id, b"not the driver")
    with pytest.raises(PlanDefinitionError):
        pub.svg_rng_factory(
            resource=wrong,
            options={},
            resource_policy=policy,
            document=doc,
        )

    validator = pub.svg_rng_factory(
        resource=resource,
        options={},
        resource_policy=policy,
        document=doc,
    )
    assert isinstance(validator, RelaxNgValidator)

    member_policy = pub._ArchiveMemberPolicy(policy)
    identity = (
        f"{urljoin(ARCHIVE_URL, 'REC-SVGTiny12-20081222/relaxng/Tiny-1.2.rng')}#{RESOURCE_ID}"
    )
    direct = member_policy.read(
        "https://www.w3.org/TR/2008/REC-SVGTiny12-20081222/REC-SVGTiny12-20081222/relaxng/datatypes.rng",
        base=identity,
        purpose="schema",
    )
    assert b"<" in direct.content
    with pytest.raises(ResourceUnavailable):
        member_policy.read("https://example.invalid/absent.rng", base=None, purpose="schema")
