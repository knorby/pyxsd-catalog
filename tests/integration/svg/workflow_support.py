"""Shared constants and output assertions for the split SVG installed workflows.

The four workflow modules exercise the installed catalog through its public
surfaces: Python, CLI, MCP, and the candidate-wheel installation. They share
only the canonical record IDs, the shape-study drawing, and the visible output
checks; each module owns its own fixtures and transport setup.
"""

from __future__ import annotations

import base64
import hashlib
import io
import tempfile
from pathlib import Path

import pypdf.filters  # noqa: F401 - bind pypdf filters before PATH narrowing

from pyxsd.pipeline import FormatRef

NAMESPACE = "pyxsd-catalog"
NS = f"catalog:{NAMESPACE}"

SCHEMA_ID = f"{NS}/schema/svg-tiny-1.2@1"
RESOURCE_ID = f"{NS}/resource/svg-tiny-1.2@2008-12-22"
PROFILE_ID = f"{NS}/profile/svg-tiny-1.2@1"
DATA_REQUIREMENT_ID = f"{NS}/requirement/svg-tiny-1.2@1"
CLI_REQUIREMENT_ID = f"{NS}/requirement/resvg-cli@1"
RESVG_PROVIDER_ID = f"{NS}/provider/resvg@1"
SVG_XHTML_PROVIDER_ID = f"{NS}/provider/svg-xhtml@1"
WEASY_PROVIDER_ID = f"{NS}/provider/weasyprint@1"
SVG_PNG_TRANSFORM_ID = f"{NS}/transform/svg-png-resvg@1"
SVG_XHTML_TRANSFORM_ID = f"{NS}/transform/svg-xhtml-package@1"
XHTML_PDF_TRANSFORM_ID = f"{NS}/transform/xhtml-pdf@1"
SVG_PNG_FORMULA_ID = f"{NS}/formula/svg-png@1"
SVG_PDF_FORMULA_ID = f"{NS}/formula/svg-pdf@1"
SVG_FORMAT_ID = f"{NS}/format/svg@1"
PNG_FORMAT_ID = f"{NS}/format/png@1"
PDF_FORMAT_ID = f"{NS}/format/pdf@1"
XHTML_PACKAGE_FORMAT_ID = f"{NS}/format/xhtml-package@1"

COLLECTION_KEY = f"{NAMESPACE}:svg@1"
ENTRY_VALUE = "pyxsd_catalog.svg.extensions:svg_extensions"
TRUST_VALUE = f"{COLLECTION_KEY}={ENTRY_VALUE}"

ARCHIVE_SHA256 = "658fc2ba70f56bc342276f229473944f2b0780e8cf0af41564b685261c22ae52"
ENTRY_SHA256 = "e9048dbaa193573d3244a3c652a9a13c2be551990577d28c08d53448115d10e7"
ARCHIVE_URL = "https://www.w3.org/TR/2008/REC-SVGTiny12-20081222/REC-SVGTiny12-20081222.zip"

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_HREF = "{http://www.w3.org/1999/xlink}href"
PLATE_PATH = f"/{{{SVG_NS}}}svg[1]/{{{SVG_NS}}}g[1]/{{{SVG_NS}}}rect[1]"
INNER_RECTS_SELECT = f"/{{{SVG_NS}}}svg/{{{SVG_NS}}}g/{{{SVG_NS}}}g/{{{SVG_NS}}}rect"
POINT_OP = f"{COLLECTION_KEY}#operation:direct:contains_point"
BOUNDS_OP = f"{COLLECTION_KEY}#operation:direct:local_bounds"
AREA_OP = f"{COLLECTION_KEY}#operation:direct:area"

SVG_FORMAT = FormatRef("image/svg+xml", catalog_id=SVG_FORMAT_ID, representation="xdm-document")
PNG_FORMAT = FormatRef("image/png", catalog_id=PNG_FORMAT_ID, representation="binary")
PDF_FORMAT = FormatRef("application/pdf", catalog_id=PDF_FORMAT_ID, representation="binary")
XHTML_PACKAGE_FORMAT = FormatRef(
    "application/vnd.pyxsd.xhtml-package",
    catalog_id=XHTML_PACKAGE_FORMAT_ID,
    representation="resource-package",
)

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "tests" / "fixtures" / "svg"

