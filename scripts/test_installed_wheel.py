"""Run installed-wheel gates in fresh environments, or check production patch coverage."""

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import monotonic
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
RELEASED_CORE = "pyxsd>=1.6,<2"
RELEASE_DOWNLOADER = "pip==26.1.2"
PANDOC_VERSION = "3.14"
RESVG_VERSION = "0.51.0"
RESVG_BINARY_SHA256 = {
    "darwin-arm64": "83b83a7cceeb6266d4915d9af3062c228bdd4a0234715ac7cd06bd702c9cf9d6",
    "darwin-x86_64": "a77189b151dfbe9ad7f6df94592828661482b97445b3e84b2222b8091177640e",
    "linux-x86_64": "fa6d8b1fb091c23cb1528fb42a2f747a0d406887dca199d1d31e216aed0550ce",
}
PRODUCTION = "src/pyxsd_catalog/"
RENDERERS = ("html5lib", "reportlab", "weasyprint", "pypdfium2")
PARSERS = ("markdown_it", "linkify_it")
WEASYPRINT_VERSION_PREFIX = "WeasyPrint version 70."


def catalog_extras(root: Path) -> tuple[str, ...]:
    """Read the suite's backend extras from project metadata."""
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    return tuple(sorted(project["project"]["optional-dependencies"]))

# Tests that need the explicit candidate wheels or launch their own isolated
# distribution environment. Every path exists in the test tree.
CROSS_FILES = (
    "tests/integration/svg/test_installed_workflow.py",
    "tests/integration/test_clean_worker.py",
    "tests/integration/test_installed_wheel.py",
    "tests/integration/test_pandoc_routes.py",
    "tests/integration/test_weasyprint_extra.py",
    "tests/pandoc/test_integration.py",
)
CROSS_NODES = ("tests/pandoc/test_adapter.py::test_real_pandoc_round_trip",)
# Real sandbox-exec confinement proofs. Their modules skip them everywhere
# else, so the Linux suite deselects them to keep every selected test running.
DARWIN_SANDBOX_NODES = (
    "tests/xhtml/test_real_renderers.py::test_real_transports_use_declared_type_for_extensionless_stylesheet[cli]",
    "tests/xhtml/test_real_renderers.py::test_real_confined_cli_broken_image_fails_without_output",
)
# Artifact contents and installed-catalog proofs that need no backend extra,
# renderer executable, or published external component.
LAZY_TESTS = (
    "tests/packaging/test_wheel_contents.py",
    "tests/integration/test_installed_wheel.py",
    "tests/integration/svg/test_installed_workflow.py::test_lazy_base_svg_metadata_discovery",
)
# The base distribution with external providers blocked: no renderer, extra,
# or system converter may be installed, and trusted execution never retries.
CLEAN_WORKER_TESTS = (
    "tests/integration/test_clean_worker.py",
    "tests/integration/svg/test_installed_workflow.py::test_clean_worker_svg_metadata_and_offline_blockers",
    "tests/integration/svg/test_installed_workflow.py::test_clean_worker_svg_mcp_disabled_blocks_without_trusted_retry",
)
# Three disjoint selections cover the serial catalog-only test set once.
CATALOG_GROUPS = (
    ("default", "not example_resources and not ci_group_b and not ci_group_c"),
    ("ci_group_b", "not example_resources and ci_group_b"),
    ("ci_group_c", "not example_resources and ci_group_c"),
)


