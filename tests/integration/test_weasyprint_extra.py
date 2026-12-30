"""Real ``uvx`` launch of the catalog with the WeasyPrint backend extra.

The candidate wheels are installed into a fresh isolated tool environment by
``uvx --from <core>[mcp] --with <catalog>[weasyprint]``. The launched MCP
server fetches the pinned SVG archive explicitly, discovers the ``svg-pdf``
formula route, and renders a PDF in-process through the extra's real
WeasyPrint installation. Nothing is installed by a tool call, and the
ordinary base-wheel clean-worker proof stays dependency-free.
"""

from __future__ import annotations

import base64
import hashlib
import os
import shutil
import sys
from pathlib import Path

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from candidate_wheels import candidate_wheels

NS = "catalog:pyxsd-catalog"
SVG_FORMAT = f"{NS}/format/svg@1"
PDF_FORMAT = f"{NS}/format/pdf@1"
SVG_PDF_FORMULA = f"{NS}/formula/svg-pdf@1"
RESOURCE = f"{NS}/resource/svg-tiny-1.2@2008-12-22"
SVG_XHTML = f"{NS}/transform/svg-xhtml-package@1"
XHTML_PDF = f"{NS}/transform/xhtml-pdf@1"
WEASY_PROVIDER = f"{NS}/provider/weasyprint@1"
TRUST_VALUE = "pyxsd-catalog:svg@1=pyxsd_catalog.svg.extensions:svg_extensions"
ARCHIVE_SHA256 = "658fc2ba70f56bc342276f229473944f2b0780e8cf0af41564b685261c22ae52"
DRAWING = """<svg xmlns="http://www.w3.org/2000/svg" width="120" height="80">
  <rect id="plate" x="4" y="4" width="40" height="32" fill="#ff0000"/>
  <circle id="dot" cx="90" cy="40" r="12" fill="#0000ff"/>
</svg>
"""


def _require_uvx() -> str:
    found = shutil.which("uvx")
    assert found is not None, "uvx is required for the real launched WeasyPrint extra proof"
    return found


def _snapshot(root: Path, *, exclude_pycache: bool = False) -> dict[str, str]:
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file() and not (exclude_pycache and "__pycache__" in path.parts)
    }


async def _call(client: ClientSession, name: str, arguments: dict) -> dict:
    result = await client.call_tool(name, arguments)
    assert result.structured_content is not None, (name, result)
    assert result.is_error is False, (name, result.structured_content)
    return result.structured_content


def test_uvx_weasyprint_extra_trusted_local_in_process_pdf(tmp_path):
    uvx = _require_uvx()
    core_wheel, catalog_wheel = candidate_wheels()
    cache = tmp_path / "uv-cache"
    cache.mkdir()
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    env = {
        **{key: os.environ[key] for key in ("UV_CONSTRAINT",) if key in os.environ},
        "UV_ISOLATED": "1",
        "UV_CACHE_DIR": str(cache),
        "PATH": os.environ["PATH"],
        "UV_PYTHON": sys.executable,
        "HOME": str(home),
    }
    if sys.platform == "darwin":
        env["DYLD_FALLBACK_LIBRARY_PATH"] = "/opt/homebrew/lib:/usr/local/lib"
    args = [
        "--refresh",
        "--from",
        f"{core_wheel}[mcp]",
        "--with",
        f"{catalog_wheel}[weasyprint]",
        "pyxsd-mcp",
        "--no-persist",
        "--execution-backend",
        "trusted-local",
        "--trust-extension",
        TRUST_VALUE,
        "--provider-env",
        f"{WEASY_PROVIDER}=PATH",
    ]

    async def scenario() -> None:
        parameters = StdioServerParameters(command=uvx, args=args, env=env, cwd=str(cwd))
        async with (
            stdio_client(parameters) as (read, write),
            ClientSession(read, write) as client,
        ):
            with anyio.fail_after(300):
                await client.initialize()
                before_cache = _snapshot(cache, exclude_pycache=True)
                created = await _call(client, "pyxsd_manage_workspace", {"action": "create"})
                workspace = created["data"]["id"]
                await _call(
                    client,
                    "pyxsd_put_files",
                    {
                        "workspace_id": workspace,
                        "files": [{"path": "drawing.svg", "text": DRAWING}],
                    },
                )
                common = {
                    "workspace_id": workspace,
                    "document": {"path": "drawing.svg"},
                    "source_format": SVG_FORMAT,
                    "target_format": PDF_FORMAT,
                    "formula": SVG_PDF_FORMULA,
                }
                pre = await _call(client, "pyxsd_pipeline_routes", common)
                routes = pre["data"]["routes"]
                assert routes["available"] == [] and routes["blocked"]
                fetched = await _call(
                    client,
                    "pyxsd_catalog_fetch",
                    {"workspace_id": workspace, "refs": [RESOURCE], "allow_network": True},
                )
                assert fetched["data"]["fetched"][0]["sha256"] == ARCHIVE_SHA256
                listed = await _call(client, "pyxsd_pipeline_routes", common)
                routes = listed["data"]["routes"]
                candidates = list(routes["available"]) + list(routes["blocked"])
                matches = [item for item in candidates if item["formula_id"] == SVG_PDF_FORMULA]
                assert matches, routes
                (candidate,) = matches
                assert [step["transform_id"] for step in candidate["steps"]] == [
                    SVG_XHTML,
                    XHTML_PDF,
                ]
                assert candidate["step_transports"] == ["in-process", "in-process"]
                run = await _call(
                    client,
                    "pyxsd_pipeline_run",
                    {**common, "route_id": candidate["id"], "outputs": ["drawing.pdf"]},
                )
                provenance = run["data"]["result"]["provenance"]
                assert provenance["transport"] == "in-process"
                assert provenance["step_transports"] == ["in-process", "in-process"]
                (artifact,) = run["artifacts"]
                assert artifact["media_type"] == "application/pdf"
                read = await _call(client, "pyxsd_read_artifact", {"artifact_id": artifact["id"]})
                content = base64.b64decode(read["data"]["data"])
                assert content.startswith(b"%PDF") and len(content) > 500
                assert artifact["digest"] == hashlib.sha256(content).hexdigest()
                lowered = content.lower()
                assert b"pyxsd" not in lowered and b"weasyprint" not in lowered
                assert b"producer" not in lowered
                assert _snapshot(cache, exclude_pycache=True) == before_cache

    anyio.run(scenario)
    assert _snapshot(cwd) == {}
