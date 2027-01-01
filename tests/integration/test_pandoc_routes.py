"""An explicit formula uses installed Pandoc records without copying them."""

from __future__ import annotations

import pytest

from pandoc.fixtures import AST
from pandoc.fixtures import fake_pandoc as fake_pandoc
from pyxsd.catalog import (
    Catalog,
    CatalogId,
    CatalogResourcePolicy,
    FetchMode,
    FileCatalogSource,
    ResourceCache,
    VerifiedResourceStore,
)
from pyxsd.pipeline import (
    AdapterExecutionError,
    DocumentProvenance,
    FormatRef,
    Pipeline,
    PipelineDocument,
    PipelineExecutionError,
    RoutePreferences,
    SourceRef,
    Validity,
)
from pyxsd.pipeline.routes import RoutePlanningError
from pyxsd.providers import ProviderProbe, ProviderRegistry
from pyxsd.remote import RemoteResourcePolicy
from pyxsd.schemaless import xdm_to_native
from pyxsd.xdm import as_xdm

NS = "catalog:pyxsd-catalog"
PANDOC_PROVIDER = f"{NS}/provider/pandoc@1"
PANDOC_REQUIREMENT = f"{NS}/requirement/pandoc@1"
PANDOC_JSON = f"{NS}/format/pandoc-json-ast@1"
FORMULA = "catalog:pandoc-test/formula/markdown-json@1"
ALTERNATE = "catalog:pandoc-test/provider/alternate@1"
MARKDOWN_ID = "catalog:pandoc-test/format/markdown@1"
CAPABILITY = "transform.pandoc"
ALTERNATE_CAPABILITY = "transform.alternate"
MARKDOWN = FormatRef("text/markdown", catalog_id=MARKDOWN_ID, representation="xdm-sequence")
JSON_AST = FormatRef(
    "application/vnd.pandoc.ast+json", catalog_id=PANDOC_JSON, representation="xdm-map"
)

MANIFEST = f"""\
catalog_version = 1
manifest_id = "pandoc-test/conversion"
namespace = "pandoc-test"
manifest_revision = "1"

[formats.markdown]
revision = "1"
representation = "xdm-sequence"
media_type = "text/markdown"

[providers.alternate]
revision = "1"
kind = "python"
distribution = "pandoc-test"
entry_point = "alternate"
capabilities = ["{ALTERNATE_CAPABILITY}"]

[transforms.pandoc]
revision = "1"
input = "format/markdown@1"
output = "{PANDOC_JSON}"
provider = "{PANDOC_PROVIDER}"
capability = "{CAPABILITY}"
settings = {{ from = "markdown", to = "json" }}
modes = [{{ transport = "cli", requirements = ["{PANDOC_REQUIREMENT}"] }}]

[transforms.alternate]
revision = "1"
input = "format/markdown@1"
output = "{PANDOC_JSON}"
provider = "provider/alternate@1"
capability = "{ALTERNATE_CAPABILITY}"
modes = [{{ transport = "in-process" }}]

[formulas.markdown-json]
revision = "1"
input = "format/markdown@1"
output = "{PANDOC_JSON}"
"""


class Alternate:
    def __init__(self):
        self.executed = False

    def probe(self, context):
        return ProviderProbe(
            context.provider_id,
            True,
            frozenset({ALTERNATE_CAPABILITY}),
            None,
            None,
            {},
            None,
        )

    def supports_transport(self, transport, policy, context=None):
        return transport == "in-process"

    def transform(self, record, *, resources, context):
        self.executed = True
        pytest.fail("Pandoc selection must not execute the alternate provider")


def _document():
    return PipelineDocument(
        as_xdm("# Example"),
        MARKDOWN,
        provenance=DocumentProvenance(SourceRef("example.md")),
    )


@pytest.fixture
def scene(tmp_path, fake_pandoc):
    manifest = tmp_path / "catalog.toml"
    manifest.write_text(MANIFEST, encoding="utf-8")
    catalog = Catalog.discover(sources=[FileCatalogSource(manifest)])
    from pyxsd_catalog.pandoc.adapters import provider as pandoc_provider

    alternate = Alternate()
    registry = ProviderRegistry(
        catalog=catalog,
        entry_points=lambda: (),
        paths={PANDOC_PROVIDER: {"pandoc": str(fake_pandoc.executable)}},
    )
    registry.register(catalog.get(PANDOC_PROVIDER), pandoc_provider)
    registry.register(catalog.get(ALTERNATE), lambda: alternate)
    policy = CatalogResourcePolicy(
        catalog,
        RemoteResourcePolicy(),
        store=VerifiedResourceStore(ResourceCache(tmp_path / "cache")),
        fetch_mode=FetchMode.OFFLINE,
    )
    pipeline = Pipeline(catalog=catalog, providers=registry, resource_policy=policy)
    return pipeline, _document(), registry, alternate


def _routes(pipeline, document, **options):
    return pipeline.routes(
        document,
        JSON_AST,
        source=MARKDOWN,
        formula=FORMULA,
        preferences=RoutePreferences(preferred_providers=(PANDOC_PROVIDER,)),
        **options,
    )


def test_formula_discovers_both_pandoc_and_alternate_candidates(scene, fake_pandoc):
    pipeline, document, registry, _alternate = scene
    routes = _routes(pipeline, document)
    assert {
        tuple(step.transform_id.name for step in route.steps) for route in routes.available
    } == {("pandoc",), ("alternate",)}
    candidate = next(
        route for route in routes.available if route.steps[0].transform_id.name == "pandoc"
    )
    assert candidate.transport == "cli"
    assert not any("--sandbox" in call[0] for call in fake_pandoc.calls())
    result = pipeline.run_route(candidate, document)
    assert result.final_document.format.version == "1.23"
    assert xdm_to_native(result.final_document.xdm) == AST
    assert result.provenance.transform_ids == ("catalog:pandoc-test/transform/pandoc@1",)
    registry.configure(CatalogId.parse(PANDOC_PROVIDER), paths={"pandoc": "/missing/pandoc"})
    listed = _routes(pipeline, document)
    assert [route.steps[0].transform_id.name for route in listed.available] == ["alternate"]
    (blocked,) = listed.blocked
    assert blocked.steps[0].transform_id.name == "pandoc"
    assert any("Install Pandoc 3" in item.summary for item in blocked.remediation)
    with pytest.raises(RoutePlanningError, match="Install Pandoc 3"):
        pipeline.run_route(candidate, document)


def test_pandoc_failure_never_runs_alternate_or_marks_invalid(scene, fake_pandoc):
    pipeline, document, _registry, alternate = scene
    candidate = next(
        route
        for route in _routes(pipeline, document).available
        if route.steps[0].transform_id.name == "pandoc"
    )
    fake_pandoc.respond(conversion={"status": 4})
    with pytest.raises(PipelineExecutionError, match="status 4") as error:
        pipeline.run_route(candidate, document)
    assert isinstance(error.value.cause, AdapterExecutionError)
    partial = error.value.partial_result
    assert partial.validity is Validity.NOT_EVALUATED
    assert partial.final_document is document
    assert partial.report.issues == ()
    assert not alternate.executed
    assert sum("--sandbox" in call[0] for call in fake_pandoc.calls()) == 1
