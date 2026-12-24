"""Real confined SVG PNG formula records, offline rendering, and visible pixels."""

from __future__ import annotations

import base64
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pytest

from pyxsd import Base64Binary, ExtensionPolicy, HttpClientTransport
from pyxsd.catalog import (
    Catalog,
    CatalogLock,
    CatalogResourcePolicy,
    ExtensionGrant,
    FetchMode,
    FormatRecord,
    FormulaPreflight,
    FormulaRecord,
    ImplementationRecord,
    ProviderRecord,
    RequirementRecord,
    ResourceCache,
    ResourceLimits,
    TransformRecord,
    VerifiedResourceStore,
    resolve_formula,
)
from pyxsd.pipeline import (
    AdapterContext,
    BinaryFileSink,
    DocumentProvenance,
    FileDestination,
    FormatRef,
    Pipeline,
    PipelineDocument,
    PipelineExecutionError,
    SourceRef,
    Validity,
)
from pyxsd.providers import ProviderRegistry
from pyxsd.remote import RemoteResourcePolicy
from pyxsd.xdm import XdmAtomic, XdmDocument

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "svg"

NS = "catalog:pyxsd.official"
PROFILE_ID = f"{NS}/profile/svg-tiny-1.2@1"
DATA_REQUIREMENT_ID = f"{NS}/requirement/svg-tiny-1.2@1"
CLI_REQUIREMENT_ID = f"{NS}/requirement/resvg-cli@1"
PROVIDER_ID = f"{NS}/provider/resvg@adapter-1"
TRANSFORM_ID = f"{NS}/transform/svg-png-resvg@1"
FORMAT_ID = f"{NS}/format/png@1"
FORMULA_ID = f"{NS}/formula/svg-png@1"
IMPLEMENTATION_ID = f"{NS}/implementation/svg-png-resvg@1"

TESTED_RESVG_RELEASE = "0.51.0"
TESTED_RESVG_TAG = "v0.51.0"
RESVG_ARCHIVE_PINS = {
    "resvg-linux-x86_64.tar.gz": "e2a3e1fd663fe4d1bb9569b8080dd86115194a47cdf3462c98bdcb2f1c453bb8",
    "resvg-macos-aarch64.zip": "6720c6c1cea5ea65297571a49f765183c3074977a9e84554cdc036296c5c7b57",
    "resvg-macos-x86_64.zip": "7456793302f49bafba1f7438c4e6d23e86c9596d1d3fa017c9b0e6afc4c25b1b",
}
RESVG_BINARY_PINS = {
    "linux-x86_64": "fa6d8b1fb091c23cb1528fb42a2f747a0d406887dca199d1d31e216aed0550ce",
    "darwin-arm64": "83b83a7cceeb6266d4915d9af3062c228bdd4a0234715ac7cd06bd702c9cf9d6",
    "darwin-x86_64": "a77189b151dfbe9ad7f6df94592828661482b97445b3e84b2222b8091177640e",
}
RESVG_RELEASE_BASE_URL = "https://github.com/linebender/resvg/releases/download"

SVG_FORMAT = FormatRef(
    "image/svg+xml", catalog_id=f"{NS}/format/svg@1", representation="xdm-document"
)
PNG_FORMAT = FormatRef("image/png", catalog_id=FORMAT_ID, representation="binary")
BASE64_TYPE = "{http://www.w3.org/2001/XMLSchema}base64Binary"
SVG_NS = "http://www.w3.org/2000/svg"


# --- Test-only PNG reader (stdlib zlib/struct only, no Pillow dependency) ---


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


@dataclass(frozen=True)
class DecodedPng:
    """Decoded non-interlaced 8-bit RGB/RGBA PNG with pixel access."""

    width: int
    height: int
    channels: int
    rows: tuple[bytes, ...]
    chunk_types: tuple[bytes, ...]

    def pixel(self, x: int, y: int) -> tuple[int, ...]:
        """Return ``(r, g, b, a)`` at integer pixel ``(x, y)``."""
        assert 0 <= x < self.width and 0 <= y < self.height
        row = self.rows[y]
        offset = x * self.channels
        values = tuple(row[offset : offset + self.channels])
        if self.channels == 3:
            return (*values, 255)
        return values


