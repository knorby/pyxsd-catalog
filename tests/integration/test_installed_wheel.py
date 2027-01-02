"""Discover the installed family catalog and preflight it without a source checkout.

Both candidate wheels are supplied explicitly and installed into a fresh
interpreter that has no backend extra, renderer, or MCP dependency. The proofs
read the installed package only: metadata discovery and preflight never import
a family module, start a process, open a network connection, or write to the
resource cache.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from candidate_wheels import candidate_wheels
from host_channels import WEASYPRINT_CLI_CHANNELS, host_instruction
from source_inventory import (
    backend_extras,
    declared_entry_points,
    entry_points,
    family_names,
    formula_ids,
    manifests,
    record_ids,
)

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "src" / "pyxsd_catalog"
NAMESPACE = "catalog:pyxsd-catalog"
BACKENDS = tuple(sorted(backend_extras(ROOT)))
FORBIDDEN_IMPORTS = (
    "html5lib",
    "linkify_it",
    "markdown_it",
    "mcp",
    "numpy",
    "pypdfium2",
    "reportlab",
    "scipy",
    "weasyprint",
)
SOURCE_MANIFESTS = tuple(data["manifest_id"] for data in manifests(PACKAGE).values())
SOURCE_RECORDS = tuple(sorted(record_ids(PACKAGE)))
SOURCE_FORMULAS = formula_ids(PACKAGE)
ENTRY_POINTS = entry_points(ROOT)
PROVIDERS = ENTRY_POINTS["pyxsd.providers"]
BINDINGS = ENTRY_POINTS["pyxsd.bindings"]
CATALOG_POINT = ENTRY_POINTS["pyxsd.catalog"]["pyxsd-catalog"]

DISCOVERY = """
import socket, subprocess, sys, tomllib
from io import BytesIO
from importlib.metadata import entry_points, metadata, version
from importlib.util import find_spec
from pathlib import Path

def forbidden(*args, **kwargs):
    raise AssertionError("catalog metadata discovery spawned a process, fetched, or opened a network connection")

subprocess.Popen = forbidden
socket.socket.connect = forbidden
for name in ABSENT:
    assert find_spec(name) is None, (name, find_spec(name))

import pyxsd
import pyxsd_catalog
from pyxsd import HttpClientTransport
from pyxsd.catalog import Catalog, FormulaPreflight, ProviderRecord, ResourceCache, VerifiedResourceStore

HttpClientTransport.fetch = forbidden
for package in (pyxsd, pyxsd_catalog):
    assert Path(package.__file__).resolve().is_relative_to(Path(sys.prefix)), package.__file__
for retired in ("pyxsd_catalog.adapters",):
    assert find_spec(retired) is None, retired
package_root = Path(pyxsd_catalog.__file__).resolve().parent
assert not list(package_root.glob("**/manifests/__init__.py"))
assert not list((package_root / "manifests").glob("*.toml"))

base = Path("cache")
catalog = Catalog.discover()
sources, records, formulas = sys.argv[1], sys.argv[2], sys.argv[3]
catalog_sources = tuple(source for source in catalog.sources if source.startswith("installed:pyxsd-catalog:"))
assert catalog_sources == tuple(f"installed:pyxsd-catalog:pyxsd-catalog:{manifest_id}" for manifest_id in sources.split())
assert "installed:pyxsd:pyxsd:providers" in catalog.sources
assert not catalog.aliases
ids = {str(record_id) for record_id in catalog.records}
catalog_ids = {record_id for record_id in ids if record_id.startswith("catalog:pyxsd-catalog/")}
assert records.split() and catalog_ids == set(records.split())
assert ids - catalog_ids == {"catalog:pyxsd/provider/xslt@1"}
(xslt,) = (
    record for record in catalog.records.values()
    if isinstance(record, ProviderRecord) and "transform.xslt" in record.capabilities
)
assert str(xslt.id) == "catalog:pyxsd/provider/xslt@1"
assert xslt.distribution == xslt.provenance.distribution == xslt.provenance.entry_point == "pyxsd"
assert xslt.entry_point == "pyxsd.pipeline.xslt:XsltProvider"
assert xslt.provenance.source_id == "installed:pyxsd:pyxsd:providers"
assert catalog.get("catalog:pyxsd-catalog/transform/ubl-invoice-xhtml@1").provider.to_id() == xslt.id

