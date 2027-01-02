"""Documentation and example contracts for the declarative catalog.

The guidance documents, examples, package sources, components, and harness must
describe the declarative model exactly: logical manifest identities, recursive
``manifests/**/*.toml`` discovery, declarative schema sources, atomic graph
routes, display-only setup, backend-only extras, and family ownership. Every
executable documentation block—``sh``/``python`` fences in the top-level
README and ``examples/svg/README.md`` and the ``sh`` fences in the release
guide—runs as written against the installed candidate wheels. Non-renderer
blocks run under an outer OS network-denial wrapper; renderer-invoking blocks
rely on their provider's network-denying confinement profile, and only the
documented explicit acquisition steps may use network. All other documented
commands are prompt-prefixed ``console`` operator procedures that no test
executes, and no other document may carry an executable ``sh``/``python``
block. Retired identities, selectors, wrappers, and flat layouts stay retired.
"""

from __future__ import annotations

import hashlib
import importlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tomllib
from pathlib import Path

import pytest

import pyxsd_catalog
from host_channels import PANDOC_CHANNELS, host_command
from pandoc.fixtures import PANDOC_UPSTREAM_ID, PANDOC_UPSTREAM_URL, seed_pandoc_grammar
from pyxsd.catalog import (
    Catalog,
    FileCatalogSource,
    ResourceCache,
    VerifiedResourceStore,
    build_bundle,
    resolve_formula,
)
from source_inventory import example_notices, family_names, manifests, root_manifests

ROOT = Path(__file__).resolve().parents[2]
README = (ROOT / "README.md").read_text(encoding="utf-8")


