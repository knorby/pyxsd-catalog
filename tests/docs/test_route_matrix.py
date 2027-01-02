"""Generated route matrix: complete, declaration-only, deterministic, generic.

``scripts/generate_route_matrix.py`` derives ``docs/routes.md`` from installed
public declarations and core's declaration-only preflight. A synthetic formula
contribution proves that direct and indirect routes, structurally ineligible
candidates, locally blocked candidates, and more than 32 candidates all appear
without any generator edit, that generation is deterministic, that ``--check``
fails on drift without writing, and that generation imports no provider or
supplier, reads no resource, and opens no network connection. The committed
document must stay current for the installed catalog.
"""

from __future__ import annotations

import ast
import hashlib
import importlib
import importlib.util
import re
import socket
import subprocess
import sys
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest

from pyxsd.catalog import (
    Catalog,
    CatalogDefinitionError,
    CatalogResourcePolicy,
    FetchMode,
    FileCatalogSource,
    FormulaPreflight,
    ResourceCache,
    VerifiedResourceStore,
    resolve_formula,
)
from pyxsd.pipeline import (
    DocumentProvenance,
    FormatRef,
    PipelineDocument,
    RoutePlanner,
    SourceRef,
)
from pyxsd.providers import ProviderProbe, ProviderRegistry
from pyxsd.remote import RemoteResourcePolicy
from pyxsd.resource_policy import ResourceData
from source_inventory import family_names

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "generate_route_matrix.py"
DOCUMENT = ROOT / "docs" / "routes.md"

NS = "catalog:demo"
FORMULA = f"{NS}/formula/output@1"
SOURCE = f"{NS}/format/source@1"
MID = f"{NS}/format/mid@1"
TARGET = f"{NS}/format/target@1"
RESOURCE = f"{NS}/resource/data@1"
PROVIDER = f"{NS}/provider/demo@1"
ABSENT_ENGINE = f"{NS}/requirement/absent-engine@1"
DIRECT = f"{NS}/transform/direct@1"
TO_MID = f"{NS}/transform/to-mid@1"
MID_TO_TARGET = f"{NS}/transform/mid-to-target@1"
NORMALIZING = f"{NS}/transform/lexical-drop@1"
BLOCKED = f"{NS}/transform/blocked@1"
ALTERNATIVES = tuple(f"{NS}/transform/alt-{index:02d}@1" for index in range(1, 32))
# 33 one-step preserving edges, one preserving edge whose only mode needs an
# executable no environment installs, one normalizing edge, and one two-edge
# path through the intermediate format: 35 candidates, 34 of them eligible.
CANDIDATES = 35
CONTENT = b"verified synthetic resource bytes\n"
# Catalog families and provider tools the generator must never name.
FAMILY_NAMES = tuple(
    sorted(family_names(ROOT / "src" / "pyxsd_catalog") | {"resvg", "weasyprint", "reportlab"})
)
# The only catalog modules ordinary discovery may import: the package and its
# generic source factory. Every other ``pyxsd_catalog`` module is a provider,
# runner, or supplier.
ALLOWED_CATALOG_MODULES = {"pyxsd_catalog", "pyxsd_catalog.catalog"}