def decode_png(data: bytes) -> DecodedPng:
    """Decode an 8-bit non-interlaced RGB/RGBA PNG for pixel assertions in tests."""
    assert data[:8] == b"\x89PNG\r\n\x1a\n", "not a PNG signature"
    pos = 8
    ihdr = None
    idat: list[bytes] = []
    types: list[bytes] = []
    while pos < len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        ctype = data[pos + 4 : pos + 8]
        body = data[pos + 8 : pos + 8 + length]
        crc = struct.unpack(">I", data[pos + 8 + length : pos + 12 + length])[0]
        assert zlib.crc32(ctype + body) & 0xFFFFFFFF == crc
        types.append(ctype)
        if ctype == b"IHDR":
            ihdr = struct.unpack(">IIBBBBB", body)
        elif ctype == b"IDAT":
            idat.append(body)
        elif ctype == b"IEND":
            pos += 12
            break
        pos += 12 + length
    assert ihdr is not None and pos == len(data), "incomplete PNG"
    width, height, depth, color_type, comp, filt, interlace = ihdr
    assert depth == 8 and color_type in (2, 6) and comp == 0 and filt == 0 and interlace == 0
    channels = 4 if color_type == 6 else 3
    stride = width * channels
    raw = zlib.decompress(b"".join(idat))
    assert len(raw) == height * (stride + 1), "unexpected decompressed PNG byte count"
    rows: list[bytes] = []
    previous = bytearray(stride)
    offset = 0
    for _y in range(height):
        filter_kind = raw[offset]
        offset += 1
        line = bytearray(raw[offset : offset + stride])
        offset += stride
        for i in range(stride):
            left = line[i - channels] if i >= channels else 0
            up = previous[i]
            upper_left = previous[i - channels] if i >= channels else 0
            if filter_kind == 1:
                line[i] = (line[i] + left) & 0xFF
            elif filter_kind == 2:
                line[i] = (line[i] + up) & 0xFF
            elif filter_kind == 3:
                line[i] = (line[i] + ((left + up) >> 1)) & 0xFF
            elif filter_kind == 4:
                line[i] = (line[i] + _paeth(left, up, upper_left)) & 0xFF
            else:
                assert filter_kind == 0
        rows.append(bytes(line))
        previous = line
    return DecodedPng(width, height, channels, tuple(rows), tuple(types))


def _png_chunk(ctype: bytes, body: bytes, *, crc_xor: int = 0) -> bytes:
    crc = (zlib.crc32(ctype + body) & 0xFFFFFFFF) ^ crc_xor
    return struct.pack(">I", len(body)) + ctype + body + struct.pack(">I", crc)


def _filter_row(row: bytes, previous: bytes, filter_kind: int, bpp: int) -> bytes:
    out = bytearray(row)
    for i in range(len(row)):
        left = row[i - bpp] if i >= bpp else 0
        up = previous[i] if previous else 0
        upper_left = previous[i - bpp] if previous and i >= bpp else 0
        if filter_kind == 1:
            out[i] = (row[i] - left) & 0xFF

        elif filter_kind == 2:
            out[i] = (row[i] - up) & 0xFF
        elif filter_kind == 3:
            out[i] = (row[i] - ((left + up) >> 1)) & 0xFF
        elif filter_kind == 4:
            out[i] = (row[i] - _paeth(left, up, upper_left)) & 0xFF
    return bytes(out)


def encode_test_png(
    width: int,
    height: int,
    pixel: tuple[int, ...] = (200, 10, 30, 255),
    *,
    color_type: int = 6,
    bit_depth: int = 8,
    interlace: int = 0,
    compression: int = 0,
    filter_method: int = 0,
    filter_kind: int | None = None,
    crc_xor: int = 0,
) -> bytes:
    """Build a structurally valid PNG (or CRC-corrupted variant) for unit tests."""
    channels = 4 if color_type == 6 else 3
    bpp = max(1, channels * max(1, bit_depth) // 8)
    row = bytes(pixel[:channels]) * width
    raw = bytearray()
    previous = b"\x00" * len(row)
    for y in range(height):
        kind = y % 5 if filter_kind is None else filter_kind
        raw.append(kind)
        raw.extend(_filter_row(row, previous, kind, bpp))
        previous = row
    ihdr = struct.pack(
        ">IIBBBBB", width, height, bit_depth, color_type, compression, filter_method, interlace
    )
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr, crc_xor=crc_xor)
        + _png_chunk(b"IDAT", zlib.compress(bytes(raw)))
        + _png_chunk(b"IEND", b"")
    )