points = {group: {ep.name: ep.value for ep in entry_points(group=group)} for group in ("pyxsd.catalog", "pyxsd.providers", "pyxsd.bindings")}
assert points["pyxsd.catalog"] == {
    "pyxsd": "pyxsd.catalog:core_catalog_source",
    "pyxsd-catalog": CATALOG_POINT,
}
assert points["pyxsd.providers"] == PROVIDERS
assert points["pyxsd.bindings"] == BINDINGS
assert not [value for values in points.values() for value in values.values() if value.startswith("pyxsd_catalog.adapters")]
for record in catalog.records.values():
    if isinstance(record, ProviderRecord) and str(record.id).startswith("catalog:pyxsd-catalog/"):
        assert record.distribution == "pyxsd-catalog", record.id
        module = points["pyxsd.providers"][record.entry_point].partition(":")[0]
        assert module.startswith("pyxsd_catalog.") and module.split(".")[1] not in {"adapters", "manifests"}, record.id
info = metadata("pyxsd-catalog")
assert info["Version"] == version("pyxsd-catalog")
extras = {line.removeprefix("Provides-Extra: ") for line in info.get_all("Provides-Extra")}
assert extras == set(BACKENDS), extras

html = catalog.get("catalog:pyxsd-catalog/format/html@1")
provider = catalog.get("catalog:pyxsd-catalog/provider/html5lib@1")
requirement = catalog.get("catalog:pyxsd-catalog/requirement/html5lib-python@1")
assert html.media_type == "text/html" and html.extensions == ("html", "htm")
assert provider.entry_point == "html5lib" and provider.capabilities == ("parse.html5.xdm",)
assert provider.provenance.source_id == "installed:pyxsd-catalog:pyxsd-catalog:html/provider"
assert requirement.layer == "python" and requirement.kind == "extra"
assert requirement.requires["extra"] == "html5lib" and requirement.requires["distribution"] == "pyxsd-catalog"

store = VerifiedResourceStore(ResourceCache(base))
preflight = FormulaPreflight(catalog, store)
for formula in formulas.split(","):
    report = preflight.describe(formula)
    assert report.formula == formula and report.routes, formula
    assert all(route.state == "declared" for route in report.routes), formula
    assert all(mode.state == "declared" for mode in report.modes), formula
    assert report.candidates and all(candidate.state == "declared" for candidate in report.candidates)
    assert all(candidate.instructions for candidate in report.candidates), formula
