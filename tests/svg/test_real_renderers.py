"""Real resvg and WeasyPrint proofs for SVG PNG and discovered PDF publication.

Nothing here is skipped for a missing renderer: resvg 0.51.0 with OS
confinement and the WeasyPrint extra and CLI must be installed. Two drawings
that differ only in one plate colour prove visible pixel changes on PNG and
PDF while the blue control stays unchanged, the PNG and PDF outputs carry no
library markers, and a broken drawing asset fails every transport without a
blank successful artifact.
"""

from __future__ import annotations

import base64
import importlib.util
import io
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import zlib
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pypdf.filters  # noqa: F401 - bind pypdf filters before PATH narrowing
import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader

from pyxsd import HttpClientTransport
from pyxsd.pipeline import (
    AdapterContext,
    AdapterExecutionError,
    PipelineDocument,
    PipelineExecutionError,
    PipelineResource,
    TransformInput,
    Validity,
)
from pyxsd.pipeline.providers import ProviderExecutionContext
from pyxsd.providers import ProviderRegistry
from svg.conftest import (
    FIXTURES,
    PDF_FORMAT,
    PNG_FORMAT,
    PROFILE_ID,
    RESVG_PROVIDER_ID,
    SVG_FORMAT,
    SVG_NS,
    SVG_PDF_FORMULA_ID,
    SVG_PNG_FORMULA_ID,
    SVG_PNG_TRANSFORM_ID,
    SVG_XHTML_TRANSFORM_ID,
    TESTED_RESVG_RELEASE,
    WEASY_PROVIDER_ID,
    XHTML_PACKAGE_FORMAT,
    XHTML_PDF_TRANSFORM_ID,
    make_pipeline,
    svg_document,
)

BASE64_TYPE = "{http://www.w3.org/2001/XMLSchema}base64Binary"
XLINK_NS = "http://www.w3.org/1999/xlink"


# ---------------------------------------------------------------------------
# Test-only renderer prerequisites and raster inspection
# ---------------------------------------------------------------------------


def _resvg_executable() -> str:
    candidate = os.environ.get("PYXSD_RESVG_CLI") or shutil.which("resvg")
    if not candidate:
        pytest.fail(
            "resvg 0.51.0 is required for the real SVG PNG proof (set PYXSD_RESVG_CLI or PATH)"
        )
    completed = subprocess.run(
        [candidate, "--version"], capture_output=True, text=True, timeout=15, check=False
    )
    if completed.returncode != 0 or completed.stdout.strip() != TESTED_RESVG_RELEASE:
        pytest.fail(
            f"resvg {TESTED_RESVG_RELEASE} is required at {candidate}; got "
            f"status={completed.returncode} stdout={completed.stdout!r} stderr={completed.stderr!r}"
        )
    return os.path.abspath(candidate)


def _weasyprint_cli() -> str:
    candidate = (
        os.environ.get("PYXSD_WEASYPRINT_CLI")
        or shutil.which("weasyprint")
        or str(Path(sys.executable).with_name("weasyprint"))
    )
    if not Path(candidate).is_file() or not os.access(candidate, os.X_OK):
        pytest.fail("WeasyPrint CLI is required for the real confined PDF proofs")
    assert importlib.util.find_spec("weasyprint") is not None, (
        "WeasyPrint extra is required for the real PDF proofs"
    )
    return os.path.abspath(candidate)


def _tool_dir(tmp_path: Path, name: str, cli: str) -> Path:
    directory = tmp_path / name
    directory.mkdir(parents=True, exist_ok=True)
    link = directory / "weasyprint"
    if not link.exists():
        link.symlink_to(cli)
    if sys.platform == "linux":
        bwrap = shutil.which("bwrap")
        if not bwrap:
            pytest.fail(
                "bubblewrap (bwrap) is required on Linux for confined WeasyPrint CLI renders"
            )
        bwrap_link = directory / "bwrap"
        if not bwrap_link.exists():
            bwrap_link.symlink_to(bwrap)
    elif sys.platform != "darwin":
        pytest.fail(f"no supported renderer confinement on platform {sys.platform!r}")
    return directory