def test_png_decoder_handles_all_filters_and_rgb_rgba() -> None:
    for color_type, pixel in ((6, (255, 0, 0, 255)), (2, (0, 0, 255))):
        data = encode_test_png(5, 5, pixel, color_type=color_type, filter_kind=None)
        decoded = decode_png(data)
        assert (decoded.width, decoded.height) == (5, 5)
        expected = (*pixel, 255) if color_type == 2 else pixel
        for y in range(5):
            for x in range(5):
                assert decoded.pixel(x, y) == expected
    lexical = base64.b64encode(b"\x00\xff").decode("ascii")
    raw = base64.b64decode(lexical, validate=True)
    assert raw and base64.b64encode(raw).decode("ascii") == lexical


# --- Fixtures and pipeline helpers ---


@pytest.fixture(scope="session")
def svg_cache() -> Path:
    root = Path(tempfile.gettempdir()) / "pyxsd-catalog-svg-test-cache"
    from pyxsd_catalog import svg

    svg.fetch_schema(cache_root=root)
    return root


def _tested_resvg() -> str:
    candidate = os.environ.get("PYXSD_RESVG_CLI") or shutil.which("resvg")
    if not candidate:
        pytest.fail(
            "Tested resvg 0.51.0 CLI is required (provision resvg 0.51.0 on PATH or set "
            "PYXSD_RESVG_CLI; see CONTRIBUTING.md and integration.yml)."
        )
    completed = subprocess.run(
        [candidate, "--version"], capture_output=True, text=True, timeout=15, check=False
    )
    if completed.returncode != 0 or completed.stdout.strip() != TESTED_RESVG_RELEASE:
        pytest.fail(
            f"Expected resvg {TESTED_RESVG_RELEASE} CLI at {candidate}, got "
            f"status={completed.returncode} stdout={completed.stdout!r} stderr={completed.stderr!r}"
        )
    return os.path.abspath(candidate)


@pytest.fixture(scope="session")
def resvg_executable() -> str:
    return _tested_resvg()


@pytest.fixture
def only_resvg_tool_dir(tmp_path: Path, resvg_executable: str) -> Path:
    """Directory exposing only the renderer resvg (plus OS bwrap on Linux)."""
    directory = tmp_path / "only-resvg-tools"
    directory.mkdir()
    (directory / "resvg").symlink_to(resvg_executable)
    if sys.platform == "linux":
        bwrap = shutil.which("bwrap")
        if not bwrap:
            pytest.fail("bubblewrap (bwrap) is required for Linux confined rendering")
        (directory / "bwrap").symlink_to(bwrap)
    return directory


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
        provenance=DocumentProvenance(SourceRef(label)),
    )


def _pipeline(catalog: Catalog, policy: CatalogResourcePolicy) -> Pipeline:
    providers = ProviderRegistry(catalog=catalog)
    return Pipeline(catalog=catalog, providers=providers, resource_policy=policy)


def _artifact_png(document: PipelineDocument) -> bytes:
    items = document.xdm
    assert len(items) == 1 and isinstance(items[0], XdmAtomic)
    item = items[0]
    assert item.type_name == BASE64_TYPE
    assert isinstance(item.value, Base64Binary)
    raw = item.value.to_bytes()
    assert raw and item.lexical == base64.b64encode(raw).decode("ascii")
    return raw