assert sorted(name for name in sys.modules if name.startswith("pyxsd_catalog")) == ["pyxsd_catalog", "pyxsd_catalog.catalog"]
schema = catalog.schema_source("catalog:pyxsd-catalog/schema/commonmark-gfm@1").compile()
xml = b'<document xmlns="urn:pyxsd-catalog:commonmark:1" preset="gfm-like"><paragraph><text>Example</text></paragraph></document>'
assert schema.parse(BytesIO(xml)).is_valid
assert all(name not in sys.modules for name in ABSENT)
assert not [p for p in base.rglob("*") if p.is_file()], "metadata inspection wrote to cache"
print("discovered", len(catalog_sources), "manifests and", len(ids), "records")
"""


@pytest.fixture(scope="module")
def installed(tmp_path_factory):
    """A fresh interpreter holding only the candidate core and catalog wheels."""
    core, catalog = candidate_wheels()
    home = tmp_path_factory.mktemp("installed-catalog")
    venv = home / "venv"

    clean_env = {
        key: value
        for key, value in os.environ.items()
        if key not in {"PYXSD_WEASYPRINT_CLI", "PYXSD_RESVG_CLI", "PYXSD_RUNNER_PYTHON"}
    }
    tools = home / "tools"
    tools.mkdir()
    for name in ("uv", "uvx", "dirname", "realpath"):
        found = shutil.which(name)
        if found:
            (tools / name).symlink_to(Path(found).resolve())
    entries = []
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if entry and any(
            (Path(entry) / name).is_file() and os.access(Path(entry) / name, os.X_OK)
            for name in ("pandoc", "resvg", "weasyprint")
        ):
            continue
        entries.append(entry)
    clean_env["PATH"] = os.pathsep.join(
        (str(tools), *[entry for entry in entries if entry and entry != str(tools)])
    )

    def run(*argv, check=True):
        completed = subprocess.run(
            argv, cwd=home, env=clean_env, capture_output=True, text=True, timeout=300, check=False
        )
        if check:
            assert completed.returncode == 0, completed.stdout + completed.stderr
        return completed

    run("uv", "--no-config", "venv", "--python", sys.executable, str(venv))
    run(
        "uv",
        "--no-config",
        "pip",
        "install",
        "--python",
        str(venv / "bin" / "python"),
        str(core),
        str(catalog),
    )
    return home, venv / "bin" / "python", run


def test_catalog_install_resolves_the_candidate_core_dependency(tmp_path):
    core, catalog = candidate_wheels()
    python = tmp_path / "venv" / "bin" / "python"
    constraints = tmp_path / "core.txt"
    constraints.write_text(f"pyxsd @ {core.as_uri()}\n", encoding="utf-8")
    commands = (
        ["uv", "--no-config", "venv", "--python", sys.executable, str(python.parents[1])],
        [
            "uv",
            "--no-config",
            "pip",
            "install",
            "--python",
            str(python),
            "--constraints",
            str(constraints),
            str(catalog),
        ],
        [
            str(python),
            "-I",
            "-c",
            "import json, sys; from importlib.metadata import distribution; "
            "dist = distribution('pyxsd'); "
            "assert json.loads(dist.read_text('direct_url.json'))['url'] == sys.argv[1]",
            core.as_uri(),
        ],
    )
    for command in commands:
        result = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True, timeout=120)
        assert result.returncode == 0, result.stdout + result.stderr


def test_source_tree_declares_valid_manifests_and_referenced_entry_points():
    source = manifests(PACKAGE)
    identities = [data["manifest_id"] for data in source.values()]
    assert len(identities) == len(set(identities))
    declared = declared_entry_points(PACKAGE)
    assert declared["pyxsd.providers"] == set(PROVIDERS)
    assert declared["pyxsd.bindings"] == set(BINDINGS)
    families = family_names(PACKAGE)
    for family in families:
        assert (PACKAGE / family / "manifests").is_dir(), family


def test_installed_wheel_discovers_the_family_catalog_without_backends(installed):
    _home, python, run = installed
    script = (
        f"PROVIDERS = {PROVIDERS!r}\n"
        f"BINDINGS = {BINDINGS!r}\n"
        f"CATALOG_POINT = {CATALOG_POINT!r}\n"
        f"BACKENDS = {BACKENDS!r}\n"
        f"ABSENT = {FORBIDDEN_IMPORTS!r}\n" + DISCOVERY
    )
    completed = run(
        str(python),
        "-I",
        "-c",
        script,
        " ".join(SOURCE_MANIFESTS),
        " ".join(SOURCE_RECORDS),
        ",".join(SOURCE_FORMULAS),
    )
    expected = f"discovered {len(SOURCE_MANIFESTS)} manifests and {len(SOURCE_RECORDS) + 1} records"
    assert expected in completed.stdout, completed.stdout


def test_only_the_installed_core_xslt_declaration_is_automatically_bound(installed, tmp_path):
    _home, python, run = installed
    identity = "catalog:pyxsd/provider/xslt@1"
    command = (str(python), "-I", "-m", "pyxsd", "providers", "show", identity, "--json")
    assert json.loads(run(*command).stdout)["probe"]["available"]

    manifest = tmp_path / "providers.toml"
    manifest.write_text(
        """\
catalog_version = 1
manifest_id = "providers"
namespace = "pyxsd"
manifest_revision = "1"

