"""CLI workflow for the installed SVG catalog.

Every command runs in a fresh interpreter as ``python -I -m pyxsd`` against
the installed catalog wheels and a verified cache seeded once by explicit
fetch. Routes, renders, cycle validation, and operation calls match the Python
API semantics; blocked gates and missing renderers fail without output files.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from workflow_support import (
    CHANGED_DRAWING,
    COLLECTION_KEY,
    CYCLE_DRAWING,
    DRAWING,
    ENTRY_VALUE,
    INNER_RECTS_SELECT,
    INVALID_DRAWING,
    PDF_FORMAT_ID,
    PNG_FORMAT_ID,
    POINT_OP,
    SCHEMA_ID,
    SVG_FORMAT_ID,
    SVG_PDF_FORMULA_ID,
    SVG_PNG_FORMULA_ID,
    SVG_PNG_TRANSFORM_ID,
    SVG_XHTML_TRANSFORM_ID,
    TRUST_VALUE,
    XHTML_PDF_TRANSFORM_ID,
    assert_drawing_pdf,
    assert_drawing_png,
    cycle_issue_from_dto,
    shared_svg_cache,
)

from pyxsd import ExtensionPolicy
from pyxsd.catalog import Catalog, ExtensionGrant

pytestmark = pytest.mark.ci_group_c


@pytest.fixture(scope="module")
def svg_cache() -> Path:
    return shared_svg_cache()


def _base_env() -> dict[str, str]:
    env = {
        key: value for key, value in os.environ.items() if key not in {"PYTHONPATH", "PYTHONHOME"}
    }
    resvg = env.get("PYXSD_RESVG_CLI") or shutil.which("resvg")
    assert resvg, "resvg 0.51.0 is required via PYXSD_RESVG_CLI or PATH"
    env["PYXSD_RESVG_CLI"] = os.path.abspath(resvg)
    weasy = env.get("PYXSD_WEASYPRINT_CLI") or shutil.which("weasyprint")
    if not weasy:
        sibling = Path(sys.executable).with_name("weasyprint")
        if sibling.is_file():
            weasy = str(sibling)
    if weasy:
        env["PYXSD_WEASYPRINT_CLI"] = os.path.abspath(weasy)
    return env


def _run_cli(
    args: list[str],
    *,
    cwd: Path,
    env: dict[str, str] | None = None,
    codes: tuple[int, ...] = (0,),
) -> subprocess.CompletedProcess[str]:
    completed = subprocess.run(
        [sys.executable, "-I", "-m", "pyxsd", *args],
        cwd=cwd,
        env=_base_env() if env is None else env,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert completed.returncode in codes, (
        f"CLI {args[:4]} exited {completed.returncode} (expected {codes})\n"
        f"STDOUT:\n{completed.stdout[-3000:]}\nSTDERR:\n{completed.stderr[-3000:]}"
    )
    return completed


def _pipeline_args(
    formula: str,
    target: str,
    cache_root: Path,
    *,
    policy: str = "off",
    trust: bool = False,
) -> list[str]:
    args = [
        "--format",
        SVG_FORMAT_ID,
        "--to",
        target,
        "--formula",
        formula,
        "--offline",
        "--cache-root",
        str(cache_root),
        "--allow-origin",
        "https://www.w3.org",
        "--extension-validation",
        policy,
        "--operations",
        "auto" if policy != "off" else "off",
        "--json",
    ]
    if trust:
        args += ["--trust-extension", TRUST_VALUE]
    return args


def test_catalog_and_operation_metadata_need_no_process_network_or_supplier_import():
    script = textwrap.dedent(
        f"""
        import contextlib, io, json, subprocess, sys

        def forbidden(*args, **kwargs):
            raise AssertionError("metadata CLI spawned a process or fetched")

        subprocess.Popen = forbidden
        from pyxsd import HttpClientTransport
        HttpClientTransport.fetch = forbidden
        from pyxsd.pipeline_cli import main as command_main

        outputs = {{}}
        for label, argv in (
            ("show", ["catalog", "show", {SCHEMA_ID!r}, "--json"]),
            ("list", ["catalog", "list", "--kind", "formula", "--json"]),
            ("describe", ["operations", "describe", "--target", {SCHEMA_ID!r}, "--json"]),
        ):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = command_main(argv)
            assert code == 0, (label, code)
            outputs[label] = json.loads(buf.getvalue())
        assert outputs["describe"]["operations"] or outputs["describe"]["members"]
        assert outputs["list"]["records"]
        assert outputs["show"]["record"]["id"] == {SCHEMA_ID!r}
        for module in (
            "pyxsd_catalog.svg.geometry",
            "pyxsd_catalog.svg.extensions",
            "pyxsd_catalog.svg.adapters.resvg",
            "pyxsd_catalog.svg.adapters.xhtml",
            "weasyprint",
        ):
            assert module not in sys.modules, module
        print("META_OK")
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
    assert "META_OK" in completed.stdout


