"""Installed-client SVG workflow proofs from explicit candidate wheels.

The module runs in three harness modes. Its metadata-discovery node runs in
the dependency-free lazy-base gate: discovering the installed catalog and
preflighting both SVG formulas imports no supplier, renderer, or extra and
starts no process, network connection, or cache write. Its clean-worker nodes
run with only the base wheels and no renderer executable: SVG metadata still
works, offline compilation fails closed, and a disabled MCP worker blocks SVG
operations and routes without installing anything or retrying through a
trusted backend. The installed-wheels proof builds a private distribution
wheel from source, installs it beside both candidate wheels, and exercises the
private binding collections and operations through the Python, CLI, and MCP
surfaces.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from workflow_support import (
    ARCHIVE_SHA256,
    AREA_OP,
    CYCLE_DRAWING,
    DRAWING,
    PLATE_PATH,
    PNG_FORMAT_ID,
    RESOURCE_ID,
    SCHEMA_ID,
    SVG_FORMAT_ID,
    SVG_PDF_FORMULA_ID,
    SVG_PNG_FORMULA_ID,
    SVG_PNG_TRANSFORM_ID,
    SVG_XHTML_TRANSFORM_ID,
    TRUST_VALUE,
    XHTML_PDF_TRANSFORM_ID,
    shared_svg_cache,
)

from candidate_wheels import candidate_wheels
from pyxsd import HttpClientTransport
from pyxsd.catalog import Catalog, resolve_formula

ROOT = Path(__file__).resolve().parents[3]
NS = "catalog:pyxsd-catalog"
LAB_COLLECTION = "example.lab:geometry@1"
LAB_RULES_COLLECTION = "example.lab:svg-rules@1"
LAB_GEO_ENTRY = "pyxsd_svg_lab.extensions:geometry_extensions"
LAB_RULES_ENTRY = "pyxsd_svg_lab.extensions:svg_rules_extensions"
LAB_GEO_TRUST = f"{LAB_COLLECTION}={LAB_GEO_ENTRY}"
LAB_RULES_TRUST = f"{LAB_RULES_COLLECTION}={LAB_RULES_ENTRY}"
LAB_PERIMETER_OP = f"{LAB_COLLECTION}#operation:direct:perimeter"
SVG_GRANT_KEY = TRUST_VALUE.split("=", 1)[0]
SVG_GRANT_ENTRY = TRUST_VALUE.split("=", 1)[1]
LAB_DIST = "pyxsd-svg-lab"
LAB_SOURCE = f"installed:{LAB_DIST}:lab:lab/catalog"


def test_lazy_base_svg_metadata_discovery(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Dependency-free discovery: no process, network, renderer or geometry import."""
    import importlib.metadata

    import pyxsd.providers.local as local_mod

    isolated = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            """
import sys
from pyxsd.catalog import Catalog, FormulaPreflight, ResourceCache, VerifiedResourceStore
catalog = Catalog.discover()
catalog.methods_for("catalog:pyxsd-catalog/schema/svg-tiny-1.2@1")
store = VerifiedResourceStore(ResourceCache(sys.argv[1]))
for name in ("svg-png", "svg-pdf"):
    assert FormulaPreflight(catalog, store).describe(f"catalog:pyxsd-catalog/formula/{name}@1").candidates
for prefix in ("pyxsd_catalog.svg.geometry", "pyxsd_catalog.svg.extensions",
               "pyxsd_catalog.svg.publication", "pyxsd_catalog.svg.adapters",
               "weasyprint", "reportlab", "html5lib", "mcp"):
    assert not any(name == prefix or name.startswith(prefix + ".") for name in sys.modules), prefix
""",
            str(tmp_path / "isolated-cache"),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert isolated.returncode == 0, isolated.stdout + isolated.stderr
    assert not any(path.is_file() for path in (tmp_path / "isolated-cache").rglob("*"))

    def forbidden(*args, **kwargs):
        raise AssertionError("SVG metadata inspection spawned a process or used network")

    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(local_mod, "run_local", forbidden)
    monkeypatch.setattr(HttpClientTransport, "fetch", forbidden)
    monkeypatch.setattr("socket.getaddrinfo", forbidden)

    before_modules = set(sys.modules)
    catalog = Catalog.discover()
    assert LAB_SOURCE not in catalog.sources
    methods = catalog.methods_for(SCHEMA_ID)
    assert {rule.local_id for rule in methods.rules} >= {"negative-dimensions", "circular-use"}
    assert {spec.name for spec in methods.operations} >= {
        "area",
        "contains_point",
        "local_bounds",
        "path_data",
        "point_at_length",
        "total_length",
    }
    for identifier in (
        SCHEMA_ID,
        RESOURCE_ID,
        SVG_PNG_FORMULA_ID,
        SVG_PDF_FORMULA_ID,
        SVG_PNG_TRANSFORM_ID,
        SVG_XHTML_TRANSFORM_ID,
        XHTML_PDF_TRANSFORM_ID,
    ):
        assert catalog.get(identifier) is not None
    resolved = resolve_formula(catalog, SVG_PNG_FORMULA_ID)
    assert resolved.profile is not None and str(resolved.profile.id).endswith(
        "/profile/svg-tiny-1.2@1"
    )
    assert resolve_formula(catalog, SVG_PDF_FORMULA_ID).profile is not None
    from pyxsd.catalog import FormulaPreflight, ResourceCache, VerifiedResourceStore

    cache = tmp_path / "lazy-svg-cache"
    preflight = FormulaPreflight(catalog, VerifiedResourceStore(ResourceCache(cache)))
    assert preflight.describe(SVG_PNG_FORMULA_ID).candidates
    assert preflight.describe(SVG_PDF_FORMULA_ID).candidates
    assert not cache.exists() or not any(path.is_file() for path in cache.rglob("*"))

    new_modules = set(sys.modules) - before_modules
    for prefix in (
        "pyxsd_catalog.svg.geometry",
        "pyxsd_catalog.svg.extensions",
        "pyxsd_catalog.svg.publication",
        "pyxsd_catalog.svg.adapters",
        "weasyprint",
        "reportlab",
        "html5lib",
        "mcp",
    ):
        assert not any(
            module == prefix or module.startswith(f"{prefix}.") for module in new_modules
        ), (
            prefix,
            sorted(module for module in new_modules if module.startswith(prefix)),
        )
    # Base wheel imports cleanly and exposes its distribution metadata without extras.
    assert importlib.metadata.distribution("pyxsd-catalog").version
    from pyxsd_catalog.svg import parse_path
    from pyxsd_catalog.svg.measure import measure

    assert measure(parse_path("M0 0L3 4")).length == 5