def _text(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def _flat(text: str) -> str:
    return " ".join(text.split())


def _lower(text: str) -> str:
    return _flat(text).lower()


def _has_sentence(text: str, *parts: str, lower: bool = False) -> bool:
    sentences = re.split(r"(?<=[.!?])\s+", _flat(text))
    if lower:
        sentences = [sentence.lower() for sentence in sentences]
        parts = tuple(part.lower() for part in parts)
    return any(all(part in sentence for part in parts) for sentence in sentences)


def _fences(document: str, *kinds: str) -> list[tuple[str, str]]:
    return [
        (match.group(1), match.group(2))
        for match in re.finditer(r"```(\w+)\n(.*?)```", document, re.DOTALL)
        if match.group(1) in kinds
    ]


def _markdown_files() -> list[Path]:
    files = [ROOT / name for name in ("README.md", "AGENTS.md", "CONTRIBUTING.md", "CHANGELOG.md")]
    files.extend(sorted((ROOT / "docs").glob("*.md")))
    files.extend(sorted((ROOT / "examples").rglob("*.md")))
    return [path for path in files if path.is_file()]


def test_installed_source_is_recursive_family_manifests_only():
    package = Path(pyxsd_catalog.__file__).resolve().parent
    assert package.is_relative_to(Path(sys.prefix).resolve())
    source = ROOT / "src" / "pyxsd_catalog"
    expected = manifests(source)
    assert manifests(package) == expected
    assert family_names(package) == family_names(source)
    assert root_manifests(package) == root_manifests(source)
    assert not (package / "adapters").exists()
    assert not list(package.glob("**/manifests/__init__.py"))
    catalog = Catalog.discover(installed=True)
    catalog_sources = tuple(
        source for source in catalog.sources if source.startswith("installed:pyxsd-catalog:")
    )
    assert catalog_sources == tuple(
        f"installed:pyxsd-catalog:pyxsd-catalog:{item['manifest_id']}" for item in expected.values()
    )


def test_declared_entry_points_use_family_modules():
    project = tomllib.loads(_text("pyproject.toml"))
    entry_points = project["project"]["entry-points"]
    for group in ("pyxsd.providers", "pyxsd.bindings"):
        for name, value in entry_points[group].items():
            module, _, attribute = value.partition(":")
            assert module.startswith("pyxsd_catalog.") and attribute, (name, value)
            family = module.split(".")[1]
            assert family not in {"adapters", "manifests"}, (name, value)
    for name, value in entry_points["pyxsd.providers"].items():
        assert value.endswith(":provider"), (name, value)
    for name, value in entry_points["pyxsd.bindings"].items():
        assert value.endswith(f":{name}_extensions"), (name, value)
    assert project["project"]["dependencies"] == ["pyxsd>=1.6,<2"]


def test_console_fences_are_prompt_prefixed_operator_procedures():
    consoles = [
        (path, body)
        for path in _markdown_files()
        for _, body in _fences(path.read_text(encoding="utf-8"), "console")
    ]
    assert consoles, "documentation carries operator console procedures"
    for path, body in consoles:
        lines = [line for line in body.splitlines() if line.strip()]
        assert lines, path
        continued = False
        for line in lines:
            if continued:
                assert line.startswith((" " * 4, "  ")), (path.relative_to(ROOT), line)
            else:
                assert line.startswith("$ "), (path.relative_to(ROOT), line)
            continued = line.rstrip().endswith("\\")


def test_readme_console_fences_are_operator_install_guidance_only():
    consoles = _fences(README, "console")
    assert consoles, "README documents candidate installation"
    allowed = ("uv build", "uv pip install", "uv venv", "uvx", "uv lock")
    for _, body in consoles:
        for line in body.splitlines():
            command = line.lstrip("$ ").strip()
            if command:
                assert command.startswith(allowed), command
                assert "--with" not in command or "uvx" in command.split()[0]


def test_renderer_confinement_detection_matches_actual_renderer_blocks():
    assert _uses_confined_renderer("python -I examples/svg/render.py --job png")
    assert _uses_confined_renderer(
        "pyxsd pipeline run drawing.svg --formula catalog:x/formula/svg-png@1"
    )
    assert _uses_confined_renderer('await client.call_tool("pyxsd_pipeline_run", {})')
    assert not _uses_confined_renderer(
        "pyxsd catalog bundle build catalog:x/formula/svg-png@1 --offline --cache-root .cache"
    )
    assert not _uses_confined_renderer("pyxsd catalog lock create out/a.lock.json --offline")


def test_every_executable_documentation_block_is_covered_by_a_runner():
    executable = {
        path.relative_to(ROOT).as_posix()
        for path in _markdown_files()
        if _fences(path.read_text(encoding="utf-8"), "sh", "python")
    }
    # Application Python walkthroughs are covered by each source family's
    # example tests; find their owners from the server modules.
    application_readmes = {
        path.with_name("README.md").relative_to(ROOT).as_posix()
        for path in ROOT.glob("examples/*/server.py")
    }
    for readme in executable & application_readmes:
        assert (ROOT / "tests" / Path(readme).parent.name / "test_example_examples.py").is_file()
    assert executable - application_readmes == {
        "README.md",
        "examples/svg/README.md",
        "docs/releasing.md",
    }
    contributing = _text("CONTRIBUTING.md")
    assert not _fences(contributing, "sh", "python"), "CONTRIBUTING uses console procedures only"
    assert _fences(contributing, "console"), "CONTRIBUTING keeps its operator procedures"


def _write_private_project(work: Path) -> None:
    """Materialize the README's private project from its toml and xml fences."""
    toml_fences = [body for kind, body in _fences(README, "toml")]
    xml_fences = [body for kind, body in _fences(README, "xml")]
    assert len(toml_fences) == 2 and len(xml_fences) == 2
    stylesheet = xml_fences[0].encode("utf-8")
    digest = hashlib.sha256(stylesheet).hexdigest()
    manifest = toml_fences[1]
    assert manifest.count('sha256 = "') == 1
    private = work / "private"
    private.mkdir()
    (private / "catalog.toml").write_text(
        manifest.replace(re.search(r'sha256 = "([0-9a-f]{64})"', manifest).group(1), digest),
        encoding="utf-8",
    )
    (private / "ingredient-xhtml.xsl").write_bytes(stylesheet)
    (private / "ingredient.xml").write_bytes(xml_fences[1].encode("utf-8"))
    return None


def _command_env(work: Path) -> dict[str, str]:
    resvg = os.environ.get("PYXSD_RESVG_CLI") or shutil.which("resvg")
    assert resvg, "resvg 0.51.0 is required via PYXSD_RESVG_CLI or PATH"
    weasy = (
        os.environ.get("PYXSD_WEASYPRINT_CLI")
        or shutil.which("weasyprint")
        or str(Path(sys.executable).with_name("weasyprint"))
    )
    assert Path(weasy).is_file(), f"WeasyPrint CLI is required at {weasy}"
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
    env = {
        key: os.environ[key]
        for key in ("DYLD_FALLBACK_LIBRARY_PATH", "LANG", "LC_ALL")
        if key in os.environ
    }
    if sys.platform == "darwin":
        env.setdefault("DYLD_FALLBACK_LIBRARY_PATH", "/opt/homebrew/lib:/usr/local/lib")
    env["PATH"] = os.pathsep.join(dict.fromkeys(e for e in entries if e))
    env["PYXSD_RESVG_CLI"] = os.path.abspath(resvg)
    env["PYXSD_WEASYPRINT_CLI"] = os.path.abspath(weasy)
    env["HOME"] = str(work / "home")
    env["TMPDIR"] = str(work / "tmp")
    for folder in ("home", "tmp"):
        (work / folder).mkdir(parents=True, exist_ok=True)
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    return env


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
        # sandbox-exec is a restricted binary, so dyld drops DYLD_* variables on
        # the way in: restore the library path for the confined process itself.
        library_path = os.environ.get(
            "DYLD_FALLBACK_LIBRARY_PATH", "/opt/homebrew/lib:/usr/local/lib"
        )
        return (
            "/usr/bin/sandbox-exec",
            "-p",
            "(version 1)(allow default)(deny network*)",
            "/usr/bin/env",
            f"DYLD_FALLBACK_LIBRARY_PATH={library_path}",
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
    confined = not _requires_network(body) and not _uses_confined_renderer(body)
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
        script_path = work / f"readme_block_{index}.py"
        script_path.write_text(body, encoding="utf-8")
        argv = [sys.executable, "-I", str(script_path)]
    if confined:
        argv = [*_network_denied_prefix(work), *argv]
    return subprocess.run(
        argv, cwd=work, env=env, capture_output=True, text=True, timeout=600, check=False
    )


def test_broken_executable_block_is_rejected(tmp_path: Path):
    result = _run_block(
        "python", 'raise RuntimeError("broken example")', tmp_path, dict(os.environ), 0
    )
    assert result.returncode != 0
    assert "broken example" in result.stderr


@pytest.fixture(scope="module")
def readme_run(tmp_path_factory: pytest.TempPathFactory) -> dict:
    work = tmp_path_factory.mktemp("readme-work")
    (work / "examples").mkdir()
    shutil.copytree(
        ROOT / "examples" / "svg",
        work / "examples/svg",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    # Explicit acquisition provisions the verified store once; every README
    # block then runs offline against it.
    Catalog.discover().schema_source(
        "catalog:pyxsd-catalog/schema/svg-tiny-1.2@1", cache_root=work / ".cache"
    ).fetch()
    _write_private_project(work)
    env = _command_env(work)
    blocks = _fences(README, "sh", "python")
    assert [kind for kind, _ in blocks].count("sh") >= 4
    assert [kind for kind, _ in blocks].count("python") >= 4
    # The fixture provisions the verified cache once with an explicit
    # Catalog.schema_source(...).fetch(); no README block may touch the network.
    assert not [body for _, body in blocks if _requires_network(body)]
    assert not [body for _, body in blocks if "--allow-network" in body]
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
    results = []
    for index, (kind, body) in enumerate(blocks):
        completed = _run_block(kind, body, work, env, index)
        allowed = (
            {0, 1} if kind == "sh" and body.lstrip().startswith("pyxsd catalog check") else {0}
        )
        assert completed.returncode in allowed, (
            f"README block {index} ({kind}) failed with {completed.returncode}:\n"
            f"{body}\nSTDOUT:\n{completed.stdout[-3000:]}\nSTDERR:\n{completed.stderr[-3000:]}"
        )
        results.append(
            {"kind": kind, "body": body, "code": completed.returncode, "stdout": completed.stdout}
        )
    # The release guide's bundle, lock, and import commands run from the same
    # seeded cache and must work offline exactly as documented. They stage a
    # manual selection under ``staging/``, never inside the builder's release
    # asset directory, whose exact membership ``verify`` checks.
    releasing_blocks = _fences(_text("docs/releasing.md"), "sh")
    assert releasing_blocks
    for _kind, body in releasing_blocks:
        assert not _requires_network(body)
        assert "allow_network" not in body and "HttpClientTransport" not in body, body
        assert "--cache-root" in body, body
        if "pyxsd catalog lock" in body or "pyxsd catalog bundle" in body:
            assert "--offline" in body, body
        assert not _uses_confined_renderer(body), body
    staged = [
        target
        for _kind, body in releasing_blocks
        for target in re.findall(
            r"(?:--output |lock create |lock verify |catalog import )(\S+)", body
        )
    ]
    assert len(staged) == 7, staged
    assert all(target.startswith("staging/") for target in staged), staged
    for index, (kind, body) in enumerate(releasing_blocks):
        completed = _run_block(kind, body, work, env, 1000 + index)
        assert completed.returncode == 0, (
            f"releasing.md block {index} failed with {completed.returncode}:\n"
            f"{body}\nSTDOUT:\n{completed.stdout[-3000:]}\nSTDERR:\n{completed.stderr[-3000:]}"
        )
        results.append({"kind": kind, "body": body, "code": 0, "stdout": completed.stdout})
    return {"work": work, "env": env, "results": results}


def _open_bundle(path: Path) -> tarfile.TarFile:
    module = importlib.import_module(
        "compression.zstd" if sys.version_info >= (3, 14) else "backports.zstd"
    )
    return tarfile.open(fileobj=io.BytesIO(module.decompress(path.read_bytes())))


def _bundle_notice(path: Path) -> str:
    with _open_bundle(path) as archive:
        member = archive.extractfile("NOTICE")
        assert member is not None
        return member.read().decode("utf-8")


def test_readme_blocks_execute_in_document_order(readme_run):
    work = readme_run["work"]
    assert (work / "out/drawing.pdf").read_bytes().startswith(b"%PDF")
    article = (work / "out/article.pdf").read_bytes()
    ingredient = (work / "out/ingredient.pdf").read_bytes()
    for data in (article, ingredient):
        assert data.startswith(b"%PDF")
        assert b"pyxsd" not in data.lower() and b"weasyprint" not in data.lower()
        assert b"producer" not in data.lower()
    assert (work / "out/svg-pdf.lock.json").is_file()
    lock = json.loads((work / "out/svg-pdf.lock.json").read_text(encoding="utf-8"))
    assert lock["lock_version"] == 1 and "implementation" not in json.dumps(lock)
    assert lock["records"]["transforms"] == [
        "catalog:pyxsd-catalog/transform/svg-xhtml-package@1",
        "catalog:pyxsd-catalog/transform/xhtml-pdf@1",
    ]
    assert all("manifest_id" in item for item in lock["manifests"].values())
    # The release guide's manual selection checks stage formula-named bundles
    # and locks beside each other, outside the builder's release asset
    # directory, and import them offline from the same seeded cache.
    for name in ("svg-png", "svg-pdf"):
        bundle = work / "staging" / f"pyxsd_catalog-{name}-1.tar.zst"
        assert bundle.stat().st_size > 1_000_000, "a selected bundle carries the verified archive"
        assert (work / "staging" / f"{name}.lock.json").is_file()
        notice = _bundle_notice(bundle)
        for phrase in (
            "catalog:pyxsd-catalog/resource/svg-tiny-1.2@2008-12-22",
            "Copyright (c) 2008 W3C, MIT, ERCIM, Keio",
            "W3C copyright-software notice in style/W3C-WD.css",
            "CC BY-SA 3.0 self-declaration in examples/metadata-license.svg",
            "https://www.w3.org/Consortium/Legal/copyright-documents",
            "https://www.w3.org/Consortium/Legal/copyright-software",
            "http://creativecommons.org/licenses/by-sa/3.0/",
            "https://www.w3.org/TR/2008/REC-SVGTiny12-20081222/REC-SVGTiny12-20081222.zip",
            "separate clearance",
        ):
            assert phrase in notice, (name, phrase)
        assert "ubl-invoice-xhtml-xsl" not in notice
    imported = VerifiedResourceStore(ResourceCache(work / "import-cache"))
    assert imported.contains(
        Catalog.discover().get("catalog:pyxsd-catalog/resource/svg-tiny-1.2@2008-12-22")
    )
    imports = [r for r in readme_run["results"] if "pyxsd catalog import" in r["body"]]
    (imports,) = imports
    assert imports["stdout"].count("imported bundle:") == 2
    assert "existing catalog:pyxsd-catalog/resource/svg-tiny-1.2@2008-12-22" in imports["stdout"]

    info = next(r for r in readme_run["results"] if "pyxsd catalog info " in r["body"])
    assert "formula-route-" in info["stdout"] and "declared" in info["stdout"]
    assert "catalog:pyxsd-catalog/formula/svg-pdf@1" in info["stdout"]
    check = next(r for r in readme_run["results"] if "pyxsd catalog check " in r["body"])
    report = json.loads(check["stdout"])
    assert {candidate["state"] for candidate in report["candidates"]} <= {
        "available",
        "missing",
        "incompatible",
        "unverified",
    }
    assert all(candidate["instructions"] for candidate in report["candidates"])
    assert any(
        host_command(PANDOC_CHANNELS) in item["command"]
        for candidate in report["candidates"]
        for item in candidate["instructions"]
    )
    routes = next(r for r in readme_run["results"] if "pipeline routes" in r["body"])
    assert "implementation" not in routes["stdout"].lower()
    assert (
        json.loads((work / "out/svg-pdf.lock.json").read_text(encoding="utf-8"))["records"][
            "formula"
        ]
        == "catalog:pyxsd-catalog/formula/svg-pdf@1"
    )


def test_selected_bundle_notices_and_licenses_follow_their_own_resource_closure(
    readme_run, tmp_path
):
    catalog = Catalog.discover()
    store = VerifiedResourceStore(ResourceCache(tmp_path / "cache"))
    original = seed_pandoc_grammar(catalog, store)
    bundle = tmp_path / "xhtml-docx.tar.zst"
    build_bundle(
        resolve_formula(catalog, "catalog:pyxsd-catalog/formula/xhtml-docx@1"),
        store,
        bundle,
        catalog=catalog,
        transforms=(
            "catalog:pyxsd-catalog/transform/xhtml-pandoc-xml-ast@1",
            "catalog:pyxsd-catalog/transform/pandoc-xml-ast-docx@1",
        ),
        extension_policy="off",
    )
    svg = readme_run["work"] / "staging" / "pyxsd_catalog-svg-png-1.tar.zst"
    svg_notice = _bundle_notice(svg)
    notice = _bundle_notice(bundle)
    assert notice.partition("\nresources:\n")[2] == (
        f"  {PANDOC_UPSTREAM_ID}  GPL-2.0-or-later  {PANDOC_UPSTREAM_URL}\n"
    )
    svg_rows = svg_notice.partition("\nresources:\n")[2].splitlines()
    assert len(svg_rows) == 1
    assert svg_rows[0].split()[0] == "catalog:pyxsd-catalog/resource/svg-tiny-1.2@2008-12-22"
    assert "separate clearance" in svg_rows[0]
    assert "svg-tiny" not in notice and "ubl-invoice" not in notice
    assert "pandoc" not in svg_notice.lower() and "ubl-invoice" not in svg_notice
    with _open_bundle(bundle) as archive:
        [object_member] = [name for name in archive.getnames() if name.startswith("objects/")]
        assert archive.extractfile(object_member).read() == original
        assert b"Pandoc" in original


def test_readme_schema_only_manifest_loads_without_python(tmp_path: Path):
    [(_, toml_fence)] = [
        fence for fence in _fences(README, "toml") if 'namespace = "acme"' in fence[1]
    ]
    manifest = tmp_path / "acme.toml"
    manifest.write_text(toml_fence, encoding="utf-8")
    catalog = Catalog.load([FileCatalogSource(manifest)])
    source = catalog.schema_source("catalog:acme/schema/example-1-0@1")
    assert [str(record.id) for record in source.closure] == [
        "catalog:acme/resource/example-1-0-xsd@2026-12-24"
    ]
    assert source.binding.preset == "namespaced" and dict(source.binding.overrides) == {}
    assert source.acquisition.origins == ("https://schemas.example.org",)
    assert source.acquisition.max_response_bytes == 1048576
    assert source.resolver is None and source.schema.extensions is None
    assert (
        str(catalog.get("catalog:acme/format/example@1").suggested_schemas[0].to_id())
        == "catalog:acme/schema/example-1-0@1"
    )


def test_family_directories_match_the_documented_layout():
    package = ROOT / "src" / "pyxsd_catalog"
    for root in (package, Path(pyxsd_catalog.__file__).resolve().parent):
        families = family_names(root)
        assert not (root / "adapters").exists()
        assert not list(root.glob("**/manifests/__init__.py"))
        assert root_manifests(root)
        assert families == {
            path.name
            for path in root.iterdir()
            if path.is_dir() and path.name not in {"__pycache__", "manifests", "runners"}
        }
        for family in families:
            assert (root / family / "manifests").is_dir(), family
        assert example_notices(ROOT / "examples", families)
    for retired in ("core.toml", "html5lib.toml", "providers.toml", "formats_v2.toml"):
        assert not (package / "manifests" / retired).exists(), retired


def _assert_architecture_layout(architecture: str, package: Path) -> None:
    for item in (
        "svg/adapters/binding.py",
        "xhtml/adapters/composition.py",
    ):
        assert (package / item).is_file(), item
    for item in ("adapters", "xhtml/composition.py"):
        assert not (package / item).exists(), item

    manifests(package)
    for module in package.rglob("*.py"):
        relative = module.relative_to(package)
        assert {"assets", "manifests"}.isdisjoint(relative.parts[:-1]), (
            f"Python module in a data directory: {relative}"
        )
        assert module.stem.isidentifier(), f"Invalid module name: {relative}"
        for parent in module.parents:
            assert parent.name.isidentifier(), f"Invalid package name: {parent}"
            assert (parent / "__init__.py").is_file(), (
                f"Missing package initializer for {relative}: {parent.relative_to(package)}"
            )
            if parent == package:
                break


def test_architecture_matches_the_current_module_layout_and_ownership():
    _assert_architecture_layout(_text("docs/architecture.md"), ROOT / "src" / "pyxsd_catalog")


@pytest.fixture
def architecture_probe_package(tmp_path: Path) -> Path:
    return shutil.copytree(
        ROOT / "src" / "pyxsd_catalog",
        tmp_path / "pyxsd_catalog",
        ignore=shutil.ignore_patterns("__pycache__"),
    )


def test_architecture_layout_accepts_new_contributions(architecture_probe_package: Path):
    package = architecture_probe_package
    schema = package / "foo/manifests/schema.toml"
    schema.parent.mkdir(parents=True)
    schema.write_text(
        """catalog_version = 1
namespace = "pyxsd-catalog"
manifest_id = "foo/schema"
manifest_revision = "1"

[schemas.foo]
revision = "1"
language = "xsd"
resource = "resource/foo-xsd@1"

[resources.foo-xsd]
revision = "1"
url = "https://example.org/foo.xsd"
sha256 = "06baa0abfd9229015ebe96ec743ca2a891ded432fece6b577eb8fbf7f756a802a"
media_type = "application/xml"
license = "CC0-1.0"
""",
        encoding="utf-8",
    )
    (package / "manifests/extra-bare.toml").write_text(
        """catalog_version = 1
namespace = "pyxsd-catalog"
manifest_id = "extra-bare"
manifest_revision = "1"

[formats.architecture-probe]
revision = "1"
description = "Synthetic binary format."
representation = "binary"
media_type = "application/x-architecture-probe"
""",
        encoding="utf-8",
    )
    architecture = _text("docs/architecture.md")
    _assert_architecture_layout(architecture, package)

    (package / "foo/__init__.py").touch()
    (package / "foo/operations.py").write_text('"""Family operations."""\n', encoding="utf-8")
    _assert_architecture_layout(architecture, package)


@pytest.mark.parametrize(
    ("relative", "contents", "error"),
    [
        (
            "foo/manifests/schema.toml",
            'catalog_version = 1\nnamespace = "pyxsd-catalog"\n'
            'manifest_id = "wrong/schema"\nmanifest_revision = "1"\n',
            "foo/manifests/schema.toml",
        ),
        ("manifests/nested/extra.toml", "", "manifests/nested/extra.toml"),
        ("manifests/helper.py", "", "Python module in a data directory"),
        ("foo/helper.py", "", "Missing package initializer"),
        ("bad-name.py", "", "Invalid module name"),
        ("bad-name/__init__.py", "", "Invalid package name"),
    ],
)
def test_architecture_layout_rejects_invalid_source(
    architecture_probe_package: Path, relative: str, contents: str, error: str
):
    path = architecture_probe_package / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents, encoding="utf-8")
    with pytest.raises(AssertionError, match=re.escape(error)):
        _assert_architecture_layout(_text("docs/architecture.md"), architecture_probe_package)


# --- contributor walkthroughs -------------------------------------------------

WALKTHROUGHS = {
    "add a bare format": {
        "heading": "### Add a bare format",
        "files": (
            "src/pyxsd_catalog/manifests/formats.toml",
            "tests/formats/test_bare_formats.py",
        ),
        "keys": ("[formats.<name>]", 'representation = "', 'media_type = "'),
        "commands": (
            '"$TEST_ENV/bin/python" -m pytest -q tests/packaging/test_wheel_contents.py',
            "python scripts/generate_route_matrix.py",
            "python scripts/generate_route_matrix.py --check",
        ),
        "scope": (
            "no package or `__init__.py`",
            "no entry-point",
            "no provider, adapter, release-policy, or generator file",
            "bump `manifest_revision`",
        ),
    },
    "add a schema-only family": {
        "heading": "### Add a schema-only family",
        "files": (
            "src/pyxsd_catalog/foo/manifests/schema.toml",
            "src/pyxsd_catalog/foo/SOURCES.md",
            "tests/foo/test_schema_source.py",
        ),
        "keys": (
            'manifest_id = "foo/schema"',
            "[schemas.<name>]",
            "closure =",
            "binding =",
            "acquisition =",
            "resolver =",
            "extensions =",
        ),
        "commands": (
            '"$TEST_ENV/bin/python" -m pytest -q tests/foo/test_schema_source.py',
            "tests/packaging/test_wheel_contents.py",
        ),
        "scope": (
            "no central family list",
            "no factory",
            "no provider",
            "no adapter",
            "no `pyproject.toml`",
        ),
    },
    "add a toml-plus-stylesheet transform": {
        "heading": "### Add a TOML-plus-stylesheet transform",
        "files": (
            "src/pyxsd_catalog/foo/manifests/publication.toml",
            "src/pyxsd_catalog/foo/assets/",
            "src/pyxsd_catalog/foo/SOURCES.md",
            "tests/foo/test_publication_routes.py",
        ),
        "keys": (
            "[formats.foo]",
            "[resources.<name>]",
            "path = ",
            "sha256 = ",
            "byte_size = ",
            "license = ",
            "[transforms.<name>]",
            'provider = "catalog:pyxsd/provider/xslt@1"',
            'capability = "transform.xslt"',
            "resources = { stylesheet = ",
            "guarantees = ",
            "preserves = ",
            "[formulas.<name>]",
        ),
        "commands": (
            "python scripts/generate_route_matrix.py",
            "python scripts/generate_route_matrix.py --check",
            '"$TEST_ENV/bin/python" -m pytest -q tests/foo/test_publication_routes.py',
            "tests/packaging/test_wheel_contents.py",
        ),
        "scope": (
            "no python wrapper",
            "no provider entry point",
            "no generator table",
            "no release suffix list",
            "no other family",
        ),
    },
    "add another binding collection": {
        "heading": "### Add another binding collection",
        "files": (
            "src/pyxsd_catalog/foo/extensions.py",
            "src/pyxsd_catalog/foo/manifests/operations.toml",
            '[project.entry-points."pyxsd.bindings"]',
            "tests/foo/test_extensions.py",
        ),
        "keys": (
            '[[extensions."pyxsd.bindings.v1".collections]]',
            "name = ",
            "revision = ",
            "target = ",
            "binding = ",
            'supplier = "pyxsd-catalog"',
            "implementation_revision = ",
            "entry_point = ",
            "# BEGIN GENERATED EXTENSION INVENTORY",
            "# END GENERATED EXTENSION INVENTORY",
            'foo = "pyxsd_catalog.foo.extensions:foo_extensions"',
        ),
        "commands": (
            "python scripts/generate_extension_inventory.py "
            "src/pyxsd_catalog/foo/manifests/operations.toml",
            "python scripts/generate_extension_inventory.py --check "
            "src/pyxsd_catalog/foo/manifests/operations.toml",
            '"$TEST_ENV/bin/python" -m pytest -q tests/foo/test_extensions.py',
            "python scripts/generate_route_matrix.py",
            "python scripts/generate_route_matrix.py --check",
        ),
        "scope": (
            "the one necessary publication",
            "need no family-specific change",
            "never load a supplier",
        ),
    },
    "add a reusable provider": {
        "heading": "### Add a reusable provider",
        "files": (
            "src/pyxsd_catalog/foo/manifests/provider.toml",
            "src/pyxsd_catalog/foo/adapters/__init__.py",
            "src/pyxsd_catalog/foo/adapters/<name>.py",
            '[project.entry-points."pyxsd.providers"]',
            "tests/foo/test_<name>_adapter.py",
        ),
        "keys": (
            "[providers.<name>]",
            'kind = "python"',
            'distribution = "pyxsd-catalog"',
            'entry_point = "<name>"',
            "capabilities = ",
            "[requirements.<name>]",
            "setup = { summary = ",
            'provider = "provider/<name>@1"',
            "modes = [",
            "provider = <name>provider",
            '<name> = "pyxsd_catalog.foo.adapters.<name>:provider"',
            "`bundle`",
        ),
        "commands": (
            '"$TEST_ENV/bin/python" -m pytest -q tests/foo/test_<name>_adapter.py',
            '"$TEST_ENV/bin/python" -I scripts/test_installed_wheel.py lazy-base',
            "python scripts/generate_route_matrix.py",
            "python scripts/generate_route_matrix.py --check",
        ),
        "scope": (
            "core, release selection, and generic packaging tests need no family-specific edit",
            "display-only",
            "import-free",
            "never owns vocabulary semantics",
        ),
    },
    "replace one record for one application": {
        "heading": "### Replace one record only for one application",
        "files": (
            "private/override/catalog.toml",
            "FileCatalogSource(",
            "overrides=(GOAL,)",
        ),
        "keys": (
            'namespace = "pyxsd-catalog"',
            "catalog_overrides",
            "--catalog-override FULL_ID",
        ),
        "commands": ('"$TEST_ENV/bin/python" -m pytest -q tests/integration/test_toml_formula.py',),
        "scope": (
            "only that `catalog` instance",
            "installed sources receive no override grant",
            "other applications are unchanged",
            "supplier trust",
            "catalogconflict",
            "never inherits",
        ),
    },
}


def _walkthrough(heading: str) -> str:
    contributing = _text("CONTRIBUTING.md")
    assert contributing.count(heading) == 1, heading
    start = contributing.index(heading) + len(heading)
    following = [
        offset
        for offset in (
            contributing.index(spec["heading"])
            for spec in WALKTHROUGHS.values()
            if spec["heading"] != heading
        )
        if offset > start
    ]
    section = contributing[start : min(following) if following else len(contributing)]
    assert "\n### " not in section, heading
    return section


@pytest.mark.parametrize("name", sorted(WALKTHROUGHS))
def test_each_walkthrough_names_destination_files_keys_commands_and_scope(name):
    section = _walkthrough(WALKTHROUGHS[name]["heading"])
    lowered = _lower(section)
    flat = " ".join(section.split())
    missing = [item for item in WALKTHROUGHS[name]["files"] if item not in flat]
    assert missing == [], ("files", missing)
    missing = [item for item in WALKTHROUGHS[name]["keys"] if item.lower() not in lowered]
    assert missing == [], ("keys", missing)
    missing = [item for item in WALKTHROUGHS[name]["commands"] if item not in flat]
    assert missing == [], ("commands", missing)
    # The scope boundaries are stated in prose exactly as the design fixes them.
    missing = [item for item in WALKTHROUGHS[name]["scope"] if item not in lowered]
    assert missing == [], ("scope", missing)
    # Every walkthrough validates against the installed wheels.
    assert '"$TEST_ENV/bin/python" -m pytest -q' in section
    assert section.count("```") % 2 == 0


def test_bare_format_walkthrough_does_not_require_unrelated_test_edits():
    section = _walkthrough("### Add a bare format")
    prose = _flat(re.sub(r"^```[^\n]*\n.*?^```", "", section, flags=re.M | re.S))
    for unrelated in (
        "tests/packaging/test_wheel_contents.py",
        "tests/pandoc/test_routes.py",
        "tests/svg/test_publication_routes.py",
        "tests/xrechnung/test_records.py",
    ):
        assert unrelated not in prose, unrelated
    assert "No unrelated test edits" in prose
    assert "Tests read the current revision from the source declaration" in prose


def test_walkthroughs_are_complete_accurate_and_console_only():
    contributing = _text("CONTRIBUTING.md")
    headings = re.findall(r"^### (.+)$", contributing, re.M)
    for spec in WALKTHROUGHS.values():
        assert spec["heading"][4:] in headings, spec["heading"]
    # The exact destination files exist for the shipped families the
    # walkthroughs generalize; no invented flag or family is named.
    for relative in (
        "src/pyxsd_catalog/manifests/formats.toml",
        "src/pyxsd_catalog/bpmn/manifests/schema.toml",
        "tests/bpmn/test_schema_source.py",
        "src/pyxsd_catalog/xrechnung/manifests/publication.toml",
        "src/pyxsd_catalog/xrechnung/assets/invoice-xhtml.xsl",
        "src/pyxsd_catalog/xrechnung/SOURCES.md",
        "src/pyxsd_catalog/ubl/extensions.py",
        "src/pyxsd_catalog/ubl/manifests/operations.toml",
        "src/pyxsd_catalog/html/manifests/provider.toml",
        "src/pyxsd_catalog/html/adapters/__init__.py",
        "src/pyxsd_catalog/html/adapters/html5lib.py",
    ):
        assert (ROOT / relative).is_file(), relative
    for invented in ("--family", "--manifest", "--format=", "pyxsd catalog generate"):
        assert invented not in contributing, invented
    # Walkthroughs are operator procedures: prompt-prefixed console fences for
    # commands and inline code for Python; the only other fences are TOML
    # snippets, and every one of them must be valid TOML.
    assert not _fences(contributing, "sh", "python")
    snippets = [body for _, body in _fences(contributing, "toml")]
    assert len(snippets) >= 3
    for body in snippets:
        tomllib.loads(body)
    for _, body in _fences(contributing, "console"):
        for line in body.splitlines():
            command = line.lstrip("$ ").strip()
            if command and not line.startswith("    "):
                assert not command.startswith("pytest "), line
    # The private override walkthrough shows the exact scope in prose and the
    # exact syntax in inline code, and names the CLI/MCP confirmation the
    # override mechanism requires.
    override = _walkthrough(WALKTHROUGHS["replace one record for one application"]["heading"])
    assert '`project = FileCatalogSource(Path("private/override"), overrides=(GOAL,))`' in override
    assert '`GOAL = "catalog:pyxsd-catalog/formula/svg-png@1"`' in override
    assert 'catalog.overrides == {GOAL: "private/override/catalog.toml"}' in override
    assert _has_sentence(override, "--catalog-override", "--catalog", "requires", lower=True)
    assert "`--catalog PATH`" in override and "catalog_manifests" in override
    # The stylesheet snippet declares its own input format and needs no
    # undeclared profile record; the provider walkthrough names every valid
    # requirement kind, including a composed `bundle`.
    stylesheet = _walkthrough(WALKTHROUGHS["add a toml-plus-stylesheet transform"]["heading"])
    assert "profile/foo@1" not in stylesheet
    assert "[formats.foo]" in stylesheet
    provider = _walkthrough(WALKTHROUGHS["add a reusable provider"]["heading"])
    assert _has_sentence(provider, "`bundle`", "`data`", lower=True)


def _console_lines(section: str) -> list[str]:
    return [
        line
        for _, body in _fences(section, "console")
        for line in body.splitlines()
        if line.strip()
    ]


def _pytest_paths(line: str) -> list[str]:
    return [token for token in line.split() if token.endswith(".py") and "/" in token]


CONDITIONAL_MARKER = "# once created"


def test_console_validation_paths_exist_or_are_marked_conditional():
    """Every pytest path in a walkthrough command must exist, be the file the
    walkthrough creates, or be explicitly conditional."""
    declared = {
        name: {item for item in spec["files"] if item.startswith(("tests/", "src/"))}
        for name, spec in WALKTHROUGHS.items()
    }
    conditional: list[str] = []
    for name, spec in WALKTHROUGHS.items():
        section = _walkthrough(spec["heading"])
        for line in _console_lines(section):
            if "pytest" not in line:
                continue
            paths = _pytest_paths(line)
            assert paths, line
            for path in paths:
                if (ROOT / path).is_file():
                    continue
                if CONDITIONAL_MARKER in line:
                    conditional.append(path)
                    continue
                assert path in declared[name], (name, path)
    assert "tests/formats/test_bare_formats.py" in conditional
    # The bare-format validation block always runs an existing gate; only the
    # focused format test is conditional on its creation.
    bare = _walkthrough(WALKTHROUGHS["add a bare format"]["heading"])
    unconditional = [
        line for line in _console_lines(bare) if "pytest" in line and CONDITIONAL_MARKER not in line
    ]
    assert unconditional
    assert all((ROOT / path).is_file() for line in unconditional for path in _pytest_paths(line))
    conditional_lines = [
        line for line in _console_lines(bare) if "pytest" in line and CONDITIONAL_MARKER in line
    ]
    assert len(conditional_lines) == 1
    assert "tests/formats/test_bare_formats.py" in conditional_lines[0]