def _force_weasyprint_transport(monkeypatch: pytest.MonkeyPatch, transport: str) -> None:
    if transport == "in-process":
        return
    from pyxsd_catalog.xhtml.adapters import weasyprint as weasy_module

    original = weasy_module.WeasyPrintProvider.supports_transport

    def supports(self, mode, policy=None, context=None):
        if mode != transport:
            return False
        return original(self, mode, policy, context)

    monkeypatch.setattr(weasy_module.WeasyPrintProvider, "supports_transport", supports)


def _deny_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def deny(*args, **kwargs):
        raise AssertionError("offline SVG publication attempted network access")

    monkeypatch.setattr(HttpClientTransport, "fetch", deny)
    monkeypatch.setattr(socket, "getaddrinfo", deny)


# --- decode real PNG pixels (stdlib only) ---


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
    width: int
    height: int
    channels: int
    rows: tuple[bytes, ...]
    chunk_types: tuple[bytes, ...]

    def pixel(self, x: int, y: int) -> tuple[int, ...]:
        assert 0 <= x < self.width and 0 <= y < self.height
        row = self.rows[y]
        offset = x * self.channels
        values = tuple(row[offset : offset + self.channels])
        if self.channels == 3:
            return (*values, 255)
        return values


def decode_png(data: bytes) -> DecodedPng:
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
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
    assert ihdr is not None and pos == len(data)
    width, height, depth, color_type, comp, filt, interlace = ihdr
    assert depth == 8 and color_type in (2, 6) and comp == 0 and filt == 0 and interlace == 0
    channels = 4 if color_type == 6 else 3
    stride = width * channels
    raw = zlib.decompress(b"".join(idat))
    assert len(raw) == height * (stride + 1)
    rows: list[bytes] = []
    previous = bytearray(stride)
    offset = 0
    for _ in range(height):
        kind = raw[offset]
        offset += 1
        line = bytearray(raw[offset : offset + stride])
        offset += stride
        for i in range(stride):
            left = line[i - channels] if i >= channels else 0
            up = previous[i]
            upper_left = previous[i - channels] if i >= channels else 0
            if kind == 1:
                line[i] = (line[i] + left) & 0xFF
            elif kind == 2:
                line[i] = (line[i] + up) & 0xFF
            elif kind == 3:
                line[i] = (line[i] + ((left + up) >> 1)) & 0xFF
            elif kind == 4:
                line[i] = (line[i] + _paeth(left, up, upper_left)) & 0xFF
            else:
                assert kind == 0
        rows.append(bytes(line))
        previous = line
    return DecodedPng(width, height, channels, tuple(rows), tuple(types))


def _binary_bytes(document: PipelineDocument) -> bytes:
    items = document.xdm
    assert len(items) == 1 and items[0].type_name == BASE64_TYPE
    raw = base64.b64decode(items[0].lexical, validate=True)
    assert raw and document.xdm[0].value.to_bytes() == raw
    return raw


# --- rasterize PDF pages ---


@dataclass(frozen=True)
class RasterPage:
    count: int
    width: int
    height: int
    stride: int
    channels: int
    data: bytes

    def pixel(self, x: int, y: int) -> tuple[int, int, int]:
        offset = y * self.stride + x * self.channels
        return tuple(self.data[offset : offset + 3])

    def region_mean(self, x0: int, y0: int, x1: int, y1: int) -> tuple[float, float, float]:
        pixels = [self.pixel(x, y) for y in range(y0, y1) for x in range(x0, x1)]
        count = len(pixels)
        return tuple(sum(channel[i] for channel in pixels) / count for i in range(3))


def _rasterize_first(pdf_bytes: bytes) -> RasterPage:
    assert pdf_bytes.startswith(b"%PDF")
    document = pdfium.PdfDocument(pdf_bytes)
    assert len(document) >= 1
    bitmap = document[0].render(scale=96 / 72, rev_byteorder=True)
    return RasterPage(
        len(document),
        bitmap.width,
        bitmap.height,
        bitmap.stride,
        bitmap.n_channels,
        bytes(bitmap.buffer),
    )


