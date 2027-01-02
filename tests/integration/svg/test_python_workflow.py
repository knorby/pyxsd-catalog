"""Python API workflow over the installed SVG catalog, offline after explicit fetch.

The installed catalog is exercised through its public Python interfaces only:
metadata and preflight inspection import no supplier or renderer and start no
process; acquisition is explicit; extension policy, private overrides, batch
operations, version-1 locks, bundles, discovered routes, and real PNG/PDF
renders all observe the same verified store and discovered transform graph.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from dataclasses import asdict
from io import BytesIO
from pathlib import Path

import pytest
from workflow_support import (
    ARCHIVE_SHA256,
    BOUNDS_OP,
    CHANGED_DRAWING,
    CLI_REQUIREMENT_ID,
    COLLECTION_KEY,
    CYCLE_DRAWING,
    DRAWING,
    ENTRY_VALUE,
    INNER_RECTS_SELECT,
    PDF_FORMAT,
    PLATE_PATH,
    PNG_FORMAT,
    POINT_OP,
    PROFILE_ID,
    RESOURCE_ID,
    RESVG_PROVIDER_ID,
    SCHEMA_ID,
    SVG_FORMAT,
    SVG_PDF_FORMULA_ID,
    SVG_PNG_FORMULA_ID,
    SVG_PNG_TRANSFORM_ID,
    SVG_XHTML_TRANSFORM_ID,
    WEASY_PROVIDER_ID,
    XHTML_PACKAGE_FORMAT,
    XHTML_PDF_TRANSFORM_ID,
    assert_drawing_pdf,
    assert_drawing_png,
    binary_payload,
    cycle_issue_from_dto,
    rule_annotations,
    shared_svg_cache,
)

from pyxsd import ExtensionPolicy, HttpClientTransport, operation
from pyxsd.catalog import (
    Catalog,
    CatalogId,
    CatalogLock,
    CatalogLockError,
    CatalogResourcePolicy,
    ExtensionGrant,
    FetchMode,
    ResourceCache,
    ResourceLimits,
    ResourceUnavailable,
    VerifiedResourceStore,
    build_bundle,
    import_bundle,
    resolve_formula,
)
from pyxsd.exceptions import PyXSDError
from pyxsd.formats.xhtml import compose_xhtml
from pyxsd.operation_service import call_operation, describe_operations
from pyxsd.pipeline import (
    AdapterContext,
    BinaryFileSink,
    DocumentProvenance,
    FileDestination,
    FormatRef,
    Pipeline,
    PipelineDocument,
    PipelineExecutionError,
    PipelineResource,
    SourceRef,
    Validity,
)
from pyxsd.pipeline.presentation import present_result, present_routes
from pyxsd.providers import ProviderRegistry
from pyxsd.remote import RemoteLimits, RemoteResourcePolicy, RemoteResponse
from pyxsd.xdm import XdmDocument
from pyxsd_catalog import svg
from pyxsd_catalog.svg import geometry

pytestmark = pytest.mark.ci_group_c

SOURCE_BYTES = 80 * 1024 * 1024


@pytest.fixture(scope="module")
def svg_cache() -> Path:
    return shared_svg_cache()


def _granted_catalog() -> Catalog:
    base = Catalog.discover()
    grant = ExtensionGrant(base, COLLECTION_KEY, entry_point_value=ENTRY_VALUE)
    return Catalog.discover(extension_grants=(grant,))


def _pipeline(catalog: Catalog, cache_root: Path, *, registry: ProviderRegistry | None = None):
    store = VerifiedResourceStore(
        ResourceCache(cache_root), ResourceLimits(source_bytes=SOURCE_BYTES)
    )
    policy = CatalogResourcePolicy(
        catalog,
        RemoteResourcePolicy(allowed_origins=("https://www.w3.org",)),
        store=store,
        fetch_mode=FetchMode.OFFLINE,
    )
    providers = ProviderRegistry(catalog=catalog) if registry is None else registry
    return Pipeline(catalog=catalog, providers=providers, resource_policy=policy)


def _document(xml: bytes, label: str = "drawing.svg") -> PipelineDocument:
    return PipelineDocument(
        (XdmDocument.parse(xml),),
        SVG_FORMAT,
        provenance=DocumentProvenance(SourceRef(label)),
    )


class _RecordingTransport:
    def __init__(self) -> None:
        self.inner = HttpClientTransport()
        self.urls: list[str] = []

    def fetch(self, url: str, *, limits: object) -> RemoteResponse:
        self.urls.append(url)
        return self.inner.fetch(url, limits=limits)


def test_metadata_and_preflight_need_no_process_network_or_supplier_import():
    import subprocess
    import sys
    import textwrap

    script = textwrap.dedent(
        f"""
        import socket, subprocess, sys

        def forbidden(*args, **kwargs):
            raise AssertionError("metadata inspection spawned a process, fetched, or queried DNS")

        subprocess.Popen = forbidden
        from pyxsd import HttpClientTransport
        from pyxsd.catalog import (
            Catalog, FormulaPreflight, ResourceCache, ResourceLimits, VerifiedResourceStore,
            resolve_formula,
        )
        HttpClientTransport.fetch = forbidden
        socket.getaddrinfo = forbidden

        catalog = Catalog.discover()
        for identifier in (
            {SCHEMA_ID!r}, {RESOURCE_ID!r}, {PROFILE_ID!r},
            {CLI_REQUIREMENT_ID!r}, {RESVG_PROVIDER_ID!r}, {WEASY_PROVIDER_ID!r},
            {SVG_PNG_TRANSFORM_ID!r}, {SVG_XHTML_TRANSFORM_ID!r},
            {XHTML_PDF_TRANSFORM_ID!r}, {SVG_PNG_FORMULA_ID!r}, {SVG_PDF_FORMULA_ID!r},
        ):
            catalog.get(identifier)
        methods = catalog.methods_for({SCHEMA_ID!r})
        assert {{rule.local_id for rule in methods.rules}} >= {{"negative-dimensions", "circular-use"}}
        assert {{spec.name for spec in methods.operations}} >= {{
            "area", "contains_point", "local_bounds", "path_data", "point_at_length", "total_length",
        }}
        store = VerifiedResourceStore(ResourceCache("prefetch-cache"), ResourceLimits(source_bytes={SOURCE_BYTES}))
        preflight = FormulaPreflight(catalog, store)
        png_report = preflight.describe({SVG_PNG_FORMULA_ID!r})
        pdf_report = preflight.describe({SVG_PDF_FORMULA_ID!r})
        assert png_report.candidates and pdf_report.candidates
        assert all(candidate.state == "declared" for candidate in png_report.candidates)
        assert all(candidate.state == "declared" for candidate in pdf_report.candidates)
        resolved = resolve_formula(catalog, {SVG_PNG_FORMULA_ID!r})
        assert resolved.profile is not None and str(resolved.profile.id) == {PROFILE_ID!r}
        assert dict(resolved.requirements) == {{}}
        assert [str(item.id) for item in catalog.schema_source({SCHEMA_ID!r}).closure] == [
            {RESOURCE_ID!r}
        ]
        for module in (
            "pyxsd_catalog.svg.geometry",
            "pyxsd_catalog.svg.extensions",
            "pyxsd_catalog.svg.publication",
            "pyxsd_catalog.svg.adapters.resvg",
            "pyxsd_catalog.svg.adapters.xhtml",
            "weasyprint",
            "reportlab",
            "html5lib",
        ):
            assert module not in sys.modules, module
        assert sorted(name for name in sys.modules if name.startswith("pyxsd_catalog")) == [
            "pyxsd_catalog",
            "pyxsd_catalog.catalog",
        ]
        print("METADATA_OK")
        """
    )
    completed = subprocess.run(
        [sys.executable, "-I", "-c", script],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "METADATA_OK" in completed.stdout


def test_offline_compile_on_empty_cache_fails_closed_without_transport(tmp_path, monkeypatch):
    import subprocess

    def forbidden(*args, **kwargs):
        raise AssertionError("offline compile started a process or transport")

    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(HttpClientTransport, "fetch", forbidden)
    cache = tmp_path / "empty-cache"
    source = Catalog.discover().schema_source(SCHEMA_ID, cache_root=cache)
    with pytest.raises(ResourceUnavailable) as error:
        source.compile(fresh=True)
    assert error.value.remediation is not None
    assert not cache.exists() or not [path for path in cache.rglob("*") if path.is_file()]


def test_explicit_fetch_provisions_only_selected_closure_and_routes_never_fetch(tmp_path):
    catalog = Catalog.discover()
    recorder = _RecordingTransport()
    store = VerifiedResourceStore(
        ResourceCache(tmp_path / "store"), ResourceLimits(source_bytes=SOURCE_BYTES)
    )
    remote = RemoteResourcePolicy(
        transport=recorder,
        allowed_origins=("https://www.w3.org",),
        limits=RemoteLimits(response_bytes=SOURCE_BYTES),
    )
    route_store = VerifiedResourceStore(
        ResourceCache(tmp_path / "route-store"), ResourceLimits(source_bytes=SOURCE_BYTES)
    )
    route_policy = CatalogResourcePolicy(
        catalog, remote, store=route_store, fetch_mode=FetchMode.ON_DEMAND
    )
    pipeline = Pipeline(
        catalog=catalog,
        providers=ProviderRegistry(catalog=catalog),
        resource_policy=route_policy,
    )
    document = _document(DRAWING)
    planning = pipeline.routes(
        document, PNG_FORMAT, source=SVG_FORMAT, formula=SVG_PNG_FORMULA_ID, extension_policy="off"
    )
    assert not planning.available and planning.blocked
    assert all(blocked.remediation for blocked in planning.blocked)
    assert recorder.urls == []

    policy = CatalogResourcePolicy(catalog, remote, store=store, fetch_mode=FetchMode.ON_DEMAND)
    views = catalog.fetch([RESOURCE_ID], store, policy)
    assert [str(view.record_id) for view in views] == [RESOURCE_ID]
    assert views[0].source_digest == ARCHIVE_SHA256
    assert recorder.urls and all(
        url.startswith("https://www.w3.org/") and "REC-SVGTiny12-20081222" in url
        for url in recorder.urls
    ), recorder.urls
    unrelated = catalog.get("catalog:pyxsd-catalog/resource/musicxml-oasis-catalog@1")
    assert not store.contains(unrelated)


def test_private_extension_override_family_defaults_hiding_and_revalidation(svg_cache):
    granted = _granted_catalog()

    class PrivateRect(geometry.TinyAreaMixin):
        __slots__ = ()

        @operation
        def area(self) -> float:
            """Return doubled area for this private selection only.

            :example: area()
            """
            return 2.0 * svg.area(self, profile="tiny")

    class PlainHiddenRect(geometry.TinyAreaMixin):
        __slots__ = ()

        def area(self) -> float:
            return 999.0

    private_ext = svg.svg_extensions()
    private_ext.for_element(
        f"{{{'http://www.w3.org/2000/svg'}}}rect", fallback="view", mixin=PrivateRect
    )
    source = granted.schema_source(SCHEMA_ID, cache_root=svg_cache)
    private_schema = source.compile(extensions=private_ext, fresh=True)
    private_plate = private_schema.parse(BytesIO(DRAWING)).view_at(PLATE_PATH).node
    assert private_plate.area() == 2560.0

    # Bare and off compilations select no Python mixins or rules.
    for bare_schema in (
        Catalog.discover().schema_source(SCHEMA_ID, cache_root=svg_cache).compile(fresh=True),
        Catalog.discover()
        .schema_source(SCHEMA_ID, cache_root=svg_cache)
        .compile(extension_policy="off", fresh=True),
    ):
        bare_doc = bare_schema.parse(BytesIO(DRAWING))
        assert not hasattr(bare_doc.view_at(PLATE_PATH).node, "area")
        assert bare_doc.validation.status == "disabled"

    # Explicit declared selection through a host-granted catalog binds the family default.
    auto_schema = source.compile(extensions="declared", fresh=True)
    auto_doc = auto_schema.parse(BytesIO(DRAWING))
    assert auto_doc.view_at(PLATE_PATH).node.area() == 1280.0
    assert auto_doc.validation.policy.extension_validation == "report"
    builder_schema = source.compile(extensions=granted.extensions_for(SCHEMA_ID), fresh=True)
    assert builder_schema.parse(BytesIO(DRAWING)).view_at(PLATE_PATH).node.area() == 1280.0

    # A plain undecorated override hides the operation from describe and the call surface.
    hiding = svg.svg_extensions()
    hiding.for_element(f"{{{'http://www.w3.org/2000/svg'}}}rect", mixin=PlainHiddenRect)
    hide_doc = source.compile(extensions=hiding, fresh=True).parse(BytesIO(DRAWING))
    hidden_names = {
        spec.name for spec in describe_operations(hide_doc, selection=PLATE_PATH).operations
    }
    assert "area" not in hidden_names
    assert hide_doc.view_at(PLATE_PATH).node.area() == 999.0

    # Mutating a parsed document rejects held views and revalidates to a fresh tree.
    edit_doc = auto_schema.parse(BytesIO(DRAWING))
    held_view = edit_doc.view_at(PLATE_PATH)
    edit_plate = held_view.node
    edit_plate.set_attribute("width", "50")
    with pytest.raises(PyXSDError):
        _ = held_view.node
    assert edit_doc.interpretations_current is False
    revalidated = edit_doc.revalidate()
    new_plate = revalidated.view_at(PLATE_PATH).node
    assert revalidated.is_valid and new_plate.area() == 1600.0
    assert auto_doc.view_at(PLATE_PATH).node.area() == 1280.0


def test_batch_operations_and_receiver_discovery(svg_cache):
    catalog = _granted_catalog()
    source = catalog.schema_source(SCHEMA_ID, cache_root=svg_cache)
    auto_doc = source.compile(extensions="declared", fresh=True).parse(BytesIO(DRAWING))
    point = call_operation(
        auto_doc, POINT_OP, {"x": 10, "y": 50}, selection=INNER_RECTS_SELECT, many=True
    )
    bounds = call_operation(auto_doc, BOUNDS_OP, {}, selection=INNER_RECTS_SELECT, many=True)
    assert [item.value for item in point.items] == [True, False]
    assert [item.error for item in point.items] == [None, None]
    assert [item.location.path[-1].index for item in point.items] == [1, 2]
    assert [list(item.value) for item in bounds.items] == [
        [6.0, 44.0, 14.0, 14.0],
        [24.0, 44.0, 20.0, 14.0],
    ]
    assert point.operation_id == POINT_OP and bounds.operation_id == BOUNDS_OP
    assert sorted(
        {spec.selector.receiver for spec in auto_doc.methods_at(PLATE_PATH).operations}
    ) == ["direct"]


def test_version_1_locks_scope_svg_formula_dependencies_and_extension_policy(svg_cache):
    granted = _granted_catalog()
    png_lock = CatalogLock.create(granted, SVG_PNG_FORMULA_ID, transforms=[SVG_PNG_TRANSFORM_ID])
    pdf_lock = CatalogLock.create(
        granted,
        SVG_PDF_FORMULA_ID,
        transforms=[SVG_XHTML_TRANSFORM_ID, XHTML_PDF_TRANSFORM_ID],
    )
    assert png_lock.version == 1 and png_lock.verify(granted) == ()
    png_text = png_lock.to_json()
    assert "resvg-cli" in png_text and "weasyprint" not in png_text
    assert "resvg-cli" not in pdf_lock.to_json() and "format/png@" not in pdf_lock.to_json()
    assert CatalogLock.from_json(png_text).to_json() == png_text
    png_doc = json.loads(png_text)
    assert png_doc["records"]["formula"] == SVG_PNG_FORMULA_ID
    assert png_doc["records"]["transforms"] == [SVG_PNG_TRANSFORM_ID]
    assert "implementation" not in png_text

    # Extension policy is part of the locked selection and fails stale verification closed.
    report_policy = ExtensionPolicy(extension_validation="report")
    enforce_policy = ExtensionPolicy(extension_validation="enforce")
    profile_lock = CatalogLock.create(granted, PROFILE_ID, extension_policy=report_policy)
    assert profile_lock.verify(granted, extension_policy=report_policy) == ()
    with pytest.raises(CatalogLockError):
        profile_lock.verify(granted, extension_policy="off")
    with pytest.raises(CatalogLockError):
        profile_lock.verify(granted, extension_policy=enforce_policy)


def test_offline_bundle_round_trip_for_a_private_toml_formula(tmp_path):
    xsl = (
        b'<xsl:stylesheet version="1.0" xmlns:xsl="http://www.w3.org/1999/XSL/Transform" '
        b'xmlns:e="urn:example:bundle" xmlns="http://www.w3.org/1999/xhtml" exclude-result-prefixes="e">'
        b'<xsl:template match="/e:Source"><html><head><title>Bundle</title></head><body><p>bundled</p></body></html></xsl:template></xsl:stylesheet>'
    )
    manifest = tmp_path / "catalog.toml"
    manifest.write_text(
        f"""\