def test_svg_png_records_chain_and_independent_locks(catalog):
    png = catalog.get(FORMAT_ID)
    assert isinstance(png, FormatRecord)
    assert png.representation == "binary" and png.media_type == "image/png"
    assert png.extensions == ("png",)

    provider = catalog.get(PROVIDER_ID)
    assert isinstance(provider, ProviderRecord)
    assert provider.revision == "adapter-1" and provider.kind == "python"
    assert provider.distribution == "pyxsd-catalog" and provider.entry_point == "resvg"
    assert tuple(provider.capabilities) == ("render.svg.png",)

    req = catalog.get(CLI_REQUIREMENT_ID)
    assert isinstance(req, RequirementRecord)
    assert req.layer == "non-python" and req.kind == "executable"
    assert req.requires["executable"] == "resvg"
    assert req.requires["version"] == f"=={TESTED_RESVG_RELEASE}"
    assert req.setup["summary"]

    transform = catalog.get(TRANSFORM_ID)
    assert isinstance(transform, TransformRecord)
    assert str(transform.input.to_id()) == f"{NS}/format/svg@1"
    assert str(transform.output.to_id()) == FORMAT_ID
    assert str(transform.provider.to_id()) == PROVIDER_ID
    assert transform.capability == "render.svg.png"
    assert transform.required_bindings == ("svg",)

    formula = catalog.get(FORMULA_ID)
    assert isinstance(formula, FormulaRecord)
    assert str(formula.input.to_id()) == f"{NS}/format/svg@1"
    assert str(formula.output.to_id()) == FORMAT_ID
    assert str(formula.profile.to_id()) == PROFILE_ID
    assert formula.required_bindings == ("svg",)
    assert [str(ref) for ref in formula.requirements] == ["requirement/svg-tiny-1.2@1"]

    impl = catalog.get(IMPLEMENTATION_ID)
    assert isinstance(impl, ImplementationRecord)
    assert str(impl.formula.to_id()) == FORMULA_ID
    assert [str(step) for step in impl.steps] == ["transform/svg-png-resvg@1"]
    assert len(impl.modes) == 1
    (mode,) = impl.modes
    assert mode.transport == "cli"
    assert [str(ref) for ref in mode.requirements] == ["requirement/resvg-cli@1"]

    resolved = resolve_formula(catalog, FORMULA_ID)
    assert str(resolved.formula.id) == FORMULA_ID
    lock = CatalogLock.create(catalog, FORMULA_ID, implementation=IMPLEMENTATION_ID)
    assert lock.verify(catalog) == ()
    doc = json.loads(lock.to_json())
    names = {str(key).rsplit(":", 1)[-1] for key in doc.get("manifests", {})}
    assert "svg-publication.toml" in names
    # Pre-existing manifests and their locks stay byte-identical and are not
    # part of this new formula's contributing manifest closure.
    assert names.isdisjoint({"formats.toml", "providers.toml", "transforms.toml", "formulas.toml"})


def test_svg_png_integration_provisioning_records_pinned_release_and_digests():
    workflow = (ROOT / ".github" / "workflows" / "integration.yml").read_text(encoding="utf-8")
    harness = (ROOT / "scripts" / "test_installed_wheel.py").read_text(encoding="utf-8")
    manifest = (ROOT / "src" / "pyxsd_catalog" / "manifests" / "svg-publication.toml").read_text(
        encoding="utf-8"
    )
    assert f"resvg_tag={TESTED_RESVG_TAG}" in workflow
    assert "https://github.com/linebender/resvg/releases/download/$resvg_tag/$asset" in workflow
    for asset, digest in RESVG_ARCHIVE_PINS.items():
        assert asset in workflow
        assert digest in workflow
    for key, digest in RESVG_BINARY_PINS.items():
        assert digest in workflow
        assert key in harness
        assert digest in harness
    assert f'RESVG_VERSION = "{TESTED_RESVG_RELEASE}"' in harness
    assert f'version = "=={TESTED_RESVG_RELEASE}"' in manifest