def _assert_rgb(actual: tuple[float, ...], expected: tuple[int, ...], tol: float = 4.0) -> None:
    assert all(abs(a - b) <= tol for a, b in zip(actual, expected, strict=True)), (
        f"expected RGB {expected} within {tol}, got {actual}"
    )


def _assert_drawing_pdf(pdf_bytes: bytes, plate_rgb: tuple[int, int, int]) -> RasterPage:
    reader = PdfReader(io.BytesIO(pdf_bytes))
    assert len(reader.pages) == 1
    box = reader.pages[0].mediabox
    width_pt, height_pt = float(box.width), float(box.height)
    assert width_pt > 0 and height_pt > 0 and abs(width_pt / height_pt - 1.5) < 0.01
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
    assert raster.count == 1 and (raster.width, raster.height) == (120, 80)
    _assert_rgb(raster.region_mean(10, 10, 34, 28), plate_rgb)
    _assert_rgb(raster.region_mean(86, 36, 94, 44), (0, 0, 255))
    _assert_rgb(raster.region_mean(56, 6, 64, 14), (255, 255, 255))
    return raster


# ---------------------------------------------------------------------------
# Real resvg PNG proof
# ---------------------------------------------------------------------------


def test_real_resvg_png_changes_visible_content(catalog, svg_cache, monkeypatch):
    _deny_network(monkeypatch)
    resvg = _resvg_executable()
    registry = ProviderRegistry(catalog=catalog)
    registry.configure(
        "catalog:pyxsd-catalog/provider/resvg@1",
        paths={"resvg-cli": resvg},
        environment={"PATH": os.environ.get("PATH", "")},
    )
    pipeline = make_pipeline(catalog, svg_cache, registry=registry)
    decoded_by_name = {}
    for name, plate in (("shapes.svg", (255, 0, 0, 255)), ("changed.svg", (0, 255, 0, 255))):
        document = svg_document((FIXTURES / name).read_bytes(), name)
        routes = pipeline.routes(
            document, PNG_FORMAT, source=SVG_FORMAT, formula=SVG_PNG_FORMULA_ID
        )
        assert routes.available, [
            item.summary for route in routes.blocked for item in route.remediation
        ]
        (candidate,) = routes.available
        assert candidate.gates == ("svg-valid",)
        assert candidate.step_transports == ("cli",)
        assert not hasattr(candidate, "implementation_id")
        result = pipeline.run_route(candidate, document)
        assert result.validity is Validity.VALID
        png_bytes = _binary_bytes(result.final_document)
        assert result.final_document.format == PNG_FORMAT
        decoded = decode_png(png_bytes)
        assert (decoded.width, decoded.height) == (120, 80)
        assert decoded.pixel(10, 10) == plate
        assert decoded.pixel(90, 40) == (0, 0, 255, 255)
        assert decoded.pixel(60, 10) == (0, 0, 0, 0)
        assert b"pyxsd" not in png_bytes.lower() and b"resvg" not in png_bytes.lower()
        assert not {b"tEXt", b"zTXt", b"iTXt"} & set(decoded.chunk_types)
        provenance = result.provenance
        assert provenance.formula_id == SVG_PNG_FORMULA_ID
        assert provenance.transform_ids == (SVG_PNG_TRANSFORM_ID,)
        assert provenance.step_transports == ("cli",)
        assert provenance.transport == "cli"
        assert provenance.intermediate_formats[1].catalog_id == PNG_FORMAT.catalog_id
        details = result.final_document.provenance.details
        assert details["resvg-version"] == TESTED_RESVG_RELEASE
        assert details["width"] == "120" and details["height"] == "80"
        assert result.final_document.provenance.parents == (document.provenance,)
        decoded_by_name[name] = decoded
    red = decoded_by_name["shapes.svg"].pixel(10, 10)
    green = decoded_by_name["changed.svg"].pixel(10, 10)
    assert red[0] > 240 and red[1] < 20
    assert green[1] > 240 and green[0] < 20
    assert decoded_by_name["shapes.svg"].pixel(90, 40) == decoded_by_name["changed.svg"].pixel(
        90, 40
    )