DRAWING = b"""<svg xmlns="http://www.w3.org/2000/svg" width="120" height="80" viewBox="0 0 120 80" preserveAspectRatio="xMidYMid meet">
  <title>Shape study</title>
  <g id="outer">
    <rect id="plate" x="4" y="4" width="40" height="32" fill="#ff0000"/>
    <g id="inner">
      <rect id="tile-one" x="6" y="44" width="14" height="14" fill="#cc6600"/>
      <rect id="tile-two" x="24" y="44" width="20" height="14" rx="3" fill="#cc6600"/>
    </g>
  </g>
  <circle id="dot" cx="90" cy="40" r="12" fill="#0000ff"/>
  <ellipse id="oval" cx="88" cy="66" rx="14" ry="7" fill="#008800"/>
</svg>
"""
CHANGED_DRAWING = DRAWING.replace(b'fill="#ff0000"', b'fill="#00ff00"', 1)
CYCLE_DRAWING = (FIXTURES / "cycle.svg").read_bytes()
INVALID_DRAWING = f'<svg xmlns="{SVG_NS}" width="120" height="80"><bogus/></svg>'.encode("ascii")


def shared_svg_cache() -> Path:
    """Fetch the pinned W3C archive explicitly into the shared verified cache."""
    from pyxsd.catalog import Catalog

    cache = Path(tempfile.gettempdir()) / "pyxsd-catalog-svg-test-cache"
    Catalog.discover().schema_source(SCHEMA_ID, cache_root=cache).fetch()
    return cache


def binary_payload(document) -> bytes:
    items = document.xdm
    assert len(items) == 1
    raw = base64.b64decode(items[0].lexical, validate=True)
    assert raw and items[0].value.to_bytes() == raw
    return raw


def assert_drawing_png(data: bytes, plate: tuple[int, int, int, int]) -> None:
    from svg.test_real_renderers import decode_png

    decoded = decode_png(data)
    assert (decoded.width, decoded.height) == (120, 80)
    assert decoded.pixel(20, 20) == plate
    assert decoded.pixel(90, 40) == (0, 0, 255, 255)
    assert decoded.pixel(88, 66) == (0, 136, 0, 255)
    assert decoded.pixel(60, 10) == (0, 0, 0, 0)
    assert b"pyxsd" not in data.lower() and b"resvg" not in data.lower()
    assert not {b"tEXt", b"zTXt", b"iTXt"} & set(decoded.chunk_types)


def assert_drawing_pdf(data: bytes, plate: tuple[int, int, int]) -> None:
    import pypdfium2 as pdfium
    from pypdf import PdfReader

    lowered = data.lower()
    assert data.startswith(b"%PDF")
    assert b"weasyprint" not in lowered and b"pyxsd" not in lowered
    assert b"producer" not in lowered
    reader = PdfReader(io.BytesIO(data))
    assert len(reader.pages) == 1
    assert "/Producer" not in (reader.metadata or {})
    document = pdfium.PdfDocument(data)
    bitmap = document[0].render(scale=96 / 72, rev_byteorder=True)
    raw = bytes(bitmap.buffer)
    stride, channels = bitmap.stride, bitmap.n_channels

    def pixel(x: int, y: int) -> tuple[int, int, int]:
        offset = y * stride + x * channels
        return (raw[offset], raw[offset + 1], raw[offset + 2])

    def region_mean(x0: int, y0: int, x1: int, y1: int) -> tuple[float, float, float]:
        samples = [pixel(x, y) for y in range(y0, y1) for x in range(x0, x1)]
        return tuple(sum(sample[index] for sample in samples) / len(samples) for index in range(3))

    assert (bitmap.width, bitmap.height) == (120, 80)

    def close(actual: tuple[float, ...], expected: tuple[int, int, int]) -> None:
        assert all(abs(a - b) <= 5.0 for a, b in zip(actual, expected, strict=True)), (
            actual,
            expected,
        )

    close(region_mean(10, 10, 34, 28), plate)
    close(region_mean(86, 36, 94, 44), (0, 0, 255))
    close(region_mean(84, 64, 92, 68), (0, 136, 0))
    assert pixel(60, 10) == (255, 255, 255)


def cycle_issue_from_dto(dto: dict) -> dict:
    """Return the circular-use finding from a presented pipeline result."""
    actions = {action["node_id"]: action for action in dto["actions"]}
    assert actions["route.transform.0"]["status"] != "executed", actions["route.transform.0"][
        "status"
    ]
    assert not actions["route.transform.0"]["attempts"]
    issues = [
        issue
        for issue in (actions["svg-rng"].get("report") or {}).get("issues", [])
        if issue["code"] == "circular-use"
    ]
    (issue,) = issues
    return issue


def rule_annotations(validation) -> list[dict]:
    found = []
    for issue in validation.report:
        if (
            issue.phase == "extension"
            and issue.details
            and issue.details.get("status") == "finding"
        ):
            location = issue.location
            found.append(
                {
                    "code": issue.code,
                    "details": dict(issue.details),
                    "location": {
                        "path": [
                            {"name": step.name, "index": step.index}
                            for step in (location.path or ())
                        ]
                        if location is not None
                        else [],
                        "attribute": location.attribute if location is not None else None,
                    }
                    if location is not None
                    else None,
                    "location_precision": issue.location_precision,
                }
            )
    return found


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