def test_pipeline_routes_and_run_render_both_drawings_for_png_and_pdf(svg_cache, tmp_path):
    working = tmp_path / "work"
    working.mkdir()
    files = {"drawing": "drawing.svg", "changed": "changed-drawing.svg"}
    (working / files["drawing"]).write_bytes(DRAWING)
    (working / files["changed"]).write_bytes(CHANGED_DRAWING)
    (working / "out").mkdir()

    expected = {
        "png": (PNG_FORMAT_ID, SVG_PNG_FORMULA_ID, [SVG_PNG_TRANSFORM_ID], ["cli"], "image/png"),
        "pdf": (
            PDF_FORMAT_ID,
            SVG_PDF_FORMULA_ID,
            [SVG_XHTML_TRANSFORM_ID, XHTML_PDF_TRANSFORM_ID],
            ["in-process", "in-process"],
            "application/pdf",
        ),
    }
    for label, source_file in files.items():
        for job, (target, formula, transforms, transports, media_type) in expected.items():
            common = _pipeline_args(formula, target, svg_cache)
            listed = json.loads(
                _run_cli(["pipeline", "routes", source_file, *common], cwd=working).stdout
            )
            assert listed["available"], listed
            (route,) = listed["available"]
            assert [step["transform_id"] for step in route["steps"]] == transforms
            assert route["formula_id"] == formula
            assert route["gates"] == ["svg-valid"]
            assert route["step_transports"] == transports
            assert route["steps"][-1]["output_format"]["catalog_id"] == target
            assert route["steps"][-1]["output_format"]["media_type"] == media_type

            out_path = working / "out" / f"cli-{label}.{job}"
            ran = json.loads(
                _run_cli(
                    [
                        "pipeline",
                        "run",
                        source_file,
                        *common,
                        "--route",
                        route["id"],
                        "--output",
                        f"{job}={out_path}",
                    ],
                    cwd=working,
                ).stdout
            )
            result = ran["result"]
            assert result["validity"] == "valid"
            assert result["final_format"]["media_type"] == media_type
            provenance = result["provenance"]
            assert provenance["route_id"] == route["id"]
            assert provenance["formula_id"] == formula
            assert provenance["transform_ids"] == transforms
            assert provenance["step_transports"] == transports
            assert "implementation_id" not in provenance
            assert out_path.is_file()
            raw = out_path.read_bytes()
            if job == "png":
                plate = (255, 0, 0, 255) if label == "drawing" else (0, 255, 0, 255)
                assert_drawing_png(raw, plate)
            else:
                plate_rgb = (255, 0, 0) if label == "drawing" else (0, 255, 0)
                assert_drawing_pdf(raw, plate_rgb)