def test_real_resvg_broken_asset_fails_without_output(catalog, svg_cache, tmp_path, monkeypatch):
    _deny_network(monkeypatch)
    resvg = _resvg_executable()
    registry = ProviderRegistry(catalog=catalog)
    registry.configure(
        "catalog:pyxsd-catalog/provider/resvg@1",
        paths={"resvg-cli": resvg},
        environment={"PATH": os.environ.get("PATH", "")},
    )
    pipeline = make_pipeline(catalog, svg_cache, registry=registry)
    out_path = tmp_path / "broken.png"
    invalid = svg_document(
        f'<svg xmlns="{SVG_NS}" width="120" height="80"><bogusElement/></svg>'.encode(),
        "invalid.svg",
    )
    routes = pipeline.routes(invalid, PNG_FORMAT, source=SVG_FORMAT, formula=SVG_PNG_FORMULA_ID)
    assert routes.available
    result = pipeline.run_route(routes.available[0], invalid)
    assert result.validity is not Validity.VALID
    assert not out_path.exists()

    # A grammar-valid drawing outside the static publication subset fails the
    # composition boundary before any renderer runs and writes no artifact.
    from pyxsd_catalog.svg.adapters import resvg as resvg_module

    calls: list[object] = []
    real_render = resvg_module.render_png
    monkeypatch.setattr(
        resvg_module,
        "render_png",
        lambda **kwargs: (calls.append(kwargs), real_render(**kwargs))[1],
    )
    unsupported = svg_document(
        f'<svg xmlns="{SVG_NS}" xmlns:xlink="{XLINK_NS}" width="120" height="80" '
        'xml:lang="en"><rect width="10" height="10"/></svg>'.encode(),
        "unsupported.svg",
    )
    routes = pipeline.routes(unsupported, PNG_FORMAT, source=SVG_FORMAT, formula=SVG_PNG_FORMULA_ID)
    assert routes.available
    with pytest.raises(PipelineExecutionError):
        pipeline.run_route(routes.available[0], unsupported)
    assert calls == [] and not out_path.exists()