[providers.xslt]
revision = "1"
kind = "python"
distribution = "pyxsd"
entry_point = "pyxsd.pipeline.xslt:XsltProvider"
capabilities = ["transform.xslt"]
""",
        encoding="utf-8",
    )
    report = json.loads(run(*command, "--catalog", str(manifest)).stdout)
    assert report["record"]["id"] == identity
    assert not report["probe"]["available"]


def test_installed_base_wheel_reports_missing_backends_without_installing(installed):
    home, python, run = installed
    formula = f"{NAMESPACE}/formula/svg-pdf@1"
    cache = home / "check-cache"

    def catalog(*arguments):
        return run(str(python), "-I", "-m", "pyxsd", "catalog", *arguments, check=False)

    described = catalog("info", "--formula", formula, "--cache-root", str(cache))
    assert described.returncode == 0, described.stdout + described.stderr
    # ``info`` works with every backend absent and resolves nothing.
    declared = described.stdout
    for heading in (
        "catalog:pyxsd-catalog/resource/svg-tiny-1.2@2008-12-22 declared",
        "non-python/executable catalog:pyxsd-catalog/requirement/weasyprint-cli@1 declared",
        "python/extra catalog:pyxsd-catalog/requirement/weasyprint-python@1 declared",
        "python/runner catalog:pyxsd-catalog/requirement/weasyprint-runner@1 declared",
        "catalog:pyxsd-catalog/provider/svg-xhtml@1 declared",
        "catalog:pyxsd-catalog/provider/weasyprint@1 declared",
        "catalog:pyxsd-catalog/transform/svg-xhtml-package@1 (in-process) declared",
    ):
        assert heading in declared, heading
    assert "requirement/svg-tiny-1.2@1" not in declared
    (route,) = [
        line.strip() for line in declared.splitlines() if line.strip().startswith("formula-route-")
    ]
    assert route.endswith(
        " declared catalog:pyxsd-catalog/transform/svg-xhtml-package@1"
        " -> catalog:pyxsd-catalog/transform/xhtml-pdf@1"
    ), route

    checked = catalog("check", "--formula", formula, "--cache-root", str(cache))
    assert checked.returncode == 1, checked.stdout + checked.stderr
    report = checked.stdout
    # ``check`` reports the actual states and never converts a document.
    for heading in (
        "catalog:pyxsd-catalog/resource/svg-tiny-1.2@2008-12-22 missing",
        "non-python/executable catalog:pyxsd-catalog/requirement/weasyprint-cli@1 missing",
        "python/extra catalog:pyxsd-catalog/requirement/weasyprint-python@1 incompatible",
        "python/runner catalog:pyxsd-catalog/requirement/weasyprint-runner@1 incompatible",
        "catalog:pyxsd-catalog/provider/svg-xhtml@1 available",
        "catalog:pyxsd-catalog/provider/weasyprint@1 incompatible",
        "catalog:pyxsd-catalog/transform/svg-xhtml-package@1 (in-process) available",
        "catalog:pyxsd-catalog/transform/xhtml-pdf@1 (cli) blocked",
        "catalog:pyxsd-catalog/transform/xhtml-pdf@1 (in-process) blocked",
        "catalog:pyxsd-catalog/transform/xhtml-pdf@1 (runner) blocked",
    ):
        assert heading in report, heading
    assert "requirement/svg-tiny-1.2@1" not in report
    (route,) = [
        line.strip() for line in report.splitlines() if line.strip().startswith("formula-route-")
    ]
    assert route.endswith(
        " blocked catalog:pyxsd-catalog/transform/svg-xhtml-package@1"
        " -> catalog:pyxsd-catalog/transform/xhtml-pdf@1"
    ), route
    assert "weasyprint was not found" in report
    assert "uvx --with 'pyxsd[mcp]' --with 'pyxsd-catalog[weasyprint]' pyxsd-mcp" in report
    assert host_instruction(WEASYPRINT_CLI_CHANNELS) in report
    assert (
        "manual: Download from https://doc.courtbouillon.org/weasyprint/stable/first_steps.html"
        in report
    )
    assert "pyxsd catalog fetch catalog:pyxsd-catalog/resource/svg-tiny-1.2@2008-12-22" in report
    # Setup text is display-only guidance: nothing was fetched, installed, or provisioned.
    assert not [path for path in cache.rglob("*") if path.is_file()], sorted(cache.rglob("*"))
    still_absent = run(
        str(python),
        "-I",
        "-c",
        "import sys; from importlib.util import find_spec; "
        f"assert all(find_spec(name) is None for name in {FORBIDDEN_IMPORTS!r}); print('absent')",
    )
    assert "absent" in still_absent.stdout