@pytest.fixture(scope="module")
def generator():
    spec = importlib.util.spec_from_file_location("generate_route_matrix", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
        yield module
    finally:
        sys.modules.pop(spec.name, None)


def _edge(name: str, *, source: str = "source", output: str = "target", extra: str = "") -> str:
    lines = [
        f"[transforms.{name}]",
        'revision = "1"',
        f'description = "Synthetic edge {name}."',
        f'input = "format/{source}@1"',
        f'output = "format/{output}@1"',
        'provider = "provider/demo@1"',
        'capability = "convert"',
        'resources = { data = "resource/data@1" }',
    ]
    if name != "lexical-drop":
        lines.append('preserves = ["lexical-values"]')
    if extra:
        lines.append(extra)
    return "\n".join(lines) + "\n\n"


def _manifest(path: Path) -> Path:
    """Write one formula whose graph yields direct, indirect, ineligible, and
    locally blocked candidates beyond the interactive result cap."""

    header = f"""\
catalog_version = 1
manifest_id = "demo/routes"
namespace = "demo"
manifest_revision = "1"

[resources.data]
revision = "1"
description = "Synthetic verified resource reached by every edge."
url = "https://example.invalid/data.txt"
sha256 = "{hashlib.sha256(CONTENT).hexdigest()}"
byte_size = {len(CONTENT)}
media_type = "text/plain"
license = "Apache-2.0"

[formats.source]
revision = "1"
description = "Synthetic source format."
representation = "xdm-document"
media_type = "application/xml"

[formats.mid]
revision = "1"
description = "Synthetic intermediate format."
representation = "xdm-document"
media_type = "application/xml"

[formats.target]
revision = "1"
description = "Synthetic target format."
representation = "xdm-document"
media_type = "application/xml"

[formats.unused]
revision = "1"
representation = "xdm-document"
media_type = "application/xml"

[providers.demo]
revision = "1"
description = "Synthetic provider without an installed entry point."
kind = "python"
distribution = "demo"
entry_point = "demo"
capabilities = ["convert"]

[requirements.absent-engine]
revision = "1"
description = "Executable that no test environment installs."
layer = "non-python"
kind = "executable"
requires = {{ executable = "absent-demo-engine" }}
setup = {{ summary = "Install the synthetic engine; the blocked route stays eligible without it.", package = "absent-demo-engine", channels = {{ manual = "https://example.invalid/engine" }} }}

"""
    footer = """\
[formulas.output]
revision = "1"
description = "Synthetic goal with direct, indirect, ineligible, and locally blocked candidates."
input = "format/source@1"
output = "format/target@1"
preserves = ["lexical-values"]

[formulas.unreachable]
revision = "1"
input = "format/source@1"
output = "format/unused@1"
"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        header
        + _edge("direct", extra='fidelity = "faithful"\ncost = 2')
        + "".join(_edge(f"alt-{index:02d}") for index in range(1, 32))
        + _edge("to-mid", output="mid")
        + _edge("mid-to-target", source="mid")
        + _edge("lexical-drop", extra='loss = "formatting"')
        + _edge(
            "blocked",
            extra=(
                'modes = [{ transport = "cli", requirements = ["requirement/absent-engine@1"] }]'
            ),
        )
        + footer,
        encoding="utf-8",
    )
    return path


@pytest.fixture
def synthetic(tmp_path):
    """Return the synthetic catalog and a verified store holding its resource."""
    catalog = Catalog.load([FileCatalogSource(_manifest(tmp_path / "routes.toml"))])
    store = VerifiedResourceStore(ResourceCache(tmp_path / "cache"))
    record = catalog.get(RESOURCE)
    store.put(record, ResourceData(record.url, CONTENT), provenance=record.provenance)
    return catalog, store


@pytest.fixture
def installed(tmp_path):
    """Return the installed catalog and an empty verified store."""
    return Catalog.discover(), VerifiedResourceStore(ResourceCache(tmp_path / "cache"))


class _DemoProvider:
    """An in-process provider that makes local readiness observable."""

    def probe(self, context):
        return ProviderProbe(
            context.provider_id, True, frozenset({"convert"}), None, None, {}, None
        )

    def supports_transport(self, transport, policy, context=None):
        return transport == "in-process"

    def transform(self, record, *, resources, context):
        pytest.fail("route matrix generation must never execute a transform")


def _chain(route) -> str:
    return ",".join(str(step.transform_id) for step in route.steps)


def _row(text: str, token: str) -> str:
    lines = [line for line in text.splitlines() if token in line]
    assert len(lines) == 1, (token, len(lines))
    return lines[0]


def _local_check(catalog, store):
    """Check the synthetic formula with the provider present and nothing on PATH."""
    registry = ProviderRegistry(catalog=catalog)
    registry.register(catalog.get(PROVIDER), _DemoProvider)
    policy = CatalogResourcePolicy(
        catalog, RemoteResourcePolicy(), store=store, fetch_mode=FetchMode.OFFLINE
    )
    return FormulaPreflight(
        catalog, store, providers=registry, policy=policy, search_paths=(), environment={}
    ).check(FORMULA, extension_policy="off")


def _interactive(catalog, store):
    """Plan the synthetic formula the way an interactive caller does."""
    policy = CatalogResourcePolicy(
        catalog, RemoteResourcePolicy(), store=store, fetch_mode=FetchMode.OFFLINE
    )
    planner = RoutePlanner(
        catalog, providers=ProviderRegistry(catalog=catalog), resource_policy=policy
    )
    source = FormatRef("application/xml", catalog_id=SOURCE, representation="xdm-document")
    target = FormatRef("application/xml", catalog_id=TARGET, representation="xdm-document")
    document = PipelineDocument((), source, provenance=DocumentProvenance(SourceRef("routes")))
    return planner.routes(document, target, source=source, formula=FORMULA, declared_only=True)


# --- behavior over a synthetic contribution ---------------------------------


def test_direct_and_indirect_routes_appear_without_generator_edits(generator, synthetic):
    catalog, store = synthetic
    text = generator.render(catalog, store)
    routes = {
        _chain(route): route for route in FormulaPreflight(catalog, store).describe(FORMULA).routes
    }
    indirect = routes[f"{TO_MID},{MID_TO_TARGET}"]
    assert indirect.id != routes[DIRECT].id
    # The indirect chain names both steps with their transports and the
    # intermediate format; the direct chain names its single step.
    row = _row(text, f"`{indirect.id}`")
    for token in (TO_MID, MID_TO_TARGET, MID, "indirect", "`eligible`", "`declared`"):
        assert token in row, token
    row = _row(text, f"`{routes[DIRECT].id}`")
    for token in (DIRECT, "direct", "`eligible`", "`declared`", RESOURCE):
        assert token in row, token
    assert TO_MID not in row
    # The formula description and its route-wide constraints are documented.
    assert (
        "Synthetic goal with direct, indirect, ineligible, and locally blocked candidates." in text
    )
    assert "| Preserves (every edge) | `lexical-values` |" in text
    assert "`convert`" in _row(text, f"| `{PROVIDER}` |")
    # Format nodes count the edges that name them.
    assert _row(text, f"| `{SOURCE}` |").endswith("| 0 | 35 |")
    assert _row(text, f"| `{TARGET}` |").endswith("| 35 | 0 |")
    # Declared quality metadata appears on the edge and in its route.
    edge = _row(text, f"| `{DIRECT}` |")
    for token in ("fidelity `faithful`", "cost 2"):
        assert token in edge, token
    assert "loss `formatting`" in _row(text, f"| `{NORMALIZING}` |")
    # A formula with no connecting edges and no description is still listed.
    assert "### `catalog:demo/formula/unreachable@1`" in text
    assert "No route is discovered for this formula." in text
    unused = _row(text, f"| `{NS}/format/unused@1` |")
    assert unused.endswith("| 0 | 0 |")
    # The route table names the full source-to-target path, not only
    # intermediate nodes, and the summary counts every documented section.
    assert "| Format path |" in text
    assert "| Intermediate formats |" not in text
    for section in (
        "Formats",
        "Transform edges",
        "Providers",
        "Runtime requirements",
        "Profiles",
        "Formulas",
    ):
        assert f"| {section} |" in text, section
    assert "| Profiles | 0 |" in text
    indirect_row = _row(text, f"`{indirect.id}`")
    assert f"{SOURCE}` → `{MID}` → `{TARGET}" in indirect_row, indirect_row
    # Every record the contribution declares is documented by canonical ID.
    for identity in (SOURCE, MID, TARGET, DIRECT, TO_MID, MID_TO_TARGET, PROVIDER, FORMULA):
        assert identity in text, identity
    # Nothing environment-specific leaks into the document.
    lowered = text.lower()
    for leak in (sys.prefix.lower(), sys.platform, "darwin", "/users/", "/private/"):
        assert leak not in lowered, leak


def test_every_candidate_survives_the_interactive_cap_with_visible_states(generator, synthetic):
    catalog, store = synthetic
    capped = _interactive(catalog, store)
    assert len(capped.available) + len(capped.blocked) < CANDIDATES
    assert capped.omitted_available + capped.omitted_blocked > 0
    described = FormulaPreflight(catalog, store).describe(FORMULA)
    assert len(described.routes) == CANDIDATES
    text = generator.render(catalog, store)
    listed = re.findall(r"^\| `(formula-route-[0-9a-f]{64})` \|", text, re.M)
    assert listed == sorted(route.id for route in described.routes)
    assert len(listed) == CANDIDATES
    routes = {_chain(route): route for route in described.routes}
    ineligible = _row(text, f"`{routes[NORMALIZING].id}`")
    assert "| `ineligible` | `ineligible` |" in ineligible
    assert "`declared`" not in ineligible
    assert f"transform {NORMALIZING} does not preserve lexical-values" in ineligible
    for chain in (DIRECT, *ALTERNATIVES, f"{TO_MID},{MID_TO_TARGET}", BLOCKED):
        row = _row(text, f"`{routes[chain].id}`")
        assert "| `eligible` | `declared` |" in row, chain
    assert sum("`ineligible`" in line for line in text.splitlines() if line.startswith("| `")) == 1
    assert f"| Route candidates | {CANDIDATES} ({CANDIDATES - 1} eligible, 1 ineligible) |" in text


def test_locally_blocked_candidate_stays_visible_with_its_declared_needs(generator, synthetic):
    catalog, store = synthetic
    checked = _local_check(catalog, store)
    states = {_chain(route): route for route in checked.routes}
    assert states[BLOCKED].state == "blocked"
    assert states[NORMALIZING].state == "ineligible"
    assert states[DIRECT].state == "available"
    # The declaration-only document keeps the locally blocked route as an
    # eligible candidate and names what it needs instead of a local verdict.
    text = generator.render(catalog, store)
    row = _row(text, f"`{states[BLOCKED].id}`")
    assert "`eligible`" in row and "`declared`" in row
    assert f"`{BLOCKED}` (`cli`)" in row
    requirement = _row(text, f"| `{ABSENT_ENGINE}` |")
    for token in (
        "`non-python` / `executable`",
        "absent-demo-engine",
        "Install the synthetic engine",
        "package: absent-demo-engine",
    ):
        assert token in requirement, token
    assert "https://example.invalid/engine" in text
    header = " ".join(text.split())
    assert "`available` or `blocked`" in header and "pyxsd catalog check" in header
    # No cell renders a missing optional field as the literal word None.
    assert "| None |" not in text


def test_generation_is_deterministic_and_idempotent(generator, synthetic, tmp_path, monkeypatch):
    catalog, store = synthetic
    first = generator.render(catalog, store)
    assert first == generator.render(catalog, store)
    assert first.endswith("\n") and "\r" not in first
    # A local check that probes and verifies resources leaves the document
    # unchanged: the text depends on declarations only.
    _local_check(catalog, store)
    assert generator.render(catalog, store) == first
    # Writing twice yields identical bytes and the second run rewrites nothing.
    target = tmp_path / "docs" / "routes.md"
    target.parent.mkdir()
    monkeypatch.setattr(generator, "TARGET", target)
    monkeypatch.setattr(generator, "discover_catalog", lambda: catalog)
    assert generator.main([]) == 0
    written = target.read_bytes()
    assert written == first.encode("utf-8")
    target.chmod(0o444)
    assert generator.main([]) == 0  # up to date: no write is attempted
    assert target.read_bytes() == written


# --- command-line modes -------------------------------------------------------


def test_check_reports_drift_without_writing(generator, synthetic, tmp_path, monkeypatch, capsys):
    catalog, _store = synthetic
    target = tmp_path / "routes.md"
    target.write_text("# stale\n", encoding="utf-8")
    monkeypatch.setattr(generator, "TARGET", target)
    monkeypatch.setattr(generator, "discover_catalog", lambda: catalog)
    assert generator.main(["--check"]) == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert f"{target}: generated route matrix is out of date" in err
    assert "python scripts/generate_route_matrix.py" in err
    diff = [line for line in err.splitlines() if line[:1] in "+-"]
    assert diff[:2] == [f"--- {target}", f"+++ {target} (expected)"]
    assert "-# stale" in diff
    assert any(line.startswith("+# ") for line in diff)
    assert target.read_text(encoding="utf-8") == "# stale\n"
    # A missing document is drift too.
    target.unlink()
    assert generator.main(["--check"]) == 1
    assert f"+++ {target} (expected)" in capsys.readouterr().err
    assert not target.exists()
    # The default mode creates the document.
    assert generator.main([]) == 0
    expected = target.read_bytes()
    assert expected != b"# stale\n"
    # An up-to-date document passes either mode without writing or printing.
    target.chmod(0o444)
    for argv in (["--check"], []):
        assert generator.main(argv) == 0
        out, err = capsys.readouterr()
        assert out == "" and err == ""
    assert target.read_bytes() == expected


def test_input_and_write_failures_write_nothing(
    generator, synthetic, tmp_path, monkeypatch, capsys
):
    catalog, _store = synthetic

    def broken():
        raise CatalogDefinitionError("malformed record")

    target = tmp_path / "docs" / "routes.md"
    monkeypatch.setattr(generator, "TARGET", target)
    monkeypatch.setattr(generator, "discover_catalog", broken)
    for argv in ([], ["--check"]):
        assert generator.main(argv) == 2
        assert capsys.readouterr().err == "generate_route_matrix: malformed record\n"
        assert not target.exists()
    monkeypatch.setattr(generator, "discover_catalog", lambda: catalog)
    # An unwritable destination fails with status 2 and a diagnostic.
    target.parent.mkdir()
    target.write_bytes(b"# stale\n")
    target.chmod(0o444)
    assert generator.main([]) == 2
    assert capsys.readouterr().err.startswith("generate_route_matrix: ")
    assert target.read_bytes() == b"# stale\n"


# --- hard proofs: no provider, supplier, resource read, or network -----------


class _ImportBlocker:
    """Refuse every catalog module except the generic source factory."""

    def __init__(self) -> None:
        self.attempts: list[str] = []

    def find_spec(self, fullname, path=None, target=None):
        if fullname in ALLOWED_CATALOG_MODULES or not fullname.startswith("pyxsd_catalog"):
            return None
        self.attempts.append(fullname)
        raise ImportError(f"route matrix generation must not import {fullname}")


class _DeniedSocket(socket.socket):
    def __init__(self, *args, **kwargs):
        raise AssertionError("route matrix generation opened a socket")


@pytest.fixture
def sealed(monkeypatch) -> Iterator[list[str]]:
    """Block provider/supplier imports, resource reads, and network access."""
    calls: list[str] = []

    def denied(*args, **kwargs):
        calls.append("network")
        raise AssertionError("route matrix generation used the network")

    def refusing(name):
        def refuse(self, *args, **kwargs):
            calls.append(name)
            raise AssertionError(f"route matrix generation used the resource store ({name})")

        return refuse

    monkeypatch.setattr(socket, "socket", _DeniedSocket)
    monkeypatch.setattr(socket, "create_connection", denied)
    monkeypatch.setattr(socket, "getaddrinfo", denied)
    monkeypatch.setattr(urllib.request, "urlopen", denied)
    for name in ("read_local", "cached", "contains", "put"):
        monkeypatch.setattr(VerifiedResourceStore, name, refusing(name))
    blocker = _ImportBlocker()
    before = set(sys.modules)
    sys.meta_path.insert(0, blocker)
    try:
        yield calls
    finally:
        sys.meta_path.remove(blocker)
        leaks = sorted(
            name
            for name in set(sys.modules) - before
            if name.startswith("pyxsd_catalog") and name not in ALLOWED_CATALOG_MODULES
        )
        assert blocker.attempts == [], blocker.attempts
        assert leaks == [], leaks
        assert calls == [], calls


def test_generation_imports_no_provider_and_opens_no_network(
    generator, synthetic, tmp_path, monkeypatch, sealed
):
    catalog, store = synthetic
    generator.render(catalog, store)
    monkeypatch.setattr(generator, "TARGET", tmp_path / "routes.md")
    monkeypatch.setattr(generator, "discover_catalog", lambda: catalog)
    assert generator.main([]) == 0
    assert generator.main(["--check"]) == 0


def test_installed_catalog_generation_imports_no_provider_and_opens_no_network(
    generator, installed, sealed
):
    catalog, store = installed
    text = generator.render(catalog, store)
    assert "catalog:pyxsd/provider/xslt@1" in text
    assert "catalog:pyxsd-catalog/formula/xrechnung-invoice-pdf@1" in text


FRESH_INTERPRETER = """
import runpy, socket, sys

ALLOWED = {ALLOWED}


class Blocker:
    attempts = []

    def find_spec(self, fullname, path=None, target=None):
        if fullname in ALLOWED or not fullname.startswith("pyxsd_catalog"):
            return None
        self.attempts.append(fullname)
        raise ImportError("route matrix generation imported " + fullname)


class DeniedSocket(socket.socket):
    def __init__(self, *args, **kwargs):
        raise AssertionError("route matrix generation opened a socket")


sys.meta_path.insert(0, Blocker())
socket.socket = DeniedSocket
sys.argv = [sys.argv[1], "--check"]
try:
    runpy.run_path(sys.argv[0], run_name="__main__")
except SystemExit as exit:
    leaked = sorted(
        name for name in sys.modules
        if name.startswith("pyxsd_catalog") and name not in ALLOWED
    )
    print("IMPORT_ATTEMPTS", Blocker.attempts, "LEAKS", leaked, file=sys.stderr)
    raise
"""


def test_command_line_in_a_fresh_interpreter_imports_no_provider():
    """The real ``__main__`` path, sealed before anything is imported."""
    completed = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            FRESH_INTERPRETER.replace("{ALLOWED}", repr(ALLOWED_CATALOG_MODULES)),
            str(SCRIPT),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "IMPORT_ATTEMPTS [] LEAKS []" in completed.stderr, completed.stderr


# --- generic generator and committed document --------------------------------


def _family_dispatches(source: str) -> set[str]:
    families = set(FAMILY_NAMES) | {"markdown"}
    found = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Compare):
            values = [node.left, *node.comparators]
        elif isinstance(node, ast.Dict):
            values = node.keys
        else:
            continue
        found.update(
            value.value
            for value in values
            if isinstance(value, ast.Constant)
            and isinstance(value.value, str)
            and value.value in families
        )
    return found


def test_generator_family_check_ignores_prose_but_rejects_dispatch():
    assert not _family_dispatches('"""Render Markdown output."""\n')
    assert _family_dispatches('if family == "markdown":\n    pass\n') == {"markdown"}
    assert _family_dispatches('handlers = {"svg": render_svg}\n') == {"svg"}


def test_generator_names_no_family_or_registry_and_uses_public_core_only(generator):
    source = SCRIPT.read_text(encoding="utf-8")
    assert not _family_dispatches(source)
    assert "pyxsd_catalog" not in source
    tree = ast.parse(source)
    modules = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module]
        else:
            continue
        for name in names:
            if name.startswith("pyxsd"):
                assert not name.startswith("pyxsd_catalog"), name
                modules.add(name)
    assert modules <= {"pyxsd.catalog", "pyxsd.pipeline"}, modules
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module in {"pyxsd.catalog", "pyxsd.pipeline"}
        for alias in node.names
    }
    public = set(importlib.import_module("pyxsd.catalog").__all__)
    public |= set(importlib.import_module("pyxsd.pipeline").__all__)
    assert imported <= public, imported - public


def test_committed_document_is_current_for_the_installed_catalog(generator, installed):
    catalog, store = installed
    assert DOCUMENT.read_text(encoding="utf-8") == generator.render(catalog, store)
    committed = DOCUMENT.read_text(encoding="utf-8")
    preflight = FormulaPreflight(catalog, store)
    counts = {"FormatRecord": 0, "TransformRecord": 0, "ProviderRecord": 0, "ProfileRecord": 0}
    for record in sorted(catalog.records.values(), key=lambda record: str(record.id)):
        kind = type(record).__name__
        if kind in counts:
            counts[kind] += 1
            assert str(record.id) in committed, str(record.id)
        elif kind == "FormulaRecord":
            assert str(record.id) in committed
            for route in preflight.describe(record).routes:
                assert f"`{route.id}`" in committed, route.id
    assert f"| Formats | {counts['FormatRecord']} |" in committed
    assert f"| Transform edges | {counts['TransformRecord']} |" in committed
    assert f"| Providers | {counts['ProviderRecord']} |" in committed
    assert f"| Profiles | {counts['ProfileRecord']} |" in committed
    assert "| Format path |" in committed
    assert not re.search(
        r"^\| `formula-route-[0-9a-f]{64}` \| (?:direct|indirect) \| `eligible` \| `(?!declared`)",
        committed,
        re.M,
    )


def test_contributing_stylesheet_snippet_loads_and_describes_its_route(
    generator, installed, tmp_path
):
    """The walkthrough's TOML snippet is a complete contribution as written."""
    contributing = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
    section = contributing.split("### Add a TOML-plus-stylesheet transform", 1)[1].split(
        "### Add another binding collection", 1
    )[0]
    snippets = [
        body
        for kind, body in re.findall(r"```(\w+)\n(.*?)```", section, re.DOTALL)
        if kind == "toml"
    ]
    assert len(snippets) == 1
    snippet = snippets[0]
    assert "profile =" not in snippet
    # Materialize the manifest and the manifest-anchored asset it declares,
    # filling in the verified digest and size the walkthrough asks the author
    # to compute.
    asset = (
        b'<?xml version="1.0" encoding="UTF-8"?>\n'
        b'<xsl:stylesheet version="1.0" xmlns:xsl="http://www.w3.org/1999/XSL/Transform">\n'
        b'  <xsl:template match="/"><html xmlns="http://www.w3.org/1999/xhtml">'
        b"<head><title>Foo</title></head><body><p>Foo</p></body></html></xsl:template>\n"
        b"</xsl:stylesheet>\n"
    )
    package = tmp_path / "contribution"
    (package / "foo/assets").mkdir(parents=True)
    (package / "foo/assets/foo-xhtml.xsl").write_bytes(asset)
    manifest = snippet.replace("<digest of the saved bytes>", hashlib.sha256(asset).hexdigest())
    manifest = re.sub(r"byte_size = \d+", f"byte_size = {len(asset)}", manifest)
    manifest_path = package / "publication.toml"
    manifest_path.write_text(manifest, encoding="utf-8")
    catalog = Catalog.discover(sources=[FileCatalogSource(manifest_path)])
    assert str(catalog.get("catalog:pyxsd-catalog/format/foo@1").media_type) == (
        "application/vnd.example.foo+xml"
    )
    formula = "catalog:pyxsd-catalog/formula/foo-xhtml@1"
    assert str(resolve_formula(catalog, formula).formula.id) == formula
    _installed, store = installed
    report = FormulaPreflight(catalog, store).describe(formula)
    assert len(report.routes) == 1
    (route,) = report.routes
    assert route.state == "declared"
    assert [str(step.transform_id) for step in route.steps] == [
        "catalog:pyxsd-catalog/transform/foo-xhtml@1"
    ]
    text = generator.render(catalog, store)
    assert formula in text
    assert f"`{route.id}`" in text


def test_committed_document_check_mode_passes_from_the_command_line():
    completed = subprocess.run(
        [sys.executable, "-I", str(SCRIPT), "--check"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert completed.stdout == "" and completed.stderr == ""