def test_validate_cycle_modes_match_python_results_and_annotations(svg_cache, tmp_path):
    working = tmp_path / "work"
    working.mkdir()
    (working / "cycle.svg").write_bytes(CYCLE_DRAWING)

    base = Catalog.discover()
    grant = ExtensionGrant(base, COLLECTION_KEY, entry_point_value=ENTRY_VALUE)
    granted = Catalog.discover(extension_grants=(grant,))
    source = granted.schema_source(SCHEMA_ID, cache_root=svg_cache)
    python_verdicts = {}
    for mode in ("report", "enforce", "off"):
        policy = (
            "off"
            if mode == "off"
            else ExtensionPolicy(operations="auto", extension_validation=mode)
        )
        schema = source.compile(
            extensions="declared" if mode != "off" else None,
            extension_policy=policy,
            fresh=True,
        )
        parsed = schema.parse(working / "cycle.svg")
        python_verdicts[mode] = (
            parsed.validation.base_valid,
            parsed.validation.rules_valid,
            parsed.validation.effective_valid,
        )

    for mode in ("report", "enforce", "off"):
        args = [
            "validate",
            "cycle.svg",
            "--target",
            SCHEMA_ID,
            "--installed-catalogs",
            "--offline",
            "--cache-root",
            str(svg_cache),
            "--extension-validation",
            mode,
            "--operations",
            "auto" if mode != "off" else "off",
            "--json",
        ]
        if mode != "off":
            args += ["--trust-extension", TRUST_VALUE]
        payload = json.loads(_run_cli(args, cwd=working).stdout)
        assert (
            payload["base_valid"],
            payload["rules_valid"],
            payload["effective_valid"],
        ) == python_verdicts[mode]
    assert python_verdicts == {
        "report": (True, False, True),
        "enforce": (True, False, False),
        "off": (True, None, True),
    }
    report = json.loads(
        _run_cli(
            [
                "validate",
                "cycle.svg",
                "--target",
                SCHEMA_ID,
                "--installed-catalogs",
                "--offline",
                "--cache-root",
                str(svg_cache),
                "--extension-validation",
                "report",
                "--operations",
                "auto",
                "--trust-extension",
                TRUST_VALUE,
                "--json",
            ],
            cwd=working,
        ).stdout
    )
    issues = [issue for issue in report["report"]["issues"] if issue["code"] == "circular-use"]
    (issue,) = issues
    assert issue["details"]["chain"] == ["#a", "#b", "#a"]
    assert issue["details"]["link"].endswith("#UseElement")
    assert issue["location"]["attribute"] == "{http://www.w3.org/1999/xlink}href"


def test_blocked_cycle_and_invalid_routes_fail_without_output(svg_cache, tmp_path):
    working = tmp_path / "work"
    working.mkdir()
    (working / "cycle.svg").write_bytes(CYCLE_DRAWING)
    (working / "invalid.svg").write_bytes(INVALID_DRAWING)

    enforce_common = _pipeline_args(
        SVG_PNG_FORMULA_ID, PNG_FORMAT_ID, svg_cache, policy="enforce", trust=True
    )
    listed = json.loads(
        _run_cli(["pipeline", "routes", "cycle.svg", *enforce_common], cwd=working).stdout
    )
    assert listed["available"]
    (route,) = listed["available"]
    blocked_png = working / "out" / "cli-cycle-blocked.png"
    blocked_png.parent.mkdir()
    failed = _run_cli(
        [
            "pipeline",
            "run",
            "cycle.svg",
            *enforce_common,
            "--route",
            route["id"],
            "--output",
            f"png={blocked_png}",
        ],
        cwd=working,
        codes=(1,),
    )
    payload = json.loads(failed.stdout)
    assert payload["outputs"] == [] and payload["result"]["validity"] == "invalid"
    assert not blocked_png.exists()
    issue = cycle_issue_from_dto(payload["result"])
    assert issue["details"]["chain"] == ["#a", "#b", "#a"]

    bare_common = _pipeline_args(SVG_PNG_FORMULA_ID, PNG_FORMAT_ID, svg_cache, policy="off")
    invalid_listed = json.loads(
        _run_cli(["pipeline", "routes", "invalid.svg", *bare_common], cwd=working).stdout
    )
    assert invalid_listed["available"]
    (invalid_route,) = invalid_listed["available"]
    invalid_out = working / "out" / "cli-invalid-blocked.png"
    invalid_run = _run_cli(
        [
            "pipeline",
            "run",
            "invalid.svg",
            *bare_common,
            "--route",
            invalid_route["id"],
            "--output",
            f"png={invalid_out}",
        ],
        cwd=working,
        codes=(1,),
    )
    assert json.loads(invalid_run.stdout)["outputs"] == [] and not invalid_out.exists()