def _make_clean_base_venv(tmp_path: Path, *, mcp: bool) -> Path:
    """Create a real base-catalog clean environment from explicit candidate wheels."""
    core_wheel, catalog_wheel = candidate_wheels()
    inner = tmp_path / ("clean-mcp-venv" if mcp else "clean-base-venv")
    subprocess.run(
        ["uv", "--no-config", "venv", "--python", sys.executable, str(inner)],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    )
    core_spec = f"{core_wheel}[mcp]" if mcp else str(core_wheel)
    packages = [core_spec, str(catalog_wheel)]
    if not mcp:
        packages.append("pytest")
    env = {
        key: value for key, value in os.environ.items() if key not in ("PYTHONPATH", "PYTHONHOME")
    }
    subprocess.run(
        ["uv", "pip", "install", "--python", str(inner / "bin" / "python"), *packages],
        cwd=tmp_path,
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=240,
    )
    return inner / "bin" / "python"


def test_clean_worker_svg_metadata_and_offline_blockers(tmp_path: Path) -> None:
    """Clean base environment: no renderer packages/executables and offline never fetches."""
    clean_python = _make_clean_base_venv(tmp_path, mcp=False)
    empty_bin = tmp_path / "clean-empty-bin"
    empty_bin.mkdir()
    tools_dir = tmp_path / "clean-uv-tools"
    tools_dir.mkdir()
    (tools_dir / "uv").symlink_to(shutil.which("uv"))
    script = r"""
import importlib.util, json, os, shutil, sys
from pathlib import Path
for pkg in ("weasyprint", "reportlab", "html5lib", "mcp"):
    assert importlib.util.find_spec(pkg) is None, (pkg, importlib.util.find_spec(pkg))
for exe in ("resvg", "weasyprint", "pandoc"):
    assert shutil.which(exe, path=os.environ["PATH"]) is None, exe
from pyxsd import HttpClientTransport
from pyxsd.catalog import Catalog, ResourceUnavailable
def forbidden(*a, **k):
    raise AssertionError("network attempted in clean offline check")
HttpClientTransport.fetch = forbidden
import socket
socket.getaddrinfo = forbidden
cat = Catalog.discover()
assert any(op.name == "area" for op in cat.methods_for("catalog:pyxsd-catalog/schema/svg-tiny-1.2@1").operations)
assert "pyxsd_catalog.svg.geometry" not in sys.modules
source = cat.schema_source("catalog:pyxsd-catalog/schema/svg-tiny-1.2@1", cache_root=sys.argv[1])
try:
    source.compile(fresh=True)
except ResourceUnavailable:
    pass
else:
    raise AssertionError("offline compile must fail closed on empty store")
assert "pyxsd_catalog.svg.geometry" not in sys.modules
print(json.dumps({"clean_base_ok": True}))
"""
    env = {
        "PATH": os.pathsep.join((str(clean_python.parent), str(tools_dir), str(empty_bin))),
        "HOME": str(tmp_path / "home"),
    }
    (tmp_path / "home").mkdir(exist_ok=True)
    proc = subprocess.run(
        [str(clean_python), "-I", "-c", script, str(tmp_path / "empty-cache")],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert json.loads(proc.stdout.strip().splitlines()[-1])["clean_base_ok"] is True


def test_clean_worker_svg_mcp_disabled_blocks_without_trusted_retry(tmp_path: Path) -> None:
    """Clean MCP server with disabled backend returns structured blockers, never trusted retry."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    clean_python = _make_clean_base_venv(tmp_path, mcp=True)
    empty_bin = tmp_path / "mcp-empty-bin"
    empty_bin.mkdir()
    cwd = tmp_path / "clean-mcp-cwd"
    cwd.mkdir()
    server_tmp = tmp_path / "clean-mcp-tmp"
    server_tmp.mkdir()
    server_path = os.pathsep.join((str(clean_python.parent), str(empty_bin)))
    for exe in ("resvg", "weasyprint", "pandoc"):
        assert shutil.which(exe, path=server_path) is None

    env = {
        "PATH": server_path,
        "HOME": str(tmp_path),
        "TMPDIR": str(server_tmp),
    }
    params = StdioServerParameters(
        command=str(clean_python),
        args=[
            "-I",
            "-m",
            "pyxsd.mcp",
            "--no-persist",
            "--execution-backend",
            "disabled",
            "--trust-extension",
            TRUST_VALUE,
        ],
        env=env,
        cwd=str(cwd),
    )

    async def scenario() -> None:
        async with (
            stdio_client(params) as (read, write),
            ClientSession(read, write) as client,
            asyncio.timeout(180),
        ):
            await client.initialize()

            async def call(name: str, args: dict, *, ok: bool = True):
                result = await client.call_tool(name, args)
                assert result.structured_content is not None
                if ok:
                    assert result.is_error is False, (name, result.structured_content)
                return result, result.structured_content

            _, described = await call("pyxsd_describe_operations", {"target": SCHEMA_ID})
            assert any(op["name"] == "area" for op in described["data"]["operations"])
            _, created = await call("pyxsd_manage_workspace", {"action": "create"})
            workspace = created["data"]["id"]
            await call(
                "pyxsd_put_files",
                {
                    "workspace_id": workspace,
                    "files": [{"path": "drawing.svg", "text": DRAWING.decode("ascii")}],
                },
            )
            result, called = await call(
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
            assert result.is_error and called["artifacts"] == []
            assert called["data"]["fault"]["code"] == "execution_unavailable"

            for target, formula in (
                (PNG_FORMAT_ID, SVG_PNG_FORMULA_ID),
                (f"{NS}/format/pdf@1", SVG_PDF_FORMULA_ID),
            ):
                common = {
                    "workspace_id": workspace,
                    "document": {"path": "drawing.svg"},
                    "source_format": SVG_FORMAT_ID,
                    "target_format": target,
                    "formula": formula,
                }
                _, routes = await call("pyxsd_pipeline_routes", common)
                candidates = (
                    routes["data"]["routes"]["available"] + routes["data"]["routes"]["blocked"]
                )
                assert candidates
                run_result, run = await call(
                    "pyxsd_pipeline_run",
                    {**common, "route_id": candidates[0]["id"], "outputs": ["clean.out"]},
                    ok=False,
                )
                assert run_result.is_error and run["artifacts"] == []
                assert run["data"]["fault"]["code"] == "route-blocked"

            _, artifacts = await call("pyxsd_list_artifacts", {})
            assert artifacts["data"]["artifacts"] == []
        assert all(path.is_dir() for path in cwd.rglob("*")), list(cwd.iterdir())

    asyncio.run(scenario())


def _lab_extension_source() -> str:
    return (
        '"""Private SVG lab binding collections authored without catalog edits."""\n\n'
        "from pyxsd import Extensions, operation\n"
        "from pyxsd_catalog.svg.geometry import local_bounds\n"
        "from pyxsd_catalog.svg.references import SVG_NAMESPACE\n"
        "from pyxsd_catalog.svg.validation import circular_use\n\n\n"
        "class PerimeterRect:\n"
        '    """Add a perimeter operation on rectangles."""\n\n'
        "    __slots__ = ()\n\n"
        "    @operation\n"
        "    def perimeter(self) -> float:\n"
        '        """Return rectangle perimeter in local units.\n\n'
        "        :example: perimeter()\n"
        '        """\n'
        "        _, _, width, height = local_bounds(self, profile='tiny')\n"
        "        return 2.0 * (width + height)\n\n\n"
        "def geometry_extensions() -> Extensions:\n"
        '    """Return a fresh private geometry builder."""\n'
        '    ext = Extensions(collection="example.lab:geometry", revision="1")\n'
        '    ext.for_element(f"{{{SVG_NAMESPACE}}}rect", fallback="view", mixin=PerimeterRect)\n'
        "    return ext\n\n\n"
        "def svg_rules_extensions() -> Extensions:\n"
        '    """Return a fresh private cycle-rule builder."""\n'
        '    ext = Extensions(collection="example.lab:svg-rules", revision="1")\n'
        "    ext.for_document(circular_use)\n"
        "    return ext\n"
    )


