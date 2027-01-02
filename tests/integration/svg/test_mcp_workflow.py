"""MCP workflow for the installed SVG catalog across execution backends.

Each scenario launches the documented ``pyxsd.mcp`` stdio server in a fresh
isolated interpreter. The trusted-local session fetches the pinned archive
explicitly, runs discovered PNG and PDF formula routes, invokes SVG geometry
operations, validates cycle rules in every mode, retains report artifacts,
locks the selected transform chain, and explains findings after workspace
release. Disabled and ungranted sessions stay blocked with truthful faults and
no artifacts, never substituting or retrying through another provider.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from workflow_support import (
    ARCHIVE_SHA256,
    AREA_OP,
    CYCLE_DRAWING,
    DRAWING,
    INNER_RECTS_SELECT,
    PDF_FORMAT_ID,
    PLATE_PATH,
    PNG_FORMAT_ID,
    POINT_OP,
    RESOURCE_ID,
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
    shared_svg_cache,
)

from pyxsd.catalog import Catalog, ResourceCache, ResourceLimits, VerifiedResourceStore

pytestmark = pytest.mark.ci_group_b

SOURCE_BYTES = 80 * 1024 * 1024
DRIVER_PATH = "REC-SVGTiny12-20081222/relaxng/Tiny-1.2.rng"
SERVER_TIMEOUT = 300


@pytest.fixture(scope="module")
def svg_cache() -> Path:
    return shared_svg_cache()


def _server_env(work: Path) -> dict[str, str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in {"PYTHONPATH", "PYTHONHOME", "UV_CONSTRAINT"}
    }
    (work / "home").mkdir(parents=True, exist_ok=True)
    (work / "tmp").mkdir(parents=True, exist_ok=True)
    tools = work / "tools"
    tools.mkdir(exist_ok=True)
    entries = [str(Path(sys.executable).parent), str(tools)]
    for tool in ("resvg", "weasyprint"):
        found = os.environ.get(f"PYXSD_{tool.upper()}_CLI") or shutil.which(tool)
        if not found:
            sibling = Path(sys.executable).with_name(tool)
            found = str(sibling) if sibling.is_file() else None
        if found:
            resolved = Path(found).resolve()
            env[f"PYXSD_{tool.upper()}_CLI"] = str(resolved)
            link = tools / tool
            if not link.exists():
                link.symlink_to(resolved)
    entries.extend(os.environ.get("PATH", "").split(os.pathsep))
    env["PATH"] = os.pathsep.join(dict.fromkeys(entry for entry in entries if entry))
    env["HOME"] = str(work / "home")
    env["TMPDIR"] = str(work / "tmp")
    if sys.platform == "darwin":
        env["DYLD_FALLBACK_LIBRARY_PATH"] = os.environ.get(
            "DYLD_FALLBACK_LIBRARY_PATH", "/opt/homebrew/lib:/usr/local/lib"
        )
    return env


def _params(
    work: Path,
    *,
    backend: str,
    label: str,
    trusts: tuple[str, ...] = (),
) -> StdioServerParameters:
    cwd = work / f"mcp-cwd-{label}"
    cwd.mkdir(parents=True, exist_ok=True)
    args = [
        "-I",
        "-m",
        "pyxsd.mcp",
        "--no-persist",
        "--execution-backend",
        backend,
    ]
    for trust in trusts:
        args += ["--trust-extension", trust]
    return StdioServerParameters(
        command=sys.executable, args=args, env=_server_env(work), cwd=str(cwd)
    )


def _workspace_files() -> list[dict[str, str]]:
    return [
        {"path": "drawing.svg", "text": DRAWING.decode("ascii")},
        {"path": "cycle.svg", "text": CYCLE_DRAWING.decode("ascii")},
    ]


def _snapshot(root: Path) -> dict[str, str]:
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


async def _call(client: ClientSession, name: str, args: dict, *, ok: bool = True):
    result = await client.call_tool(name, args)
    assert result.structured_content is not None, (name, result)
    if ok:
        assert result.is_error is False, (name, result.structured_content)
    return result, result.structured_content


async def _put_files(client: ClientSession, workspace: str, files: list[dict[str, str]]) -> None:
    await _call(client, "pyxsd_put_files", {"workspace_id": workspace, "files": files})


def _route_request(workspace: str, *, target: str, formula: str) -> dict:
    return {
        "workspace_id": workspace,
        "document": {"path": "drawing.svg"},
        "source_format": SVG_FORMAT_ID,
        "target_format": target,
        "formula": formula,
    }


def _assert_png_and_pdf(renders: dict[str, dict]) -> None:
    png = renders["png"]
    assert png["artifact_media_type"] == png["output_media_type"] == "image/png"
    assert png["sha256"] == hashlib.sha256(png["content"]).hexdigest()
    assert_drawing_png(png["content"], (255, 0, 0, 255))
    pdf = renders["pdf"]
    assert pdf["artifact_media_type"] == pdf["output_media_type"] == "application/pdf"
    assert pdf["sha256"] == hashlib.sha256(pdf["content"]).hexdigest()
    assert_drawing_pdf(pdf["content"], (255, 0, 0))


async def _render_job(client: ClientSession, workspace: str, job: str) -> dict:
    target, formula, transforms, transports = {
        "png": (PNG_FORMAT_ID, SVG_PNG_FORMULA_ID, [SVG_PNG_TRANSFORM_ID], ["cli"]),
        "pdf": (
            PDF_FORMAT_ID,
            SVG_PDF_FORMULA_ID,
            [SVG_XHTML_TRANSFORM_ID, XHTML_PDF_TRANSFORM_ID],
            ["in-process", "in-process"],
        ),
    }[job]
    request = _route_request(workspace, target=target, formula=formula)
    _, listed = await _call(client, "pyxsd_pipeline_routes", request)
    routes = listed["data"]["routes"]
    candidates = list(routes["available"]) + list(routes["blocked"])
    assert candidates, routes
    (candidate,) = [item for item in candidates if item["formula_id"] == formula]
    assert [step["transform_id"] for step in candidate["steps"]] == transforms
    _, ran = await _call(
        client,
        "pyxsd_pipeline_run",
        {**request, "route_id": candidate["id"], "outputs": [f"drawing.{job}"]},
    )
    assert ran["data"]["result"]["validity"] == "valid"
    provenance = ran["data"]["result"]["provenance"]
    assert provenance["route_id"] == candidate["id"]
    assert provenance["formula_id"] == formula
    assert provenance["transform_ids"] == transforms
    assert provenance["step_transports"] == transports
    assert "implementation_id" not in provenance
    (artifact,) = ran["artifacts"]
    (output,) = ran["data"]["outputs"]
    assert output["id"] == artifact["id"] and output["digest"] == artifact["digest"]
    _, read_back = await _call(client, "pyxsd_read_artifact", {"artifact_id": artifact["id"]})
    content = base64.b64decode(read_back["data"]["data"])
    resource = await client.read_resource(f"pyxsd://artifacts/{artifact['id']}")
    assert resource.contents and resource.contents[0].blob
    assert base64.b64decode(resource.contents[0].blob) == content
    digest = hashlib.sha256(content).hexdigest()
    assert digest == artifact["digest"] == read_back["data"]["digest"]
    return {
        "candidate_id": candidate["id"],
        "route_id": provenance["route_id"],
        "formula_id": provenance["formula_id"],
        "transform_ids": list(provenance["transform_ids"]),
        "artifact_media_type": artifact["media_type"],
        "output_media_type": output["media_type"],
        "sha256": digest,
        "content": content,
        "artifact_path": Path(artifact["path"]),
    }


def test_trusted_local_workflow_fetches_renders_operations_validates_and_locks(svg_cache, tmp_path):
    work = tmp_path / "mcp"
    work.mkdir()
    server_tmp = work / "tmp"

    store = VerifiedResourceStore(
        ResourceCache(svg_cache), ResourceLimits(source_bytes=SOURCE_BYTES)
    )
    record = Catalog.discover().get(RESOURCE_ID)
    view = store.cached(record, provenance=record.provenance, authorize=lambda _r, _o: None)
    assert view is not None and view.archive is not None
    rng_files = [
        {"path": name, "text": view.archive.read_member(name).read_bytes().decode("utf-8")}
        for name in sorted(view.archive.entry_names)
        if name.endswith(".rng")
    ]
    assert len(rng_files) == 40 and DRIVER_PATH in {item["path"] for item in rng_files}

    async def scenario() -> None:
        params = _params(work, backend="trusted-local", label="trusted", trusts=(TRUST_VALUE,))
        async with (
            stdio_client(params) as (read, write),
            ClientSession(read, write) as client,
            asyncio.timeout(SERVER_TIMEOUT),
        ):
            await client.initialize()
            _, described = await _call(client, "pyxsd_describe_operations", {"target": SCHEMA_ID})
            assert any(op["name"] == "area" for op in described["data"]["operations"])
            assert {rule["local_id"] for rule in described["data"]["rules"]} >= {
                "negative-dimensions",
                "circular-use",
            }

            _, created = await _call(client, "pyxsd_manage_workspace", {"action": "create"})
            workspace = created["data"]["id"]
            await _put_files(client, workspace, _workspace_files())

            # Pretreatment: a fresh session cache has no archive and lists remediation.
            pre = _route_request(workspace, target=PNG_FORMAT_ID, formula=SVG_PNG_FORMULA_ID)
            _, pre_routes = await _call(
                client,
                "pyxsd_pipeline_routes",
                {**pre, "extension_validation": "off", "operations": "off"},
            )
            listed = pre_routes["data"]["routes"]
            assert listed["available"] == [] and listed["blocked"]
            assert listed["blocked"][0]["remediation"]

            _, fetched = await _call(
                client,
                "pyxsd_catalog_fetch",
                {"workspace_id": workspace, "refs": [RESOURCE_ID], "allow_network": True},
            )
            assert fetched["data"]["fetched"][0]["sha256"] == ARCHIVE_SHA256
            _, verified = await _call(
                client, "pyxsd_catalog_verify", {"workspace_id": workspace, "refs": [RESOURCE_ID]}
            )
            assert verified["data"]["verified"][0]["sha256"] == ARCHIVE_SHA256

            renders = {
                "png": await _render_job(client, workspace, "png"),
                "pdf": await _render_job(client, workspace, "pdf"),
            }
            _assert_png_and_pdf(renders)
            for render in renders.values():
                assert render["artifact_path"].resolve().is_relative_to(server_tmp.resolve()), (
                    "MCP artifacts are retained in the server's private store, not user cwd"
                )

            _, doc_desc = await _call(
                client,
                "pyxsd_describe_operations",
                {
                    "workspace_id": workspace,
                    "target": SCHEMA_ID,
                    "document": {"path": "drawing.svg"},
                    "select": INNER_RECTS_SELECT,
                },
            )
            assert any(
                operation["name"] == "contains_point"
                for operation in doc_desc["data"]["operations"]
            )
            _, called = await _call(
                client,
                "pyxsd_call_operation",
                {
                    "workspace_id": workspace,
                    "target": SCHEMA_ID,
                    "document": {"path": "drawing.svg"},
                    "operation_id": POINT_OP,
                    "arguments": {"x": 10, "y": 50},
                    "select": INNER_RECTS_SELECT,
                    "many": True,
                },
            )
            items = called["data"]["items"]
            assert [item["value"] for item in items] == [True, False]
            assert [item["location"]["path"][-1]["index"] for item in items] == [1, 2]

            expected_verdicts = {
                "report": (True, False, True),
                "enforce": (True, False, False),
                "off": (True, None, True),
            }
            report_ref = None
            report_offset = 0
            report_location = None
            for mode in ("report", "enforce", "off"):
                _, validated = await _call(
                    client,
                    "pyxsd_validate_document",
                    {
                        "workspace_id": workspace,
                        "document": {"path": "cycle.svg"},
                        "target": SCHEMA_ID,
                        "extension_validation": mode,
                        "operations": "auto" if mode == "report" else "off",
                    },
                )
                data = validated["data"]
                assert (
                    data["base_valid"],
                    data["rules_valid"],
                    data["effective_valid"],
                ) == expected_verdicts[mode]
                extension = data["extension"]
                if mode == "report":
                    report_ref = extension["report"]
                    assert report_ref is not None
                    issues = extension.get("issues") or []
                    if not issues:
                        _, paged = await _call(
                            client,
                            "pyxsd_validate_document",
                            {
                                "workspace_id": workspace,
                                "document": {"path": "cycle.svg"},
                                "target": SCHEMA_ID,
                                "extension_validation": "report",
                                "operations": "auto",
                                "page": {"limit": 10},
                            },
                        )
                        issues = paged["data"]["extension"]["issues"]
                    issue = next(item for item in issues if item["code"] == "circular-use")
                    report_offset = extension.get("offset", 0)
                    report_location = issue["location"]
                    assert issue["details"]["chain"] == ["#a", "#b", "#a"]
                    assert (
                        issue["location"]["attribute"] == "{" + "http://www.w3.org/1999/xlink}href"
                    )
                elif mode == "enforce":
                    assert data["rules_valid"] is False and extension["rules_valid"] is False
                else:
                    assert data["rules_valid"] is None and extension["status"] == "disabled"

            _, batch = await _call(
                client,
                "pyxsd_validate_documents",
                {
                    "workspace_id": workspace,
                    "target": SCHEMA_ID,
                    "documents": [
                        {"document": {"path": "cycle.svg"}},
                        {"document": {"path": "drawing.svg"}},
                    ],
                    "extension_validation": "report",
                    "operations": "off",
                },
            )
            results = batch["data"]["results"]
            assert len(results) == 2
            assert [item["rules_valid"] for item in results] == [False, True]

            cycle_request = {
                "workspace_id": workspace,
                "document": {"path": "cycle.svg"},
                "source_format": SVG_FORMAT_ID,
                "target_format": PNG_FORMAT_ID,
                "formula": SVG_PNG_FORMULA_ID,
                "extension_validation": "enforce",
                "operations": "auto",
            }
            _, cycle_routes = await _call(client, "pyxsd_pipeline_routes", cycle_request)
            candidates = list(cycle_routes["data"]["routes"]["available"]) + list(
                cycle_routes["data"]["routes"]["blocked"]
            )
            assert candidates
            _, before = await _call(client, "pyxsd_list_artifacts", {})
            before_ids = {item["id"] for item in before["data"]["artifacts"]}
            failed_result, failed = await _call(
                client,
                "pyxsd_pipeline_run",
                {**cycle_request, "route_id": candidates[0]["id"], "outputs": ["blocked.png"]},
            )
            _, after = await _call(client, "pyxsd_list_artifacts", {})
            after_ids = {item["id"] for item in after["data"]["artifacts"]}
            assert not failed_result.is_error
            assert failed["data"]["result"]["validity"] == "invalid"
            assert failed["artifacts"] == [] and before_ids == after_ids
            actions = {action["node_id"]: action for action in failed["data"]["result"]["actions"]}
            assert actions["route.transform.0"]["status"] != "executed"
            assert not actions["route.transform.0"]["attempts"]

            _, locked = await _call(
                client,
                "pyxsd_catalog_lock",
                {
                    "workspace_id": workspace,
                    "action": "create",
                    "formula": SVG_PNG_FORMULA_ID,
                    "transform_ids": [SVG_PNG_TRANSFORM_ID],
                },
            )
            lock_json = locked["data"]["lock_json"]
            lock_document = json.loads(lock_json) if isinstance(lock_json, str) else lock_json
            assert lock_document["lock_version"] == 1
            assert lock_document["records"]["transforms"] == [SVG_PNG_TRANSFORM_ID]
            assert "resvg-cli" in json.dumps(lock_document)
            _, verified_lock = await _call(
                client,
                "pyxsd_catalog_lock",
                {
                    "workspace_id": workspace,
                    "action": "verify",
                    "formula": SVG_PNG_FORMULA_ID,
                    "transform_ids": [SVG_PNG_TRANSFORM_ID],
                    "lock_json": lock_json,
                },
            )
            assert verified_lock["data"]["changes"] == []

            await _call(
                client, "pyxsd_manage_workspace", {"action": "release", "workspace_id": workspace}
            )
            _, explained = await _call(
                client,
                "pyxsd_explain_issue",
                {"code": "circular-use", "report": report_ref, "issue_index": report_offset},
            )
            explained_data = explained["data"]
            assert explained_data["issue"]["details"]["chain"] == ["#a", "#b", "#a"]
            assert explained_data["issue"]["details"]["link"].endswith("#UseElement")
            query_location = report_location

            _, fresh = await _call(client, "pyxsd_manage_workspace", {"action": "create"})
            fresh_workspace = fresh["data"]["id"]
            await _put_files(
                client,
                fresh_workspace,
                [
                    {"path": "cycle.svg", "text": CYCLE_DRAWING.decode("ascii")},
                    *rng_files,
                ],
            )
            _, queried = await _call(
                client,
                "pyxsd_query_document",
                {
                    "workspace_id": fresh_workspace,
                    "document": {"path": "cycle.svg"},
                    "schema_ref": {"source": {"path": DRIVER_PATH}, "format": "relax-ng"},
                    "location": query_location,
                },
            )
            query_data = queried["data"]
            assert query_data["location_status"] == "attribute"
            (result,) = query_data["results"]
            assert result["attribute"]["value"] == "#a"
            assert result["location"]["path"] == query_location["path"]

        # Artifacts stayed under the server's private temporary store, never the cwd.
        cwd = work / "mcp-cwd-trusted"
        assert list(cwd.iterdir()) == []
        assert server_tmp.exists()

    asyncio.run(scenario())


def test_disabled_backend_blocks_operations_and_routes_without_trusted_retry(svg_cache, tmp_path):
    work = tmp_path / "mcp"
    work.mkdir()

    async def scenario() -> None:
        params = _params(work, backend="disabled", label="disabled", trusts=(TRUST_VALUE,))
        cwd = work / "mcp-cwd-disabled"
        before = _snapshot(cwd)
        async with (
            stdio_client(params) as (read, write),
            ClientSession(read, write) as client,
            asyncio.timeout(SERVER_TIMEOUT),
        ):
            await client.initialize()
            _, described = await _call(client, "pyxsd_describe_operations", {"target": SCHEMA_ID})
            assert any(op["name"] == "area" for op in described["data"]["operations"])
            _, created = await _call(client, "pyxsd_manage_workspace", {"action": "create"})
            workspace = created["data"]["id"]
            await _put_files(client, workspace, _workspace_files())

            _, called = await _call(
                client,
                "pyxsd_call_operation",
                {
                    "workspace_id": workspace,
                    "target": SCHEMA_ID,
                    "document": {"path": "drawing.svg"},
                    "operation_id": AREA_OP,
                    "select": PLATE_PATH,
                },
                ok=False,
            )
            assert called["artifacts"] == []
            assert called["data"]["fault"]["code"] == "execution_unavailable"

            run_codes = []
            remediations = []
            for target, formula in (
                (PNG_FORMAT_ID, SVG_PNG_FORMULA_ID),
                (PDF_FORMAT_ID, SVG_PDF_FORMULA_ID),
            ):
                request = _route_request(workspace, target=target, formula=formula)
                _, routes = await _call(client, "pyxsd_pipeline_routes", request)
                candidates = list(routes["data"]["routes"]["available"]) + list(
                    routes["data"]["routes"]["blocked"]
                )
                assert candidates
                _, run = await _call(
                    client,
                    "pyxsd_pipeline_run",
                    {**request, "route_id": candidates[0]["id"], "outputs": ["blocked.out"]},
                    ok=False,
                )
                assert run["artifacts"] == []
                fault = run["data"]["fault"]
                run_codes.append(fault["code"])
                remediations.append(
                    bool(
                        fault["details"].get("error", {}).get("remediation")
                        or fault["details"].get("remediation")
                    )
                )
            assert run_codes == ["route-blocked", "route-blocked"]
            assert all(remediations)
            _, artifacts = await _call(client, "pyxsd_list_artifacts", {})
            assert artifacts["data"]["artifacts"] == []
        assert _snapshot(cwd) == before

    asyncio.run(scenario())


def test_trusted_local_without_host_grant_reports_extension_blocked(svg_cache, tmp_path):
    work = tmp_path / "mcp"
    work.mkdir()

    async def scenario() -> None:
        params = _params(work, backend="trusted-local", label="ungranted")
        cwd = work / "mcp-cwd-ungranted"
        before = _snapshot(cwd)
        async with (
            stdio_client(params) as (read, write),
            ClientSession(read, write) as client,
            asyncio.timeout(SERVER_TIMEOUT),
        ):
            await client.initialize()
            _, created = await _call(client, "pyxsd_manage_workspace", {"action": "create"})
            workspace = created["data"]["id"]
            await _put_files(client, workspace, _workspace_files())

            _, called = await _call(
                client,
                "pyxsd_call_operation",
                {
                    "workspace_id": workspace,
                    "target": SCHEMA_ID,
                    "document": {"path": "cycle.svg"},
                    "operation_id": AREA_OP,
                    "select": PLATE_PATH,
                },
                ok=False,
            )
            assert called["artifacts"] == []
            fault = called["data"]["fault"]
            assert fault["code"] == "extension_blocked", fault
            assert fault["details"].get("remediation") or "grant" in fault["message"]

            request = {
                "workspace_id": workspace,
                "document": {"path": "cycle.svg"},
                "source_format": SVG_FORMAT_ID,
                "target_format": PNG_FORMAT_ID,
                "formula": SVG_PNG_FORMULA_ID,
                "extension_validation": "enforce",
                "operations": "auto",
            }
            routes_result, routes_error = await _call(
                client, "pyxsd_pipeline_routes", request, ok=False
            )
            assert routes_result.is_error and routes_error["artifacts"] == []
            assert "blocked: no matching host grant" in routes_error["data"]["fault"]["message"]

            # Planning and running without extension behavior stays possible offline,
            # but the ungranted extension policy never silently falls back to it.
            _, bare = await _call(
                client,
                "pyxsd_pipeline_routes",
                {
                    **request,
                    "extension_validation": "off",
                    "operations": "off",
                },
            )
            routes = bare["data"]["routes"]
            candidates = list(routes["available"]) + list(routes["blocked"])
            assert candidates and bare["artifacts"] == []
            _, bare_run = await _call(
                client,
                "pyxsd_pipeline_run",
                {
                    **request,
                    "extension_validation": "off",
                    "operations": "off",
                    "route_id": candidates[0]["id"],
                    "outputs": ["u.png"],
                },
                ok=False,
            )
            assert bare_run["artifacts"] == []
            assert bare_run["data"]["fault"]["code"] in {"route-blocked", "resource-denied"}

            # Content acquisition is allowed without an extension grant;
            # standards-only validation then succeeds with rules off.
            await _call(
                client,
                "pyxsd_catalog_fetch",
                {"workspace_id": workspace, "refs": [RESOURCE_ID], "allow_network": True},
            )
            _, standards = await _call(
                client,
                "pyxsd_validate_document",
                {
                    "workspace_id": workspace,
                    "document": {"path": "cycle.svg"},
                    "target": SCHEMA_ID,
                    "extension_validation": "off",
                    "operations": "off",
                },
            )
            data = standards["data"]
            assert data["base_valid"] is True and data["rules_valid"] is None
        assert _snapshot(cwd) == before

    asyncio.run(scenario())