def test_operations_call_batch_matches_python_results(svg_cache, tmp_path):
    working = tmp_path / "work"
    working.mkdir()
    (working / "drawing.svg").write_bytes(DRAWING)
    payload = json.loads(
        _run_cli(
            [
                "operations",
                "call",
                "drawing.svg",
                "--target",
                SCHEMA_ID,
                "--offline",
                "--cache-root",
                str(svg_cache),
                "--select",
                INNER_RECTS_SELECT,
                "--many",
                "--operation",
                POINT_OP,
                "--arg",
                "x=10",
                "--arg",
                "y=50",
                "--trust-extension",
                TRUST_VALUE,
                "--json",
            ],
            cwd=working,
        ).stdout
    )
    assert [item["value"] for item in payload["items"]] == [True, False]
    assert [item["error"] for item in payload["items"]] == [None, None]
    assert [item["location"]["path"][-1]["index"] for item in payload["items"]] == [1, 2]
    assert payload["operation_id"] == POINT_OP


def test_missing_resvg_blocks_only_png_route_and_pdf_still_runs(svg_cache, tmp_path):
    working = tmp_path / "work"
    working.mkdir()
    (working / "drawing.svg").write_bytes(DRAWING)
    missing_dir = working / "png-missing-bin"
    missing_dir.mkdir()
    base_env = _base_env()
    ambient_path = base_env.get("PATH", "")
    missing_env = {
        **base_env,
        "PATH": os.pathsep.join((str(missing_dir), "/usr/bin", "/bin")),
    }
    missing_env.pop("PYXSD_RESVG_CLI", None)
    assert shutil.which("resvg", path=missing_env["PATH"]) is None

    png_routes = json.loads(
        _run_cli(
            [
                "pipeline",
                "routes",
                "drawing.svg",
                *_pipeline_args(SVG_PNG_FORMULA_ID, PNG_FORMAT_ID, svg_cache),
            ],
            cwd=working,
            env=missing_env,
        ).stdout
    )
    assert not png_routes["available"]
    (png_blocked,) = png_routes["blocked"]
    assert [step["transform_id"] for step in png_blocked["steps"]] == [SVG_PNG_TRANSFORM_ID]
    assert png_blocked["remediation"]

    pdf_routes = json.loads(
        _run_cli(
            [
                "pipeline",
                "routes",
                "drawing.svg",
                *_pipeline_args(SVG_PDF_FORMULA_ID, PDF_FORMAT_ID, svg_cache),
            ],
            cwd=working,
            env=missing_env,
        ).stdout
    )
    (pdf_route,) = pdf_routes["available"]
    pdf_out = working / "out" / "pdf-without-resvg.pdf"
    pdf_out.parent.mkdir()
    _run_cli(
        [
            "pipeline",
            "run",
            "drawing.svg",
            *_pipeline_args(SVG_PDF_FORMULA_ID, PDF_FORMAT_ID, svg_cache),
            "--route",
            pdf_route["id"],
            "--output",
            f"pdf={pdf_out}",
        ],
        cwd=working,
        env=missing_env,
    )
    assert_drawing_pdf(pdf_out.read_bytes(), (255, 0, 0))
    assert ambient_path