def _build_lab_package(work: Path, inner_python: Path, env: dict[str, str]) -> Path:
    """Build and install a tiny private wheel adding SVG operations and rules."""
    source = work / "lab-src"
    package = source / "src/pyxsd_svg_lab"
    (package / "manifests").mkdir(parents=True)
    (package / "__init__.py").write_text(
        '"""Private SVG lab distribution (lazy binding modules; no eager imports)."""\n',
        encoding="ascii",
    )
    (package / "manifests/__init__.py").write_text("", encoding="ascii")
    (package / "extensions.py").write_text(_lab_extension_source(), encoding="ascii")
    (source / "pyproject.toml").write_text(
        '[build-system]\nrequires = ["hatchling"]\nbuild-backend = "hatchling.build"\n\n'
        f'[project]\nname = "{LAB_DIST}"\nversion = "0.1.0"\nrequires-python = ">=3.11"\n'
        "dependencies = []\n\n"
        '[project.entry-points."pyxsd.catalog"]\nlab = "pyxsd_svg_lab.manifests"\n\n'
        '[project.entry-points."pyxsd.bindings"]\n'
        f'geometry = "{LAB_GEO_ENTRY}"\nsvg-rules = "{LAB_RULES_ENTRY}"\n\n'
        '[tool.hatch.build.targets.wheel]\npackages = ["src/pyxsd_svg_lab"]\n',
        encoding="ascii",
    )
    inventory_code = (
        "import json, sys, types, importlib.util\n"
        "pkg = types.ModuleType('pyxsd_svg_lab')\n"
        "pkg.__path__ = []\n"
        "sys.modules['pyxsd_svg_lab'] = pkg\n"
        "spec = importlib.util.spec_from_file_location('pyxsd_svg_lab.extensions', sys.argv[1])\n"
        "mod = importlib.util.module_from_spec(spec)\n"
        "sys.modules[spec.name] = mod\n"
        "spec.loader.exec_module(mod)\n"
        "print(json.dumps({\n"
        "    'geometry': mod.geometry_extensions().describe().to_manifest(),\n"
        "    'rules': mod.svg_rules_extensions().describe().to_manifest(),\n"
        "}))\n"
    )
    completed = subprocess.run(
        [str(inner_python), "-I", "-c", inventory_code, str(package / "extensions.py")],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    )
    inventories = json.loads(completed.stdout.strip().splitlines()[-1])
    manifest = (
        'catalog_version = 1\nmanifest_id = "lab/catalog"\nnamespace = "example.lab"\n'
        'manifest_revision = "1"\n\n'
        '[[extensions."pyxsd.bindings.v1".collections]]\n'
        'name = "geometry"\nrevision = "1"\n'
        f'target = "{SCHEMA_ID}"\nbinding = "rng"\n'
        f'supplier = "{LAB_DIST}"\nimplementation_revision = "1"\nentry_point = "geometry"\n\n'
        '[extensions."pyxsd.bindings.v1".collections.inventory]\n'
        f"{inventories['geometry']}\n\n"
        '[[extensions."pyxsd.bindings.v1".collections]]\n'
        'name = "svg-rules"\nrevision = "1"\n'
        f'target = "{SCHEMA_ID}"\nbinding = "rng"\n'
        f'supplier = "{LAB_DIST}"\nimplementation_revision = "1"\nentry_point = "svg-rules"\n\n'
        '[extensions."pyxsd.bindings.v1".collections.inventory]\n'
        f"{inventories['rules']}\n"
    )
    (package / "manifests/catalog.toml").write_text(manifest, encoding="ascii")
    dist_dir = work / "lab-dist"
    subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(dist_dir), str(source)],
        cwd=work,
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=180,
    )
    (wheel,) = dist_dir.glob("*.whl")
    subprocess.run(
        [
            "uv",
            "pip",
            "install",
            "--python",
            str(inner_python),
            "--reinstall",
            "--no-deps",
            str(wheel),
        ],
        cwd=work,
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    )
    return wheel