# ---------------------------------------------------------------------------
# Real WeasyPrint PDF proof over the discovered SVG-to-XHTML-to-PDF chain
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("transport", ["in-process", "runner", "cli"])
def test_real_svg_pdf_renders_two_drawings_on_all_modes_without_resvg(
    catalog, svg_cache, tmp_path, monkeypatch, transport
):
    _deny_network(monkeypatch)
    cli = _weasyprint_cli()
    tool_dir = _tool_dir(tmp_path, f"weasy-{transport}", cli)
    path_env = str(tool_dir)
    assert shutil.which("resvg", path=path_env) is None
    monkeypatch.setenv("PATH", path_env)
    monkeypatch.delenv("PYXSD_RESVG_CLI", raising=False)
    monkeypatch.delenv("PYXSD_WEASYPRINT_CLI", raising=False)
    monkeypatch.delenv("PYXSD_RUNNER_PYTHON", raising=False)
    _force_weasyprint_transport(monkeypatch, transport)
    if transport == "in-process":
        registry = ProviderRegistry(catalog=catalog)
    elif transport == "runner":
        registry = ProviderRegistry(
            catalog=catalog,
            paths={WEASY_PROVIDER_ID: {"runner-python": sys.executable}},
            environment={WEASY_PROVIDER_ID: {"PATH": path_env}},
        )
    else:
        registry = ProviderRegistry(
            catalog=catalog,
            paths={WEASY_PROVIDER_ID: {"weasyprint-cli": cli}},
            environment={WEASY_PROVIDER_ID: {"PATH": path_env}},
        )
    pipeline = make_pipeline(catalog, svg_cache, registry=registry)
    rasters = {}
    for name, plate in (("shapes.svg", (255, 0, 0)), ("changed.svg", (0, 255, 0))):
        document = svg_document((FIXTURES / name).read_bytes(), name)
        routes = pipeline.routes(
            document, PDF_FORMAT, source=SVG_FORMAT, formula=SVG_PDF_FORMULA_ID
        )
        assert routes.available, [
            item.summary for route in routes.blocked for item in route.remediation
        ]
        assert routes.blocked == ()
        (candidate,) = routes.available
        assert [step.transform_id.name for step in candidate.steps] == [
            "svg-xhtml-package",
            "xhtml-pdf",
        ]
        assert candidate.gates == ("svg-valid",)
        assert candidate.step_transports == ("in-process", transport)
        assert candidate.steps[1].provider_id == __import__(
            "pyxsd.catalog", fromlist=["CatalogId"]
        ).CatalogId.parse(WEASY_PROVIDER_ID)
        # The resvg provider is not on any probe or plan step of this route.
        probe_ids = {str(probe.provider_id) for probe in candidate.probes}
        assert WEASY_PROVIDER_ID in probe_ids
        assert RESVG_PROVIDER_ID not in probe_ids
        result = pipeline.run_route(candidate, document)
        assert result.validity is Validity.VALID
        pdf_bytes = _binary_bytes(result.final_document)
        rasters[name] = _assert_drawing_pdf(pdf_bytes, plate)
        provenance = result.provenance
        assert provenance.formula_id == SVG_PDF_FORMULA_ID
        assert provenance.transform_ids == (SVG_XHTML_TRANSFORM_ID, XHTML_PDF_TRANSFORM_ID)
        assert provenance.step_transports == ("in-process", transport)
        assert [fmt.catalog_id for fmt in provenance.intermediate_formats] == [
            SVG_FORMAT.catalog_id,
            XHTML_PACKAGE_FORMAT.catalog_id,
            PDF_FORMAT.catalog_id,
        ]
        assert document.provenance in _all_provenance(result.final_document.provenance)
    red = rasters["shapes.svg"].pixel(20, 20)
    green = rasters["changed.svg"].pixel(20, 20)
    assert red != green
    assert red[0] > 240 and red[1] < 20
    assert green[1] > 240 and green[0] < 20
    assert rasters["shapes.svg"].pixel(90, 40)[2] > 240
    assert rasters["changed.svg"].pixel(90, 40)[2] > 240


def test_cli_only_and_runner_only_render_without_in_process_renderer_installed(
    catalog, svg_cache, tmp_path
):
    """Real CLI-only and runner-only renders with in-process WeasyPrint absent.

    A fresh interpreter raises ImportError for every ``weasyprint`` import, so
    the provider reports in-process unavailable and the discovered SVG-to-PDF
    route selects the CLI or prepared-runner transport without monkeypatching
    ``supports_transport``. Both drawings render visibly distinct plates with
    no library markers and no blank success.
    """
    weasy_dir = _tool_dir(tmp_path, "subprocess-weasy-bin", _weasyprint_cli())
    empty_dir = tmp_path / "empty-bin"
    empty_dir.mkdir()
    home = tmp_path / "home"
    home.mkdir()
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
from pyxsd.catalog import (
    Catalog, CatalogResourcePolicy, FetchMode, ResourceCache, ResourceLimits,
    VerifiedResourceStore,
)
from pyxsd.pipeline import (
    DocumentProvenance, FormatRef, Pipeline, PipelineDocument, SourceRef, Validity,
)
from pyxsd.providers import ProviderRegistry
from pyxsd.remote import RemoteResourcePolicy
from pyxsd.xdm import XdmDocument
from pyxsd_catalog.xhtml.adapters import weasyprint as weasy_module

mode, weasy_dir, empty_dir, cache_root, encoded_fixtures, prepared_python = sys.argv[1:7]
assert "weasyprint" not in sys.modules
provider = weasy_module.WeasyPrintProvider()
assert provider.supports_transport("in-process") is False

