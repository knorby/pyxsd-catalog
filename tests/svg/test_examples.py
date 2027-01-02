"""Execute the SVG example family's documented commands and offline contracts.

Every ``sh`` and ``python`` block in ``examples/svg/README.md`` runs as written
against the installed candidate wheels (the interpreter's site-packages, never
the checkout ``src/`` tree), in document order, from a scratch copy of the
example. Only the explicit download command and the MCP fetch call may use the
network; every other non-renderer block runs under outer OS network denial and
renderer blocks rely on their provider's network-denying confinement profile,
all from the verified cache. The failure, cache-reuse, and portability
contracts are pinned separately.
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import math
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tomllib
import zipfile
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import pypdf.filters  # noqa: F401 - bind pypdf filters before PATH narrowing
import pytest
from pypdf import PdfReader

import pyxsd_catalog
from pyxsd import HttpClientTransport
from pyxsd.catalog import Catalog, SchemaSource

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE_DIR = ROOT / "examples" / "svg"
README_PATH = EXAMPLE_DIR / "README.md"
EXPECTED_FILES = {
    "README.md",
    "SOURCES.md",
    "sources.toml",
    "download_sources.py",
    "inspect_shapes.py",
    "render.py",
    "drawing.svg",
}

NS = "catalog:pyxsd-catalog"
SCHEMA_ID = f"{NS}/schema/svg-tiny-1.2@1"
RESOURCE_ID = f"{NS}/resource/svg-tiny-1.2@2008-12-22"
ARCHIVE_SHA256 = "658fc2ba70f56bc342276f229473944f2b0780e8cf0af41564b685261c22ae52"
ENTRY_SHA256 = "e9048dbaa193573d3244a3c652a9a13c2be551990577d28c08d53448115d10e7"
SVG_NS = "http://www.w3.org/2000/svg"
XLINK_HREF = "{http://www.w3.org/1999/xlink}href"
COLLECTION_KEY = "pyxsd-catalog:svg@1"
TRUST_VALUE = f"{COLLECTION_KEY}=pyxsd_catalog.svg.extensions:svg_extensions"

FULL_IDS = (
    f"{NS}/schema/svg-tiny-1.2@1",
    f"{NS}/resource/svg-tiny-1.2@2008-12-22",
    f"{NS}/format/svg@1",
    f"{NS}/format/png@1",
    f"{NS}/format/pdf@1",
    f"{NS}/format/xhtml-package@1",
    f"{NS}/profile/svg-tiny-1.2@1",
    f"{NS}/requirement/resvg-cli@1",
    f"{NS}/provider/resvg@1",
    f"{NS}/formula/svg-png@1",
    f"{NS}/formula/svg-pdf@1",
    f"{NS}/transform/svg-png-resvg@1",
    f"{NS}/transform/svg-xhtml-package@1",
    f"{NS}/transform/xhtml-pdf@1",
)

RETIRED = (
    "pyxsd.official",
    "implementation",
    "compile_schema",
    "fetch_schema",
    "pyxsd_catalog.adapters",
    "pyxsd_catalog._schemas",
    "lock_version",
)


def _assert_installed_catalog() -> None:
    package = Path(pyxsd_catalog.__file__).resolve()
    assert package.is_relative_to(Path(sys.prefix).resolve())
    assert not package.is_relative_to(ROOT / "src")


def _load_module(name: str, path: Path, monkeypatch: pytest.MonkeyPatch):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    return module


def _deny_network(*args, **kwargs):
    raise AssertionError("offline SVG example attempted network access")


def _resvg_binary() -> str:
    candidate = os.environ.get("PYXSD_RESVG_CLI") or shutil.which("resvg")
    assert candidate, "resvg 0.51.0 is required via PYXSD_RESVG_CLI or PATH"
    resolved = os.path.abspath(candidate)
    completed = subprocess.run(
        [resolved, "--version"], capture_output=True, text=True, timeout=15, check=False
    )
    assert completed.returncode == 0 and completed.stdout.strip() == "0.51.0", completed
    return resolved


def _weasyprint_cli() -> str:
    candidate = (
        os.environ.get("PYXSD_WEASYPRINT_CLI")
        or shutil.which("weasyprint")
        or str(Path(sys.executable).with_name("weasyprint"))
    )
    assert Path(candidate).is_file(), f"WeasyPrint CLI is required at {candidate}"
    return os.path.abspath(candidate)


def _command_env(work: Path) -> dict[str, str]:
    resvg = _resvg_binary()
    weasy = _weasyprint_cli()
    entries = [
        str(Path(sys.executable).parent),
        str(Path(resvg).parent),
        str(Path(weasy).parent),
        *os.environ.get("PATH", "").split(os.pathsep),
        "/opt/homebrew/bin",
        "/usr/local/bin",
        "/usr/bin",
        "/bin",
    ]
    path = os.pathsep.join(dict.fromkeys(e for e in entries if e))
    env = {
        key: os.environ[key]
        for key in ("DYLD_FALLBACK_LIBRARY_PATH", "LANG", "LC_ALL")
        if key in os.environ
    }
    if sys.platform == "darwin":
        env.setdefault("DYLD_FALLBACK_LIBRARY_PATH", "/opt/homebrew/lib:/usr/local/lib")
    env["PATH"] = path
    env["PYXSD_RESVG_CLI"] = resvg
    env["PYXSD_WEASYPRINT_CLI"] = weasy
    env["HOME"] = str(work / "home")
    env["TMPDIR"] = str(work / "tmp")
    for folder in ("home", "tmp"):
        (work / folder).mkdir(parents=True, exist_ok=True)
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    return env


def _fenced_blocks() -> list[tuple[str, str]]:
    text = README_PATH.read_text(encoding="utf-8")
    return [
        (m.group(1), m.group(2))
        for m in re.finditer(r"```(sh|python|toml|xml)\n(.*?)```", text, re.DOTALL)
    ]


def _requires_network(body: str) -> bool:
    """Return whether a documented block is an explicit acquisition step."""
    return "download_sources.py" in body or "allow_network" in body


def _uses_confined_renderer(body: str) -> bool:
    """Return whether a block invokes a renderer that confines itself.

    These renderer providers already run their child process under a
    network-denying confinement profile (macOS ``sandbox-exec``, which refuses
    nested profile application, or Linux ``bwrap``); the structural assertions
    still require the offline flags and cache root on the documented command.
    """
    return "render.py" in body or "pyxsd pipeline run" in body or "pyxsd_pipeline_run" in body


def _network_denied_prefix(work: Path) -> tuple[str, ...]:
    """Return a host-confinement argv prefix that denies network access."""
    if sys.platform == "darwin":
        return (
            "/usr/bin/sandbox-exec",
            "-p",
            "(version 1)(allow default)(deny network*)",
        )
    if sys.platform == "linux":
        bwrap = shutil.which("bwrap")
        assert bwrap, "bubblewrap (bwrap) is required on Linux to deny block networking"
        return (
            bwrap,
            "--unshare-all",
            "--die-with-parent",
            "--ro-bind",
            "/",
            "/",
            "--bind",
            str(work),
            str(work),
            "--proc",
            "/proc",
            "--dev",
            "/dev",
            "--chdir",
            str(work),
        )
    pytest.fail(f"no network-denial confinement is supported on {sys.platform}")


def _run_block(kind: str, body: str, work: Path, env: dict[str, str], index: int):
    if kind == "sh":
        script = body
        if sys.platform == "darwin":
            # dyld drops DYLD_* variables when it launches the restricted
            # /bin/sh, so the shell restores the library path for the commands
            # it launches.
            library_path = shlex.quote(env["DYLD_FALLBACK_LIBRARY_PATH"])
            script = f"export DYLD_FALLBACK_LIBRARY_PATH={library_path}\n{body}"
        argv = ["/bin/sh", "-e", "-c", script]
    else:
        script = work / f"readme_block_{index}.py"
        script.write_text(body, encoding="utf-8")
        argv = [sys.executable, "-I", str(script)]
    if not _requires_network(body) and not _uses_confined_renderer(body):
        argv = [*_network_denied_prefix(work), *argv]
    return subprocess.run(
        argv,
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )


def _assert_drawing_png(data: bytes, plate_rgba: tuple[int, int, int, int]) -> None:
    from svg.test_real_renderers import decode_png

    decoded = decode_png(data)
    assert (decoded.width, decoded.height) == (120, 80)
    assert decoded.pixel(20, 20) == plate_rgba
    assert decoded.pixel(90, 40) == (0, 0, 255, 255)
    assert decoded.pixel(88, 66) == (0, 136, 0, 255)
    assert decoded.pixel(60, 10) == (0, 0, 0, 0)
    assert b"pyxsd" not in data.lower() and b"resvg" not in data.lower()
    assert not {b"tEXt", b"zTXt", b"iTXt"} & set(decoded.chunk_types)


def _pdf_raster(data: bytes):
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(data)
    bitmap = doc[0].render(scale=96 / 72, rev_byteorder=True)
    raw = bytes(bitmap.buffer)
    stride, channels = bitmap.stride, bitmap.n_channels

    def pixel(x: int, y: int) -> tuple[int, int, int]:
        offset = y * stride + x * channels
        return (raw[offset], raw[offset + 1], raw[offset + 2])

    return (bitmap.width, bitmap.height), pixel


def _region_mean(pixel, x0: int, y0: int, x1: int, y1: int) -> tuple[float, float, float]:
    samples = [pixel(x, y) for y in range(y0, y1) for x in range(x0, x1)]
    return tuple(sum(p[i] for p in samples) / len(samples) for i in range(3))


def _assert_drawing_pdf(data: bytes, plate_rgb: tuple[int, int, int]) -> None:
    lowered = data.lower()
    assert data.startswith(b"%PDF")
    assert b"pyxsd" not in lowered and b"weasyprint" not in lowered
    assert b"producer" not in lowered
    reader = PdfReader(io.BytesIO(data))
    assert len(reader.pages) == 1
    assert "/Producer" not in (reader.metadata or {})
    size, pixel = _pdf_raster(data)
    assert size == (120, 80), size
    for actual, expected in (
        (_region_mean(pixel, 10, 10, 34, 28), plate_rgb),
        (_region_mean(pixel, 86, 36, 94, 44), (0, 0, 255)),
        (_region_mean(pixel, 84, 64, 92, 68), (0, 136, 0)),
    ):
        assert all(abs(a - b) <= 5.0 for a, b in zip(actual, expected, strict=True)), (
            actual,
            expected,
        )
    assert pixel(60, 10) == (255, 255, 255)


@pytest.fixture(scope="module")
def readme_run(tmp_path_factory: pytest.TempPathFactory) -> SimpleNamespace:
    _assert_installed_catalog()
    assert EXAMPLE_DIR.is_dir(), "missing examples/svg example directory"
    for name in sorted(EXPECTED_FILES):
        path = EXAMPLE_DIR / name
        assert path.is_file() and path.stat().st_size > 0, f"missing example file {path}"
        path.read_bytes().decode("ascii")

    work = tmp_path_factory.mktemp("svg-example-readme-work")
    (work / "examples").mkdir()
    shutil.copytree(
        EXAMPLE_DIR, work / "examples/svg", ignore=shutil.ignore_patterns("__pycache__")
    )
    env = _command_env(work)
    results: list[SimpleNamespace] = []
    blocks = [block for block in _fenced_blocks() if block[0] in {"sh", "python"}]
    assert blocks, "README must carry runnable sh and python blocks"
    acquisition = [body for _, body in blocks if _requires_network(body)]
    assert len(acquisition) == 2, "only the two explicit acquisition blocks may use the network"
    assert any("download_sources.py" in body for body in acquisition)
    assert any("pyxsd_catalog_fetch" in body and "allow_network" in body for body in acquisition)
    for kind, body in blocks:
        if _requires_network(body):
            continue
        assert "allow_network" not in body and "HttpClientTransport" not in body, body
        if kind == "sh":
            for command in (
                "pyxsd pipeline",
                "pyxsd validate",
                "pyxsd catalog lock",
                "pyxsd operations call",
            ):
                if command in body:
                    assert "--offline" in body and "--cache-root" in body, body
            if any(script in body for script in ("render.py", "inspect_shapes.py")):
                assert "--cache-root" in body, body
        elif "FetchMode" in body:
            assert "FetchMode.OFFLINE" in body, body
    for index, (kind, body) in enumerate(blocks):
        completed = _run_block(kind, body, work, env, index)
        assert completed.returncode == 0, (
            f"README block {index} ({kind}) failed with {completed.returncode}:\n"
            f"{body}\nSTDOUT:\n{completed.stdout[-3000:]}\nSTDERR:\n{completed.stderr[-3000:]}"
        )
        results.append(
            SimpleNamespace(
                index=index, kind=kind, body=body, proc=completed, stdout=completed.stdout
            )
        )
    return SimpleNamespace(work=work, env=env, results=results, blocks=blocks)


def _inspect_json(run: SimpleNamespace, flag: str) -> dict:
    matches = [
        r
        for r in run.results
        if r.kind == "sh"
        and r.body.strip().startswith("python -I examples/svg/inspect_shapes.py")
        and flag in r.body
    ]
    assert len(matches) == 1, f"expected one inspect_shapes README block for {flag}"
    return json.loads(matches[0].stdout)


def test_example_files_sources_and_rights_pins() -> None:
    _assert_installed_catalog()
    for name in EXPECTED_FILES:
        (EXAMPLE_DIR / name).read_bytes().decode("ascii")

    root = ET.fromstring((EXAMPLE_DIR / "drawing.svg").read_bytes())
    assert root.tag == f"{{{SVG_NS}}}svg"
    assert root.attrib["width"] == "120" and root.attrib["height"] == "80"
    assert root.findall(f".//{{{SVG_NS}}}g/{{{SVG_NS}}}g")
    assert len(root.findall(f".//{{{SVG_NS}}}rect")) >= 3
    assert len(root.findall(f".//{{{SVG_NS}}}circle")) >= 1
    assert len(root.findall(f".//{{{SVG_NS}}}ellipse")) >= 1
    assert not root.findall(f".//{{{SVG_NS}}}script")
    assert (EXAMPLE_DIR / "drawing.svg").read_bytes().count(b'fill="#ff0000"') == 1

    sources = tomllib.loads((EXAMPLE_DIR / "sources.toml").read_text(encoding="utf-8"))
    schema_section = sources["svg-schema"]
    record = Catalog.discover().get(RESOURCE_ID)
    assert schema_section["resource"] == RESOURCE_ID
    assert schema_section["schema"] == SCHEMA_ID
    assert schema_section["origin"] == record.url
    assert schema_section["sha256"] == record.sha256 == ARCHIVE_SHA256
    assert schema_section["byte_size"] == record.byte_size == 6_331_910
    assert schema_section["entry_sha256"] == record.entry_sha256 == ENTRY_SHA256
    assert schema_section["entry"] == record.archive_entry

    sources_md = (
        (EXAMPLE_DIR / "../../src/pyxsd_catalog/svg/SOURCES.md").read_text(encoding="utf-8").lower()
    )
    for token in (
        "658fc2ba",
        "e9048db",
        "w3c",
        "cc by-sa 3.0",
        "copyright-software",
        "not bundled",
    ):
        assert token in sources_md, token

    readme = README_PATH.read_text(encoding="utf-8")
    # Every record is named by its full canonical ID or by its namespace-relative form.
    for identifier in FULL_IDS:
        assert identifier in readme or identifier.removeprefix(f"{NS}/") in readme, identifier
    for token in (
        COLLECTION_KEY,
        "--trust-extension",
        "--offline",
        "--route",
        "--output",
        "--many",
        "--provider-env",
        "pyxsd_pipeline_routes",
        "pyxsd_pipeline_run",
        "pyxsd_read_artifact",
        "pyxsd_catalog_fetch",
        "0.51.0",
        "geometry-only",
        "schema_source",
        'extensions="declared"',
        "SOURCES.md",
    ):
        assert token in readme, token
    for retired in RETIRED:
        assert retired not in readme.lower(), retired
    for name in ("download_sources.py", "inspect_shapes.py", "render.py", "sources.toml"):
        text = (EXAMPLE_DIR / name).read_text(encoding="utf-8").lower()
        for retired in RETIRED:
            assert retired not in text, (name, retired)
        assert not re.search(r"\._name_\b|_attribs_", text), name

    blocks = [block for block in _fenced_blocks() if block[0] in {"sh", "python"}]
    describe_idx = next(i for i, (_, b) in enumerate(blocks) if "pyxsd operations describe" in b)
    fetch_idx = next(i for i, (_, b) in enumerate(blocks) if "download_sources.py" in b)
    schema_idx = next(i for i, (_, b) in enumerate(blocks) if "schema_source" in b)
    offline_idx = next(i for i, (_, b) in enumerate(blocks) if "inspect_shapes.py" in b)
    assert describe_idx < fetch_idx < schema_idx < offline_idx
    acquisition_blocks = [b for _, b in blocks if _requires_network(b)]
    assert len(acquisition_blocks) == 2, acquisition_blocks
    assert any("download_sources.py" in body for body in acquisition_blocks)
    assert any("pyxsd_catalog_fetch" in body for body in acquisition_blocks)
    assert not any("--allow-network" in body for body in acquisition_blocks)


def test_documented_geometry_blocks_match_models_and_cycle_annotations(readme_run) -> None:
    off = _inspect_json(readme_run, "--extension-validation off")
    assert off["methods_bound"] is False and off["status"] == "disabled"
    assert off["base_valid"] is True and off["rules_valid"] is None
    assert off["effective_valid"] is True
    assert off["policy"] == {"operations": "off", "extension_validation": "off"}
    assert off["private_override"] == {
        "default_area": None,
        "private_area": None,
        "default_after_private_area": None,
    }

    report = _inspect_json(readme_run, "--extension-validation report")
    assert report["schema_id"] == SCHEMA_ID and report["resource_id"] == RESOURCE_ID
    assert report["methods_bound"] is True
    assert (report["base_valid"], report["rules_valid"], report["effective_valid"]) == (
        True,
        True,
        True,
    )
    shapes = {item["id"]: item for item in report["shapes"]}
    assert {"plate", "tile-one", "tile-two", "dot", "oval"} <= set(shapes)
    assert shapes["plate"]["bounds"] == [4.0, 4.0, 40.0, 32.0]
    assert shapes["plate"]["area"] == pytest.approx(1280.0)
    assert shapes["tile-two"]["area"] == pytest.approx(280.0 - (4.0 - math.pi) * 9.0)
    assert shapes["dot"]["bounds"] == [78.0, 28.0, 24.0, 24.0]
    assert shapes["dot"]["area"] == pytest.approx(math.pi * 144.0)
    assert shapes["oval"]["area"] == pytest.approx(math.pi * 98.0)
    assert all(item["contains_point"] and not item["contains_outside"] for item in shapes.values())

    batch = report["rect_batch"]
    assert batch["values"] == [True, False] and batch["errors"] == [None, None]
    assert [item["path"][-1]["index"] for item in batch["locations"]] == [1, 2]

    dv = report["direct_vs_view"]
    assert dv["direct_node_has_area"] is True and dv["direct_view_wrapper_has_area"] is False
    assert dv["generic_node_has_area"] is False and dv["generic_view_area"] == pytest.approx(60.0)
    assert dv["generic_direct_error_code"] == "operation-unavailable"
    assert dv["generic_view_id_value"] == pytest.approx(60.0)
    assert dv["occurrence_xsd_view_area"] == pytest.approx(60.0)
    assert dv["occurrence_xsd_sibling_has_area"] is False

    models = report["models"]
    assert models["schemaless_area"] == pytest.approx(60.0)
    assert models["schemaless_direct_area"] == pytest.approx(60.0)
    assert models["xsd_rect_area"] == 60.0
    assert models["xsd_sibling_has_type_method"] is True

    edit = report["edit_revalidate"]
    assert edit["area_before"] == pytest.approx(1280.0)
    assert edit["area_after"] == pytest.approx(1600.0)
    assert edit["interpretations_current_after_edit"] is False and edit["revalidated_valid"] is True

    override = report["private_override"]
    assert override["default_area"] == pytest.approx(1280.0)
    assert override["private_area"] == pytest.approx(2560.0)
    assert override["default_after_private_area"] == pytest.approx(1280.0)

    enforce = _inspect_json(readme_run, "--extension-validation enforce")
    assert (enforce["effective_valid"], enforce["rules_valid"]) == (True, True)
    for summary, cycle_effective in ((report, True), (enforce, False)):
        cyc_report = summary["cycle"]
        assert (
            cyc_report["base_valid"],
            cyc_report["rules_valid"],
            cyc_report["effective_valid"],
        ) == (True, False, cycle_effective)
        (ann,) = cyc_report["annotations"]
        assert ann["code"] == "circular-use"
        assert ann["details"]["chain"] == ["#a", "#b", "#a"]
        assert ann["details"]["link"] == (
            "https://www.w3.org/TR/2008/REC-SVGTiny12-20081222/struct.html#UseElement"
        )
        assert ann["details"]["guidance"] and ann["location"]["attribute"] == XLINK_HREF
        assert ann["location_precision"] == "exact"
    assert (readme_run.work / "out/cycle.svg").is_file()

    cli_validations = [
        json.loads(r.stdout)
        for r in readme_run.results
        if r.kind == "sh" and r.body.lstrip().startswith("pyxsd validate") and "--json" in r.body
    ]
    assert len(cli_validations) == 3
    by_mode = {v["policy"]["extension_validation"]: v for v in cli_validations}
    for mode, rules_valid, effective in (
        ("report", False, True),
        ("enforce", False, False),
        ("off", None, True),
    ):
        item = by_mode[mode]
        assert (item["base_valid"], item["rules_valid"], item["effective_valid"]) == (
            True,
            rules_valid,
            effective,
        )
    cycle_issue = next(
        i for i in by_mode["report"]["report"]["issues"] if i["code"] == "circular-use"
    )
    assert cycle_issue["details"]["chain"] == ["#a", "#b", "#a"]
    assert cycle_issue["location"]["attribute"] == XLINK_HREF

    (schema_block,) = [b for k, b in readme_run.blocks if "schema_source" in b]
    assert "source.compile()" in schema_block and 'extensions="declared"' in schema_block


def test_documented_renders_and_mcp_artifacts_match_visible_drawing(readme_run) -> None:
    work = readme_run.work
    red = (255, 0, 0)
    for rel in ("out/render-drawing.png", "out/cli-drawing.png", "out/mcp-drawing.png"):
        _assert_drawing_png((work / rel).read_bytes(), (*red, 255))
    for rel in ("out/render-drawing.pdf", "out/cli-drawing.pdf", "out/mcp-drawing.pdf"):
        _assert_drawing_pdf((work / rel).read_bytes(), red)
    for rel in ("render-drawing", "cli-drawing", "mcp-drawing"):
        assert (work / f"out/{rel}.png").read_bytes() == (
            work / "out/render-drawing.png"
        ).read_bytes()
        assert (work / f"out/{rel}.pdf").read_bytes() == (
            work / "out/render-drawing.pdf"
        ).read_bytes()

    (mcp_block,) = [
        r for r in readme_run.results if r.kind == "python" and "pyxsd_pipeline_run" in r.body
    ]
    summary = json.loads(mcp_block.stdout)
    assert set(summary) == {"png", "pdf"}
    assert summary["png"]["transform_ids"] == [f"{NS}/transform/svg-png-resvg@1"]
    assert summary["png"]["step_transports"] == ["cli"]
    assert summary["pdf"]["transform_ids"] == [
        f"{NS}/transform/svg-xhtml-package@1",
        f"{NS}/transform/xhtml-pdf@1",
    ]
    assert summary["pdf"]["step_transports"] == ["in-process", "in-process"]
    for job in ("png", "pdf"):
        artifact = summary[job]
        data = (work / f"out/mcp-drawing.{job}").read_bytes()
        assert hashlib.sha256(data).hexdigest() == artifact["sha256"]
        assert artifact["route_id"].startswith("formula-route-")

    for render_block in (r for r in readme_run.results if "render.py --job" in r.body):
        rendered = json.loads(render_block.stdout)
        assert rendered["validity"] == "valid" and "implementation_id" not in rendered
        assert rendered["formula_id"] in (f"{NS}/formula/svg-png@1", f"{NS}/formula/svg-pdf@1")
        assert rendered["transform_ids"]

    locks = sorted((work / "out").glob("*.lock.json"))
    assert len(locks) == 2, "documented lock commands must create selected lock files"
    for lock_path in locks:
        data = json.loads(lock_path.read_text(encoding="utf-8"))
        assert data["lock_version"] == 1
        assert all("manifest_id" in item for item in data["manifests"].values())
        text = lock_path.read_text(encoding="utf-8")
        assert RESOURCE_ID in text and "implementation" not in text
    png_lock = (work / "out/svg-png.lock.json").read_text(encoding="utf-8")
    pdf_lock = (work / "out/svg-pdf.lock.json").read_text(encoding="utf-8")
    assert "resvg-cli" in png_lock and "weasyprint" not in png_lock
    assert "resvg-cli" not in pdf_lock and "format/png@" not in pdf_lock
    assert json.loads(png_lock)["records"]["transforms"] == [f"{NS}/transform/svg-png-resvg@1"]

    (batch_block,) = [
        r
        for r in readme_run.results
        if r.kind == "sh" and r.body.lstrip().startswith("pyxsd operations call")
    ]
    batch = json.loads(batch_block.stdout)
    assert [item["value"] for item in batch["items"]] == [True, False]
    assert [item["error"] for item in batch["items"]] == [None, None]
    assert [item["location"]["path"][-1]["index"] for item in batch["items"]] == [1, 2]


def test_changed_drawing_changes_visible_output(readme_run) -> None:
    work = readme_run.work
    changed_svg = work / "changed-drawing.svg"
    original = (EXAMPLE_DIR / "drawing.svg").read_bytes()
    changed_svg.write_bytes(original.replace(b'fill="#ff0000"', b'fill="#00ff00"', 1))
    for job in ("png", "pdf"):
        out = work / f"out/changed-drawing.{job}"
        proc = _run_block(
            "sh",
            f"python -I examples/svg/render.py --job {job} --input changed-drawing.svg "
            f"--cache-root .cache --output {out}",
            work,
            readme_run.env,
            900 + len(job),
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        summary = json.loads(proc.stdout)
        assert summary["media_type"] == ("image/png" if job == "png" else "application/pdf")
        data = out.read_bytes()
        assert hashlib.sha256(data).hexdigest() == summary["sha256"]
        if job == "png":
            _assert_drawing_png(data, (0, 255, 0, 255))
        else:
            _assert_drawing_pdf(data, (0, 255, 0))


def test_download_sources_checks_pins_then_fetches_the_declared_closure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _assert_installed_catalog()
    module = _load_module("svg_download_sources", EXAMPLE_DIR / "download_sources.py", monkeypatch)
    calls: list[tuple[str, bool]] = []
    real_fetch = SchemaSource.fetch

    def spy_fetch(self, refresh=False):
        calls.append((str(self.schema.id), refresh))
        return real_fetch(self, refresh=refresh)

    monkeypatch.setattr(SchemaSource, "fetch", spy_fetch)
    cache = tmp_path / "cache"
    assert module.main(["--cache-root", str(cache)]) == 0
    assert calls == [(SCHEMA_ID, False)]
    assert [p.name for p in cache.iterdir()], "explicit fetch must populate the verified store"
    assert module.main(["--cache-root", str(cache), "--force"]) == 0
    assert calls[-1] == (SCHEMA_ID, True)

    # Cached verified bytes are reused without a transport; a forced refresh
    # under a denied transport fails closed instead of silently reusing bytes.
    monkeypatch.setattr(HttpClientTransport, "fetch", _deny_network)
    monkeypatch.setattr("socket.getaddrinfo", _deny_network)
    assert module.main(["--cache-root", str(cache)]) == 0
    assert calls[-1] == (SCHEMA_ID, False)
    with pytest.raises(AssertionError, match="attempted network access"):
        module.main(["--cache-root", str(cache), "--refresh"])

    pins = tmp_path / "sources.toml"
    pins.write_text(
        (EXAMPLE_DIR / "sources.toml")
        .read_text(encoding="utf-8")
        .replace(ARCHIVE_SHA256, "0" * 64),
        encoding="utf-8",
    )
    tampered = tmp_path / "example"
    tampered.mkdir()
    shutil.copy(EXAMPLE_DIR / "download_sources.py", tampered / "download_sources.py")
    shutil.copy(pins, tampered / "sources.toml")
    before = len(calls)
    with pytest.raises(ValueError, match="sha256 mismatch"):
        _load_module("svg_download_tampered", tampered / "download_sources.py", monkeypatch).main(
            ["--cache-root", str(cache)]
        )
    assert len(calls) == before, "a pin mismatch must fail before any fetch"


def test_geometry_example_runs_offline_under_c_locale_and_empty_path(tmp_path: Path) -> None:
    _assert_installed_catalog()
    work = tmp_path / "c-locale-work"
    shutil.copytree(
        EXAMPLE_DIR, work / "examples/svg", ignore=shutil.ignore_patterns("__pycache__")
    )
    cache = tmp_path / "preseed-cache"
    Catalog.discover().schema_source(SCHEMA_ID, cache_root=cache).fetch()
    shutil.copytree(cache, work / ".cache")
    (tmp_path / "home").mkdir()
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    env = {
        "PATH": str(empty_bin),
        "HOME": str(tmp_path / "home"),
        "LC_ALL": "C",
        "LANG": "C",
        "PYTHONUTF8": "0",
    }
    proc = subprocess.run(
        [
            *_network_denied_prefix(work),
            sys.executable,
            "-I",
            "examples/svg/inspect_shapes.py",
            "--cache-root",
            ".cache",
            "--extension-validation",
            "off",
            "--operations",
            "off",
        ],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["methods_bound"] is False and payload["base_valid"] is True
    assert payload["rules_valid"] is None and payload["status"] == "disabled"
    assert payload["shapes"][0]["id"] == "plate"


def test_render_failures_write_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _assert_installed_catalog()
    cache = tmp_path / "cache"
    Catalog.discover().schema_source(SCHEMA_ID, cache_root=cache).fetch()
    monkeypatch.setattr(HttpClientTransport, "fetch", _deny_network)
    work = tmp_path / "fail-work"
    work.mkdir()
    render_mod = _load_module("svg_render_example", EXAMPLE_DIR / "render.py", monkeypatch)

    cases = {
        "invalid.svg": f'<svg xmlns="{SVG_NS}" width="120" height="80"><bogus/></svg>',
        "negative.svg": f'<svg xmlns="{SVG_NS}" width="-20" height="80"><rect width="5" height="5"/></svg>',
    }
    for name, text in cases.items():
        src = work / name
        src.write_text(text, encoding="utf-8")
        for job in ("png", "pdf"):
            out = work / f"{name}.{job}"
            rc = render_mod.main(
                [
                    "--job",
                    job,
                    "--input",
                    str(src),
                    "--cache-root",
                    str(cache),
                    "--output",
                    str(out),
                ]
            )
            assert rc != 0 and not out.exists(), (name, job, rc)

    # A missing renderer blocks only its own route, and an ungranted rule policy
    # never writes an output either.
    src = work / "drawing.svg"
    shutil.copy(EXAMPLE_DIR / "drawing.svg", src)
    monkeypatch.setenv("PYXSD_RESVG_CLI", str(work / "missing-resvg"))
    out = work / "blocked.png"
    rc = render_mod.main(
        ["--job", "png", "--input", str(src), "--cache-root", str(cache), "--output", str(out)]
    )
    assert rc == 2 and not out.exists()
    pdf_out = work / "still-renders.pdf"
    assert (
        render_mod.main(
            [
                "--job",
                "pdf",
                "--input",
                str(src),
                "--cache-root",
                str(cache),
                "--output",
                str(pdf_out),
            ]
        )
        == 0
    )
    _assert_drawing_pdf(pdf_out.read_bytes(), (255, 0, 0))
    ungranted = work / "ungranted.png"
    assert (
        render_mod.main(
            [
                "--job",
                "png",
                "--input",
                str(src),
                "--cache-root",
                str(cache),
                "--output",
                str(ungranted),
                "--extension-validation",
                "report",
            ]
        )
        == 2
    )
    assert not ungranted.exists()


@pytest.mark.parametrize("mode", ["png", "pdf"])
def test_render_blocked_cycle_gate_invokes_no_renderer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    _assert_installed_catalog()
    cache = tmp_path / "cache"
    Catalog.discover().schema_source(SCHEMA_ID, cache_root=cache).fetch()
    cycle = tmp_path / "cycle.svg"
    cycle.write_text(
        f'<svg xmlns="{SVG_NS}" xmlns:xlink="http://www.w3.org/1999/xlink" width="120" height="80" viewBox="0 0 120 80">'
        '<g id="a"><use xlink:href="#b"/></g><g id="b"><use xlink:href="#a"/></g></svg>',
        encoding="utf-8",
    )
    calls: list[list[str]] = []
    real_popen = subprocess.Popen

    def watch_popen(argv, *args, **kwargs):
        calls.append([str(a) for a in argv])
        return real_popen(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", watch_popen)
    render_mod = _load_module("svg_render_cycle", EXAMPLE_DIR / "render.py", monkeypatch)

    import pyxsd_catalog.svg.adapters.resvg as resvg_adapter
    import pyxsd_catalog.xhtml.adapters.weasyprint as weasy_adapter

    def forbidden(*args, **kwargs):
        raise AssertionError("a renderer ran after a blocked cycle gate")

    monkeypatch.setattr(resvg_adapter.ResvgTransform, "transform", forbidden)
    monkeypatch.setattr(weasy_adapter.WeasyPrintTransform, "transform", forbidden)
    out = tmp_path / f"cycle-{mode}.out"
    rc = render_mod.main(
        [
            "--job",
            mode,
            "--input",
            str(cycle),
            "--cache-root",
            str(cache),
            "--output",
            str(out),
            "--extension-validation",
            "enforce",
            "--trust-svg",
        ]
    )
    assert rc == 1 and not out.exists()
    # Planning may run the bounded resvg `--version` probe, never a render.
    for argv in calls:
        if any("resvg" in Path(part).name for part in argv[:3]):
            assert "--version" in argv, f"unexpected resvg invocation on blocked gate: {argv}"


def test_inspect_shapes_refuses_ungranted_rule_policy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    module = _load_module("svg_inspect_ungranted", EXAMPLE_DIR / "inspect_shapes.py", monkeypatch)
    assert (
        module.main(["--cache-root", str(tmp_path / "unused"), "--extension-validation", "report"])
        == 2
    )
    assert not (tmp_path / "unused").exists()


def test_svg_paint_extra_is_a_direct_dependency() -> None:
    extras = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
        "optional-dependencies"
    ]
    assert any(value.startswith("tinycss2") for value in extras["tinycss2"])


def test_sdist_carries_versioned_examples_but_wheel_does_not(tmp_path: Path) -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["project"]["dependencies"] == ["pyxsd>=1.6,<2"]
    assert "/examples" in project["tool"]["hatch"]["build"]["targets"]["sdist"]["include"]
    assert "mcp>=2.3,<3" in project["dependency-groups"]["dev"]

    subprocess.run(
        ["uv", "build", "--out-dir", str(tmp_path)],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    )
    wheel = next(tmp_path.glob("pyxsd_catalog-*.whl"))
    sdist = next(tmp_path.glob("pyxsd_catalog-*.tar.gz"))
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
        assert not any(n.startswith("examples/") or n.endswith(".svg") for n in names)
    with tarfile.open(sdist, "r:gz") as archive:
        files = {
            m.name.removeprefix("pyxsd_catalog-0.1.0/"): m
            for m in archive.getmembers()
            if m.isfile()
        }
        for name in EXPECTED_FILES:
            rel = f"examples/svg/{name}"
            assert rel in files
            member = archive.extractfile(files[rel])
            assert member is not None and member.read() == (EXAMPLE_DIR / name).read_bytes()
        for family in ("bpmn", "citygml", "musicxml", "opendrive", "xrechnung"):
            for name in ("server.py", "README.md", "SOURCES.md", "sources.toml"):
                assert f"examples/{family}/{name}" in files
