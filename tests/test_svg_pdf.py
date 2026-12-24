"""Real WeasyPrint PDF publication of validated static SVG drawings via XHTML packages."""

from __future__ import annotations

import base64
import io
import json
import logging
import os
import shutil
import socket
import subprocess
import sys
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader

import pyxsd_catalog.adapters._cli_hook as cli_hook
import pyxsd_catalog.adapters.weasyprint.adapter as weasy_adapter
import pyxsd_catalog.runners.weasyprint as weasy_runner
from pyxsd import HttpClientTransport
from pyxsd.catalog import (
    Catalog,
    CatalogId,
    CatalogLock,
    CatalogResourcePolicy,
    FetchMode,
    FormatRecord,
    FormulaRecord,
    ImplementationRecord,
    ProviderRecord,
    ResourceCache,
    ResourceLimits,
    TransformRecord,
    VerifiedResourceStore,
    resolve_formula,
)
from pyxsd.formats.xhtml import XhtmlPackageError, inspect_xhtml_package
from pyxsd.pipeline import (
    AdapterContext,
    AdapterExecutionError,
    CapabilityUnavailable,
    DocumentProvenance,
    FormatRef,
    Pipeline,
    PipelineDocument,
    PipelineExecutionError,
    PipelineResource,
    ResourceBag,
    SourceRef,
    TransformInput,
    Validity,
)
from pyxsd.pipeline.providers import ProviderExecutionContext
from pyxsd.providers import ProviderRegistry
from pyxsd.remote import RemoteResourcePolicy
from pyxsd.xdm import XdmDocument
from pyxsd_catalog import svg
from pyxsd_catalog.svg import publication as pub_module
from pyxsd_catalog.svg.publication import static_drawing

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "svg"

NS = "catalog:pyxsd.official"
PROFILE_ID = f"{NS}/profile/svg-tiny-1.2@1"
DATA_REQUIREMENT_ID = f"{NS}/requirement/svg-tiny-1.2@1"
SVG_FORMAT_ID = f"{NS}/format/svg@1"
PACKAGE_FORMAT_ID = f"{NS}/format/xhtml-package@2"
PDF_FORMAT_ID = f"{NS}/format/pdf@1"

SVG_XHTML_PROVIDER_ID = f"{NS}/provider/svg-xhtml@adapter-1"
SVG_XHTML_TRANSFORM_ID = f"{NS}/transform/svg-xhtml-package@1"
SVG_XHTML_FORMULA_ID = f"{NS}/formula/svg-xhtml-package@1"
SVG_XHTML_IMPL_ID = f"{NS}/implementation/svg-xhtml-package@1"

WEASY_PROVIDER_ID = f"{NS}/provider/weasyprint@adapter-1"
XHTML_PDF_TRANSFORM_ID = f"{NS}/transform/xhtml-pdf@2"
XHTML_PDF_FORMULA_ID = f"{NS}/formula/xhtml-pdf@2"
XHTML_PDF_IMPL_ID = f"{NS}/implementation/xhtml-pdf-weasyprint@2"

SVG_PDF_FORMULA_ID = f"{NS}/formula/svg-pdf@1"
SVG_PDF_IMPL_ID = f"{NS}/implementation/svg-pdf-weasyprint@1"

WEASY_REQUIREMENTS = [
    f"{NS}/requirement/weasyprint-python@1",
    f"{NS}/requirement/weasyprint-cli@1",
    f"{NS}/requirement/weasyprint-runner@1",
]

SVG_FORMAT = FormatRef("image/svg+xml", catalog_id=SVG_FORMAT_ID, representation="xdm-document")
PACKAGE_FORMAT = FormatRef(
    "application/vnd.pyxsd.xhtml-package",
    catalog_id=PACKAGE_FORMAT_ID,
    representation="resource-package",
)
PDF_FORMAT = FormatRef("application/pdf", catalog_id=PDF_FORMAT_ID, representation="binary")
BASE64_TYPE = "{http://www.w3.org/2001/XMLSchema}base64Binary"


def _mod():
    from pyxsd_catalog.adapters import svg_xhtml

    return svg_xhtml


def _adapter_module():
    from pyxsd_catalog.adapters.svg_xhtml import adapter

    return adapter


# --- Test-only PDF raster inspection (pypdfium2 raw buffer; no branding writes) ---


@dataclass(frozen=True)
class RasterPage:
    """One rendered PDF page with integer RGB pixel access."""

    count: int
    width: int
    height: int
    stride: int
    channels: int
    data: bytes

    def pixel(self, x: int, y: int) -> tuple[int, int, int]:
        assert 0 <= x < self.width and 0 <= y < self.height
        offset = y * self.stride + x * self.channels
        r, g, b = self.data[offset : offset + 3]
        return r, g, b

    def region_mean(self, x0: int, y0: int, x1: int, y1: int) -> tuple[float, float, float]:
        pixels = [self.pixel(x, y) for y in range(y0, y1) for x in range(x0, x1)]
        count = len(pixels)
        return tuple(sum(channel[i] for channel in pixels) / count for i in range(3))


def _rasterize_first(pdf_bytes: bytes) -> RasterPage:
    assert pdf_bytes.startswith(b"%PDF"), "not a PDF payload"
    document = pdfium.PdfDocument(pdf_bytes)
    assert len(document) >= 1
    page = document[0]
    # 96 dpi makes CSS px map 1:1 to raster pixels for a px-sized @page box.
    bitmap = page.render(scale=96 / 72, rev_byteorder=True)
    return RasterPage(
        count=len(document),
        width=bitmap.width,
        height=bitmap.height,
        stride=bitmap.stride,
        channels=bitmap.n_channels,
        data=bytes(bitmap.buffer),
    )


def _assert_rgb(actual: tuple[float, ...], expected: tuple[int, ...], tol: float = 4.0) -> None:
    assert len(actual) == len(expected)
    assert all(abs(a - b) <= tol for a, b in zip(actual, expected, strict=True)), (
        f"expected RGB {expected} within {tol}, got {actual}"
    )


def _assert_drawing_pdf(pdf_bytes: bytes, plate_rgb: tuple[int, int, int]) -> RasterPage:
    reader = PdfReader(io.BytesIO(pdf_bytes))
    assert len(reader.pages) == 1
    box = reader.pages[0].mediabox
    width_pt, height_pt = float(box.width), float(box.height)
    assert width_pt > 0 and height_pt > 0
    assert abs(width_pt / height_pt - 1.5) < 0.01, (width_pt, height_pt)

    metadata = {str(k): str(v) for k, v in (reader.metadata or {}).items()}
    assert "/Producer" not in metadata
    for key, value in (*metadata.items(), *(k for k in metadata)):
        for forbidden in ("weasyprint", "pyxsd", "pydyf", "pypdfium", "producer"):
            assert forbidden not in f"{key}={value}".lower(), (key, value, forbidden)
    lowered = pdf_bytes.lower()
    assert b"weasyprint" not in lowered
    assert b"pyxsd" not in lowered
    assert b"producer" not in lowered

    raster = _rasterize_first(pdf_bytes)
    assert raster.count == 1
    assert (raster.width, raster.height) == (120, 80), (raster.width, raster.height)
    # Interior regions (avoiding antialiased shape edges), with tolerance.
    _assert_rgb(raster.region_mean(10, 10, 34, 28), plate_rgb)
    _assert_rgb(raster.region_mean(86, 36, 94, 44), (0, 0, 255))
    _assert_rgb(raster.pixel(60, 10), (255, 255, 255))
    _assert_rgb(raster.pixel(60, 60), (255, 255, 255))
    return raster