def core_wheel(work, env):
    local = env.get("PYXSD_WHEEL")
    url = env.get("PYXSD_WHEEL_URL")
    expected = env.get("PYXSD_WHEEL_SHA256")
    if not (local or url or expected):
        subprocess.run(
            [
                "uv",
                "--no-config",
                "run",
                "--no-project",
                "--python",
                sys.executable,
                "--with",
                RELEASE_DOWNLOADER,
                "python",
                "-I",
                "-m",
                "pip",
                "download",
                "--only-binary=:all:",
                "--no-deps",
                "--dest",
                str(work),
                RELEASED_CORE,
            ],
            cwd=work,
            env=env,
            check=True,
        )
        (wheel,) = work.glob("pyxsd-*.whl")
        return wheel
    if bool(local) == bool(url):
        raise ValueError("provide exactly one of PYXSD_WHEEL and PYXSD_WHEEL_URL")
    if not expected:
        raise ValueError("candidate wheels require PYXSD_WHEEL_SHA256")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", expected):
        raise ValueError("PYXSD_WHEEL_SHA256 must be 64 hexadecimal digits")
    if local:
        source = Path(local).resolve(strict=True)
        name = source.name
    else:
        link = urlsplit(url)
        if link.scheme != "https" or not link.hostname or link.username is not None:
            raise ValueError("PYXSD_WHEEL_URL must be an HTTPS URL without credentials")
        name = unquote(link.path.rsplit("/", 1)[-1])
    if not re.fullmatch(r"pyxsd-[A-Za-z0-9_.+-]+\.whl", name):
        raise ValueError("candidate must name a pyxsd wheel (.whl)")
    target = work / name
    if local:
        shutil.copyfile(source, target)
    else:
        subprocess.run(
            [
                "curl",
                "--fail",
                "--silent",
                "--show-error",
                "--location",
                "--proto",
                "=https",
                "--proto-redir",
                "=https",
                "--max-time",
                "120",
                "--output",
                str(target),
                "--",
                url,
            ],
            cwd=work,
            env=env,
            check=True,
        )
    with target.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != expected.lower():
        raise ValueError(f"core wheel SHA-256 mismatch: expected {expected}, got {actual}")
    print(f"Verified {target.name} (SHA-256 {actual})", flush=True)
    return target


def pytest_gate(run, work, name, paths, options=()):
    print(f"=== {name} ===", flush=True)
    report = Path(name + ".xml")
    started = monotonic()
    try:
        run(
            "-m",
            "pytest",
            "-q",
            "-rs",
            "-p",
            "no:cacheprovider",
            "-o",
            "junit_family=xunit1",
            "--durations=30",
            f"--junitxml={report}",
            *options,
            *(str(ROOT / path) for path in paths),
        )
    finally:
        print(f"=== {name}: elapsed {monotonic() - started:.2f}s ===", flush=True)
    report_path = work / report
    if not report_path.is_file():
        raise ValueError(f"{name} did not write its JUnit report")
    skips = [
        f"{case.attrib['name']}: {skip.attrib.get('message', '')}"
        for case in ElementTree.parse(report_path).iter("testcase")
        for skip in case.findall("skipped")
    ]
    if skips:
        raise ValueError(f"{name} requires every selected test to run:\n" + "\n".join(skips))


def require_pandoc(env):
    version = subprocess.check_output(["pandoc", "--version"], text=True, env=env).splitlines()[0]
    if version != f"pandoc {PANDOC_VERSION}":
        raise ValueError(f"Pandoc {PANDOC_VERSION} is required (found {version})")
    for option in ("--list-input-formats", "--list-output-formats"):
        formats = subprocess.check_output(["pandoc", option], text=True, env=env).splitlines()
        if "xml" not in formats:
            raise ValueError(f"Pandoc must support XML ({option})")
    print(version, flush=True)


