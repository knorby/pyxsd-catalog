"""Focused branch coverage for the executable ``examples/svg`` scripts.

These tests import ``examples/svg/download_sources.py``, ``inspect_shapes.py``
and ``render.py`` in-process so every statement and branch of the documented
example scripts is executed. ``tests/svg/test_example_coverage.py`` runs this
module under ``coverage`` and enforces 100% statement and branch coverage of
the three scripts; the README block runner in ``tests/svg/test_examples.py``
proves the same scripts work as installed command-line programs.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import runpy
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from pyxsd.catalog import Catalog, SchemaSource

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE_DIR = ROOT / "examples" / "svg"
SCHEMA_ID = "catalog:pyxsd-catalog/schema/svg-tiny-1.2@1"
RESOURCE_ID = "catalog:pyxsd-catalog/resource/svg-tiny-1.2@2008-12-22"
SVG_NS = "http://www.w3.org/2000/svg"
PNG_TRANSFORM_ID = "catalog:pyxsd-catalog/transform/svg-png-resvg@1"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _resvg_binary() -> str:
    candidate = os.environ.get("PYXSD_RESVG_CLI") or shutil.which("resvg")
    assert candidate, "resvg 0.51.0 is required via PYXSD_RESVG_CLI or PATH"
    resolved = os.path.abspath(candidate)
    return resolved


@pytest.fixture(scope="module")
def svg_cache(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Return a verified cache, reusing the host-provided one when present."""
    provided = os.environ.get("PYXSD_SVG_EXAMPLE_CACHE")
    if provided and Path(provided).is_dir():
        return Path(provided)
    cache = tmp_path_factory.mktemp("svg-script-cache")
    Catalog.discover().schema_source(SCHEMA_ID, cache_root=cache).fetch()
    return cache


@pytest.fixture(scope="module")
def download_module():
    return _load("svg_download_scripts", EXAMPLE_DIR / "download_sources.py")


@pytest.fixture
def render_env(monkeypatch: pytest.MonkeyPatch) -> str:
    resvg = _resvg_binary()
    monkeypatch.setenv("PYXSD_RESVG_CLI", resvg)
    return resvg


# ---------------------------------------------------------------------------
# download_sources.py
# ---------------------------------------------------------------------------


def test_download_sources_entry_point_prints_verified_closure(
    download_module, svg_cache, monkeypatch, capsys
):
    monkeypatch.setattr(sys, "argv", ["download_sources.py", "--cache-root", str(svg_cache)])
    with pytest.raises(SystemExit) as raised:
        runpy.run_path(str(EXAMPLE_DIR / "download_sources.py"), run_name="__main__")
    assert raised.value.code == 0
    out = capsys.readouterr().out
    assert out.startswith(f"verified: {RESOURCE_ID} entry_sha256=")
    assert "source_sha256=658fc2ba" in out


def test_download_sources_refresh_flag_paths(download_module, svg_cache, monkeypatch, capsys):
    source = Catalog.discover().schema_source(SCHEMA_ID, cache_root=svg_cache)
    views = source.fetch()
    seen: list[bool] = []

    def spy_fetch(self, refresh=False):
        seen.append(refresh)
        return views

    monkeypatch.setattr(SchemaSource, "fetch", spy_fetch)
    assert download_module.main(["--cache-root", str(svg_cache)]) == 0
    assert download_module.main(["--cache-root", str(svg_cache), "--refresh"]) == 0
    assert download_module.main(["--cache-root", str(svg_cache), "--force"]) == 0
    assert seen == [False, True, True]
    assert capsys.readouterr().out.count(f"verified: {RESOURCE_ID}") == 3