def _pdf_of(document: PipelineDocument) -> bytes:
    items = document.xdm
    assert len(items) == 1 and items[0].type_name == BASE64_TYPE
    raw = base64.b64decode(items[0].lexical, validate=True)
    assert document.xdm[0].value.to_bytes() == raw
    return raw


def _ancestry(provenance: DocumentProvenance) -> list[DocumentProvenance]:
    found: list[DocumentProvenance] = []
    stack = [provenance]
    while stack:
        item = stack.pop()
        found.append(item)
        stack.extend(item.parents)
    return found


# --- Fixtures and pipeline helpers ---


@pytest.fixture(scope="session")
def svg_cache() -> Path:
    root = Path(__import__("tempfile").gettempdir()) / "pyxsd-catalog-svg-test-cache"
    svg.fetch_schema(cache_root=root)
    return root


@pytest.fixture(scope="module", autouse=True)
def restore_weasyprint_sys_modules():
    """Keep test_svg_pdf's in-process WeasyPrint imports from leaking to later files.

    Also import ``pypdf.filters`` before any test narrows ``PATH`` so pypdf's
    module-level ``jbig2dec`` lookup is bound to the normal test environment.
    """
    import pypdf.filters  # noqa: F401

    before = {k for k in sys.modules if k == "weasyprint" or k.startswith("weasyprint.")}
    yield
    for key in list(sys.modules):
        if (key == "weasyprint" or key.startswith("weasyprint.")) and key not in before:
            del sys.modules[key]


@pytest.fixture(autouse=True)
def deny_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*args: object, **kwargs: object) -> object:
        raise AssertionError("SVG PDF publication attempted network access")

    monkeypatch.setattr(HttpClientTransport, "fetch", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)


def _store(svg_cache: Path) -> VerifiedResourceStore:
    return VerifiedResourceStore(
        ResourceCache(svg_cache), ResourceLimits(source_bytes=80 * 1024 * 1024)
    )


def _policy(catalog: Catalog, store: VerifiedResourceStore) -> CatalogResourcePolicy:
    return CatalogResourcePolicy(
        catalog,
        RemoteResourcePolicy(),
        store=store,
        fetch_mode=FetchMode.OFFLINE,
    )


def _document(xml: bytes, label: str = "drawing.svg") -> PipelineDocument:
    return PipelineDocument(
        (XdmDocument.parse(xml),),
        SVG_FORMAT,
        provenance=DocumentProvenance(SourceRef(label, sha256=sha256(xml).hexdigest())),
    )


_SESSION_BINDINGS: dict[tuple[str, bytes], SimpleNamespace] = {}


def _bound_input(catalog: Catalog, svg_cache: Path, xml: bytes, label: str) -> SimpleNamespace:
    """Run only the pinned SVG profile to produce a real T14 ``svg`` BindingView."""
    key = (label, xml)
    if key not in _SESSION_BINDINGS:
        store = _store(svg_cache)
        policy = _policy(catalog, store)
        pipeline = Pipeline(
            catalog=catalog, providers=ProviderRegistry(catalog=catalog), resource_policy=policy
        )
        document = _document(xml, label)
        plan = pipeline.compile(CatalogId.parse(PROFILE_ID), document=document)
        result = pipeline.run(plan, document)
        assert result.validity is Validity.VALID, result
        binding = result.bindings["svg"]
        _SESSION_BINDINGS[key] = SimpleNamespace(
            document=document,
            binding=binding,
            input=TransformInput(document, {"svg": binding}, {}),
        )
    return _SESSION_BINDINGS[key]


def _real_weasyprint_cli() -> str:
    found = (
        os.environ.get("PYXSD_WEASYPRINT_CLI")
        or shutil.which("weasyprint")
        or str(Path(sys.executable).with_name("weasyprint"))
    )
    assert Path(found).is_file() and os.access(found, os.X_OK), (
        "WeasyPrint CLI executable is required in the provisioned test environment"
    )
    return os.path.abspath(found)


def _prepared_python() -> str:
    """Interpreter of a Python environment with WeasyPrint installed for runner."""
    configured = os.environ.get("PYXSD_T24_RUNNER_PYTHON")
    if configured:
        candidate = configured
    else:
        first = Path(_real_weasyprint_cli()).read_text(encoding="utf-8").splitlines()[0]
        assert first.startswith("#!")
        candidate = first[2:].strip()
    assert Path(candidate).is_file(), candidate
    return candidate


def _check_confinement_host() -> None:
    if sys.platform == "darwin":
        assert Path("/usr/bin/sandbox-exec").is_file()
    else:
        assert sys.platform == "linux"
        assert shutil.which("bwrap") is not None, "bubblewrap is required for confined CLI tests"


def _weasy_registry(
    catalog: Catalog, tool_dir: Path, *, paths_extra: dict[str, str] | None = None
) -> ProviderRegistry:
    path_env = str(tool_dir)
    paths = {"weasyprint-cli": _real_weasyprint_cli(), "runner-python": _prepared_python()}
    if paths_extra:
        paths.update(paths_extra)
    return ProviderRegistry(
        catalog=catalog,
        paths={WEASY_PROVIDER_ID: paths},
        environment={WEASY_PROVIDER_ID: {"PATH": path_env}},
    )


def _make_tool_dir(tmp_path: Path, name: str = "weasy-tools") -> Path:
    """Create a directory with weasyprint (and bwrap on Linux), never resvg."""
    _check_confinement_host()
    directory = tmp_path / name
    directory.mkdir(parents=True, exist_ok=True)
    weasy = directory / "weasyprint"
    if not weasy.exists():
        weasy.symlink_to(_real_weasyprint_cli())
    if sys.platform == "linux":
        bwrap = directory / "bwrap"
        if not bwrap.exists():
            bwrap.symlink_to(shutil.which("bwrap"))
    return directory