catalog_version = 1
manifest_id = "bundle/catalog"
namespace = "example.bundle"
manifest_revision = "1"

[formats.source]
revision = "1"
representation = "xdm-document"
media_type = "application/xml"
root_namespaces = ["urn:example:bundle"]
root_local_names = ["Source"]

[resources.external-xsl]
revision = "1"
url = "https://example.test/bundle/external.xsl"
sha256 = "{hashlib.sha256(xsl).hexdigest()}"
media_type = "application/xslt+xml"
license = "Apache-2.0"

[transforms.source-xhtml]
revision = "1"
input = "format/source@1"
output = "catalog:pyxsd-catalog/format/xhtml@1"
provider = "catalog:pyxsd/provider/xslt@1"
capability = "transform.xslt"
settings = {{ stylesheet = "resource/external-xsl@1" }}

[formulas.source-xhtml]
revision = "1"
input = "format/source@1"
output = "catalog:pyxsd-catalog/format/xhtml@1"
""",
        encoding="utf-8",
    )
    from pyxsd.catalog import FileCatalogSource
    from pyxsd.resource_policy import ResourceData

    catalog = Catalog.discover(sources=[FileCatalogSource(manifest)])
    resource = catalog.get("catalog:example.bundle/resource/external-xsl@1")
    store = VerifiedResourceStore(
        ResourceCache(tmp_path / "bundle-store"), ResourceLimits(source_bytes=SOURCE_BYTES)
    )
    store.put(resource, ResourceData(resource.url, xsl), provenance=resource.provenance)
    transform_id = "catalog:example.bundle/transform/source-xhtml@1"
    formula_id = "catalog:example.bundle/formula/source-xhtml@1"
    resolved = resolve_formula(catalog, formula_id)
    bundle_path = tmp_path / "licensed-bundle.tar.zst"
    build_bundle(resolved, store, bundle_path, catalog=catalog, transforms=[transform_id])
    import_store = VerifiedResourceStore(
        ResourceCache(tmp_path / "import-cache"), ResourceLimits(source_bytes=SOURCE_BYTES)
    )
    import_bundle(bundle_path, catalog=catalog, store=import_store)
    assert import_store.contains(resource)

    # The W3C archive is a direct schema-closure resource of the installed SVG
    # formulas; its bundle selections carry the verified archive source bytes.
    svg_catalog = Catalog.discover()
    svg_cache = shared_svg_cache()
    svg_store = VerifiedResourceStore(
        ResourceCache(svg_cache), ResourceLimits(source_bytes=SOURCE_BYTES)
    )
    svg_resolved = resolve_formula(svg_catalog, SVG_PNG_FORMULA_ID)
    assert dict(svg_resolved.requirements) == {}
    assert [str(item.id) for item in svg_catalog.schema_source(SCHEMA_ID).closure] == [RESOURCE_ID]
    svg_bundle = tmp_path / "svg-png.tar.zst"
    index = build_bundle(
        svg_resolved,
        svg_store,
        svg_bundle,
        catalog=svg_catalog,
        transforms=[SVG_PNG_TRANSFORM_ID],
    )
    assert svg_bundle.is_file()
    assert RESOURCE_ID in {item.resource_id for item in index.resources}


def test_profile_cycle_policy_matrix_and_spawn_free_enforce_gate(svg_cache, tmp_path):
    catalog = _granted_catalog()
    pipeline = _pipeline(catalog, svg_cache)
    enforce_policy = ExtensionPolicy(extension_validation="enforce")
    report_policy = ExtensionPolicy(extension_validation="report")

    shapes = _document(DRAWING)
    profile = pipeline.compile(CatalogId.parse(PROFILE_ID), document=shapes)
    profile_run = pipeline.run(profile, shapes, extension_policy="off")
    assert profile_run.validity is Validity.VALID

    cycle = _document(CYCLE_DRAWING, label="cycle.svg")
    verdicts = {}
    for label, policy in (("report", report_policy), ("enforce", enforce_policy), ("off", "off")):
        plan = pipeline.compile(
            CatalogId.parse(PROFILE_ID), document=cycle, extension_policy=policy
        )
        run = pipeline.run(plan, cycle, extension_policy=policy)
        validation = run.validations["svg-rng"][0]
        verdicts[label] = {
            "base_valid": validation.base_valid,
            "rules_valid": validation.rules_valid,
            "effective_valid": validation.effective_valid,
            "validity": run.validity.value,
            "codes": sorted(
                {issue.code for issue in validation.report if issue.phase == "extension"}
            ),
        }
    assert verdicts["report"]["base_valid"] is True
    assert verdicts["report"]["rules_valid"] is False
    assert verdicts["report"]["effective_valid"] is True
    assert verdicts["enforce"]["effective_valid"] is False
    assert verdicts["enforce"]["validity"] == "invalid"
    assert verdicts["off"]["rules_valid"] is None
    assert verdicts["off"]["base_valid"] is True

    # Direct schema parsing agrees with the profile route verdicts and reports locations.
    source = catalog.schema_source(SCHEMA_ID, cache_root=svg_cache)
    direct = {}
    for label, schema in (
        (
            "report",
            source.compile(extensions="declared", extension_policy=report_policy, fresh=True),
        ),
        (
            "enforce",
            source.compile(extensions="declared", extension_policy=enforce_policy, fresh=True),
        ),
        ("off", source.compile(extensions="declared", extension_policy="off", fresh=True)),
    ):
        parsed = schema.parse(BytesIO(CYCLE_DRAWING))
        direct[label] = {
            "base_valid": parsed.validation.base_valid,
            "rules_valid": parsed.validation.rules_valid,
            "effective_valid": parsed.validation.effective_valid,
            "status": parsed.validation.status,
            "annotations": rule_annotations(parsed.validation) if label != "off" else [],
        }
    assert direct["report"]["base_valid"] is True and direct["report"]["rules_valid"] is False
    assert direct["enforce"]["effective_valid"] is False
    assert direct["off"]["rules_valid"] is None and direct["off"]["annotations"] == []
    (annotation,) = direct["report"]["annotations"]
    assert annotation["code"] == "circular-use"
    assert annotation["details"]["chain"] == ["#a", "#b", "#a"]
    assert annotation["location"]["attribute"] == "{http://www.w3.org/1999/xlink}href"
    assert annotation["location_precision"] == "exact"

    # Cycle routes enforce the rule gate before any renderer spawn or output.
    spawns: list[list[str]] = []
    import subprocess

    real_popen = subprocess.Popen

    def watch_popen(argv, *args, **kwargs):
        spawns.append([str(arg) for arg in argv])
        return real_popen(argv, *args, **kwargs)

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(subprocess, "Popen", watch_popen)
        listed = pipeline.routes(
            cycle,
            PNG_FORMAT,
            source=SVG_FORMAT,
            formula=SVG_PNG_FORMULA_ID,
            extension_policy=enforce_policy,
        )
        assert listed.available
        (candidate,) = listed.available
        enforce_run = pipeline.run_route(candidate, cycle, extension_policy=enforce_policy)
        assert enforce_run.validity is not Validity.VALID
        presented = json.loads(json.dumps(asdict(present_result(enforce_run)), default=str))
        issue = cycle_issue_from_dto(presented)
        assert issue["code"] == "circular-use"
        assert issue["details"]["chain"] == ["#a", "#b", "#a"]
        assert issue["location"]["attribute"] == "{http://www.w3.org/1999/xlink}href"

        for policy in (report_policy, "off"):
            listed = pipeline.routes(
                cycle,
                PNG_FORMAT,
                source=SVG_FORMAT,
                formula=SVG_PNG_FORMULA_ID,
                extension_policy=policy,
            )
            assert listed.available
            with pytest.raises(PipelineExecutionError) as error:
                pipeline.run_route(listed.available[0], cycle, extension_policy=policy)
            assert error.value.partial_result is not None
    render_procs = [
        argv
        for argv in spawns
        if any(Path(part).name.startswith("resvg") for part in argv[:3]) and "--version" not in argv
    ]
    assert render_procs == []


def test_routes_render_two_drawings_on_python_png_and_pdf_with_visible_pixels(svg_cache, tmp_path):
    catalog = Catalog.discover()
    pipeline = _pipeline(catalog, svg_cache)
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    results: dict[str, dict] = {}
    for label, xml_bytes in (("drawing", DRAWING), ("changed", CHANGED_DRAWING)):
        document = _document(xml_bytes, label=f"{label}.svg")
        for job, target, formula, expected_transforms, expected_transports in (
            ("png", PNG_FORMAT, SVG_PNG_FORMULA_ID, (SVG_PNG_TRANSFORM_ID,), ("cli",)),
            (
                "pdf",
                PDF_FORMAT,
                SVG_PDF_FORMULA_ID,
                (SVG_XHTML_TRANSFORM_ID, XHTML_PDF_TRANSFORM_ID),
                ("in-process", "in-process"),
            ),
        ):
            listed = pipeline.routes(
                document, target, source=SVG_FORMAT, formula=formula, extension_policy="off"
            )
            assert listed.available, [
                item.summary for route in listed.blocked for item in route.remediation
            ]
            (candidate,) = listed.available
            assert not hasattr(candidate, "implementation_id")
            routes_dto = json.loads(json.dumps(asdict(present_routes(listed)), default=str))
            route_dto = routes_dto["available"][0]
            assert [step["transform_id"] for step in route_dto["steps"]] == list(
                expected_transforms
            )
            assert route_dto["steps"][-1]["output_format"]["catalog_id"] == target.catalog_id
            assert route_dto["gates"] == ["svg-valid"]
            assert route_dto["formula_id"] == formula
            assert route_dto["step_transports"] == list(expected_transports)
            run = pipeline.run_route(candidate, document, extension_policy="off")
            assert run.validity is Validity.VALID
            final = run.final_document
            assert final.format.media_type == target.media_type
            sink_path = out_dir / f"py-{label}.{job}"
            BinaryFileSink().write(
                final,
                FileDestination(sink_path),
                AdapterContext("svg-proof-sink", destination_key=job),
            )
            raw = binary_payload(final)
            assert sink_path.read_bytes() == raw
            assert run.provenance.formula_id == formula
            assert run.provenance.transform_ids == expected_transforms
            assert run.provenance.route_id == candidate.id
            assert run.provenance.step_transports == expected_transports
            results[f"{job}-{label}"] = {
                "path": sink_path,
                "sha256": hashlib.sha256(raw).hexdigest(),
            }
            if job == "png":
                plate = (255, 0, 0, 255) if label == "drawing" else (0, 255, 0, 255)
                assert_drawing_png(raw, plate)
            else:
                plate_rgb = (255, 0, 0) if label == "drawing" else (0, 255, 0)
                assert_drawing_pdf(raw, plate_rgb)
    assert len({entry["sha256"] for entry in results.values()}) == 4


def test_missing_renderer_blocks_only_its_route_with_setup_guidance(
    svg_cache, tmp_path, monkeypatch
):
    catalog = Catalog.discover()
    document = _document(DRAWING)
    ambient_path = os.environ.get("PATH", "")
    ambient_resvg = os.environ.get("PYXSD_RESVG_CLI") or shutil.which("resvg", path=ambient_path)
    assert ambient_resvg is not None

    # Missing resvg blocks only PNG; the discovered PDF chain stays available and renders.
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    missing = tmp_path / "missing-resvg"
    monkeypatch.delenv("PYXSD_RESVG_CLI", raising=False)
    monkeypatch.setenv("PATH", str(empty))
    registry = ProviderRegistry(catalog=catalog)
    registry.configure(
        RESVG_PROVIDER_ID, paths={"resvg-cli": str(missing)}, environment={"PATH": str(empty)}
    )
    pipeline = _pipeline(catalog, svg_cache, registry=registry)
    png_routes = pipeline.routes(
        document, PNG_FORMAT, source=SVG_FORMAT, formula=SVG_PNG_FORMULA_ID, extension_policy="off"
    )
    assert png_routes.available == ()
    summaries = " ".join(item.summary for route in png_routes.blocked for item in route.remediation)
    assert "Provide a compatible resvg CLI (>=0.51.0,<0.52)" in summaries
    pdf_routes = pipeline.routes(
        document, PDF_FORMAT, source=SVG_FORMAT, formula=SVG_PDF_FORMULA_ID, extension_policy="off"
    )
    (pdf_candidate,) = pdf_routes.available
    assert_drawing_pdf(
        binary_payload(
            pipeline.run_route(pdf_candidate, document, extension_policy="off").final_document
        ),
        (255, 0, 0),
    )

    # Missing WeasyPrint blocks only the PDF edge; PNG stays available.
    from pyxsd_catalog.xhtml.adapters import weasyprint as weasy_module

    def blocked(*args, **kwargs):
        raise ImportError("in-process WeasyPrint intentionally missing")

    monkeypatch.setattr(weasy_module, "find_spec", lambda name: None)
    monkeypatch.setattr(weasy_module, "_load_renderer", blocked)
    monkeypatch.delenv("PYXSD_WEASYPRINT_CLI", raising=False)
    monkeypatch.delenv("PYXSD_RUNNER_PYTHON", raising=False)
    registry = ProviderRegistry(catalog=catalog)
    registry.configure(
        WEASY_PROVIDER_ID,
        paths={
            "weasyprint-cli": str(tmp_path / "missing-weasy"),
            "runner-python": str(tmp_path / "missing-python"),
        },
        environment={"PATH": str(empty)},
    )
    pipeline = _pipeline(catalog, svg_cache, registry=registry)
    pdf_routes = pipeline.routes(
        document, PDF_FORMAT, source=SVG_FORMAT, formula=SVG_PDF_FORMULA_ID, extension_policy="off"
    )
    assert pdf_routes.available == ()
    summaries = " ".join(item.summary for route in pdf_routes.blocked for item in route.remediation)
    assert "Use a Python environment with WeasyPrint" in summaries
    resvg_bin = tmp_path / "resvg-bin"
    resvg_bin.mkdir()
    (resvg_bin / "resvg").symlink_to(ambient_resvg)
    resvg_path = f"{resvg_bin}{os.pathsep}{ambient_path}"
    monkeypatch.setenv("PATH", resvg_path)
    registry = ProviderRegistry(catalog=catalog)
    registry.configure(
        RESVG_PROVIDER_ID,
        paths={"resvg-cli": str(resvg_bin / "resvg")},
        environment={"PATH": resvg_path},
    )
    png_pipeline = _pipeline(catalog, svg_cache, registry=registry)
    png_routes = png_pipeline.routes(
        document, PNG_FORMAT, source=SVG_FORMAT, formula=SVG_PNG_FORMULA_ID, extension_policy="off"
    )
    assert png_routes.available


def test_direct_xhtml_pdf_composition_is_marker_free(svg_cache):
    catalog = _granted_catalog()
    pipeline = _pipeline(catalog, svg_cache)
    article = PipelineResource.from_bytes(
        "article.xhtml",
        b'<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Article</title></head>'
        b"<body><h1>Direct route</h1></body></html>",
        media_type="application/xhtml+xml",
        origin=SourceRef("article.xhtml"),
    )
    css = PipelineResource.from_bytes(
        "styles/site.css",
        b"@page { size: 8cm 8cm; margin: 1cm; }",
        media_type="text/css",
        origin=SourceRef("article.xhtml"),
    )
    xhtml_format = FormatRef(
        "application/xhtml+xml",
        catalog_id="catalog:pyxsd-catalog/format/xhtml@1",
        representation="xdm-document",
    )
    xdoc = PipelineDocument(
        (article.to_xdm(),),
        xhtml_format,
        provenance=DocumentProvenance(SourceRef("article.xhtml")),
    )
    package = compose_xhtml(
        xdoc, document_uri="articles/a.xhtml", stylesheet=css, output_format=XHTML_PACKAGE_FORMAT
    )
    run = pipeline.run_transforms(package, [XHTML_PDF_TRANSFORM_ID], source=package.format)
    pdf = binary_payload(run.final_document)
    assert pdf.startswith(b"%PDF")
    assert b"pyxsd" not in pdf.lower() and b"weasyprint" not in pdf.lower()