def _install_inner_venv(
    work: Path, core_wheel: Path, catalog_wheel: Path, env: dict[str, str]
) -> Path:
    inner = work / "workflow-venv"
    subprocess.run(
        ["uv", "--no-config", "venv", "--python", sys.executable, str(inner)],
        cwd=work,
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    )
    constraints = work / "inner-constraints.txt"
    subprocess.run(
        [
            "uv",
            "export",
            "--locked",
            "--all-extras",
            "--no-emit-project",
            "--no-emit-package",
            "pyxsd",
            "--no-hashes",
            "--output-file",
            str(constraints),
        ],
        cwd=ROOT,
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    )
    inner_env = {**env, "UV_CONSTRAINT": str(constraints)}
    inner_python = inner / "bin/python"
    subprocess.run(
        [
            "uv",
            "pip",
            "install",
            "--python",
            str(inner_python),
            f"{core_wheel}[mcp,bundles]",
            f"{catalog_wheel}[weasyprint]",
            "pypdf",
            "pypdfium2",
        ],
        cwd=work,
        env=inner_env,
        check=True,
        capture_output=True,
        text=True,
        timeout=300,
    )
    return inner_python


def _work_env(work: Path) -> dict[str, str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in {"PYTHONPATH", "PYTHONHOME", "UV_CONSTRAINT"}
    }
    (work / "home").mkdir(parents=True, exist_ok=True)
    (work / "tmp").mkdir(parents=True, exist_ok=True)
    env["HOME"] = str(work / "home")
    env["TMPDIR"] = str(work / "tmp")
    if sys.platform == "darwin":
        env["DYLD_FALLBACK_LIBRARY_PATH"] = env.get(
            "DYLD_FALLBACK_LIBRARY_PATH", "/opt/homebrew/lib:/usr/local/lib"
        )
    return env