def test_svg_png_locks_svg_resource_without_bundling_it_in_release_packs(catalog):
    # NOTICE states the W3C SVG Tiny archive is fetched from its pinned W3C URL and
    # is not bundled/redistributed in packs without separate clearance. The lock
    # still pins the resource for verified acquisition, while release bundles skip it.
    lock_doc = json.loads(
        CatalogLock.create(catalog, FORMULA_ID, implementation=IMPLEMENTATION_ID).to_json()
    )
    assert f"{NS}/resource/svg-tiny-1.2@2008-12-22" in lock_doc.get("resources", {})

    import runpy

    script = ROOT / "scripts" / "build_release_assets.py"
    selected = runpy.run_path(str(script))["_selected_bundles"]
    bundles = selected(Catalog.discover())
    impl_ids = {str(item.implementation.id) for item in bundles}
    assert impl_ids == {
        f"{NS}/implementation/xhtml-docx-pandoc@2",
        f"{NS}/implementation/xrechnung-reportlab@1",
        f"{NS}/implementation/xrechnung-reportlab@2",
        f"{NS}/implementation/xrechnung-xhtml-weasyprint@1",
        f"{NS}/implementation/xrechnung-xhtml-weasyprint@2",
    }
    for item in bundles:
        assert f"{NS}/resource/svg-tiny-1.2@2008-12-22" not in item.resources

    # Exercise the empty-resource branch (`not resources` True) explicitly too:
    # _selected_bundles must skip implementations whose lock carries no resources.
    import importlib.util

    spec = importlib.util.spec_from_file_location("t23_build_release_assets", script)
    assert spec is not None and spec.loader is not None
    builder_mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = builder_mod
    try:
        spec.loader.exec_module(builder_mod)
    finally:
        sys.modules.pop(spec.name, None)
    original_create = builder_mod.CatalogLock.create

    def empty_lock(c, formula, implementation=None, **kwargs):
        return SimpleNamespace(to_json=lambda: '{"resources": {}}')

    builder_mod.CatalogLock = SimpleNamespace(create=empty_lock)
    assert builder_mod._selected_bundles(Catalog.discover()) == []

    def normal_lock(c, formula, implementation=None, **kwargs):
        doc = json.loads(
            original_create(c, formula, implementation=implementation, **kwargs).to_json()
        )
        doc["resources"] = {str(rid): {} for rid in doc.get("resources", {})}
        if not doc["resources"]:
            doc["resources"] = {f"{NS}/resource/ubl-oasis-catalog@1": {}}
        return SimpleNamespace(to_json=lambda: json.dumps(doc))

    builder_mod.CatalogLock = SimpleNamespace(create=normal_lock)
    non_svg_bundles = builder_mod._selected_bundles(Catalog.discover())
    assert non_svg_bundles  # non-empty resources outside the excluded set are appended


def test_svg_png_formula_routes_metadata_need_no_process(catalog, svg_cache, monkeypatch):
    import subprocess as sp

    def forbidden(*args, **kwargs):
        raise AssertionError("metadata or offline route description started a process")

    monkeypatch.setattr(sp, "Popen", forbidden)
    import pyxsd.providers.local as local_mod

    monkeypatch.setattr(local_mod, "run_local", forbidden)
    store = _store(svg_cache)
    preflight = FormulaPreflight(catalog, store)
    described = preflight.describe(FORMULA_ID)
    assert described.candidates
    requirement_ids = {str(item.requirement_id) for item in described.candidates}
    assert requirement_ids == {DATA_REQUIREMENT_ID, CLI_REQUIREMENT_ID}
    lock = CatalogLock.create(catalog, FORMULA_ID, implementation=IMPLEMENTATION_ID)
    assert lock.verify(catalog) == ()
    resolved = resolve_formula(catalog, FORMULA_ID)
    assert resolved.formula.id.kind.value == "formula"


