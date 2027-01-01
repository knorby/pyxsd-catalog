"""Cross-distribution clean-worker proofs for the installed family catalog.

Each scenario launches the documented ``pyxsd-mcp --no-persist`` console script
through ``uvx`` with the explicit candidate wheels, so the base catalog is
installed beside pyxsd without any backend extra and can never be shadowed by
a released package. The launched environment's ``PATH`` exposes no renderer or
converter executable. Nothing may be installed as a side effect of a tool call,
and a blocked route stays blocked: the clean worker never substitutes another
provider, and trusted-local execution rechecks the same route identity and
refuses it with real setup evidence instead of retrying.

The scenarios fail (never skip) when ``uvx`` is missing: this is the
cross-distribution proof, not an optional smoke test.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

import anyio
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from candidate_wheels import candidate_wheels
from host_channels import PANDOC_CHANNELS, WEASYPRINT_CLI_CHANNELS, host_command, host_instruction

NS = "catalog:pyxsd-catalog"
XHTML_PACKAGE = f"{NS}/format/xhtml-package@1"
XHTML = f"{NS}/format/xhtml@1"
PDF = f"{NS}/format/pdf@1"
DOCX = f"{NS}/format/docx@1"
SVG_PDF_FORMULA = f"{NS}/formula/svg-pdf@1"
XHTML_PDF = f"{NS}/transform/xhtml-pdf@1"
XHTML_PANDOC_AST = f"{NS}/transform/xhtml-pandoc-xml-ast@1"
PANDOC_AST_DOCX = f"{NS}/transform/pandoc-xml-ast-docx@1"
WEASYPRINT_PYTHON = f"{NS}/requirement/weasyprint-python@1"
WEASYPRINT_CLI = f"{NS}/requirement/weasyprint-cli@1"
WEASYPRINT_RUNNER = f"{NS}/requirement/weasyprint-runner@1"
PANDOC_XML = f"{NS}/requirement/pandoc-xml@1"
MARKDOWN_IT = f"{NS}/requirement/markdown-it-python@1"
MARKDOWN_COMMONMARK = f"{NS}/transform/markdown-commonmark@1"
MARKDOWN_GUIDE = (
    "uvx --with 'pyxsd[mcp]' --with 'pyxsd-catalog[markdown-it]' pyxsd-mcp",
    'pip install "pyxsd-catalog[markdown-it]"',
)
# Display-only guidance copied from the requirement records; core renders the
# install channel of the host platform only.
WEASYPRINT_EXTRA_GUIDE = (
    "uvx --with 'pyxsd[mcp]' --with 'pyxsd-catalog[weasyprint]' pyxsd-mcp",
    'pip install "pyxsd-catalog[weasyprint]"',
)
WEASYPRINT_CLI_GUIDE = (
    "Install the WeasyPrint CLI where the executor can find it; "
    "a confinement profile is required before it can be used.",
    'pip install "weasyprint"',
    host_command(WEASYPRINT_CLI_CHANNELS),
    "Download from https://doc.courtbouillon.org/weasyprint/stable/first_steps.html",
)
WEASYPRINT_CLI_MISSING = "weasyprint was not found"
WEASYPRINT_ADAPTER_SUMMARY = (
    "Use a Python environment with WeasyPrint and its native libraries available."
)
PANDOC_GUIDE = (
    "Install Pandoc 3.8 or later as a system executable with the xml reader and writer.",
    host_command(PANDOC_CHANNELS),
    "Download from https://pandoc.org/installing.html",
)
PANDOC_MISSING = "pandoc was not found"
NOT_INSTALLED = "is not installed: install the distribution 'pyxsd-catalog'"
UNVERIFIED = ("unverified", "requires trusted-local execution")
EXTERNAL_EXECUTABLES = ("pandoc", "resvg", "weasyprint")

DOCUMENT = (
    '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Invoice</title>'
    '<link rel="stylesheet" type="text/css" href="styles/invoice.css"/></head>'
    "<body><h1>Invoice INV-42</h1><p>Amount due 336.9</p></body></html>"
)
CSS = "@page { size: 10cm 10cm; margin: 0; }\nbody { color: #1f4e79; }\n"
ARTICLE = '<html xmlns="http://www.w3.org/1999/xhtml"><body><p>Notes</p></body></html>'
FILES = {
    "invoice.xhtml": DOCUMENT,
    "styles/invoice.css": CSS,
    "article.xhtml": ARTICLE,
    "article.md": "# Notes",
}
# (document, source format, target format, transforms, step transports, output)
PDF_ROUTE = ("invoice.xhtml", XHTML_PACKAGE, PDF, (XHTML_PDF,), ("in-process",), "out.pdf")
DOCX_ROUTE = (
    "article.xhtml",
    XHTML,
    DOCX,
    (XHTML_PANDOC_AST, PANDOC_AST_DOCX),
    ("cli", "cli"),
    "out.docx",
)
COMMONMARK_ROUTE = (
    "article.md",
    f"{NS}/format/markdown@1",
    f"{NS}/format/commonmark@1",
    (MARKDOWN_COMMONMARK,),
    ("in-process",),
    "out.commonmark.xml",
)
ROUTES = (PDF_ROUTE, DOCX_ROUTE, COMMONMARK_ROUTE)
# Transports whose requirements the setup report lists for each route.
SETUP_TRANSPORTS = {
    PDF_ROUTE: {"cli", "in-process", "runner"},
    DOCX_ROUTE: {"cli"},
    COMMONMARK_ROUTE: {"in-process"},
}
# (requirement, layer, state, evidence fragment, guidance commands) of every
# declared mode requirement. In the clean worker no provider is loaded:
# executables stay unverified and Python backends are judged from
# distribution metadata alone.
CLEAN_SETUP = {
    PDF_ROUTE: (
        (WEASYPRINT_CLI, "non-python", *UNVERIFIED, WEASYPRINT_CLI_GUIDE),
        (WEASYPRINT_PYTHON, "python", "missing", "extra weasyprint", WEASYPRINT_EXTRA_GUIDE),
        (WEASYPRINT_RUNNER, "python", "missing", "protocol 1", WEASYPRINT_EXTRA_GUIDE),
    ),
    DOCX_ROUTE: (
        (PANDOC_XML, "non-python", *UNVERIFIED, PANDOC_GUIDE),
        (PANDOC_XML, "non-python", *UNVERIFIED, PANDOC_GUIDE),
    ),
    COMMONMARK_ROUTE: ((MARKDOWN_IT, "python", "missing", "extra markdown-it", MARKDOWN_GUIDE),),
}
# The same requirements once trusted-local execution has loaded the providers
# and rechecked them: the missing executable and the missing extra stay blocked.
TRUSTED_SETUP = {
    PDF_ROUTE: (
        (WEASYPRINT_CLI, "non-python", "missing", WEASYPRINT_CLI_MISSING, WEASYPRINT_CLI_GUIDE),
        (
            WEASYPRINT_PYTHON,
            "python",
            "incompatible",
            WEASYPRINT_ADAPTER_SUMMARY,
            WEASYPRINT_EXTRA_GUIDE,
        ),
        (
            WEASYPRINT_RUNNER,
            "python",
            "incompatible",
            WEASYPRINT_ADAPTER_SUMMARY,
            WEASYPRINT_EXTRA_GUIDE,
        ),
    ),
    DOCX_ROUTE: (
        (PANDOC_XML, "non-python", "missing", PANDOC_MISSING, PANDOC_GUIDE),
        (PANDOC_XML, "non-python", "missing", PANDOC_MISSING, PANDOC_GUIDE),
    ),
    COMMONMARK_ROUTE: (
        (MARKDOWN_IT, "python", "incompatible", "Install the markdown-it extra", MARKDOWN_GUIDE),
    ),
}


def _require_uvx() -> str:
    found = shutil.which("uvx")
    assert found is not None, (
        "uvx is required for the cross-distribution launch; install uv "
        "(https://docs.astral.sh/uv/getting-started/installation/) and rerun"
    )
    return found


def _renderer_free_path() -> str:
    """PATH without any directory that provides an external renderer or converter."""
    entries = []
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        provided = entry and any(
            (Path(entry) / name).is_file() and os.access(Path(entry) / name, os.X_OK)
            for name in EXTERNAL_EXECUTABLES
        )
        if not provided:
            entries.append(entry)
    return os.pathsep.join(entries)


def _snapshot(root: Path, *, exclude_pycache: bool = False) -> dict[str, str]:
    result = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            # Lazy bytecode compilation inside the uv archive is not an
            # install; package and metadata files are what must not change.
            if exclude_pycache and "__pycache__" in path.parts:
                continue
            result[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def _fault(run_result) -> dict:
    return run_result.structured_content["data"]["fault"]


def _assert_setup(run_result, route, expected) -> None:
    """Check the core setup report of one blocked run against ``expected``."""
    items = _fault(run_result)["details"]["setup"]["candidates"]
    assert [item["requirement_id"] for item in items] == [item[0] for item in expected], items
    for item, (_, layer, state, evidence, guidance) in zip(items, expected, strict=True):
        assert item["layer"] == layer and item["state"] == state, item
        assert evidence in item["evidence"], item
        assert item["transform_id"] in route[3]
        assert item["transport"] in SETUP_TRANSPORTS[route]
        commands = [instruction["command"] for instruction in item["instructions"]]
        for command in guidance:
            assert command in commands, (command, commands)


@pytest.fixture(scope="session")
def uvx_path() -> str:
    return _require_uvx()


@pytest.fixture(scope="session")
def wheels():
    return candidate_wheels()


@pytest.fixture(scope="session")
def uv_cache_dir(tmp_path_factory):
    return tmp_path_factory.mktemp("pyxsd-uvx-cache")


@pytest.fixture
def launcher(uvx_path, wheels, uv_cache_dir):
    """Launch ``pyxsd-mcp`` or the ``pyxsd`` CLI in a base isolated environment."""
    pyxsd_wheel, catalog_wheel = wheels
    environment = {
        **{key: os.environ[key] for key in ("UV_CONSTRAINT",) if key in os.environ},
        "UV_ISOLATED": "1",
        "UV_CACHE_DIR": str(uv_cache_dir),
        "PATH": _renderer_free_path(),
        "UV_PYTHON": sys.executable,
    }
    if sys.platform == "darwin":
        environment["DYLD_FALLBACK_LIBRARY_PATH"] = "/opt/homebrew/lib:/usr/local/lib"
    prefix = ["--from", f"{pyxsd_wheel}[mcp]", "--with", str(catalog_wheel)]

    def server(cwd: Path, *, backend: str | None = None) -> StdioServerParameters:
        args = [*prefix, "pyxsd-mcp", "--no-persist"]
        if backend is not None:
            args += ["--execution-backend", backend]
        return StdioServerParameters(command=uvx_path, args=args, env=environment, cwd=str(cwd))

    def cli(cwd: Path, *arguments: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [uvx_path, *prefix, "pyxsd", "catalog", *arguments],
            cwd=cwd,
            env=environment,
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )

    return server, cli


async def _workspace(client) -> str:
    created = await client.call_tool("pyxsd_manage_workspace", {"action": "create"})
    assert created.is_error is False, created.structured_content
    workspace = created.structured_content["data"]["id"]
    saved = await client.call_tool(
        "pyxsd_put_files",
        {
            "workspace_id": workspace,
            "files": [{"path": path, "text": text} for path, text in FILES.items()],
        },
    )
    assert saved.is_error is False, saved.structured_content
    return workspace


async def _blocked_route(client, workspace: str, route) -> tuple[dict, dict]:
    """Discover and run one route; return its candidate and the run result."""
    document, source_format, target_format, transforms, transports, output = route
    request = {
        "workspace_id": workspace,
        "document": {"path": document},
        "source_format": source_format,
        "target_format": target_format,
    }
    result = await client.call_tool("pyxsd_pipeline_routes", request)
    assert result.is_error is False, result.structured_content
    routes = result.structured_content["data"]["routes"]
    assert routes["available"] == [] and routes["total_available"] == 0
    assert routes["total_blocked"] == 1 and routes["blocked_truncated"] is False
    (candidate,) = routes["blocked"]
    assert candidate["status"] == "blocked" and candidate["formula_id"] is None
    assert [step["transform_id"] for step in candidate["steps"]] == list(transforms)
    assert candidate["step_transports"] == list(transports)
    assert [probe["provider_id"] for probe in candidate["probes"]] == list(
        dict.fromkeys(step["provider_id"] for step in candidate["steps"])
    )
    for probe in candidate["probes"]:
        assert probe["available"] is False and probe["capabilities"] == []
        assert probe["remediation"]["summary"] == (
            f"provider {probe['provider_id']} {NOT_INSTALLED}, which provides the entry point "
            f"'{probe['remediation']['adapter_id']}' in the group 'pyxsd.providers'"
        )
    run = await client.call_tool(
        "pyxsd_pipeline_run", {**request, "route_id": candidate["id"], "outputs": [output]}
    )
    assert run.is_error and run.structured_content["artifacts"] == []
    fault = _fault(run)
    assert fault["code"] == "route-blocked" and fault["retryable"] is False
    assert candidate["id"] in fault["message"]
    assert fault["details"]["setup"]["formula"] == candidate["id"]
    assert "result" not in run.structured_content["data"]
    return candidate, run


async def _collect(server, cwd: Path, cache: Path, *, backend: str | None = None) -> dict:
    """Exercise every route through one launched server without side effects."""
    outcomes = {}
    async with (
        stdio_client(server(cwd, backend=backend)) as (read, write),
        ClientSession(read, write) as client,
    ):
        with anyio.fail_after(300):
            await client.initialize()
            before_cache = _snapshot(cache, exclude_pycache=True)
            workspace = await _workspace(client)
            for route in ROUTES:
                candidate, run = await _blocked_route(client, workspace, route)
                assert _snapshot(cache, exclude_pycache=True) == before_cache
                outcomes[route] = (candidate, run)
    return outcomes


def _assert_clean_workspace(tmp_path: Path, scenario) -> dict:
    """Run ``scenario`` and prove that neither the workspace nor its parent grew."""
    cwd = tmp_path / "work"
    cwd.mkdir()
    before = (_snapshot(tmp_path), _snapshot(cwd))
    outcomes = anyio.run(scenario)
    assert (_snapshot(tmp_path), _snapshot(cwd)) == before
    return outcomes


def test_clean_worker_blocks_external_providers_without_install(tmp_path, launcher, uv_cache_dir):
    server, _ = launcher
    cwd = tmp_path / "work"

    async def scenario():
        outcomes = await _collect(server, cwd, uv_cache_dir)
        for route, (candidate, run) in outcomes.items():
            # The clean worker repeats the whole discovery remediation as its
            # fault; it loads no provider and adds nothing of its own.
            joined = "; ".join(item["summary"] for item in candidate["remediation"])
            assert _fault(run)["details"]["error"]["remediation"]["summary"] == joined
            assert _fault(run)["message"].endswith(joined)
            _assert_setup(run, route, CLEAN_SETUP[route])
        return {
            route[3][-1]: candidate["remediation"] for route, (candidate, _) in outcomes.items()
        }

    remediations = _assert_clean_workspace(tmp_path, scenario)
    (weasyprint,) = remediations[XHTML_PDF]
    assert weasyprint["adapter_id"] == "weasyprint"
    (provider, executable) = remediations[PANDOC_AST_DOCX]
    assert provider["adapter_id"] == "pandoc"
    # The missing system executable is reported beside its provider.
    assert executable["summary"].startswith(f"{PANDOC_XML}: {PANDOC_MISSING}. Install Pandoc 3.8")
    (markdown_it,) = remediations[MARKDOWN_COMMONMARK]
    assert markdown_it["adapter_id"] == "markdown-it"


def test_clean_worker_trusted_local_refuses_external_routes_without_retry(
    tmp_path, launcher, uv_cache_dir
):
    server, cli = launcher
    cwd = tmp_path / "work"

    async def scenario():
        clean = await _collect(server, cwd, uv_cache_dir)
        trusted = await _collect(server, cwd, uv_cache_dir, backend="trusted-local")
        return clean, trusted

    clean, trusted = _assert_clean_workspace(tmp_path, scenario)
    for route in ROUTES:
        candidate, _ = clean[route]
        trusted_candidate, run = trusted[route]
        # Trusted execution answers with the same route identity and discovery
        # payload as the disabled worker: nothing is substituted or retried.
        assert trusted_candidate == candidate
        _assert_setup(run, route, TRUSTED_SETUP[route])
        summary = _fault(run)["details"]["error"]["remediation"]["summary"]
        if route is PDF_ROUTE:
            assert summary == WEASYPRINT_ADAPTER_SUMMARY
        elif route is DOCX_ROUTE:
            assert summary.startswith("Install Pandoc 3 or later")
        else:
            assert "pyxsd-catalog[markdown-it]" in summary
    assert (
        _fault(clean[DOCX_ROUTE][1])["details"]["error"]["remediation"]["summary"]
        != _fault(trusted[DOCX_ROUTE][1])["details"]["error"]["remediation"]["summary"]
    )
    # CLI parity: the same base environment describes the declared setup and
    # reports the blocked states without fetching or converting anything.
    info = cli(cwd, "info", "--formula", SVG_PDF_FORMULA)
    assert info.returncode == 0, info.stdout + info.stderr
    assert (
        "python/extra catalog:pyxsd-catalog/requirement/weasyprint-python@1 declared" in info.stdout
    )
    assert "uvx: " + WEASYPRINT_EXTRA_GUIDE[0] in info.stdout
    check = cli(cwd, "check", "--formula", SVG_PDF_FORMULA)
    assert check.returncode == 1, check.stdout + check.stderr
    assert (
        "python/extra catalog:pyxsd-catalog/requirement/weasyprint-python@1 incompatible"
        in check.stdout
    )
    assert "catalog:pyxsd-catalog/provider/weasyprint@1 incompatible" in check.stdout
    assert "catalog:pyxsd-catalog/transform/xhtml-pdf@1 (in-process) blocked" in check.stdout
    assert WEASYPRINT_ADAPTER_SUMMARY in check.stdout
    assert host_instruction(WEASYPRINT_CLI_CHANNELS) in check.stdout
    assert _snapshot(cwd) == {}, "the CLI reports wrote into the workspace"