def _without_in_process(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make transport selection see in-process WeasyPrint as unavailable."""
    original = weasy_adapter.WeasyPrintProvider.supports_transport

    def supports(self, transport, policy=None, context=None):
        if transport == "in-process":
            return False
        return original(self, transport, policy, context)

    monkeypatch.setattr(weasy_adapter.WeasyPrintProvider, "supports_transport", supports)


# --- Records, chain, lock, and dependency isolation ---


def test_svg_pdf_records_chain_and_modes_and_lock(catalog):
    provider = catalog.get(SVG_XHTML_PROVIDER_ID)
    assert isinstance(provider, ProviderRecord)
    assert provider.revision == "adapter-1" and provider.kind == "python"
    assert provider.distribution == "pyxsd-catalog" and provider.entry_point == "svg-xhtml"
    assert tuple(provider.capabilities) == ("compose.svg.xhtml",)

    transform = catalog.get(SVG_XHTML_TRANSFORM_ID)
    assert isinstance(transform, TransformRecord)
    assert str(transform.input.to_id()) == SVG_FORMAT_ID
    assert str(transform.output.to_id()) == PACKAGE_FORMAT_ID
    assert str(transform.provider.to_id()) == SVG_XHTML_PROVIDER_ID
    assert transform.capability == "compose.svg.xhtml"
    assert tuple(transform.required_bindings) == ("svg",)
    assert dict(transform.settings) == {}

    pkg_formula = catalog.get(SVG_XHTML_FORMULA_ID)
    assert isinstance(pkg_formula, FormulaRecord)
    assert str(pkg_formula.input.to_id()) == SVG_FORMAT_ID
    assert str(pkg_formula.output.to_id()) == PACKAGE_FORMAT_ID
    assert tuple(pkg_formula.required_bindings) == ("svg",)
    assert pkg_formula.profile is None

    pkg_impl = catalog.get(SVG_XHTML_IMPL_ID)
    assert isinstance(pkg_impl, ImplementationRecord)
    assert str(pkg_impl.formula.to_id()) == SVG_XHTML_FORMULA_ID
    assert [str(s.to_id()) for s in pkg_impl.steps] == [SVG_XHTML_TRANSFORM_ID]
    assert [(m.transport, [str(r.to_id()) for r in m.requirements]) for m in pkg_impl.modes] == [
        ("in-process", [])
    ]

    xhtml_formula = catalog.get(XHTML_PDF_FORMULA_ID)
    assert isinstance(xhtml_formula, FormulaRecord)
    assert str(xhtml_formula.input.to_id()) == PACKAGE_FORMAT_ID
    assert str(xhtml_formula.output.to_id()) == PDF_FORMAT_ID

    xhtml_impl = catalog.get(XHTML_PDF_IMPL_ID)
    assert isinstance(xhtml_impl, ImplementationRecord)
    assert str(xhtml_impl.formula.to_id()) == XHTML_PDF_FORMULA_ID
    assert [str(s.to_id()) for s in xhtml_impl.steps] == [XHTML_PDF_TRANSFORM_ID]
    assert [(m.transport, [str(r.to_id()) for r in m.requirements]) for m in xhtml_impl.modes] == [
        ("in-process", [WEASY_REQUIREMENTS[0]]),
        ("cli", [WEASY_REQUIREMENTS[1]]),
        ("runner", [WEASY_REQUIREMENTS[2]]),
    ]

    pdf_formula = catalog.get(SVG_PDF_FORMULA_ID)
    assert isinstance(pdf_formula, FormulaRecord)
    assert str(pdf_formula.input.to_id()) == SVG_FORMAT_ID
    assert str(pdf_formula.output.to_id()) == PDF_FORMAT_ID
    assert str(pdf_formula.profile.to_id()) == PROFILE_ID
    assert tuple(pdf_formula.required_bindings) == ("svg",)
    assert [str(r) for r in pdf_formula.requirements] == ["requirement/svg-tiny-1.2@1"]
    assert tuple(pdf_formula.guarantees) == ("valid-svg",)

    pdf_impl = catalog.get(SVG_PDF_IMPL_ID)
    assert isinstance(pdf_impl, ImplementationRecord)
    assert str(pdf_impl.formula.to_id()) == SVG_PDF_FORMULA_ID
    assert [str(s.to_id()) for s in pdf_impl.steps] == [SVG_XHTML_IMPL_ID, XHTML_PDF_IMPL_ID]
    assert pdf_impl.modes == (), "parent must restate no modes of its nested implementations"

    resolved = resolve_formula(catalog, SVG_PDF_FORMULA_ID)
    assert [str(i.id) for i in resolved.implementations] == [SVG_PDF_IMPL_ID]
    assert set(resolved._nodes) == {
        CatalogId.parse(SVG_PDF_IMPL_ID),
        CatalogId.parse(SVG_XHTML_IMPL_ID),
        CatalogId.parse(XHTML_PDF_IMPL_ID),
    }

    # @1 package and XHTML PDF contracts are untouched.
    legacy_format = catalog.get(f"{NS}/format/xhtml-package@1")
    assert isinstance(legacy_format, FormatRecord)
    assert legacy_format.package_members == ("invoice.xhtml", "styles/invoice.css")
    legacy_formula = catalog.get(f"{NS}/formula/xhtml-pdf@1")
    assert str(legacy_formula.input.to_id()) == f"{NS}/format/xhtml-package@1"
    legacy_impl = catalog.get(f"{NS}/implementation/xhtml-pdf-weasyprint@adapter-1")
    assert [str(s) for s in legacy_impl.steps] == ["transform/xhtml-pdf@1"]

    lock = CatalogLock.create(catalog, SVG_PDF_FORMULA_ID, implementation=SVG_PDF_IMPL_ID)
    assert lock.verify(catalog) == ()
    lock_doc = json.loads(lock.to_json())
    assert f"{NS}/resource/svg-tiny-1.2@2008-12-22" in lock_doc.get("resources", {})
    manifest_names = {str(k).rsplit(":", 1)[-1] for k in lock_doc.get("manifests", {})}
    assert "svg-publication.toml" in manifest_names
    assert "xhtml-publication.toml" in manifest_names
    serialized_lock = lock.to_json()
    assert "resvg-cli" not in serialized_lock
    assert "invoice.css" not in serialized_lock
    assert "format/png@" not in serialized_lock

    # Raster test prerequisite lives only in dev/test harness, never base or extras.
    import tomllib

    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["project"]["dependencies"] == []
    assert "weasyprint" in project["project"]["optional-dependencies"]["weasyprint"][0]
    assert all(
        "pypdfium2" not in dep
        for deps in project["project"]["optional-dependencies"].values()
        for dep in deps
    )
    assert any("pypdfium2" in dep for dep in project["dependency-groups"]["dev"])


def test_svg_pdf_selection_excludes_resvg_and_release_packs_skip_archive(catalog):
    import runpy

    selected = runpy.run_path(str(ROOT / "scripts" / "build_release_assets.py"))[
        "_selected_bundles"
    ]
    impl_ids = {str(item.implementation.id) for item in selected(Catalog.discover())}
    assert SVG_PDF_IMPL_ID not in impl_ids
    assert SVG_XHTML_IMPL_ID not in impl_ids

    lock = CatalogLock.create(catalog, SVG_PDF_FORMULA_ID, implementation=SVG_PDF_IMPL_ID)
    doc = json.loads(lock.to_json())
    assert f"{NS}/resource/svg-tiny-1.2@2008-12-22" in doc.get("resources", {})


def test_svg_pdf_metadata_discovery_needs_no_renderer_process_or_import(catalog, monkeypatch):
    import subprocess as sp

    def forbidden(*args, **kwargs):
        raise AssertionError("metadata inspection started a process")

    monkeypatch.setattr(sp, "Popen", forbidden)
    import pyxsd.providers.local as local_mod

    monkeypatch.setattr(local_mod, "run_local", forbidden)
    before = set(sys.modules)
    resolve_formula(catalog, SVG_PDF_FORMULA_ID)
    CatalogLock.create(catalog, SVG_PDF_FORMULA_ID, implementation=SVG_PDF_IMPL_ID)
    assert not ({"weasyprint", "resvg"} & (set(sys.modules) - before))


# --- Runtime package composition (T24 interface and asset contract) ---


def test_runtime_svg_is_the_package_asset(catalog, svg_cache, monkeypatch, tmp_path):
    mod = _mod()
    adapter_mod = _adapter_module()
    assert adapter_mod.SvgPackageTransform is mod.SvgPackageTransform

    xml = (FIXTURES / "shapes.svg").read_bytes()
    bound = _bound_input(catalog, svg_cache, xml, "shapes.svg")
    bound_document = bound.binding.bound_document

    # Provider builds the transform from the real transform record.
    record = catalog.get(SVG_XHTML_TRANSFORM_ID)
    provider = mod.SvgXhtmlProvider()
    probe = provider.probe(SimpleNamespace(provider_id=CatalogId.parse(SVG_XHTML_PROVIDER_ID)))
    assert probe.available and set(probe.capabilities) == {"compose.svg.xhtml"}
    assert provider.supports_transport("in-process") is True
    assert provider.supports_transport("cli") is False
    assert provider.supports_transport("runner") is False

    transform = provider.transform(
        record, resources={}, context=ProviderExecutionContext(transport="in-process")
    )
    package = transform.transform(bound.input, AdapterContext("compose-svg"))

    members = {member.uri for member in package.resources.resources}
    assert members == {"drawing.xhtml", "print.css", "drawing.svg"}
    svg_bytes = package.resources.get("drawing.svg").read_bytes()
    assert svg_bytes == static_drawing(bound_document)

    inspection = inspect_xhtml_package(package)
    assert package.format == PACKAGE_FORMAT
    assert inspection.member_path == "drawing.xhtml"
    assert inspection.base_uri == "https://pyxsd.invalid/drawing.xhtml"
    assert [(r.href, r.kind, r.member_path) for r in inspection.references] == [
        ("print.css", "stylesheet", "print.css"),
        ("drawing.svg", "asset", "drawing.svg"),
    ]
    assert all(r.member_path is not None for r in inspection.references)
    assert package.resources.get("drawing.xhtml").media_type == "application/xhtml+xml"
    assert package.resources.get("print.css").media_type == "text/css"
    assert package.resources.get("drawing.svg").media_type == "image/svg+xml"
    assert inspection.references[1].member_path == "drawing.svg"

    # Primary tree: namespaced html, direct head, one img pointing at drawing.svg, no base.
    root = package.tree.root_element
    assert root.name == "{http://www.w3.org/1999/xhtml}html"
    heads = [c for c in root.children if c.name == "{http://www.w3.org/1999/xhtml}head"]
    assert len(heads) == 1
    imgs = [c for c in root.descendants if c.name == "{http://www.w3.org/1999/xhtml}img"]
    assert len(imgs) == 1
    assert imgs[0].attribute("src").string_value == "drawing.svg"
    assert not any(n.name == "{http://www.w3.org/1999/xhtml}base" for n in root.descendants)

    # Source provenance links back to the captured input, not to a catalog resource.
    assert package.provenance.parents == (bound.document.provenance,)
    ancestry = _ancestry(package.provenance)
    assert bound.document.provenance in ancestry
    assert package is not bound.document and package.provenance is not bound.document.provenance
    svg_origin = package.resources.get("drawing.svg").origin
    assert svg_origin.source_id == bound.document.provenance.source.source_id
    assert "http" not in package.resources.get("print.css").origin.source_id
    assert "://" not in svg_origin.source_id or svg_origin.source_id.startswith(
        "https://pyxsd.invalid"
    )

    # Aspect ratio and one-page fit come from the drawing viewport in page-local CSS.
    css_text = package.resources.get("print.css").read_bytes().decode("utf-8")
    assert "120px 80px" in css_text and "margin: 0" in css_text

    # No resvg executable, PNG intermediate, invoice stylesheet, remote origin, unrelated resource.
    assert "styles/invoice.css" not in members and "invoice.xhtml" not in members
    assert not any(m.endswith(".png") for m in members)
    for bad in ("resvg", "image/png", "invoice", "xrechnung"):
        assert bad not in css_text and bad.encode() not in inspection.primary_bytes

    # Missing drawing.svg member fails package inspection and WeasyPrint before rendering.
    bag = ResourceBag(m for m in package.resources.resources if m.uri != "drawing.svg")
    missing = PipelineDocument(
        package.xdm, package.format, provenance=package.provenance, resources=bag
    )
    with pytest.raises(XhtmlPackageError, match="missing package reference"):
        inspect_xhtml_package(missing)
    html, response = weasy_adapter._load_renderer()
    renderer = weasy_adapter.WeasyPrintTransform(
        html_factory=html, fetcher=weasy_adapter.PolicyUrlFetcher(), _response_factory=response
    )
    with pytest.raises(AdapterExecutionError, match="missing package reference") as caught:
        renderer.transform(TransformInput(missing, {}, {}), AdapterContext("render"))
    assert caught.value.reason == "shape"

    # A broken transform on malformed viewport fails before compose_xhtml output.
    with monkeypatch.context() as patcher:

        def fail_compose(*args, **kwargs):
            raise XhtmlPackageError("synthetic member failure")

        patcher.setattr(adapter_mod, "compose_xhtml", fail_compose)
        with pytest.raises(AdapterExecutionError, match="synthetic member failure") as err:
            transform.transform(bound.input, AdapterContext("compose-svg"))
        assert err.value.reason == "shape" and isinstance(err.value.__cause__, XhtmlPackageError)


def test_drawing_viewport_and_print_css_preserve_fractional_aspect(catalog, svg_cache):
    mod = _mod()
    custom = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="100.5" height="50" viewBox="0 0 100.5 50">'
        b'<rect width="20" height="20" fill="#ff0000"/></svg>'
    )
    bound = _bound_input(catalog, svg_cache, custom, "fractional.svg")
    assert pub_module.drawing_viewport(custom) == (100.5, 50.0)
    package = mod.SvgPackageTransform().transform(bound.input, AdapterContext("compose"))
    css_text = package.resources.get("print.css").read_bytes().decode("utf-8")
    assert "100.5px 50px" in css_text

    with pytest.raises(ValueError):
        pub_module.drawing_viewport(b'<svg xmlns="http://www.w3.org/2000/svg" height="10"/>')
    with pytest.raises(ValueError):
        pub_module.drawing_viewport(
            b'<svg xmlns="http://www.w3.org/2000/svg" width="0" height="10"/>'
        )


def test_svg_xhtml_provider_and_transform_error_paths(catalog, svg_cache, monkeypatch):
    mod = _mod()
    record = catalog.get(SVG_XHTML_TRANSFORM_ID)
    provider = mod.SvgXhtmlProvider()

    with pytest.raises(CapabilityUnavailable):
        provider.transform(record, resources={}, context=ProviderExecutionContext(transport="cli"))
    with pytest.raises(CapabilityUnavailable):
        provider.transform(
            record, resources={}, context=ProviderExecutionContext(transport="runner")
        )

    # Settings and resource restrictions (explicit branches).
    with pytest.raises(AdapterExecutionError, match="settings"):
        provider.transform(
            _record_with_settings(record, {"unexpected": "1"}),
            resources={},
            context=ProviderExecutionContext(),
        )
    with pytest.raises(AdapterExecutionError, match="resources"):
        provider.transform(
            record,
            resources={"stylesheet": object()},
            context=ProviderExecutionContext(),
        )
    bad_media = FormatRef("application/pdf", representation="resource-package")
    with pytest.raises(AdapterExecutionError, match="resource-package"):
        provider.transform(
            record, resources={}, context=ProviderExecutionContext(output_format=bad_media)
        )
    bad_rep = FormatRef("application/vnd.pyxsd.xhtml-package", representation="xdm-document")
    with pytest.raises(AdapterExecutionError, match="resource-package"):
        provider.transform(
            record, resources={}, context=ProviderExecutionContext(output_format=bad_rep)
        )

    # Default output format when context has none, and explicit format pass-through.
    default_t = provider.transform(record, resources={}, context=ProviderExecutionContext())
    explicit_t = provider.transform(
        record, resources={}, context=ProviderExecutionContext(output_format=PACKAGE_FORMAT)
    )
    bound = _bound_input(catalog, svg_cache, (FIXTURES / "shapes.svg").read_bytes(), "shapes.svg")
    assert default_t.transform(bound.input, AdapterContext("a")).format == PACKAGE_FORMAT
    assert explicit_t.transform(bound.input, AdapterContext("b")).format == PACKAGE_FORMAT
    assert default_t.output_format == mod.XHTML_PACKAGE_FORMAT

    # Static-subset rejection (grammar-valid negative root width) maps to AdapterExecutionError.
    negative_xml = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="-20" height="80">'
        b'<rect width="10" height="10"/></svg>'
    )
    negative_bound = _bound_input(catalog, svg_cache, negative_xml, "negative.svg")
    with pytest.raises(AdapterExecutionError) as err:
        mod.SvgPackageTransform().transform(negative_bound.input, AdapterContext("compose"))
    assert err.value.reason == "shape" and isinstance(err.value.__cause__, ValueError)

    # Missing svg binding surfaces the T22 binding boundary error unchanged.
    with pytest.raises(AdapterExecutionError):
        mod.SvgPackageTransform().transform(
            TransformInput(bound.document, {}, {}), AdapterContext("compose")
        )


def _record_with_settings(record, settings):
    from dataclasses import replace

    return replace(record, settings=settings)


# --- Real WeasyPrint PDF rendering on every advertised mode with resvg absent ---


@pytest.mark.parametrize("transport", ["in-process", "runner", "cli"])
def test_real_svg_pdf_renders_two_drawings_on_all_modes_without_resvg(
    catalog, svg_cache, tmp_path, monkeypatch, transport
):
    tool_dir = _make_tool_dir(tmp_path, f"weasy-only-{transport}")
    path_env = str(tool_dir)
    assert shutil.which("resvg", path=path_env) is None
    monkeypatch.setenv("PATH", path_env)
    monkeypatch.delenv("PYXSD_RESVG_CLI", raising=False)
    monkeypatch.delenv("PYXSD_WEASYPRINT_CLI", raising=False)
    monkeypatch.delenv("PYXSD_RUNNER_PYTHON", raising=False)

    if transport != "in-process":
        _without_in_process(monkeypatch)
    if transport == "runner":
        original = weasy_adapter.WeasyPrintProvider.supports_transport

        def supports(self, t, policy=None, context=None):
            if t == "cli":
                return False
            return original(self, t, policy, context)

        monkeypatch.setattr(weasy_adapter.WeasyPrintProvider, "supports_transport", supports)

    policy = _policy(catalog, _store(svg_cache))
    registry = _weasy_registry(catalog, tool_dir)
    pipeline = Pipeline(catalog=catalog, providers=registry, resource_policy=policy)

    expected = {
        "shapes.svg": (255, 0, 0),
        "changed.svg": (0, 255, 0),
    }
    rasters = {}
    for name, plate in expected.items():
        document = _document((FIXTURES / name).read_bytes(), name)
        listed = pipeline.routes(
            document,
            PDF_FORMAT,
            source=SVG_FORMAT,
            formula=SVG_PDF_FORMULA_ID,
            implementation=SVG_PDF_IMPL_ID,
        )
        assert listed.available, [item.remediation.summary for item in listed.blocked]
        assert not listed.blocked
        (candidate,) = listed.available
        assert candidate.gates == ("svg-valid",)
        assert str(candidate.implementation_id) == SVG_PDF_IMPL_ID

        result = pipeline.run_route(candidate, document)
        assert result.validity is Validity.VALID
        pdf_bytes = _pdf_of(result.final_document)
        raster = _assert_drawing_pdf(pdf_bytes, plate)
        rasters[name] = raster

        provenance = result.provenance
        assert tuple(str(t) for t in provenance.transform_ids) == (
            SVG_XHTML_TRANSFORM_ID,
            XHTML_PDF_TRANSFORM_ID,
        )
        assert provenance.step_transports == ("in-process", transport)
        assert provenance.intermediate_formats[1] == PACKAGE_FORMAT
        ancestry = _ancestry(result.final_document.provenance)
        assert document.provenance in ancestry

    # Red then green interior differs, while blue control stays stable in both.
    red_px = rasters["shapes.svg"].pixel(20, 20)
    green_px = rasters["changed.svg"].pixel(20, 20)
    assert red_px != green_px
    assert red_px[0] > 240 and green_px[1] > 240
    assert rasters["shapes.svg"].pixel(90, 40)[2] > 240
    assert rasters["changed.svg"].pixel(90, 40)[2] > 240


def test_cli_only_and_runner_only_render_without_in_process_renderer_installed(
    catalog, svg_cache, tmp_path
):
    """Subprocess with in-process WeasyPrint absent (or blocked from the start)."""
    weasy_dir = _make_tool_dir(tmp_path, "subprocess-weasy-bin")
    empty_dir = tmp_path / "empty-bin"
    empty_dir.mkdir()
    # Pass fixture bytes explicitly via base64 argv to avoid checkout-relative guesses.
    fixtures_b64 = {
        name: base64.b64encode((FIXTURES / name).read_bytes()).decode("ascii")
        for name in ("shapes.svg", "changed.svg")
    }
    script = r"""
import base64, importlib.abc, io, json, os, sys

class BlockWeasy(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "weasyprint" or fullname.startswith("weasyprint."):
            raise ImportError("in-process weasyprint is intentionally absent")
        return None

sys.meta_path.insert(0, BlockWeasy())

import pypdfium2 as pdfium
from pypdf import PdfReader
from pathlib import Path
from pyxsd.catalog import Catalog, CatalogResourcePolicy, FetchMode, ResourceCache, ResourceLimits, VerifiedResourceStore
from pyxsd.pipeline import FormatRef, Pipeline, PipelineDocument, DocumentProvenance, SourceRef, Validity
from pyxsd.remote import RemoteResourcePolicy
from pyxsd.xdm import XdmDocument
from pyxsd.providers import ProviderRegistry
from pyxsd_catalog.adapters.weasyprint.adapter import WeasyPrintProvider

mode, weasy_dir, empty_dir, cache_root = sys.argv[1:5]
prepared_python = sys.argv[6]
assert "weasyprint" not in sys.modules
assert WeasyPrintProvider().supports_transport("in-process") is False

ns = "catalog:pyxsd.official"
WEASY_ID = f"{ns}/provider/weasyprint@adapter-1"
SVG_FORMAT = FormatRef("image/svg+xml", catalog_id=f"{ns}/format/svg@1", representation="xdm-document")
PDF_FORMAT = FormatRef("application/pdf", catalog_id=f"{ns}/format/pdf@1", representation="binary")
catalog = Catalog.discover()
store = VerifiedResourceStore(ResourceCache(Path(cache_root)), ResourceLimits(source_bytes=80 * 1024 * 1024))
policy = CatalogResourcePolicy(catalog, RemoteResourcePolicy(), store=store, fetch_mode=FetchMode.OFFLINE)

if mode == "cli":
    # Strictly CLI-only: runner-python path is nonexistent, in-process blocked.
    paths = {WEASY_ID: {"weasyprint-cli": os.path.join(weasy_dir, "weasyprint"), "runner-python": os.path.join(empty_dir, "missing-python")}}
    env = {WEASY_ID: {"PATH": weasy_dir}}
    os.environ["PATH"] = weasy_dir
else:
    # Strictly runner-only: no weasyprint on PATH, runner-python explicit, in-process blocked.
    paths = {WEASY_ID: {"runner-python": prepared_python}}
    env = {WEASY_ID: {"PATH": empty_dir}}
    os.environ["PATH"] = empty_dir

registry = ProviderRegistry(catalog=catalog, paths=paths, environment=env)
pipeline = Pipeline(catalog=catalog, providers=registry, resource_policy=policy)

out = {}
b64 = json.loads(sys.argv[5])
for label, encoded in b64.items():
    document = PipelineDocument(
        (XdmDocument.parse(base64.b64decode(encoded)),),
        SVG_FORMAT,
        provenance=DocumentProvenance(SourceRef(label)),
    )
    listed = pipeline.routes(document, PDF_FORMAT, source=SVG_FORMAT, formula=f"{ns}/formula/svg-pdf@1", implementation=f"{ns}/implementation/svg-pdf-weasyprint@1")
    if not listed.available:
        raise SystemExit(f"route blocked in {mode}: {[r.summary for r in listed.blocked]}")
    (candidate,) = listed.available
    result = pipeline.run_route(candidate, document)
    if result.validity is not Validity.VALID:
        raise SystemExit(f"route invalid in {mode}: {result.validity}")
    final = result.final_document
    pdf = base64.b64decode(final.xdm[0].lexical)
    reader = PdfReader(io.BytesIO(pdf))
    pdoc = pdfium.PdfDocument(pdf)
    bmp = pdoc[0].render(scale=96/72, rev_byteorder=True)
    raw = bytes(bmp.buffer)
    stride, ch = bmp.stride, bmp.n_channels
    def px(x, y):
        o = y * stride + x * ch
        return list(raw[o:o+3])
    info = dict(reader.metadata or {})
    out[label] = {
        "step_transports": list(result.provenance.step_transports),
        "transform_ids": [str(t) for t in result.provenance.transform_ids],
        "pages": len(reader.pages),
        "size": [bmp.width, bmp.height],
        "plate": px(20, 20),
        "blue": px(90, 40),
        "white": px(60, 10),
        "producer": "/Producer" in info,
        "marker_bytes": (b"weasyprint" in pdf.lower() or b"pyxsd" in pdf.lower()),
    }
print(json.dumps(out))
"""
    cache_root = str(Path(svg_cache))
    outputs = {}
    for mode in ("cli", "runner"):
        completed = subprocess.run(
            [
                sys.executable,
                "-I",
                "-c",
                script,
                mode,
                str(weasy_dir),
                str(empty_dir),
                cache_root,
                json.dumps(fixtures_b64),
                _prepared_python(),
            ],
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
            env={
                "PATH": str(empty_dir),
                "DYLD_FALLBACK_LIBRARY_PATH": os.environ.get(
                    "DYLD_FALLBACK_LIBRARY_PATH", "/opt/homebrew/lib:/usr/local/lib"
                ),
                "HOME": str(tmp_path / "home"),
            },
        )
        assert completed.returncode == 0, completed.stdout + completed.stderr
        outputs[mode] = json.loads(completed.stdout.strip().splitlines()[-1])

    for mode, transport in (("cli", "cli"), ("runner", "runner")):
        red = outputs[mode]["shapes.svg"]
        green = outputs[mode]["changed.svg"]
        assert red["step_transports"] == ["in-process", transport]
        assert red["transform_ids"] == [SVG_XHTML_TRANSFORM_ID, XHTML_PDF_TRANSFORM_ID]
        assert red["pages"] == 1 and red["size"] == [120, 80]
        assert red["plate"][0] > 240 and red["plate"][1] < 20
        assert green["plate"][1] > 240 and green["plate"][0] < 20
        assert red["blue"][2] > 240 and green["blue"][2] > 240
        assert red["white"] == [255, 255, 255]
        assert red["producer"] is False and red["marker_bytes"] is False


# --- Failure propagation: broken assets, denied fetch, failed gate, no blank PDF ---


def _package_with_svg_bytes(package: PipelineDocument, replacement: bytes) -> PipelineDocument:
    member = PipelineResource.from_bytes(
        "drawing.svg",
        replacement,
        media_type="image/svg+xml",
        origin=package.provenance.source,
    )
    bag = package.resources.replace(member)
    return PipelineDocument(
        package.xdm, package.format, provenance=package.provenance, resources=bag
    )


@pytest.mark.parametrize("transport", ["in-process", "runner", "cli"])
def test_broken_drawing_image_is_rejected_not_blank_pdf_on_every_transport(
    catalog, svg_cache, tmp_path, monkeypatch, transport
):
    mod = _mod()
    bound = _bound_input(catalog, svg_cache, (FIXTURES / "shapes.svg").read_bytes(), "shapes.svg")
    package = mod.SvgPackageTransform().transform(bound.input, AdapterContext("compose"))
    broken = _package_with_svg_bytes(package, b"<svg><broken")

    tool_dir = _make_tool_dir(tmp_path, f"weasy-broken-{transport}")
    monkeypatch.setenv("PATH", str(tool_dir))
    monkeypatch.delenv("PYXSD_WEASYPRINT_CLI", raising=False)
    monkeypatch.delenv("PYXSD_RUNNER_PYTHON", raising=False)

    if transport == "in-process":
        provider_ctx = ProviderExecutionContext(resource_policy=None)
    elif transport == "runner":
        provider_ctx = ProviderExecutionContext(
            transport="runner", paths={"runner-python": _prepared_python()}
        )
    else:
        provider_ctx = ProviderExecutionContext(
            transport="cli",
            paths={"weasyprint-cli": _real_weasyprint_cli()},
            environment={"PATH": str(tool_dir)},
        )
    from pyxsd.catalog import CatalogId as _Cid

    transform = weasy_adapter.WeasyPrintProvider().transform(
        SimpleNamespace(provider=_Cid.parse(WEASY_PROVIDER_ID)),
        resources={},
        context=provider_ctx,
    )
    with pytest.raises(AdapterExecutionError) as caught:
        transform.transform(TransformInput(broken, {}, {}), AdapterContext("render"))
    assert caught.value.reason == "conversion"


def test_external_image_fetch_denied_without_network(catalog, svg_cache, monkeypatch, tmp_path):
    from pyxsd.formats.xhtml import compose_xhtml

    mod = _mod()
    bound = _bound_input(catalog, svg_cache, (FIXTURES / "shapes.svg").read_bytes(), "shapes.svg")
    package = mod.SvgPackageTransform().transform(bound.input, AdapterContext("compose"))
    # Recompose a package whose img points to an external origin; bag is only print.css.
    doc = PipelineDocument(
        (
            XdmDocument.parse(
                b'<html xmlns="http://www.w3.org/1999/xhtml"><head><link rel="stylesheet" href="print.css"/></head><body><img src="https://example.invalid/x.svg" alt="x"/></body></html>'
            ),
        ),
        FormatRef("application/xhtml+xml", representation="xdm-document"),
        provenance=package.provenance,
    )
    css_res = package.resources.get("print.css")
    ext_package = compose_xhtml(
        doc, document_uri="drawing.xhtml", stylesheet=css_res, output_format=PACKAGE_FORMAT
    )
    policy = _policy(catalog, _store(svg_cache))
    fetcher = weasy_adapter.PolicyUrlFetcher(
        policy=policy,
        resource_bag=ext_package.resources,
        base_uri=ext_package.provenance.source.base_uri,
    )
    html, response = weasy_adapter._load_renderer()
    renderer = weasy_adapter.WeasyPrintTransform(
        html_factory=html, fetcher=fetcher, _response_factory=response
    )
    with pytest.raises(AdapterExecutionError, match="could not fetch"):
        renderer.transform(TransformInput(ext_package, {}, {}), AdapterContext("render"))


def test_renderer_logger_errors_abort_in_process_and_runner_without_fallback(monkeypatch):
    class LoggingHTML:
        def __init__(self, *, string, base_url, url_fetcher):
            pass

        def write_pdf(self, finisher=None):
            logging.getLogger("weasyprint").error("Failed to render SVG image %s", "fake")
            return b"%PDF-1.7 synthetic"

    with pytest.raises(AdapterExecutionError, match="Failed to render SVG image") as caught:
        weasy_adapter.WeasyPrintTransform(
            html_factory=LoggingHTML, fetcher=weasy_adapter.PolicyUrlFetcher()
        ).transform(TransformInput(_minimal_package_doc(), {}, {}), AdapterContext("act"))
    assert caught.value.reason == "conversion"

    # Lower-level warnings do not trip the ERROR guard.
    class WarningHTML(LoggingHTML):
        def write_pdf(self, finisher=None):
            logging.getLogger("weasyprint").warning("harmless CSS warning")
            return b"%PDF-1.7 synthetic"

    result = weasy_adapter.WeasyPrintTransform(
        html_factory=WarningHTML, fetcher=weasy_adapter.PolicyUrlFetcher()
    ).transform(TransformInput(_minimal_package_doc(), {}, {}), AdapterContext("act"))
    assert base64.b64decode(result.xdm[0].lexical).startswith(b"%PDF")

    # Prepared runner module maps logged image failure to conversion-failed.
    class RunnerLoggingHTML:
        def __init__(self, *, string, base_url, url_fetcher):
            pass

        def write_pdf(self, finisher=None):
            logging.getLogger("weasyprint").error("Failed to load image at fake")
            return b"%PDF-1.7 fake"

    request = _runner_request_for_package(_minimal_package_doc())
    monkeypatch.setattr(weasy_runner, "_load_renderer", lambda: (RunnerLoggingHTML, None))
    with pytest.raises(weasy_runner.ProtocolError, match="conversion-failed"):
        weasy_runner.render(request)


def _minimal_package_doc() -> PipelineDocument:
    tree = XdmDocument.parse(
        b'<html xmlns="http://www.w3.org/1999/xhtml"><head><link rel="stylesheet" href="print.css"/></head><body><img src="drawing.svg"/></body></html>'
    )
    doc = PipelineDocument(
        (tree,),
        FormatRef("application/xhtml+xml", representation="xdm-document"),
        provenance=DocumentProvenance(SourceRef("drawing.xhtml")),
    )
    from pyxsd.formats.xhtml import compose_xhtml

    return compose_xhtml(
        doc,
        document_uri="drawing.xhtml",
        stylesheet=PipelineResource.from_bytes(
            "print.css", b"body { margin: 0 }", media_type="text/css", origin=SourceRef("print.css")
        ),
        assets=(
            PipelineResource.from_bytes(
                "drawing.svg",
                b"<svg/>",
                media_type="image/svg+xml",
                origin=SourceRef("drawing.svg"),
            ),
        ),
        output_format=PACKAGE_FORMAT,
    )


def _runner_request_for_package(package: PipelineDocument) -> dict:
    inspection = inspect_xhtml_package(package)
    return {
        "protocol": 1,
        "capability": "render.xhtml.pdf",
        "input": {
            "document_uri": inspection.member_path,
            "base_uri": inspection.base_uri,
            "xhtml": base64.b64encode(inspection.primary_bytes).decode("ascii"),
            "sha256": sha256(inspection.primary_bytes).hexdigest(),
            "resources": [
                {
                    "uri": member.uri,
                    "media_type": member.media_type,
                    "data": base64.b64encode(member.read_bytes()).decode("ascii"),
                }
                for member in inspection.resources.resources
            ],
        },
    }


def test_cli_hook_fails_child_when_renderer_logs_error(tmp_path):
    class FakeResponse:
        def __init__(self, url, body, headers):
            self.url, self.body, self.headers = url, body, headers

    class FakeURLFetcher:
        def fetch(self, url, headers=None):
            return "default"

    class InitErrorHTML:
        def __init__(self, *, base_url):
            logging.getLogger("weasyprint").error("Failed to load stylesheet at x")
            self.base_url = base_url

        def write_pdf(self, target=None, zoom=1, finisher=None, *args, **kwargs):
            return b"%PDF-1.7 clean"

    urls = SimpleNamespace(URLFetcher=FakeURLFetcher, URLFetcherResponse=FakeResponse)
    html = SimpleNamespace(HTML=InitErrorHTML)
    cli_hook._patch(urls, html)
    cli_hook.configure(
        workspace=str(tmp_path), base_uri="https://pyxsd.invalid/drawing.xhtml", members={}
    )
    with pytest.raises(RuntimeError, match="WeasyPrint resource or render failure"):
        html.HTML(base_url="https://pyxsd.invalid/drawing.xhtml")

    class WriteErrorHTML:
        def __init__(self, *, base_url):
            self.base_url = base_url

        def write_pdf(self, target=None, zoom=1, finisher=None, *args, **kwargs):
            logging.getLogger("weasyprint").error("Failed to render SVG image x")
            return b"%PDF-1.7 bad"

    cli_hook._patch(urls, SimpleNamespace(HTML=WriteErrorHTML))
    with pytest.raises(RuntimeError, match="Failed to render SVG image"):
        WriteErrorHTML(base_url="x").write_pdf()


def test_cli_hook_checked_runner_error_propagation():
    def raises():
        raise OSError("plain renderer exception")

    with pytest.raises(OSError, match="plain renderer exception"):
        cli_hook._checked_call(raises)
    assert cli_hook._checked_call(lambda: b"ok") == b"ok"


def test_blocked_gate_and_failed_composition_invoke_no_renderer_and_write_nothing(
    catalog, svg_cache, tmp_path, monkeypatch
):
    tool_dir = _make_tool_dir(tmp_path, "weasy-blocked-tools")
    path_env = str(tool_dir)
    monkeypatch.setenv("PATH", path_env)
    monkeypatch.delenv("PYXSD_WEASYPRINT_CLI", raising=False)
    monkeypatch.delenv("PYXSD_RUNNER_PYTHON", raising=False)

    calls = []

    def forbidden_transform(self, input, context):
        calls.append(type(self).__name__)
        raise AssertionError("WeasyPrint render transform was invoked after a blocked gate/step")

    monkeypatch.setattr(weasy_adapter.WeasyPrintTransform, "transform", forbidden_transform)
    monkeypatch.setattr(weasy_adapter.WeasyPrintCliTransform, "transform", forbidden_transform)
    monkeypatch.setattr(weasy_adapter.WeasyPrintRunnerTransform, "transform", forbidden_transform)

    policy = _policy(catalog, _store(svg_cache))
    registry = _weasy_registry(catalog, tool_dir)
    pipeline = Pipeline(catalog=catalog, providers=registry, resource_policy=policy)

    invalid = _document(
        b'<svg xmlns="http://www.w3.org/2000/svg" width="120" height="80"><bogus/></svg>',
        "invalid.svg",
    )
    listed = pipeline.routes(
        invalid,
        PDF_FORMAT,
        source=SVG_FORMAT,
        formula=SVG_PDF_FORMULA_ID,
        implementation=SVG_PDF_IMPL_ID,
    )
    assert listed.available
    result = pipeline.run_route(listed.available[0], invalid)
    assert result.validity is not Validity.VALID
    assert calls == []

    # Grammar-valid but outside static subset: composition step fails, PDF never renders.
    negative = _document(
        b'<svg xmlns="http://www.w3.org/2000/svg" width="-20" height="80"><rect width="5" height="5"/></svg>',
        "negative.svg",
    )
    listed_neg = pipeline.routes(
        negative,
        PDF_FORMAT,
        source=SVG_FORMAT,
        formula=SVG_PDF_FORMULA_ID,
        implementation=SVG_PDF_IMPL_ID,
    )
    assert listed_neg.available
    out_path = tmp_path / "must-not-exist.pdf"
    with pytest.raises(PipelineExecutionError) as caught:
        pipeline.run_route(listed_neg.available[0], negative)
    assert caught.value.partial_result is not None
    assert not out_path.exists()
    assert calls == []


# --- Harness test-only PDF raster prerequisite coverage ---


def _load_harness_module(name: str = "t24_harness"):
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        name, ROOT / "scripts" / "test_installed_wheel.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("mode", ["suite", "lazy-base"])
def test_harness_suite_installs_pypdfium2_raster_prerequisite(tmp_path, monkeypatch, mode):
    harness = _load_harness_module(f"t24_harness_{mode}")
    calls: list[list[str]] = []

    def fake_run(argv, **kwargs):
        calls.append([str(a) for a in argv])
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(harness.subprocess, "run", fake_run)
    core_wheel_file = tmp_path / "pyxsd-1.5.0-py3-none-any.whl"
    core_wheel_file.write_bytes(b"core")
    monkeypatch.setattr(harness, "core_wheel", lambda work, env: core_wheel_file)
    monkeypatch.setattr(
        harness, "export_constraints", lambda work, env: tmp_path / "constraints.txt"
    )
    monkeypatch.setattr(harness, "configure_suite_env", lambda env: None)
    gate_names: list[str] = []
    monkeypatch.setattr(
        harness, "pytest_gate", lambda run, work, name, paths, options=(): gate_names.append(name)
    )
    catalog_wheel = tmp_path / "pyxsd_catalog-0.1.0-py3-none-any.whl"
    catalog_wheel.write_bytes(b"catalog")
    args = SimpleNamespace(
        mode=mode, exclude_darwin_sandbox=False, coverage_json=tmp_path / "cov.json"
    )

    monkeypatch.setenv("PYXSD_CATALOG_WHEEL", str(catalog_wheel))
    harness.run_gates(args, tmp_path)

    pip_installs = [c for c in calls if "install" in c]
    assert len(pip_installs) == 1
    packages = pip_installs[0]
    probe_cmds = [c for c in calls if "-c" in c]
    assert probe_cmds, "harness must run its package availability check"
    probe_argv = probe_cmds[0]
    if mode == "suite":
        assert "pypdfium2" in packages
        assert "pypdfium2" in probe_argv
    else:
        assert "pypdfium2" not in packages
        assert "pypdfium2" not in probe_argv
    assert gate_names  # pytest gate helper invoked
