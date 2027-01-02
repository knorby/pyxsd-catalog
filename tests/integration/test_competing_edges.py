"""Independent TOML-only edges remain selectable and isolate their dependencies."""

from __future__ import annotations

import hashlib
import runpy
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

from pyxsd.catalog import (
    Catalog,
    CatalogDefinitionError,
    CatalogLock,
    CatalogLockError,
    CatalogResourcePolicy,
    FetchMode,
    FormulaPreflight,
    PackageCatalogSource,
    ResourceCache,
    VerifiedResourceStore,
    core_catalog_source,
)
from pyxsd.pipeline import DocumentProvenance, FormatRef, Pipeline, PipelineDocument, SourceRef
from pyxsd.pipeline.routes import RoutePlanningError
from pyxsd.pipeline.xslt import XsltProvider
from pyxsd.providers import ProviderRegistry
from pyxsd.remote import RemoteResourcePolicy, RemoteResponse
from pyxsd.xdm import XdmDocument

NS = "catalog:pyxsd-catalog"
FORMULA = f"{NS}/formula/demo-xhtml@1"
PROVIDER = "catalog:pyxsd/provider/xslt@1"
SOURCE = FormatRef(
    "application/xml", catalog_id=f"{NS}/format/demo@1", representation="xdm-document"
)
TARGET = FormatRef(
    "application/xhtml+xml", catalog_id=f"{NS}/format/xhtml@1", representation="xdm-document"
)
DOCUMENT = (
    b"<demo><amount>001.20</amount><item>A</item><item>B</item><item>A</item><note>N</note></demo>"
)
HEADER = 'catalog_version = 1\nnamespace = "pyxsd-catalog"\nmanifest_revision = "1"\n'