@pytest.mark.parametrize("policy_mode", [None, "off"])
def test_real_confined_resvg_renders_two_distinct_inputs_with_visible_pixels(
    catalog, svg_cache, tmp_path, only_resvg_tool_dir, monkeypatch, policy_mode
):
    import socket

    monkeypatch.delenv("PYXSD_RESVG_CLI", raising=False)
    monkeypatch.setenv("PATH", str(only_resvg_tool_dir))
    # With only the resvg renderer directory on PATH, neither Pandoc nor WeasyPrint is present.
    assert shutil.which("pandoc", path=str(only_resvg_tool_dir)) is None
    assert shutil.which("weasyprint", path=str(only_resvg_tool_dir)) is None
    assert shutil.which("python", path=str(only_resvg_tool_dir)) is None
    assert shutil.which("resvg", path=str(only_resvg_tool_dir)) is not None

    def no_network(*args, **kwargs):
        raise AssertionError("offline SVG PNG rendering attempted network access")

    monkeypatch.setattr(HttpClientTransport, "fetch", no_network)
    monkeypatch.setattr(socket, "getaddrinfo", no_network)

    policy = _policy(catalog, _store(svg_cache))
    pipeline = _pipeline(catalog, policy)  # default ActionAdapterRegistry() (core 466564e0)

    expected_rgb = {"shapes.svg": (255, 0, 0, 255), "changed.svg": (0, 255, 0, 255)}
    for name, expected_plate in expected_rgb.items():
        xml = (FIXTURES / name).read_bytes()
        document = _document(xml, name)
        listed = pipeline.routes(
            document,
            PNG_FORMAT,
            source=SVG_FORMAT,
            formula=FORMULA_ID,
            implementation=IMPLEMENTATION_ID,
            extension_policy=policy_mode,
        )
        assert listed.available, [item.remediation.summary for item in listed.blocked]
        (candidate,) = listed.available
        assert candidate.gates == ("svg-valid",)
        assert str(candidate.implementation_id) == IMPLEMENTATION_ID
        out_path = tmp_path / f"{name}.png"
        result = pipeline.run_route(candidate, document, extension_policy=policy_mode)
        assert result.validity is Validity.VALID
        png_bytes = _artifact_png(result.final_document)
        # Hand the exact canonical xs:base64Binary document to the public binary sink.
        receipt = BinaryFileSink().write(
            result.final_document,
            FileDestination(out_path),
            AdapterContext("png-sink", destination_key="out"),
        )
        assert receipt is not None and out_path.read_bytes() == png_bytes
        # Review focus #5: check visible content (not just PNG signature) on two inputs.
        decoded = decode_png(png_bytes)
        assert (decoded.width, decoded.height) == (120, 80)
        assert decoded.pixel(10, 10) == expected_plate
        assert decoded.pixel(90, 40) == (0, 0, 255, 255)  # unchanged blue control
        assert decoded.pixel(60, 10) == (0, 0, 0, 0)  # untouched transparent corner
        # No library branding or generator metadata inside the artifact.
        assert b"pyxsd" not in png_bytes.lower()
        assert b"resvg" not in png_bytes.lower()
        assert not {b"tEXt", b"zTXt", b"iTXt"} & set(decoded.chunk_types)
        provenance = result.final_document.provenance
        assert provenance.parents == (document.provenance,)
        assert provenance.details.get("resvg-version") == TESTED_RESVG_RELEASE
        assert provenance.details.get("width") == "120" and provenance.details.get("height") == "80"


def test_real_confined_resvg_only_resvg_provider_route_without_explicit_paths(
    catalog, svg_cache, tmp_path, only_resvg_tool_dir, monkeypatch
):
    from pyxsd.catalog.ids import CatalogId
    from pyxsd.providers import ProviderContext
    from pyxsd_catalog.adapters.resvg.adapter import ResvgProvider

    monkeypatch.delenv("PYXSD_RESVG_CLI", raising=False)
    monkeypatch.setenv("PATH", str(only_resvg_tool_dir))
    provider = ResvgProvider()
    context = ProviderContext(
        CatalogId.parse(PROVIDER_ID),
        paths={},
        search_paths=(),
        environment={},
        probe_timeout=5.0,
        token="only-resvg",
    )
    probe = provider.probe(context)
    assert probe.available and probe.observed_version == TESTED_RESVG_RELEASE
    assert provider.supports_transport("cli", None, context) is True
    assert provider.supports_transport("in-process", None, context) is False