ns = "catalog:pyxsd-catalog"
WEASY_ID = f"{ns}/provider/weasyprint@1"
SVG_FORMAT = FormatRef(
    "image/svg+xml", catalog_id=f"{ns}/format/svg@1", representation="xdm-document"
)
PDF_FORMAT = FormatRef(
    "application/pdf", catalog_id=f"{ns}/format/pdf@1", representation="binary"
)
catalog = Catalog.discover()
store = VerifiedResourceStore(
    ResourceCache(Path(cache_root)), ResourceLimits(source_bytes=80 * 1024 * 1024)
)
policy = CatalogResourcePolicy(
    catalog,
    RemoteResourcePolicy(allowed_origins=("https://www.w3.org",)),
    store=store,
    fetch_mode=FetchMode.OFFLINE,
)

if mode == "cli":
    paths = {
        WEASY_ID: {
            "weasyprint-cli": os.path.join(weasy_dir, "weasyprint"),
            "runner-python": os.path.join(empty_dir, "missing-python"),
        }
    }
    env = {WEASY_ID: {"PATH": weasy_dir}}
    os.environ["PATH"] = weasy_dir
else:
    paths = {WEASY_ID: {"runner-python": prepared_python}}
    env = {WEASY_ID: {"PATH": empty_dir}}
    os.environ["PATH"] = empty_dir

registry = ProviderRegistry(catalog=catalog, paths=paths, environment=env)
pipeline = Pipeline(catalog=catalog, providers=registry, resource_policy=policy)
out = {}
for label, encoded in json.loads(encoded_fixtures).items():
    document = PipelineDocument(
        (XdmDocument.parse(base64.b64decode(encoded)),),
        SVG_FORMAT,
        provenance=DocumentProvenance(SourceRef(label)),
    )
    listed = pipeline.routes(
        document, PDF_FORMAT, source=SVG_FORMAT, formula=f"{ns}/formula/svg-pdf@1"
    )
    if not listed.available:
        raise SystemExit(
            f"route blocked in {mode}: {[r.summary for route in listed.blocked for r in route.remediation]}"
        )
    (candidate,) = listed.available
    if candidate.step_transports != ("in-process", mode):
        raise SystemExit(f"unexpected transports in {mode}: {candidate.step_transports}")
    result = pipeline.run_route(candidate, document)
    if result.validity is not Validity.VALID:
        raise SystemExit(f"route invalid in {mode}: {result.validity}")
    final = result.final_document
    pdf = base64.b64decode(final.xdm[0].lexical)
    reader = PdfReader(io.BytesIO(pdf))
    pdoc = pdfium.PdfDocument(pdf)
    bmp = pdoc[0].render(scale=96 / 72, rev_byteorder=True)
    raw = bytes(bmp.buffer)
    stride, channels = bmp.stride, bmp.n_channels

    def px(x, y):
        offset = y * stride + x * channels
        return list(raw[offset : offset + 3])

    out[label] = {
        "step_transports": list(result.provenance.step_transports),
        "transform_ids": [str(t) for t in result.provenance.transform_ids],
        "formula_id": str(result.provenance.formula_id),
        "in_process_available": provider.supports_transport("in-process"),
        "loaded_weasyprint": "weasyprint" in sys.modules,
        "pages": len(reader.pages),
        "size": [bmp.width, bmp.height],
        "plate": px(20, 20),
        "blue": px(90, 40),
        "white": px(60, 10),
        "producer": "/Producer" in (reader.metadata or {}),
        "marker_bytes": b"weasyprint" in pdf.lower() or b"pyxsd" in pdf.lower(),
    }