def require_resvg(env):
    candidate = env.get("PYXSD_RESVG_CLI") or shutil.which("resvg", path=env.get("PATH"))
    if not candidate or not os.path.isfile(candidate):
        raise ValueError(f"resvg {RESVG_VERSION} is required on PATH or via PYXSD_RESVG_CLI")
    resolved = os.path.abspath(candidate)
    key = f"{sys.platform}-{platform.machine()}"
    if key not in RESVG_BINARY_SHA256:
        raise ValueError(f"unsupported resvg platform for digest-pinned provisioning: {key}")
    with open(resolved, "rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    expected = RESVG_BINARY_SHA256[key]
    if digest != expected:
        raise ValueError(
            f"resvg binary SHA-256 mismatch for {key}: expected {expected}, got {digest}"
        )
    version = subprocess.check_output(
        [resolved, "--version"], text=True, env=env, timeout=15
    ).strip()
    if version != RESVG_VERSION:
        raise ValueError(f"resvg {RESVG_VERSION} is required (found {version!r})")
    print(f"resvg {version} ({resolved}, SHA-256 {digest})", flush=True)
    return resolved


def require_weasyprint(env):
    """Verify a WeasyPrint 70.x CLI on the suite environment and return its path."""
    if sys.platform == "darwin":
        env.setdefault("DYLD_FALLBACK_LIBRARY_PATH", "/opt/homebrew/lib:/usr/local/lib")
    candidate = (
        env.get("PYXSD_WEASYPRINT_CLI")
        or shutil.which("weasyprint", path=env.get("PATH"))
        or str(Path(sys.executable).with_name("weasyprint"))
    )
    if not candidate or not os.path.isfile(candidate) or not os.access(candidate, os.X_OK):
        raise ValueError("WeasyPrint CLI is required on PATH or via PYXSD_WEASYPRINT_CLI")
    resolved = os.path.abspath(candidate)
    version = subprocess.check_output(
        [resolved, "--version"], text=True, env=env, timeout=30
    ).strip()
    if not version.startswith(WEASYPRINT_VERSION_PREFIX):
        raise ValueError(f"WeasyPrint 70.x is required (found {version!r})")
    print(f"{version} ({resolved})", flush=True)
    return resolved


def require_confinement(env):
    """Verify sandbox-exec (darwin) or a working bubblewrap (linux) and return its path."""
    if sys.platform == "darwin":
        sandbox = "/usr/bin/sandbox-exec"
        if not os.path.isfile(sandbox) or not os.access(sandbox, os.X_OK):
            raise ValueError("darwin sandbox-exec is required for confined rendering")
        print(f"confinement: {sandbox}", flush=True)
        return sandbox
    if sys.platform == "linux":
        bwrap = shutil.which("bwrap", path=env.get("PATH"))
        if not bwrap:
            raise ValueError("linux bubblewrap (bwrap) is required on PATH for confined rendering")
        probe = subprocess.run(
            [
                bwrap,
                "--unshare-all",
                "--ro-bind",
                "/",
                "/",
                "--proc",
                "/proc",
                "--dev",
                "/dev",
                "--",
                "/bin/true",
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if probe.returncode != 0:
            detail = (probe.stderr or probe.stdout).strip()
            raise ValueError(f"bwrap confinement capability probe failed: {detail}")
        print(f"confinement: {bwrap} (bubblewrap probe ok)", flush=True)
        return os.path.abspath(bwrap)
    raise ValueError(f"unsupported confinement platform: {sys.platform}")


def configure_suite_env(env):
    """Configure verified Pandoc, resvg and OS confinement for the suite environment."""
    require_pandoc(env)
    env["PYXSD_REQUIRE_PANDOC"] = "1"
    env["PYXSD_RESVG_CLI"] = require_resvg(env)
    require_confinement(env)


def export_constraints(work, env):
    path = work / "catalog-constraints.txt"
    subprocess.run(
        [
            "uv",
            "--no-config",
            "export",
            "--locked",
            "--all-extras",
            "--no-emit-project",
            "--no-emit-package",
            "pyxsd",
            "--no-hashes",
            "--output-file",
            str(path),
        ],
        cwd=ROOT,
        env=env,
        check=True,
        stdout=subprocess.DEVNULL,
    )
    return path


def suite_deselections(exclude_darwin_sandbox):
    nodes = CROSS_NODES + DARWIN_SANDBOX_NODES if exclude_darwin_sandbox else CROSS_NODES
    return tuple(f"--deselect={path}" for path in nodes)


def collect_catalog_nodes(python, work, env, excluded, marker):
    completed = subprocess.run(
        [
            str(python),
            "-I",
            "-m",
            "pytest",
            "--collect-only",
            "-q",
            "-p",
            "no:cacheprovider",
            *excluded,
            "-m",
            marker,
            str(ROOT / "tests"),
        ],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return [line.strip() for line in completed.stdout.splitlines() if "::" in line]


def validate_catalog_selection(serial_ids, grouped_ids):
    serial = Counter(serial_ids)
    combined = Counter(node for nodes in grouped_ids.values() for node in nodes)
    duplicates = sorted(node for node, count in combined.items() if count > 1)
    if duplicates:
        raise ValueError("catalog groups select tests more than once: " + ", ".join(duplicates))
    missing = sorted(serial - combined)
    extra = sorted(combined - serial)
    if missing or extra or any(count != 1 for count in serial.values()):
        raise ValueError(
            f"catalog groups differ from serial collection: missing={missing}, extra={extra}"
        )
    if not serial_ids:
        raise ValueError("catalog collection selected no tests")


def _junit_identities(report_path):
    if not report_path.is_file():
        raise ValueError(f"{report_path.name}: missing JUnit report")
    cases = []
    for case in ElementTree.parse(report_path).iter("testcase"):
        name = case.attrib.get("name", "")
        for tag in ("skipped", "failure", "error"):
            if case.find(tag) is not None:
                raise ValueError(f"{report_path.name}: {tag} in testcase {name}")
        cases.append(
            (
                case.attrib.get("file", ""),
                case.attrib.get("classname", ""),
                name,
            )
        )
    return cases


def validate_catalog_group_reports(work, group_counts, baseline_count):
    seen = set()
    total = 0
    for group, expected_count in group_counts.items():
        report_name = f"catalog-only-{group}.xml"
        cases = _junit_identities(work / report_name)
        if len(cases) != expected_count:
            raise ValueError(
                f"{report_name}: expected {expected_count} testcases, found {len(cases)}"
            )
        for identity in cases:
            if identity in seen:
                raise ValueError(f"duplicate JUnit testcase across groups: {identity}")
            seen.add(identity)
        total += len(cases)
    if total != baseline_count:
        raise ValueError(
            f"catalog groups reported {total} tests; serial collection selected {baseline_count}"
        )


def run_catalog_groups(python, work, env, excluded, cov, workers):
    serial_ids = collect_catalog_nodes(python, work, env, excluded, "not example_resources")
    grouped_ids = {
        group: collect_catalog_nodes(python, work, env, excluded, marker)
        for group, marker in CATALOG_GROUPS
    }
    validate_catalog_selection(serial_ids, grouped_ids)

    def run_group(group, marker):
        tmp = work / f"tmp-{group}"
        tmp.mkdir(parents=True, exist_ok=True)
        group_env = dict(env)
        group_env["TMPDIR"] = str(tmp)
        group_env["TEMP"] = str(tmp)
        group_env["TMP"] = str(tmp)
        group_env["COVERAGE_FILE"] = str(work / f".coverage.{group}")

        def group_run(*command):
            return subprocess.run(
                [str(python), "-I", *command],
                cwd=work,
                env=group_env,
                check=True,
            )

        pytest_gate(
            group_run,
            work,
            f"catalog-only-{group}",
            ("tests",),
            (*cov, *excluded, "-m", marker),
        )

    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [
            (group, executor.submit(run_group, group, marker)) for group, marker in CATALOG_GROUPS
        ]
        first_error = None
        for _group, future in futures:
            try:
                future.result()
            except Exception as error:
                if first_error is None:
                    first_error = error
        if first_error is not None:
            raise first_error
    validate_catalog_group_reports(
        work, {group: len(ids) for group, ids in grouped_ids.items()}, len(serial_ids)
    )


def catalog_only_stage(python, work, env, excluded, cov, workers, run):
    if workers == 1:
        pytest_gate(
            run, work, "catalog-only", ("tests",), (*cov, *excluded, "-m", "not example_resources")
        )
        return
    run_catalog_groups(python, work, env, excluded, cov, workers)
    run("-m", "coverage", "combine")


def run_gates(args, work):
    env = {
        key: value
        for key, value in os.environ.items()
        if key
        not in {"PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "COVERAGE_FILE", "COVERAGE_RCFILE"}
    }
    mode = args.mode
    if mode != "suite":
        env.pop("PYXSD_RESVG_CLI", None)
        env.pop("PYXSD_WEASYPRINT_CLI", None)
    if mode != "core-only":
        catalog = Path(env.get("PYXSD_CATALOG_WHEEL", "")).resolve()
        if not catalog.is_file() or not re.fullmatch(
            r"pyxsd_catalog-[A-Za-z0-9_.+-]+\.whl", catalog.name
        ):
            raise ValueError("PYXSD_CATALOG_WHEEL must name a catalog wheel (.whl)")
        env["PYXSD_CATALOG_WHEEL"] = str(catalog)
    core = core_wheel(work, env)
    venv = work / "venv"
    subprocess.run(
        ["uv", "--no-config", "venv", "--python", sys.executable, str(venv)],
        cwd=work,
        env=env,
        check=True,
    )
    python = venv / "bin/python"
    if mode == "suite":
        env["PATH"] = os.pathsep.join((str(python.parent), env["PATH"]))
    else:
        tools = work / "tools"
        tools.mkdir()
        # Relocated uvx console scripts use dirname and realpath in their shebang wrapper.
        allowed = ("uv", "uvx", "dirname", "realpath") if mode == "clean-worker" else ("uv",)
        for name in allowed:
            executable = shutil.which(name)
            if not executable:
                raise ValueError(f"{mode} requires {name} on PATH")
            (tools / name).symlink_to(Path(executable).resolve())
        env["PATH"] = os.pathsep.join((str(python.parent), str(tools)))
    env["PYXSD_WHEEL"] = str(core)
    packages = [str(core)]
    if mode != "core-only":
        env["UV_CONSTRAINT"] = str(export_constraints(work, env))
        packages += [str(catalog), "pytest", "pypdf"]
    if mode == "lazy-base":
        # Constrain core to the verified candidate, but let catalog metadata
        # request it. A missing Requires-Dist must fail this gate.
        candidate = work / "core-candidate.txt"
        candidate.write_text(f"pyxsd @ {core.as_uri()}\n", encoding="utf-8")
        packages = [
            "--constraints",
            env["UV_CONSTRAINT"],
            "--constraints",
            str(candidate),
            *packages[1:],
        ]
    if mode == "clean-worker":
        packages[0] = f"{core}[mcp]"
    if mode == "suite":
        configure_suite_env(env)
        packages = [
            f"{core}[mcp,bundles]",
            f"{catalog}[{','.join(catalog_extras(ROOT))}]",
            *packages[2:],
            "pytest-cov",
            "pyyaml",
            "pypdfium2",
            "fastapi>=0.115,<1",
            "httpx>=0.28,<1",
            "matplotlib>=3.9,<4",
        ]
    subprocess.run(
        ["uv", "--no-config", "pip", "install", "--python", str(python), *packages],
        cwd=work,
        env=env,
        check=True,
    )
    if mode == "suite":
        require_weasyprint(env)

    def run(*command):
        subprocess.run([str(python), "-I", *command], cwd=work, env=env, check=True)

    print(f"=== {mode}: installed core {core.name} ===", flush=True)
    run(
        "-c",
        """
import sys
from shutil import which
from importlib.util import find_spec
from pathlib import Path

for name in ("pyxsd", "pyxsd_catalog", "html5lib", "reportlab", "weasyprint"):
    spec = find_spec(name)
    if name in sys.argv[1:]:
        assert spec and Path(spec.origin).resolve().is_relative_to(Path(sys.prefix)), (name, spec)
    else:
        assert spec is None, (name, spec)
if "weasyprint" not in sys.argv[1:]:
    assert not any(which(name) for name in ("pandoc", "weasyprint", "resvg"))
""",
        *{
            "core-only": ("pyxsd",),
            "lazy-base": ("pyxsd", "pyxsd_catalog"),
            "clean-worker": ("pyxsd", "pyxsd_catalog"),
            "suite": ("pyxsd", "pyxsd_catalog", *RENDERERS, *PARSERS),
        }[mode],
    )
    if mode == "core-only":
        run(
            "-c",
            """
import sys
from pyxsd.catalog import Catalog

catalog = Catalog.discover()
assert catalog.sources == ("installed:pyxsd:pyxsd:providers",)
(provider,) = catalog.records.values()
assert str(provider.id) == "catalog:pyxsd/provider/xslt@1"
assert provider.distribution == provider.provenance.distribution == "pyxsd"
assert provider.provenance.entry_point == "pyxsd"
assert provider.entry_point == "pyxsd.pipeline.xslt:XsltProvider"
assert "pyxsd.pipeline.xslt" not in sys.modules
assert "pyxsd.xslt" not in sys.modules
""",
        )
    elif mode == "lazy-base":
        pytest_gate(run, work, "lazy-base", LAZY_TESTS)
        run(
            "-c",
            """
import socket, subprocess, sys, tomllib
from importlib.metadata import entry_points
from importlib.util import find_spec
from pathlib import Path

def forbidden(*args, **kwargs):
    raise AssertionError("lazy-base catalog metadata discovery spawned a process, fetched, or opened a network connection")

subprocess.Popen = forbidden
socket.socket.connect = forbidden
for name in ("weasyprint", "reportlab", "html5lib", "pypdfium2", "mcp"):
    assert find_spec(name) is None, (name, find_spec(name))

from pyxsd import HttpClientTransport
from pyxsd.catalog import Catalog, FormulaPreflight, ResourceCache, VerifiedResourceStore

HttpClientTransport.fetch = forbidden
root = Path(sys.argv[1])
package = root / "src" / "pyxsd_catalog"
expected = []
for path in sorted(package.glob("**/manifests/*.toml")):
    manifest = tomllib.loads(path.read_text(encoding="utf-8"))
    assert manifest["catalog_version"] == 1 and manifest["namespace"] == "pyxsd-catalog", path
    expected.append(manifest["manifest_id"])
base = Path("lazy-catalog-cache")
catalog = Catalog.discover()
core_source = "installed:pyxsd:pyxsd:providers"
assert set(catalog.sources) == {core_source, *(f"installed:pyxsd-catalog:pyxsd-catalog:{manifest_id}" for manifest_id in expected)}, catalog.sources
records = {str(record_id) for record_id in catalog.records if record_id.namespace == "pyxsd-catalog"}
assert {str(record_id) for record_id in catalog.records} - records == {"catalog:pyxsd/provider/xslt@1"}
providers = {ep.name: ep.value for ep in entry_points(group="pyxsd.providers")}
for record_id in sorted(record_id for record_id in records if "/provider/" in record_id):
    record = catalog.get(record_id)
    assert record.distribution == "pyxsd-catalog", record_id
    module = providers[record.entry_point].partition(":")[0]
    assert module.startswith("pyxsd_catalog.") and module.split(".")[1] not in {"adapters", "manifests"}, module
store = VerifiedResourceStore(ResourceCache(base))
preflight = FormulaPreflight(catalog, store)
formulas = sorted(record_id for record_id in records if "/formula/" in record_id)
assert formulas, "the installed catalog declares no formula"
for formula in formulas:
    report = preflight.describe(formula)
    assert report.routes and all(route.state == "declared" for route in report.routes), formula
    assert report.candidates and all(candidate.state == "declared" for candidate in report.candidates), formula
    assert all(candidate.instructions for candidate in report.candidates), formula
assert sorted(name for name in sys.modules if name.startswith("pyxsd_catalog")) == ["pyxsd_catalog", "pyxsd_catalog.catalog"]
assert not [p for p in base.rglob("*") if p.is_file()], "metadata inspection wrote to cache"
print(f"lazy-base catalog metadata discovery OK ({len(records)} records from {len(catalog.sources)} manifests; no extras, no processes, no network, no cache writes)")
""",
            str(ROOT),
        )
        run(
            "-c",
            """
import subprocess, sys
from importlib.util import find_spec
from pathlib import Path

def forbidden(*args, **kwargs):
    raise AssertionError("lazy-base SVG metadata discovery spawned a process or fetched")

subprocess.Popen = forbidden
for name in ("weasyprint", "reportlab", "html5lib", "pypdfium2", "mcp"):
    assert find_spec(name) is None, (name, find_spec(name))

from pyxsd import HttpClientTransport
from pyxsd.catalog import Catalog, FormulaPreflight, ResourceCache, VerifiedResourceStore

HttpClientTransport.fetch = forbidden
base = Path("lazy-svg-cache")
catalog = Catalog.discover()
assert "installed:pyxsd-catalog:pyxsd-catalog:svg/operations" in catalog.sources
assert "installed:pyxsd-catalog:pyxsd-catalog:svg/publication" in catalog.sources
assert "installed:pyxsd-catalog:pyxsd-catalog:svg/schema" in catalog.sources
methods = catalog.methods_for("catalog:pyxsd-catalog/schema/svg-tiny-1.2@1")
assert len(methods.operations) == 38 and len(methods.rules) == 4
store = VerifiedResourceStore(ResourceCache(base))
preflight = FormulaPreflight(catalog, store)
assert preflight.describe("catalog:pyxsd-catalog/formula/svg-png@1").candidates
assert preflight.describe("catalog:pyxsd-catalog/formula/svg-pdf@1").candidates
for module in (
    "pyxsd_catalog.svg.geometry",
    "pyxsd_catalog.svg.extensions",
    "pyxsd_catalog.svg.publication",
    "pyxsd_catalog.svg.adapters",
    "pyxsd_catalog.svg.adapters.resvg",
    "pyxsd_catalog.svg.adapters.xhtml",
    "weasyprint",
):
    assert module not in sys.modules, module
assert not base.exists() or not [p for p in base.rglob("*") if p.is_file()], "metadata inspection wrote to cache"
assert find_spec("numpy") is find_spec("scipy") is None
from pyxsd_catalog.svg import parse_path
from pyxsd_catalog.svg.measure import measure
assert measure(parse_path("M0 0L3 4")).length == 5
print("lazy-base SVG metadata discovery OK (no extras, no processes, no cache writes)")
""",
        )
    elif mode == "clean-worker":
        pytest_gate(run, work, "cross-distribution-clean-worker", CLEAN_WORKER_TESTS)
    else:
        run(
            "-c",
            "import html5lib, reportlab, weasyprint; weasyprint.HTML(string='<p>CI</p>').write_pdf()",
        )
        cov = ("--cov", f"--cov-config={ROOT / 'pyproject.toml'}", "--cov-report=")
        excluded = (
            *(f"--ignore={ROOT / path}" for path in CROSS_FILES),
            *suite_deselections(args.exclude_darwin_sandbox),
        )
        catalog_only_stage(
            python,
            work,
            env,
            excluded,
            cov,
            getattr(args, "catalog_workers", 1),
            run,
        )
        if env.get("PYXSD_RUN_EXAMPLE_RESOURCES") == "1":
            pytest_gate(
                run,
                work,
                "family-example-resources",
                ("tests",),
                (*cov, *excluded, "--cov-append", "-m", "example_resources"),
            )
        pytest_gate(
            run, work, "cross-distribution", (*CROSS_FILES, *CROSS_NODES), (*cov, "--cov-append")
        )
        run(
            "-m",
            "coverage",
            "json",
            "--rcfile",
            str(ROOT / "pyproject.toml"),
            "-o",
            str(args.coverage_json.resolve()),
        )


def patch_coverage(base, coverage_json):
    report = json.loads(coverage_json.read_text(encoding="utf-8"))
    if not report["meta"]["branch_coverage"]:
        raise ValueError("patch coverage requires branch coverage data")
    files = {}
    for path, file_data in report["files"].items():
        normalized = path.replace(os.sep, "/")
        _, marker, relative = normalized.rpartition("pyxsd_catalog/")
        if not marker or relative in files:
            raise ValueError(f"expected one coverage entry per production file: {path}")
        files[relative] = file_data
    if not files:
        raise ValueError("missing production coverage data")

    def git_diff(*options, paths):
        return subprocess.check_output(
            [
                "git",
                "diff",
                "--no-ext-diff",
                "--no-textconv",
                "--no-renames",
                *options,
                base,
                "--",
                *paths,
            ],
            text=True,
        )

    changed = git_diff("--name-only", "-z", "--diff-filter=AM", paths=(PRODUCTION,))
    misses = []
    lines = branches = 0
    for path in changed.rstrip("\0").split("\0"):
        if not path.endswith(".py"):
            continue
        touched = set()
        diff = git_diff("--unified=0", paths=(path,))
        for start, size in re.findall(r"^@@ .* \+(\d+)(?:,(\d+))? @@", diff, re.MULTILINE):
            touched.update(range(int(start), int(start) + int(size or "1")))
        data = files.get(path.removeprefix(PRODUCTION))
        if data is None:
            misses.append(f"{path}: missing coverage data")
            continue
        statements = set(data["executed_lines"]) | set(data["missing_lines"])
        lines += len(touched & statements)
        lines_uncovered = touched.intersection(data["missing_lines"])
        misses.extend(f"{path}:{line}: uncovered statement" for line in sorted(lines_uncovered))
        executed = {tuple(arc) for arc in data["executed_branches"]}
        missing = {tuple(arc) for arc in data["missing_branches"]}
        branches += sum(start in touched or end in touched for start, end in executed | missing)
        for start, end in sorted(missing):
            if start in touched or end in touched:
                misses.append(f"{path}:{start}: uncovered branch to {end}")
    if misses:
        raise ValueError("\n".join(misses))
    print(
        f"Production patch: {lines}/{lines} statements; {branches}/{branches} branch destinations covered"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "mode", choices=("core-only", "lazy-base", "clean-worker", "suite", "patch")
    )
    parser.add_argument("--coverage-json", type=Path, default=Path("coverage.json"))
    parser.add_argument(
        "--exclude-darwin-sandbox",
        action="store_true",
        help="deselect sandbox-exec-only tests in the Linux suite",
    )
    parser.add_argument(
        "--catalog-workers",
        type=int,
        choices=(1, 2, 3),
        default=1,
        help="catalog-only pytest processes: 1 serial, 2 or 3 bounded parallel groups",
    )
    parser.add_argument("--base", default="HEAD^", help="base Git revision for the patch gate")
    args = parser.parse_args()
    try:
        if args.mode == "patch":
            patch_coverage(args.base, args.coverage_json)
        else:
            scratch = Path(tempfile.gettempdir()).resolve()
            if any((directory / ".git").exists() for directory in (scratch, *scratch.parents)):
                raise ValueError("temporary directory must be outside a checkout (check TMPDIR)")
            with tempfile.TemporaryDirectory(prefix="catalog-wheel-", dir=scratch) as work:
                run_gates(args, Path(work))
    except (KeyError, OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{args.mode}: {error}\n")


if __name__ == "__main__":
    main()