def test_blocked_gate_and_invalid_svg_never_invoke_resvg_or_write_output(
    catalog, svg_cache, tmp_path, only_resvg_tool_dir, monkeypatch
):
    import pyxsd_catalog.adapters.resvg.cli as cli_mod

    monkeypatch.setenv("PATH", str(only_resvg_tool_dir))
    base = Catalog.discover()
    grant = ExtensionGrant(
        base,
        "pyxsd.official:svg@1",
        entry_point_value="pyxsd_catalog.svg.extensions:svg_extensions",
    )
    granted = Catalog.discover(extension_grants=(grant,))
    policy = _policy(granted, _store(svg_cache))
    pipeline = _pipeline(granted, policy)

    real_run_local = cli_mod.run_local

    renderer_calls: list[object] = []

    def counted_run_local(spec, **kwargs):
        if spec.argv[-2:] == ("-", "-c"):
            renderer_calls.append(spec)
        assert spec.enforcement in {"sandbox-exec", "bwrap"}
        assert Path(spec.executable).name in {"sandbox-exec", "bwrap"}
        return real_run_local(spec, **kwargs)

    monkeypatch.setattr(cli_mod, "run_local", counted_run_local)

    # 1. Grammar-invalid SVG fails the svg-rng validation gate: no renderer run.
    invalid_xml = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="120" height="80"><bogusElement/></svg>'
    )
    doc = _document(invalid_xml, "invalid.svg")
    out_path = tmp_path / "gate-failed.png"
    listed = pipeline.routes(
        doc,
        PNG_FORMAT,
        source=SVG_FORMAT,
        formula=FORMULA_ID,
        implementation=IMPLEMENTATION_ID,
        extension_policy="off",
    )
    assert listed.available
    candidate = listed.available[0]
    result = pipeline.run_route(candidate, doc, extension_policy="off")
    assert result.validity is not Validity.VALID
    assert not out_path.exists()
    assert renderer_calls == []

    # 1b. Grammar-valid negative root width is refused by static boundary before launch.
    static_bad_xml = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="-20" height="80">'
        b'<rect width="10" height="10"/></svg>'
    )
    static_doc = _document(static_bad_xml, "negative.svg")
    static_out = tmp_path / "static-failed.png"
    static_listed = pipeline.routes(
        static_doc,
        PNG_FORMAT,
        source=SVG_FORMAT,
        formula=FORMULA_ID,
        implementation=IMPLEMENTATION_ID,
        extension_policy="off",
    )
    assert static_listed.available
    with pytest.raises(PipelineExecutionError):
        pipeline.run_route(static_listed.available[0], static_doc, extension_policy="off")
    assert not static_out.exists()
    assert renderer_calls == []

    # 2. Grammar-valid cycle under enforced SVG extension policy blocks before renderer.
    cycle_doc = _document((FIXTURES / "cycle.svg").read_bytes(), "cycle.svg")
    enforce = ExtensionPolicy(collections=("pyxsd.official:svg@1",), extension_validation="enforce")
    cycle_listed = pipeline.routes(
        cycle_doc,
        PNG_FORMAT,
        source=SVG_FORMAT,
        formula=FORMULA_ID,
        implementation=IMPLEMENTATION_ID,
        extension_policy=enforce,
    )
    cycle_out = tmp_path / "cycle-blocked.png"
    if cycle_listed.available:
        (route,) = cycle_listed.available
        try:
            cycle_result = pipeline.run_route(route, cycle_doc, extension_policy=enforce)
        except PipelineExecutionError:
            cycle_result = None
        assert cycle_result is None or cycle_result.validity is not Validity.VALID
    else:
        assert cycle_listed.blocked
    assert not cycle_out.exists()
    assert renderer_calls == []


def test_real_confined_resvg_failure_produces_no_sink_output_and_no_unconfined_retry(
    catalog, svg_cache, tmp_path, only_resvg_tool_dir, monkeypatch
):
    import pyxsd_catalog.adapters.resvg.cli as cli_mod

    monkeypatch.setenv("PATH", str(only_resvg_tool_dir))
    policy = _policy(catalog, _store(svg_cache))

    real_run_local = cli_mod.run_local
    calls = []

    def wrong_dimension_png(spec, **kwargs):
        calls.append(spec)
        result = real_run_local(spec, **kwargs)
        if spec.argv[-2:] != ("-", "-c"):
            return result  # leave --version probes untouched
        # Simulate a successful exit whose renderer omitted the drawing size:
        # return a structurally valid PNG with the wrong viewport instead.
        wrong = encode_test_png(99, 80, (255, 0, 0, 255), filter_kind=0)
        from pyxsd.providers.local import ProcessResult

        return ProcessResult(result.returncode, wrong, result.stderr)

    monkeypatch.setattr(cli_mod, "run_local", wrong_dimension_png)
    pipeline = _pipeline(catalog, policy)
    document = _document((FIXTURES / "shapes.svg").read_bytes(), "shapes.svg")
    listed = pipeline.routes(
        document,
        PNG_FORMAT,
        source=SVG_FORMAT,
        formula=FORMULA_ID,
        implementation=IMPLEMENTATION_ID,
    )
    assert listed.available
    (candidate,) = listed.available
    out_path = tmp_path / "must-stay-untouched.png"
    out_path.write_bytes(b"existing-sentinel")
    with pytest.raises(PipelineExecutionError) as caught:
        pipeline.run_route(candidate, document)
    assert out_path.read_bytes() == b"existing-sentinel"
    assert caught.value.partial_result is not None
    # Exactly one render invocation, always through the OS confinement executable.
    render_calls = [spec for spec in calls if spec.argv[-2:] == ("-", "-c")]
    assert len(render_calls) == 1
    assert render_calls[0].enforcement in {"sandbox-exec", "bwrap"}
    assert Path(render_calls[0].executable).name in {"sandbox-exec", "bwrap"}