@pytest.mark.parametrize(
    ("field", "old", "new", "message"),
    [
        ("url", "https://www.w3.org/TR/", "https://example.invalid/TR/", "url mismatch"),
        (
            "sha256",
            "658fc2ba70f56bc342276f229473944f2b0780e8cf0af41564b685261c22ae52",
            "0" * 64,
            "sha256 mismatch",
        ),
        ("byte_size", "byte_size = 6331910", "byte_size = 1", "byte_size mismatch"),
        (
            "entry_sha256",
            "e9048dbaa193573d3244a3c652a9a13c2be551990577d28c08d53448115d10e7",
            "1" * 64,
            "entry_sha256 mismatch",
        ),
        (
            "archive_entry",
            'entry = "REC-SVGTiny12-20081222/relaxng/Tiny-1.2.rng"',
            'entry = "other/Tiny.rng"',
            "archive_entry mismatch",
        ),
        (
            "schema",
            f'schema = "{SCHEMA_ID}"',
            'schema = "catalog:pyxsd-catalog/format/svg@1"',
            "unexpected schema record identity",
        ),
    ],
)
def test_download_sources_rejects_tampered_pins_and_identity(
    tmp_path, svg_cache, download_module, field, old, new, message
):
    pins = tmp_path / f"tampered-{field}.toml"
    text = (EXAMPLE_DIR / "sources.toml").read_text(encoding="utf-8")
    assert old in text
    pins.write_text(text.replace(old, new), encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        download_module.main(["--cache-root", str(svg_cache)], sources_path=pins)


def test_download_sources_rejects_an_unexpected_fetched_closure(
    download_module, svg_cache, monkeypatch
):
    source = Catalog.discover().schema_source(SCHEMA_ID, cache_root=svg_cache)
    views = source.fetch()

    def bad_fetch(self, refresh=False):
        return (*views, SimpleNamespace(record_id="catalog:pyxsd-catalog/resource/other@1"))

    monkeypatch.setattr(SchemaSource, "fetch", bad_fetch)
    with pytest.raises(RuntimeError, match="unexpected fetched resource closure"):
        download_module.main(["--cache-root", str(svg_cache)])


# ---------------------------------------------------------------------------
# inspect_shapes.py
# ---------------------------------------------------------------------------


def test_inspect_shapes_policy_selection_branches():
    module = _load("svg_inspect_selection", EXAMPLE_DIR / "inspect_shapes.py")

    def args(operations: str, validation: str) -> argparse.Namespace:
        return argparse.Namespace(operations=operations, extension_validation=validation)

    assert module._geometry_only(args("off", "off")) is True
    for operations, validation in (
        ("auto", "off"),
        ("off", "report"),
        ("auto", "report"),
        ("auto", "enforce"),
    ):
        assert module._geometry_only(args(operations, validation)) is False
    assert module._compile_selection(args("off", "off")) == (None, "off")
    selected, policy = module._compile_selection(args("auto", "report"))
    assert selected == "declared"
    assert (policy.operations, policy.extension_validation) == ("auto", "report")
    selected, policy = module._compile_selection(args("off", "report"))
    assert selected == "declared" and policy.operations == "off"
    sentinel = object()
    selected, _ = module._compile_selection(args("auto", "enforce"), sentinel)
    assert selected is sentinel


def test_inspect_shapes_helper_branches(monkeypatch):
    module = _load("svg_inspect_helpers", EXAMPLE_DIR / "inspect_shapes.py")
    # Non-Clark and foreign-namespace names produce no SVG local name.
    assert module._local_name(SimpleNamespace(_name_="plain")) == ""
    assert module._local_name(SimpleNamespace(_name_="{urn:other}rect")) == ""
    assert module._local_name(SimpleNamespace(_name_=f"{{{SVG_NS}}}rect")) == "rect"
    # A located issue formats its path; an unlocated one reports None.
    located = module._finding_dict(
        SimpleNamespace(
            code="circular-use",
            message="cycle",
            details={"status": "finding"},
            location=SimpleNamespace(
                path=[SimpleNamespace(name=f"{{{SVG_NS}}}svg", index=1)], attribute="href"
            ),
            location_precision="exact",
        )
    )
    assert located["location"] == {
        "path": [{"name": f"{{{SVG_NS}}}svg", "index": 1}],
        "attribute": "href",
    }
    unlocated = module._finding_dict(
        SimpleNamespace(
            code="x",
            message="m",
            details=None,
            location=None,
            location_precision="none",
        )
    )
    assert unlocated["location"] is None and unlocated["details"] == {}
    assert module._location(SimpleNamespace(path=None, attribute=None)) == {
        "path": [],
        "attribute": None,
    }
    # Only extension findings are collected from the validation report.
    report = [
        SimpleNamespace(
            code="base",
            message="m",
            details={},
            location=None,
            location_precision="none",
            phase="base",
        ),
        SimpleNamespace(
            code="ext-null",
            message="m",
            details=None,
            location=None,
            location_precision="none",
            phase="extension",
        ),
        SimpleNamespace(
            code="ext-ok",
            message="m",
            details={"status": "ok"},
            location=None,
            location_precision="none",
            phase="extension",
        ),
        SimpleNamespace(
            code="circular-use",
            message="m",
            details={"status": "finding"},
            location=None,
            location_precision="none",
            phase="extension",
        ),
    ]
    summary = module._cycle_summary(
        SimpleNamespace(
            validation=SimpleNamespace(
                report=report,
                base_valid=True,
                rules_valid=False,
                effective_valid=True,
                status="complete",
            )
        )
    )
    assert [item["code"] for item in summary["annotations"]] == ["circular-use"]
    # No inner rectangles leaves the pure-function branch untouched.
    assert module._batch_rects(None, [], [], False) == {
        "values": [],
        "errors": [],
        "locations": [],
    }
    # A direct operation result without an error reports None instead of indexing.
    real_call = module.call_operation

    def call_without_error(doc, operation_id, arguments, **kwargs):
        if operation_id == module.DIRECT_AREA_OP_ID:
            return SimpleNamespace(items=[SimpleNamespace(error=None, value=None)])
        return real_call(doc, operation_id, arguments, **kwargs)

    monkeypatch.setattr(module, "call_operation", call_without_error)
    direct = module._direct_vs_view(
        SimpleNamespace(view_at=lambda path: SimpleNamespace()),
        SimpleNamespace(area=lambda: 1.0),
        "/fake/rect[1]",
    )
    assert direct["direct_node_has_area"] is True
    assert direct["direct_view_wrapper_has_area"] is False
    assert direct["generic_direct_error_code"] is None
    assert direct["generic_view_area"] == pytest.approx(60.0)


def test_inspect_shapes_main_modes_and_guard(svg_cache, tmp_path, capsys, monkeypatch):
    module = _load("svg_inspect_modes", EXAMPLE_DIR / "inspect_shapes.py")
    cycle_out = tmp_path / "cycle" / "cycle.svg"
    off_code = module.main(
        [
            "--cache-root",
            str(svg_cache),
            "--extension-validation",
            "off",
            "--operations",
            "off",
            "--write-cycle",
            str(cycle_out),
        ]
    )
    assert off_code == 0
    off = json.loads(capsys.readouterr().out)
    assert off["methods_bound"] is False and off["status"] == "disabled"
    assert off["rect_batch"]["values"] == [True, False]
    assert off["private_override"] == {
        "default_area": None,
        "private_area": None,
        "default_after_private_area": None,
    }
    assert cycle_out.read_bytes() == module.CYCLE_XML

    report_code = module.main(
        ["--cache-root", str(svg_cache), "--extension-validation", "report", "--trust-svg"]
    )
    assert report_code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["methods_bound"] is True
    assert report["private_override"]["private_area"] == pytest.approx(2560.0)
    assert [item["code"] for item in report["cycle"]["annotations"]] == ["circular-use"]
    assert report["rect_batch"]["locations"][0]["path"][-1]["index"] == 1

    unused = tmp_path / "unused-cache"
    assert module.main(["--cache-root", str(unused), "--extension-validation", "report"]) == 2
    assert not unused.exists()
    assert "--trust-svg" in capsys.readouterr().err

    monkeypatch.setattr(sys, "argv", ["inspect_shapes.py", "--help"])
    with pytest.raises(SystemExit) as raised:
        runpy.run_path(str(EXAMPLE_DIR / "inspect_shapes.py"), run_name="__main__")
    assert raised.value.code == 0
    capsys.readouterr()


# ---------------------------------------------------------------------------
# render.py
# ---------------------------------------------------------------------------


def _render_args(
    tmp_path: Path,
    cache: Path,
    *extra: str,
    input_path: Path | None = None,
    output_name: str = "render.png",
) -> list[str]:
    return [
        "--job",
        "png",
        "--input",
        str(input_path or EXAMPLE_DIR / "drawing.svg"),
        "--cache-root",
        str(cache),
        "--output",
        str(tmp_path / output_name),
        *extra,
    ]


def test_render_success_overwrite_and_existing_output(render_env, svg_cache, tmp_path, capsys):
    module = _load("svg_render_success", EXAMPLE_DIR / "render.py")
    out = tmp_path / "render.png"
    assert module.main(_render_args(tmp_path, svg_cache)) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["validity"] == "valid"
    assert summary["transform_ids"] == [PNG_TRANSFORM_ID]
    assert summary["step_transports"] == ["cli"]
    assert summary["sha256"] == hashlib.sha256(out.read_bytes()).hexdigest()

    before = out.read_bytes()
    out.write_bytes(b"existing")
    assert module.main(_render_args(tmp_path, svg_cache)) == 3
    assert "already exists (pass --overwrite)" in capsys.readouterr().err
    assert out.read_bytes() == b"existing"
    assert module.main(_render_args(tmp_path, svg_cache, "--overwrite")) == 0
    capsys.readouterr()
    assert out.read_bytes() != b"existing"
    assert len(out.read_bytes()) == len(before)


def test_render_trusted_rule_policy_and_missing_grant(render_env, svg_cache, tmp_path, capsys):
    module = _load("svg_render_trust", EXAMPLE_DIR / "render.py")
    assert module.main(_render_args(tmp_path, svg_cache, "--extension-validation", "report")) == 2
    assert "--trust-svg" in capsys.readouterr().err
    assert not (tmp_path / "render.png").exists()
    assert (
        module.main(
            _render_args(tmp_path, svg_cache, "--extension-validation", "report", "--trust-svg")
        )
        == 0
    )
    summary = json.loads(capsys.readouterr().out)
    assert summary["validity"] == "valid"


def test_render_route_filter_and_blocked_remediation(
    render_env, svg_cache, tmp_path, monkeypatch, capsys
):
    module = _load("svg_render_routes", EXAMPLE_DIR / "render.py")
    assert module.main(_render_args(tmp_path, svg_cache, "--route-id", "no-such-route")) == 2
    error = json.loads(capsys.readouterr().err)
    assert error == {"error": "no available route", "remediation": []}
    monkeypatch.setenv("PYXSD_RESVG_CLI", str(tmp_path / "missing-resvg"))
    assert module.main(_render_args(tmp_path, svg_cache)) == 2
    blocked = json.loads(capsys.readouterr().err)
    assert blocked["error"] == "no available route" and blocked["remediation"]
    assert not (tmp_path / "render.png").exists()


def test_render_gate_failure_and_execution_error(render_env, svg_cache, tmp_path, capsys):
    module = _load("svg_render_failures", EXAMPLE_DIR / "render.py")
    invalid = tmp_path / "invalid.svg"
    invalid.write_text(f'<svg xmlns="{SVG_NS}" width="120" height="80"><bogus/></svg>')
    assert module.main(_render_args(tmp_path, svg_cache, input_path=invalid)) == 1
    failed_gate = json.loads(capsys.readouterr().err)
    assert failed_gate["error"] == "validation gate failed"
    assert not (tmp_path / "render.png").exists()

    external = tmp_path / "external.svg"
    external.write_text(
        f'<svg xmlns="{SVG_NS}" xmlns:xlink="http://www.w3.org/1999/xlink" '
        'width="120" height="80" viewBox="0 0 120 80">'
        '<image xlink:href="http://symbolic.invalid/x.png" width="5" height="5"/>'
        '<rect x="1" y="1" width="5" height="5" fill="#ff0000"/></svg>'
    )
    assert module.main(_render_args(tmp_path, svg_cache, input_path=external)) == 3
    execution = json.loads(capsys.readouterr().err)
    assert execution["error"] == "pipeline execution failed"
    assert execution["partial_validity"] == "valid"
    assert "outside the static rendering subset" in execution["message"]
    assert not (tmp_path / "render.png").exists()


def test_render_unexpected_error_and_output_mismatch(
    render_env, svg_cache, tmp_path, monkeypatch, capsys
):
    module = _load("svg_render_defensive", EXAMPLE_DIR / "render.py")

    class BoomPipeline(module.Pipeline):
        def routes(self, *args, **kwargs):
            raise RuntimeError("boom")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(module, "Pipeline", BoomPipeline)
        assert module.main(_render_args(tmp_path, svg_cache)) == 2
    assert capsys.readouterr().err.strip() == "RuntimeError: boom"

    class WrongSink:
        def write(self, document, destination, context):
            Path(destination.path).write_bytes(b"not the rendered bytes")
            return SimpleNamespace()

    monkeypatch.setattr(module, "BinaryFileSink", WrongSink)
    with pytest.raises(RuntimeError, match="written output differs from validated binary result"):
        module.main(_render_args(tmp_path, svg_cache, output_name="mismatch.png"))
    capsys.readouterr()


def test_render_entry_point_help_guard(capsys, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["render.py", "--help"])
    with pytest.raises(SystemExit) as raised:
        runpy.run_path(str(EXAMPLE_DIR / "render.py"), run_name="__main__")
    assert raised.value.code == 0
    capsys.readouterr()