def test_installed_wheels_support_private_lab_extension(tmp_path: Path) -> None:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    work = tmp_path / "outside-checkouts-work"
    work.mkdir()
    assert not work.resolve().is_relative_to(ROOT)
    (work / "drawing.svg").write_bytes(DRAWING)
    (work / "cycle.svg").write_bytes(CYCLE_DRAWING)
    core_wheel, catalog_wheel = candidate_wheels()
    env = _work_env(work)
    cache = shared_svg_cache()

    inner_python = _install_inner_venv(work, core_wheel, catalog_wheel, env)
    _build_lab_package(work, inner_python, env)

    audit = subprocess.run(
        [
            str(inner_python),
            "-I",
            "-c",
            """
import sys, zipfile
from pathlib import Path
import pyxsd, pyxsd_catalog, pyxsd_svg_lab
core_wheel, cat_wheel = sys.argv[1:3]
for mod in (pyxsd, pyxsd_catalog, pyxsd_svg_lab):
    assert Path(mod.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()), mod.__file__
    assert "site-packages" in str(Path(mod.__file__).resolve())
with zipfile.ZipFile(core_wheel) as z:
    assert Path(pyxsd.__file__).read_bytes() == z.read("pyxsd/__init__.py")
with zipfile.ZipFile(cat_wheel) as z:
    assert Path(pyxsd_catalog.__file__).read_bytes() == z.read("pyxsd_catalog/__init__.py")
""",
            str(core_wheel),
            str(catalog_wheel),
        ],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert audit.returncode == 0, audit.stderr

    python_script = f"""
import io, json, sys
from pathlib import Path

from pyxsd import ExtensionPolicy
from pyxsd.catalog import Catalog, ExtensionGrant
from pyxsd.operation_service import describe_operations

SCHEMA = {SCHEMA_ID!r}
PLATE = {PLATE_PATH!r}
LAB = {LAB_COLLECTION!r}
RULES = {LAB_RULES_COLLECTION!r}
cache = Path(sys.argv[1])

base = Catalog.discover()
assert {LAB_SOURCE!r} in base.sources, base.sources
assert {LAB_COLLECTION!r} in base.extension_index.collections
grants = (
    ExtensionGrant(base, {SVG_GRANT_KEY!r}, entry_point_value={SVG_GRANT_ENTRY!r}),
    ExtensionGrant(base, LAB, entry_point_value={LAB_GEO_ENTRY!r}),
    ExtensionGrant(base, RULES, entry_point_value={LAB_RULES_ENTRY!r}),
)
catalog = Catalog.discover(extension_grants=grants)
source = catalog.schema_source(SCHEMA, cache_root=cache)
geometry_builder = catalog.extensions_for(
    SCHEMA, extension_policy=ExtensionPolicy(collections=(LAB,))
)
doc = source.compile(extensions=geometry_builder, fresh=True).parse(io.BytesIO({DRAWING!r}))
plate = doc.view_at(PLATE).node
assert plate.perimeter() == 144.0, plate.perimeter()
assert not hasattr(plate, "area")
names = {{spec.name for spec in describe_operations(doc, selection=PLATE).operations}}
assert "perimeter" in names, names

rules_builder = catalog.extensions_for(
    SCHEMA,
    extension_policy=ExtensionPolicy(collections=(RULES,), extension_validation="enforce"),
)
rule_doc = source.compile(extensions=rules_builder, fresh=True).parse(io.BytesIO({CYCLE_DRAWING!r}))
assert rule_doc.validation.base_valid is True
assert rule_doc.validation.rules_valid is False
assert rule_doc.validation.effective_valid is False
findings = [i for i in rule_doc.validation.report if i.phase == "extension"]
assert findings and findings[0].details["collection"] == "example.lab:svg-rules", findings
print("LAB_PYTHON_OK")
"""
    python_run = subprocess.run(
        [str(inner_python), "-I", "-c", python_script, str(cache)],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert python_run.returncode == 0, python_run.stdout + python_run.stderr
    assert "LAB_PYTHON_OK" in python_run.stdout

    cli_run = subprocess.run(
        [
            str(inner_python),
            "-I",
            "-m",
            "pyxsd",
            "operations",
            "call",
            str(work / "drawing.svg"),
            "--target",
            SCHEMA_ID,
            "--offline",
            "--cache-root",
            str(cache),
            "--select",
            PLATE_PATH,
            "--operation",
            LAB_PERIMETER_OP,
            "--collection",
            LAB_COLLECTION,
            "--trust-extension",
            LAB_GEO_TRUST,
            "--json",
        ],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert cli_run.returncode == 0, cli_run.stdout + cli_run.stderr
    cli_payload = json.loads(cli_run.stdout)
    assert cli_payload["operation_id"] == LAB_PERIMETER_OP
    assert cli_payload["items"][0]["value"] == 144.0

    mcp_tmp = work / "mcp-tmp"
    mcp_tmp.mkdir()
    mcp_cwd = work / "mcp-cwd"
    mcp_cwd.mkdir()
    mcp_env = {
        **env,
        "PATH": os.pathsep.join((str(inner_python.parent), env.get("PATH", ""))),
        "TMPDIR": str(mcp_tmp),
    }
    params = StdioServerParameters(
        command=str(inner_python),
        args=[
            "-I",
            "-m",
            "pyxsd.mcp",
            "--no-persist",
            "--execution-backend",
            "trusted-local",
            "--trust-extension",
            LAB_GEO_TRUST,
            "--trust-extension",
            LAB_RULES_TRUST,
        ],
        env=mcp_env,
        cwd=str(mcp_cwd),
    )

    async def mcp_scenario() -> None:
        async with (
            stdio_client(params) as (read, write),
            ClientSession(read, write) as client,
            asyncio.timeout(300),
        ):
            await client.initialize()

            async def call(name: str, args: dict, *, ok: bool = True):
                result = await client.call_tool(name, args)
                assert result.structured_content is not None, (name, result)
                if ok:
                    assert result.is_error is False, (name, result.structured_content)
                return result, result.structured_content

            _, described = await call("pyxsd_describe_operations", {"target": SCHEMA_ID})
            assert any(op["name"] == "area" for op in described["data"]["operations"])
            _, created = await call("pyxsd_manage_workspace", {"action": "create"})
            workspace = created["data"]["id"]
            await call(
                "pyxsd_put_files",
                {
                    "workspace_id": workspace,
                    "files": [
                        {"path": "drawing.svg", "text": DRAWING.decode("ascii")},
                        {"path": "cycle.svg", "text": CYCLE_DRAWING.decode("ascii")},
                    ],
                },
            )
            _, fetched = await call(
                "pyxsd_catalog_fetch",
                {"workspace_id": workspace, "refs": [RESOURCE_ID], "allow_network": True},
            )
            assert fetched["data"]["fetched"][0]["sha256"] == ARCHIVE_SHA256
            _, called = await call(
                "pyxsd_call_operation",
                {
                    "workspace_id": workspace,
                    "target": SCHEMA_ID,
                    "document": {"path": "drawing.svg"},
                    "operation_id": LAB_PERIMETER_OP,
                    "select": PLATE_PATH,
                    "collections": [LAB_COLLECTION],
                },
            )
            assert called["data"]["operation_id"] == LAB_PERIMETER_OP
            assert called["data"]["items"][0]["value"] == 144.0
            _, validated = await call(
                "pyxsd_validate_document",
                {
                    "workspace_id": workspace,
                    "document": {"path": "cycle.svg"},
                    "target": SCHEMA_ID,
                    "extension_validation": "enforce",
                    "operations": "off",
                    "collections": [LAB_RULES_COLLECTION],
                },
            )
            data = validated["data"]
            assert data["base_valid"] is True
            assert data["rules_valid"] is False and data["effective_valid"] is False
        assert list(mcp_cwd.iterdir()) == []

    asyncio.run(mcp_scenario())