def _write(path: Path, value: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(value.encode() if isinstance(value, str) else value)


def _stylesheet(*, intermediate: bool = False, compact: bool = False) -> bytes:
    if intermediate:
        body = '<demo><xsl:copy-of select="/*/*"/></demo>'
    else:
        nodes = "//*[local-name()='amount' or local-name()='item']"
        if not compact:
            nodes = "//*[local-name()='amount' or local-name()='item' or local-name()='note']"
        body = f'<html xmlns="http://www.w3.org/1999/xhtml"><body><xsl:copy-of select="{nodes}"/></body></html>'
    return (
        '<xsl:stylesheet version="1.0" xmlns:xsl="http://www.w3.org/1999/XSL/Transform">'
        f'<xsl:template match="/">{body}</xsl:template></xsl:stylesheet>'
    ).encode()


def _edge(package: Path, name: str, source: str, target: str, *, compact: bool = False) -> None:
    asset = _stylesheet(intermediate=target == "mid", compact=compact)
    _write(package / f"demo/assets/{name}.xsl", asset)
    _write(
        package / f"demo/manifests/transforms/{name}.toml",
        HEADER
        + f'''manifest_id = "demo/transforms/{name}"

[resources.{name}-xsl]
revision = "1"
path = "demo/assets/{name}.xsl"
sha256 = "{hashlib.sha256(asset).hexdigest()}"
byte_size = {len(asset)}
media_type = "application/xslt+xml"
license = "Apache-2.0"

[transforms.{name}]
revision = "1"
input = "format/{source}@1"
output = "format/{target}@1"
provider = "{PROVIDER}"
capability = "transform.xslt"
resources = {{ stylesheet = "resource/{name}-xsl@1" }}
preserves = ["lexical-values"]
''',
    )


@pytest.fixture
def edge_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    package = tmp_path / "edge_package"
    _write(package / "__init__.py", "")
    _write(
        package / "demo/manifests/format.toml",
        HEADER
        + """manifest_id = "demo/format"

[formats.demo]
revision = "1"
representation = "xdm-document"
media_type = "application/xml"
root_local_names = ["demo"]

[formats.mid]
revision = "1"
representation = "xdm-document"
media_type = "application/xml"

[formats.xhtml]
revision = "1"
representation = "xdm-document"
media_type = "application/xhtml+xml"
""",
    )
    _write(
        package / "demo/manifests/formulas/demo-xhtml.toml",
        HEADER
        + """manifest_id = "demo/formulas/demo-xhtml"

[formulas.demo-xhtml]
revision = "1"
input = "format/demo@1"
output = "format/xhtml@1"
preserves = ["lexical-values"]
""",
    )
    _edge(package, "demo-xhtml-original", "demo", "xhtml")
    _edge(package, "demo-mid", "demo", "mid")
    _edge(package, "mid-xhtml", "mid", "xhtml")
    monkeypatch.syspath_prepend(str(tmp_path))
    yield package
    sys.modules.pop("edge_package", None)


def _catalog() -> Catalog:
    return Catalog.discover(
        sources=[core_catalog_source(), PackageCatalogSource("edge_package", recursive=True)],
        installed=False,
    )


def _pipeline(catalog: Catalog, cache: Path, *, store=None, remote=None) -> Pipeline:
    store = store or VerifiedResourceStore(ResourceCache(cache))
    registry = ProviderRegistry(catalog=catalog, entry_points=lambda: [])
    registry.register(catalog.get(PROVIDER), XsltProvider)
    return Pipeline(
        catalog=catalog,
        providers=registry,
        resource_policy=CatalogResourcePolicy(
            catalog, remote or RemoteResourcePolicy(), store=store, fetch_mode=FetchMode.OFFLINE
        ),
    )


@pytest.mark.parametrize("selected", [(), ("compact",), ("full",), ("compact", "full")])
def test_competing_edges_compose_without_shared_edits(edge_project: Path, tmp_path: Path, selected):
    for name in selected:
        _edge(edge_project, f"demo-xhtml-{name}", "demo", "xhtml", compact=name == "compact")
    catalog = _catalog()
    pipeline = _pipeline(catalog, tmp_path / "cache")
    document = PipelineDocument(
        (XdmDocument.parse(DOCUMENT),), SOURCE, provenance=DocumentProvenance(SourceRef("demo.xml"))
    )
    routes = pipeline.routes(document, TARGET, source=SOURCE, formula=FORMULA)
    expected = {
        (f"{NS}/transform/demo-xhtml-original@1",),
        (f"{NS}/transform/demo-mid@1", f"{NS}/transform/mid-xhtml@1"),
    }
    expected |= {(f"{NS}/transform/demo-xhtml-{name}@1",) for name in selected}
    chains = [tuple(str(step.transform_id) for step in route.steps) for route in routes.available]
    assert Counter(chains) == Counter(expected)
    for name in ("original", *selected):
        chain = (f"{NS}/transform/demo-xhtml-{name}@1",)
        (candidate,) = [
            route
            for route in routes.available
            if tuple(str(step.transform_id) for step in route.steps) == chain
            and route.step_transports == ("in-process",)
        ]
        result = pipeline.run_route(candidate, document).final_document
        values = [
            (node.name, node.string_value)
            for node in result.tree.root_element.descendants
            if node.name in {"amount", "item", "note"}
        ]
        expected_values = [("amount", "001.20"), ("item", "A"), ("item", "B"), ("item", "A")]
        if name != "compact":
            expected_values.append(("note", "N"))
        assert values == expected_values


class _ConstructedIntermediateLost(AssertionError):
    """The known core strip path discarded the constructed intermediate."""


@pytest.mark.xfail(
    strict=True,
    raises=_ConstructedIntermediateLost,
    reason="pyxsd 1.6.0 strips constructed XSLT intermediate trees using placeholder source bytes",
)
def test_indirect_xslt_route_preserves_intermediate_values(edge_project: Path, tmp_path: Path):
    catalog = _catalog()
    pipeline = _pipeline(catalog, tmp_path / "cache")
    document = PipelineDocument(
        (XdmDocument.parse(DOCUMENT),), SOURCE, provenance=DocumentProvenance(SourceRef("demo.xml"))
    )
    routes = pipeline.routes(document, TARGET, source=SOURCE, formula=FORMULA)
    (candidate,) = [
        route
        for route in routes.available
        if tuple(str(step.transform_id) for step in route.steps)
        == (f"{NS}/transform/demo-mid@1", f"{NS}/transform/mid-xhtml@1")
        and route.step_transports == ("in-process", "in-process")
    ]
    run = pipeline.run_route(candidate, document)
    assert run.actions["route.transform.0"].document.tree.root_element.string_value == "001.20ABAN"
    actual = run.final_document.tree.root_element.string_value
    if actual == "":
        raise _ConstructedIntermediateLost("constructed XSLT intermediate lost its content")
    assert actual == "001.20ABAN"


def test_competing_contributions_do_not_overlap(edge_project: Path, tmp_path: Path):
    copies = [tmp_path / "first-compact", tmp_path / "first-full"]
    for destination, order in zip(copies, (("compact", "full"), ("full", "compact")), strict=True):
        shutil.copytree(edge_project, destination)
        before = {
            path.relative_to(destination): path.read_bytes()
            for path in destination.rglob("*")
            if path.is_file()
        }
        changed_by = []
        for name in order:
            _edge(destination, f"demo-xhtml-{name}", "demo", "xhtml", compact=name == "compact")
            current = {
                path.relative_to(destination): path.read_bytes()
                for path in destination.rglob("*")
                if path.is_file()
            }
            assert all(current[path] == value for path, value in before.items())
            changed_by.append(current.keys() - before.keys())
            before = current
        assert changed_by[0].isdisjoint(changed_by[1])
        assert all(len(paths) == 2 for paths in changed_by)
    files = [
        {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}
        for root in copies
    ]
    assert files[0] == files[1]


@pytest.mark.parametrize("selected", [(), ("compact",), ("full",), ("compact", "full")])
def test_independent_edges_discover_from_built_wheel(edge_project: Path, tmp_path: Path, selected):
    for name in selected:
        _edge(edge_project, f"demo-xhtml-{name}", "demo", "xhtml", compact=name == "compact")
    project = tmp_path / "project"
    shutil.copytree(edge_project, project / "src/edge_package")
    _write(
        project / "pyproject.toml",
        """[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"
[project]
name = "edge-package-fixture"
version = "0.1.0"
[tool.hatch.build.targets.wheel]
packages = ["src/edge_package"]
""",
    )
    subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(tmp_path / "dist")],
        cwd=project,
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    (wheel,) = (tmp_path / "dist").glob("*.whl")
    script = """
import socket, sys
from collections import Counter
sys.path.insert(0, sys.argv[1])
from pyxsd import HttpClientTransport
from pyxsd.catalog import Catalog, CatalogResourcePolicy, FetchMode, FormulaPreflight, PackageCatalogSource, ResourceCache, VerifiedResourceStore, core_catalog_source
from pyxsd.pipeline import DocumentProvenance, FormatRef, Pipeline, PipelineDocument, SourceRef
from pyxsd.pipeline.xslt import XsltProvider
from pyxsd.providers import ProviderRegistry
from pyxsd.remote import RemoteResourcePolicy
from pyxsd.xdm import XdmDocument
def forbidden(*args, **kwargs):
    raise AssertionError("discovery attempted network access")
socket.socket.connect = forbidden
HttpClientTransport.fetch = forbidden
catalog = Catalog.discover(sources=[core_catalog_source(), PackageCatalogSource("edge_package", recursive=True)], installed=False)
report = FormulaPreflight(catalog, VerifiedResourceStore(ResourceCache(sys.argv[2]))).describe("catalog:pyxsd-catalog/formula/demo-xhtml@1")
chains = [tuple(step.transform_id.rsplit("/", 1)[-1] for step in route.steps) for route in report.routes if route.state == "declared"]
expected = {("demo-xhtml-original@1",), ("demo-mid@1", "mid-xhtml@1")}
expected.update((f"demo-xhtml-{name}@1",) for name in sys.argv[3:])
assert Counter(chains) == Counter(expected), (chains, expected)
registry = ProviderRegistry(catalog=catalog, entry_points=lambda: [])
registry.register(catalog.get("catalog:pyxsd/provider/xslt@1"), XsltProvider)
policy = CatalogResourcePolicy(catalog, RemoteResourcePolicy(), store=VerifiedResourceStore(ResourceCache(sys.argv[2])), fetch_mode=FetchMode.OFFLINE)
pipeline = Pipeline(catalog=catalog, providers=registry, resource_policy=policy)
source = FormatRef("application/xml", catalog_id="catalog:pyxsd-catalog/format/demo@1", representation="xdm-document")
target = FormatRef("application/xhtml+xml", catalog_id="catalog:pyxsd-catalog/format/xhtml@1", representation="xdm-document")
document = PipelineDocument((XdmDocument.parse(b"<demo><amount>001.20</amount><item>A</item><item>B</item><item>A</item><note>N</note></demo>"),), source, provenance=DocumentProvenance(SourceRef("demo.xml")))
routes = pipeline.routes(document, target, source=source, formula="catalog:pyxsd-catalog/formula/demo-xhtml@1")
for name in ("original", *sys.argv[3:]):
    identity = f"catalog:pyxsd-catalog/transform/demo-xhtml-{name}@1"
    (route,) = [r for r in routes.available if tuple(str(s.transform_id) for s in r.steps) == (identity,) and r.step_transports == ("in-process",)]
    values = [(n.name, n.string_value) for n in pipeline.run_route(route, document).final_document.tree.root_element.descendants if n.name in {"amount", "item", "note"}]
    expected_values = [("amount", "001.20"), ("item", "A"), ("item", "B"), ("item", "A")]
    if name != "compact":
        expected_values.append(("note", "N"))
    assert values == expected_values, (name, values)
"""
    result = subprocess.run(
        [sys.executable, "-I", "-c", script, str(wheel), str(tmp_path / "cache"), *selected],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_sibling_lock_is_independent(edge_project: Path):
    _edge(edge_project, "demo-xhtml-compact", "demo", "xhtml", compact=True)
    _edge(edge_project, "demo-xhtml-full", "demo", "xhtml")
    catalog = _catalog()
    compact = CatalogLock.create(
        catalog, FORMULA, transforms=(f"{NS}/transform/demo-xhtml-compact@1",)
    )
    full = CatalogLock.create(catalog, FORMULA, transforms=(f"{NS}/transform/demo-xhtml-full@1",))
    manifest = edge_project / "demo/manifests/transforms/demo-xhtml-compact.toml"
    original = manifest.read_text(encoding="utf-8")
    asset = edge_project / "demo/assets/demo-xhtml-compact.xsl"
    old_bytes = asset.read_bytes()
    new_bytes = old_bytes.replace(b"</xsl:stylesheet>", b"<!-- updated --></xsl:stylesheet>")
    asset.write_bytes(new_bytes)
    manifest.write_text(
        original.replace('manifest_revision = "1"', 'manifest_revision = "2"')
        .replace(hashlib.sha256(old_bytes).hexdigest(), hashlib.sha256(new_bytes).hexdigest())
        .replace(f"byte_size = {len(old_bytes)}", f"byte_size = {len(new_bytes)}")
    )
    updated = _catalog()
    assert full.verify(updated) == ()
    with pytest.raises(CatalogLockError, match=r"resource .*demo-xhtml-compact-xsl.* now expects"):
        compact.verify(updated)


def test_missing_compact_asset_does_not_block_full_edge(edge_project: Path, tmp_path: Path):
    _edge(edge_project, "demo-xhtml-compact", "demo", "xhtml", compact=True)
    _edge(edge_project, "demo-xhtml-full", "demo", "xhtml")
    manifest = edge_project / "demo/manifests/transforms/demo-xhtml-compact.toml"
    url = "https://example.invalid/compact.xsl"
    manifest.write_text(
        manifest.read_text().replace(
            'path = "demo/assets/demo-xhtml-compact.xsl"', f'url = "{url}"'
        )
    )
    asset = (edge_project / "demo/assets/demo-xhtml-compact.xsl").read_bytes()

    class Transport:
        def __init__(self):
            self.requests = []

        def fetch(self, requested_url, *, limits):
            self.requests.append(requested_url)
            return RemoteResponse(requested_url, 200, {}, asset)

    transport = Transport()
    remote = RemoteResourcePolicy(
        transport=transport, resolver=lambda _host, _port: ["93.184.216.34"]
    )
    store = VerifiedResourceStore(ResourceCache(tmp_path / "cache"))
    catalog = _catalog()
    pipeline = _pipeline(catalog, tmp_path / "cache", store=store, remote=remote)
    document = PipelineDocument(
        (XdmDocument.parse(DOCUMENT),), SOURCE, provenance=DocumentProvenance(SourceRef("demo.xml"))
    )
    routes = pipeline.routes(document, TARGET, source=SOURCE, formula=FORMULA)
    (blocked,) = [
        route
        for route in routes.blocked
        if tuple(str(step.transform_id) for step in route.steps)
        == (f"{NS}/transform/demo-xhtml-compact@1",)
    ]
    (full,) = [
        route
        for route in routes.available
        if tuple(str(step.transform_id) for step in route.steps)
        == (f"{NS}/transform/demo-xhtml-full@1",)
    ]
    assert (
        "001.20" in pipeline.run_route(full, document).final_document.tree.root_element.string_value
    )
    with pytest.raises(RoutePlanningError, match=r"Catalog\.fetch"):
        pipeline.run_route(blocked, document)
    assert transport.requests == []
    policy = CatalogResourcePolicy(catalog, remote, store=store, fetch_mode=FetchMode.OFFLINE)
    catalog.fetch([f"{NS}/resource/demo-xhtml-compact-xsl@1"], store, policy)
    assert transport.requests == [url]
    assert (
        "001.20"
        in pipeline.run_route(blocked, document).final_document.tree.root_element.string_value
    )
    assert transport.requests == [url]


def test_matrix_and_bundles_preserve_competing_choices(edge_project: Path, tmp_path: Path):
    for name in ("compact", "full", "lossy"):
        _edge(edge_project, f"demo-xhtml-{name}", "demo", "xhtml", compact=name == "compact")
    lossy = edge_project / "demo/manifests/transforms/demo-xhtml-lossy.toml"
    lossy.write_text(lossy.read_text().replace('preserves = ["lexical-values"]', "preserves = []"))
    catalog = _catalog()
    store = VerifiedResourceStore(ResourceCache(tmp_path / "cache"))
    report = FormulaPreflight(catalog, store).describe(FORMULA)
    outcomes = {
        tuple(str(step.transform_id) for step in route.steps): route for route in report.routes
    }
    direct = {
        name: (f"{NS}/transform/demo-xhtml-{name}@1",)
        for name in ("original", "compact", "full", "lossy")
    }
    assert len(outcomes) == 5
    assert outcomes[direct["lossy"]].state == "ineligible"
    assert "lexical-values" in " ".join(
        instruction.command for instruction in outcomes[direct["lossy"]].instructions
    )
    with pytest.raises(CatalogDefinitionError, match="does not preserve lexical-values"):
        CatalogLock.create(catalog, FORMULA, transforms=direct["lossy"])
    assert all(
        outcomes[direct[name]].state == "declared" for name in ("original", "compact", "full")
    )
    root = Path(__file__).resolve().parents[2]
    matrix = runpy.run_path(str(root / "scripts/generate_route_matrix.py"))["render"](
        catalog, store
    )
    assert all(str(outcomes[chain].id) in matrix for chain in outcomes)
    assert "`ineligible`" in matrix
    builder = runpy.run_path(str(root / "scripts/build_release_assets.py"))
    selected = builder["_selected_bundles"](catalog, store)
    selections = {tuple(entry.transforms): set(entry.resources) for entry in selected}
    assert direct["lossy"] not in selections
    assert len(selections) == 4
    for name in ("original", "compact", "full"):
        assert selections[direct[name]] == {f"{NS}/resource/demo-xhtml-{name}-xsl@1"}
    indirect = (f"{NS}/transform/demo-mid@1", f"{NS}/transform/mid-xhtml@1")
    assert selections[indirect] == {
        f"{NS}/resource/demo-mid-xsl@1",
        f"{NS}/resource/mid-xhtml-xsl@1",
    }
    out = tmp_path / "bundles"
    out.mkdir()
    for selection in selected:
        bundle = builder["_build_bundle_asset"](catalog, store, out, selection, "0.1.0")
        assert {resource["resource_id"] for resource in bundle["resources"]} == set(
            selection.resources
        )
        assert bundle["sha256"] == hashlib.sha256((out / bundle["name"]).read_bytes()).hexdigest()
        members = builder["_read_bundle_members"](
            out / bundle["name"],
            {"bundle.json", "NOTICE", *(item["member"] for item in bundle["licenses"])},
        )
        assert members["NOTICE"] == (bundle["notice"]["sha256"], bundle["notice"]["size"])
        for license_file in bundle["licenses"]:
            assert members[license_file["member"]] == (license_file["sha256"], license_file["size"])