print(json.dumps(out))
"""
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
                str(svg_cache),
                json.dumps(fixtures_b64),
                sys.executable,
            ],
            capture_output=True,
            text=True,
            timeout=240,
            check=False,
            env={
                "PATH": str(empty_dir),
                "DYLD_FALLBACK_LIBRARY_PATH": os.environ.get(
                    "DYLD_FALLBACK_LIBRARY_PATH", "/opt/homebrew/lib:/usr/local/lib"
                ),
                "HOME": str(home),
            },
        )
        assert completed.returncode == 0, completed.stdout + completed.stderr
        outputs[mode] = json.loads(completed.stdout.strip().splitlines()[-1])

    for mode, transport in (("cli", "cli"), ("runner", "runner")):
        red = outputs[mode]["shapes.svg"]
        green = outputs[mode]["changed.svg"]
        for entry, label in ((red, "shapes.svg"), (green, "changed.svg")):
            assert entry["step_transports"] == ["in-process", transport], label
            assert entry["transform_ids"] == [
                SVG_XHTML_TRANSFORM_ID,
                XHTML_PDF_TRANSFORM_ID,
            ]
            assert entry["formula_id"] == SVG_PDF_FORMULA_ID
            assert entry["in_process_available"] is False
            assert entry["loaded_weasyprint"] is False
            assert entry["pages"] == 1 and entry["size"] == [120, 80]
            assert entry["blue"][2] > 240
            assert entry["white"] == [255, 255, 255]
            assert entry["producer"] is False and entry["marker_bytes"] is False
        assert red["plate"][0] > 240 and red["plate"][1] < 20
        assert green["plate"][1] > 240 and green["plate"][0] < 20


def _all_provenance(provenance):
    found = []
    stack = [provenance]
    while stack:
        item = stack.pop()
        found.append(item)
        stack.extend(item.parents)
    return found


def _renderer_context(transport: str, tmp_path: Path, cli: str) -> ProviderExecutionContext:
    if transport == "in-process":
        return ProviderExecutionContext(resource_policy=None)
    if transport == "runner":
        return ProviderExecutionContext(transport="runner", paths={"runner-python": sys.executable})
    tool_dir = _tool_dir(tmp_path, f"broken-weasy-{transport}", cli)
    return ProviderExecutionContext(
        transport="cli",
        paths={"weasyprint-cli": cli},
        environment={"PATH": str(tool_dir)},
    )


@pytest.mark.parametrize("transport", ["in-process", "runner", "cli"])
def test_broken_svg_asset_fails_on_every_transport_without_output(
    catalog, svg_cache, tmp_path, monkeypatch, transport
):
    _deny_network(monkeypatch)
    cli = _weasyprint_cli()
    if transport != "in-process":
        _force_weasyprint_transport(monkeypatch, transport)
    pipeline = make_pipeline(catalog, svg_cache)
    document = svg_document((FIXTURES / "shapes.svg").read_bytes())
    from pyxsd.catalog import CatalogId

    compose = pipeline.routes(
        document, XHTML_PACKAGE_FORMAT, source=SVG_FORMAT, profile=CatalogId.parse(PROFILE_ID)
    )
    package_candidate = next(
        route
        for route in compose.available
        if [s.transform_id.name for s in route.steps] == ["svg-xhtml-package"]
    )
    package = pipeline.run_route(package_candidate, document).final_document
    broken_member = PipelineResource.from_bytes(
        "drawing.svg",
        b"<svg><broken",
        media_type="image/svg+xml",
        origin=package.provenance.source,
    )
    broken = PipelineDocument(
        package.xdm,
        package.format,
        provenance=package.provenance,
        resources=package.resources.replace(broken_member),
    )
    from pyxsd_catalog.xhtml.adapters import weasyprint as weasy_module

    record = SimpleNamespace(provider=CatalogId.parse(WEASY_PROVIDER_ID))
    transform = weasy_module.WeasyPrintProvider().transform(
        record, resources={}, context=_renderer_context(transport, tmp_path, cli)
    )
    out_path = tmp_path / f"broken-{transport}.pdf"
    with pytest.raises(AdapterExecutionError) as caught:
        rendered = transform.transform(TransformInput(broken, {}, {}), AdapterContext("broken"))
        out_path.write_bytes(_binary_bytes(rendered))
    assert caught.value.reason == "conversion"
    assert not out_path.exists()
    assert not out_path.exists() and not list(tmp_path.glob(f"broken-{transport}.pdf"))
