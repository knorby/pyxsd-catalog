"""SVG publication records, discovered routes, and adapter boundaries.

The SVG family declares only goals and atomic edges: the static drawing
profile validates and binds an SVG document, the resvg edge writes PNG, and
the SVG-to-XHTML-package edge writes the shared package port consumed by the
shared XHTML-to-PDF edge. No implementation record or authored SVG-to-PDF
chain exists. Route discovery keeps direct and indirect candidates, probes
only providers on candidate edges, and reports blocked alternatives with
display-only setup guidance. Release selection consumes that complete core
eligibility unchanged: ineligible alternatives are skipped and every eligible
route stays packageable whatever the local renderer state.
"""

from __future__ import annotations

import base64
import importlib.metadata as metadata
import importlib.util
import json
import os
import runpy
import shlex
import shutil
import socket
import struct
import subprocess
import sys
import textwrap
import tomllib
import zlib
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest

import pyxsd_catalog
from host_channels import WEASYPRINT_CLI_CHANNELS, host_command
from pyxsd import Base64Binary, HttpClientTransport
from pyxsd.catalog import (
    Catalog,
    CatalogId,
    CatalogIdentityError,
    CatalogKind,
    CatalogLock,
    FileCatalogSource,
    FormatRecord,
    FormulaPreflight,
    FormulaRecord,
    ManifestReader,
    PackageLocator,
    ProfileRecord,
    ProviderRecord,
    RequirementRecord,
    ResourceCache,
    ResourceVerificationError,
    TransformMode,
    TransformRecord,
    VerifiedResourceStore,
    resolve_formula,
)
from pyxsd.formats.xhtml import XhtmlPackageError
from pyxsd.pipeline import (
    AdapterContext,
    AdapterExecutionError,
    BindingView,
    CapabilityUnavailable,
    DocumentProvenance,
    FormatRef,
    PipelineDocument,
    SourceRef,
    TransformInput,
    Validity,
)
from pyxsd.pipeline.documents import ValidatedXdmView
from pyxsd.pipeline.providers import ProviderExecutionContext
from pyxsd.providers import ProviderContext, ProviderProbe, ProviderRegistry
from pyxsd.providers.local import (
    ProcessCancelledError,
    ProcessLimitError,
    ProcessResult,
    ProcessSpawnError,
    ProcessTimeoutError,
)
from pyxsd.xdm import XdmDocument
from pyxsd_catalog.svg.adapters.binding import drawing_from_input
from pyxsd_catalog.svg.publication import static_drawing
from source_inventory import manifest_revisions
from svg.conftest import (
    CLI_REQUIREMENT_ID,
    ENTRY_VALUE,
    FIXTURES,
    NS,
    PDF_FORMAT,
    PDF_FORMAT_ID,
    PNG_FORMAT,
    PNG_FORMAT_ID,
    PROFILE_ID,
    PUBLICATION_SOURCE,
    RESOURCE_ID,
    RESVG_PROVIDER_ID,
    ROOT,
    SCHEMA_ID,
    SVG_FORMAT,
    SVG_FORMAT_ID,
    SVG_PDF_FORMULA_ID,
    SVG_PNG_FORMULA_ID,
    SVG_PNG_TRANSFORM_ID,
    SVG_XHTML_PROVIDER_ID,
    SVG_XHTML_TRANSFORM_ID,
    TESTED_RESVG_RELEASE,
    WEASY_PROVIDER_ID,
    XHTML_FORMAT_ID,
    XHTML_PACKAGE_FORMAT,
    XHTML_PACKAGE_FORMAT_ID,
    XHTML_PDF_TRANSFORM_ID,
    XHTML_RESOURCES_TRANSFORM_ID,
    make_pipeline,
    offline_policy,
    svg_document,
)

PACKAGE = Path(pyxsd_catalog.__file__).resolve().parent
XLINK_NS = "http://www.w3.org/1999/xlink"
BASE64_TYPE = "{http://www.w3.org/2001/XMLSchema}base64Binary"
SVG_PUBLICATION = PACKAGE / "svg" / "manifests" / "transforms" / "svg-png-resvg.toml"
SVG_PUBLICATION_OWNERS = {
    PROFILE_ID: "profiles/svg-tiny-1.2",
    RESVG_PROVIDER_ID: "providers/resvg",
    CLI_REQUIREMENT_ID: "providers/resvg",
    SVG_PNG_TRANSFORM_ID: "transforms/svg-png-resvg",
    SVG_PNG_FORMULA_ID: "formulas/svg-png",
    SVG_XHTML_PROVIDER_ID: "providers/svg-xhtml",
    SVG_XHTML_TRANSFORM_ID: "transforms/svg-xhtml-package",
    SVG_PDF_FORMULA_ID: "formulas/svg-pdf",
}
FORMULA_SVG_XHTML = f"{NS}/formula/svg-xhtml-package@1"
FOO_PROVIDER_ID = "catalog:foo-catalog/provider/foo@1"
FOO_MANIFEST = f"""\
catalog_version = 1
manifest_id = "foo/publication"
namespace = "foo-catalog"
manifest_revision = "1"

[providers.foo]
revision = "1"
kind = "python"
distribution = "foo-catalog"
entry_point = "foo"
capabilities = ["transform.foo"]

[transforms.foo-svg-xhtml]
revision = "1"
description = "Synthetic independent SVG-to-XHTML edge."
input = "{SVG_FORMAT_ID}"
output = "{XHTML_FORMAT_ID}"
provider = "provider/foo@1"
capability = "transform.foo"
guarantees = ["valid-svg"]

[transforms.foo-svg-pdf]
revision = "1"
description = "Synthetic direct SVG-to-PDF edge."
input = "{SVG_FORMAT_ID}"
output = "{PDF_FORMAT_ID}"
provider = "provider/foo@1"
capability = "transform.foo"
guarantees = ["valid-svg"]

[requirements.foo-pdf-engine]
revision = "1"
description = "PDF engine executable required by the synthetic Foo Pandoc PDF edge."
layer = "non-python"
kind = "executable"
requires = {{ executable = "tectonic" }}
setup = {{ summary = "Install a PDF engine; the synthetic Foo PDF edge is blocked without one.", package = "tectonic", channels = {{ manual = "https://pandoc.org/MANUAL.html#option--pdf-engine" }} }}

[transforms.foo-svg-pandoc]
revision = "1"
description = "Synthetic SVG reader into the installed Pandoc XML AST node."
input = "{SVG_FORMAT_ID}"
output = "{NS}/format/pandoc-xml-ast@1"
provider = "{NS}/provider/pandoc@1"
capability = "transform.pandoc"
resources = {{ schema = "{NS}/resource/pandoc-xml-rnc@3.8" }}
settings = {{ from = "html", to = "xml" }}
guarantees = ["valid-svg"]
modes = [{{ transport = "cli", requirements = ["{NS}/requirement/pandoc-xml@1"] }}]

[transforms.foo-pandoc-pdf]
revision = "1"
description = "Synthetic Pandoc AST-to-PDF edge for independent candidate discovery."
input = "{NS}/format/pandoc-xml-ast@1"
output = "{PDF_FORMAT_ID}"
provider = "{NS}/provider/pandoc@1"
capability = "transform.pandoc"
resources = {{ schema = "{NS}/resource/pandoc-xml-rnc@3.8" }}
settings = {{ from = "xml", to = "pdf" }}
guarantees = ["valid-svg"]
modes = [{{ transport = "cli", requirements = ["{NS}/requirement/pandoc-xml@1", "requirement/foo-pdf-engine@1"] }}]
"""


class FooProvider:
    """An in-process synthetic provider used only for graph discovery."""

    def probe(self, context):
        return ProviderProbe(
            context.provider_id, True, frozenset({"transform.foo"}), None, None, {}, None
        )

    def supports_transport(self, transport, policy, context=None):
        return transport == "in-process"

    def transform(self, record, *, resources, context):
        pytest.fail("route discovery must never execute a transform")


# ---------------------------------------------------------------------------
# Installed records and manifest grammar
# ---------------------------------------------------------------------------


def test_tests_run_against_the_installed_catalog_distribution():
    assert PACKAGE.is_relative_to(Path(sys.prefix).resolve())


def test_svg_profile_and_transforms_are_independently_discovered(catalog: Catalog):
    profile = catalog.get(PROFILE_ID)
    assert profile.provenance.manifest_id == "svg/profiles/svg-tiny-1.2"
    assert profile.provenance.manifest_path == "svg/manifests/profiles/svg-tiny-1.2.toml"
    for name in ("svg-png-resvg", "svg-xhtml-package"):
        record = catalog.get(f"catalog:pyxsd-catalog/transform/{name}@1")
        assert record.provenance.manifest_id == f"svg/transforms/{name}"


def test_installed_catalog_discovers_svg_publication_records(catalog: Catalog):
    expected_sources = (
        "installed:pyxsd-catalog:pyxsd-catalog:svg/schema",
        "installed:pyxsd-catalog:pyxsd-catalog:svg/operations",
        PUBLICATION_SOURCE,
        "installed:pyxsd-catalog:pyxsd-catalog:png/format",
        "installed:pyxsd-catalog:pyxsd-catalog:pdf/format",
        "installed:pyxsd-catalog:pyxsd-catalog:xhtml/format",
        "installed:pyxsd-catalog:pyxsd-catalog:xhtml/transforms/xhtml-resources",
    )
    for source in expected_sources:
        assert source in catalog.sources, source

    locations = {
        ref: (f"svg/{owner}", f"svg/manifests/{owner}.toml")
        for ref, owner in SVG_PUBLICATION_OWNERS.items()
    }
    locations.update(
        {
            "catalog:pyxsd-catalog/schema/svg-tiny-1.2@1": (
                "svg/schema",
                "svg/manifests/schema.toml",
            ),
            RESOURCE_ID: ("svg/schema", "svg/manifests/schema.toml"),
            SVG_FORMAT_ID: ("svg/schema", "svg/manifests/schema.toml"),
            PNG_FORMAT_ID: ("png/format", "png/manifests/format.toml"),
            PDF_FORMAT_ID: ("pdf/format", "pdf/manifests/format.toml"),
            XHTML_FORMAT_ID: ("xhtml/format", "xhtml/manifests/format.toml"),
            XHTML_PACKAGE_FORMAT_ID: ("xhtml/format", "xhtml/manifests/format.toml"),
        }
    )
    for record_id, (manifest_id, manifest_path) in locations.items():
        record = catalog.get(record_id)
        assert record.namespace == "pyxsd-catalog", record_id
        assert record.provenance is not None, record_id
        assert record.provenance.manifest_id == manifest_id, record_id
        assert record.provenance.manifest_path == manifest_path, record_id
        assert (
            record.provenance.manifest_revision
            == manifest_revisions(ROOT / "src" / "pyxsd_catalog")[manifest_id]
        ), record_id
        assert record.provenance.source_id == f"installed:pyxsd-catalog:pyxsd-catalog:{manifest_id}"
        assert record.provenance.distribution == "pyxsd-catalog"
        assert record.provenance.entry_point == "pyxsd-catalog"
        assert record.provenance.base_directory is None
        assert record.provenance.package == PackageLocator("pyxsd_catalog", "")
    # The SVG schema declares both its resource closure and its extension collection.
    assert "installed:pyxsd-catalog:pyxsd-catalog:svg/operations" in catalog.sources
    schema = catalog.get(SCHEMA_ID)
    assert str(schema.resource.to_id()) == RESOURCE_ID
    assert [str(item.to_id()) for item in schema.closure] == [RESOURCE_ID]
    assert str(catalog.get(SVG_FORMAT_ID).id) == SVG_FORMAT_ID
    with pytest.raises(KeyError):
        catalog.get(f"{NS}/requirement/svg-tiny-1.2@1")


def test_svg_publication_manifest_is_version_1_with_logical_identity():
    raw = tomllib.loads(SVG_PUBLICATION.read_text(encoding="utf-8"))
    assert raw["catalog_version"] == 1
    assert raw["manifest_id"] == "svg/transforms/svg-png-resvg"
    assert raw["namespace"] == "pyxsd-catalog"
    assert raw["manifest_revision"] == "1"
    assert set(raw) == {
        "catalog_version",
        "manifest_id",
        "namespace",
        "manifest_revision",
        "transforms",
    }
    assert not set(raw) & {"extensions", "aliases", "required_extensions", "implementations"}
    manifest = ManifestReader.read(
        SVG_PUBLICATION.read_bytes(),
        source_id="package:pyxsd_catalog:svg/manifests/transforms/svg-png-resvg.toml",
    )
    assert manifest.manifest_id == "svg/transforms/svg-png-resvg"
    assert manifest.namespace == "pyxsd-catalog"
    assert manifest.required_extensions == ()
    assert manifest.extension_data == {}
    assert manifest.aliases == {}
    assert {record.id.kind.plural for record in manifest.records.values()} == {
        "transforms",
    }
    text = SVG_PUBLICATION.read_text(encoding="utf-8")
    assert "implementations" not in text and "implementation/" not in text
    assert "pyxsd.official" not in text and "xhtml-package@2" not in text


def test_png_format_is_a_standalone_family_node_with_unique_shared_ports(catalog: Catalog):
    png = catalog.get(PNG_FORMAT_ID)
    assert isinstance(png, FormatRecord)
    assert png.revision == "1"
    assert png.representation == "binary"
    assert png.media_type == "image/png"
    assert png.extensions == ("png",)
    formats = [record for record in catalog.records.values() if isinstance(record, FormatRecord)]
    for name in ("svg", "png", "pdf", "xhtml", "xhtml-package"):
        assert [record.name for record in formats].count(name) == 1, name
    # Old development ports and duplicates are gone; shared ports are reused.
    for old in (
        f"{NS}/format/xhtml-package@2",
        f"{NS}/format/png@2",
        "catalog:pyxsd.official/format/png@1",
        "catalog:pyxsd.official/format/xhtml@1",
        "catalog:pyxsd.official/format/pdf@1",
        "catalog:pyxsd.official/format/xhtml-package@2",
    ):
        with pytest.raises((KeyError, CatalogIdentityError)):
            catalog.get(old)


def test_profile_and_direct_resource_closure_keep_exact_contract(catalog: Catalog):
    assert isinstance(catalog.get(PROFILE_ID), ProfileRecord)
    profile = catalog.get(PROFILE_ID)
    assert profile.revision == "1"
    assert str(profile.source_format.to_id()) == SVG_FORMAT_ID
    assert [(action.id, action.kind) for action in profile.actions] == [
        ("svg-rng", "validate"),
        ("svg", "bind"),
        ("svg-valid", "gate"),
    ]
    assert str(profile.actions[0].values["schema"]) == "schema/svg-tiny-1.2@1"
    assert profile.bindings == ("svg",)
    assert profile.outputs == ()
    assert profile.metadata == {}

    # The archive is reached directly through the schema closure, with no
    # synthetic data requirement record.
    with pytest.raises(KeyError):
        catalog.get(f"{NS}/requirement/svg-tiny-1.2@1")
    schema = catalog.get(SCHEMA_ID)
    assert str(schema.resource.to_id()) == RESOURCE_ID
    assert [str(item.to_id()) for item in schema.closure] == [RESOURCE_ID]
    source = catalog.schema_source(SCHEMA_ID)
    assert [str(item.id) for item in source.closure] == [RESOURCE_ID]
    assert source.extensions == "declared"
    resource = catalog.get(RESOURCE_ID)
    assert resource.entry_sha256 == (
        "e9048dbaa193573d3244a3c652a9a13c2be551990577d28c08d53448115d10e7"
    )
    assert resource.archive_entry == "REC-SVGTiny12-20081222/relaxng/Tiny-1.2.rng"


def test_svg_schema_closure_is_reported_as_a_direct_resource(
    catalog, svg_cache, tmp_path, monkeypatch
):
    """Preflight names the schema archive as a resource, never a requirement.

    ``describe`` performs no read and no network access; ``check`` verifies the
    one member offline and a missing member is reported once, by resource ID,
    with its fetch remediation.
    """

    def deny(*args, **kwargs):
        raise AssertionError("network access during preflight")

    monkeypatch.setattr(HttpClientTransport, "fetch", deny)
    monkeypatch.setattr(socket, "getaddrinfo", deny)
    monkeypatch.setattr(socket, "create_connection", deny)

    # No requirement record of the retired resource or data kind is declared.
    requirements = [
        record for record in catalog.records.values() if isinstance(record, RequirementRecord)
    ]
    assert requirements
    assert {record.kind for record in requirements} == {"executable", "extra", "runner"}
    for path in sorted((ROOT / "src" / "pyxsd_catalog").glob("**/manifests/**/*.toml")):
        text = path.read_text(encoding="utf-8")
        assert 'kind = "resource"' not in text and 'kind = "data"' not in text, path

    cache = tmp_path / "describe-cache"
    preflight = FormulaPreflight(catalog, VerifiedResourceStore(ResourceCache(cache)))
    for formula_id in (SVG_PNG_FORMULA_ID, SVG_PDF_FORMULA_ID):
        described = preflight.describe(formula_id)
        assert [
            (item.resource_id, item.state, item.evidence, item.instructions)
            for item in described.resources
        ] == [(RESOURCE_ID, "declared", "", ())]
        assert described.routes
        for route in described.routes:
            assert route.resource_ids == (RESOURCE_ID,)
            assert route.state == "declared"
        assert described.candidates
        assert not [
            candidate
            for candidate in described.candidates
            if "/resource/" in candidate.requirement_id
        ]
    # ``describe`` reads nothing: the store stays empty.
    assert not [path for path in cache.rglob("*") if path.is_file()]

    checked = FormulaPreflight(
        catalog,
        VerifiedResourceStore(ResourceCache(svg_cache)),
        policy=offline_policy(catalog, svg_cache),
    ).check(SVG_PDF_FORMULA_ID)
    assert [(item.resource_id, item.state) for item in checked.resources] == [
        (RESOURCE_ID, "available")
    ]
    assert all(route.resource_ids == (RESOURCE_ID,) for route in checked.routes)

    empty = tmp_path / "empty-cache"
    missing = FormulaPreflight(
        catalog,
        VerifiedResourceStore(ResourceCache(empty)),
        policy=offline_policy(catalog, empty),
    ).check(SVG_PDF_FORMULA_ID)
    assert [(item.resource_id, item.state) for item in missing.resources] == [
        (RESOURCE_ID, "missing")
    ]
    (resource,) = missing.resources
    assert resource.instructions
    assert all(RESOURCE_ID in item.command for item in resource.instructions), [
        item.command for item in resource.instructions
    ]
    assert any("pyxsd catalog fetch" in item.command for item in resource.instructions)
    for route in missing.routes:
        assert route.resource_ids == (RESOURCE_ID,)
        assert route.state == "blocked"
        assert any(RESOURCE_ID in item.command for item in route.instructions), [
            item.command for item in route.instructions
        ]
    assert not [path for path in empty.rglob("*") if path.is_file()]


def test_resvg_and_svg_xhtml_provider_records_are_display_only(catalog: Catalog):
    resvg = catalog.get(RESVG_PROVIDER_ID)
    assert isinstance(resvg, ProviderRecord)
    assert resvg.revision == "1"
    assert resvg.kind == "python"
    assert resvg.distribution == "pyxsd-catalog"
    assert resvg.entry_point == "resvg"
    assert resvg.capabilities == ("render.svg.png",)
    assert resvg.requirements == () and dict(resvg.settings) == {}
    assert resvg.remediation is None

    xhtml = catalog.get(SVG_XHTML_PROVIDER_ID)
    assert isinstance(xhtml, ProviderRecord)
    assert xhtml.revision == "1"
    assert xhtml.entry_point == "svg-xhtml"
    assert xhtml.capabilities == ("compose.svg.xhtml",)

    cli = catalog.get(CLI_REQUIREMENT_ID)
    assert isinstance(cli, RequirementRecord)
    assert cli.revision == "1"
    assert (cli.layer, cli.kind) == ("non-python", "executable")
    assert dict(cli.requires) == {"executable": "resvg", "version": ">=0.51.0,<0.52"}
    assert cli.setup["package"] == "resvg"
    assert dict(cli.setup["channels"]) == {"manual": "https://github.com/linebender/resvg/releases"}
    assert "never installed at runtime" in cli.setup["summary"]


def test_formulas_are_goals_and_constraints_while_edges_are_atomic(catalog: Catalog):
    png_transform = catalog.get(SVG_PNG_TRANSFORM_ID)
    assert isinstance(png_transform, TransformRecord)
    assert png_transform.revision == "1"
    assert str(png_transform.input.to_id()) == SVG_FORMAT_ID
    assert str(png_transform.output.to_id()) == PNG_FORMAT_ID
    assert str(png_transform.provider.to_id()) == RESVG_PROVIDER_ID
    assert png_transform.capability == "render.svg.png"
    assert png_transform.required_bindings == ("svg",)
    assert png_transform.guarantees == ("valid-svg",)
    assert dict(png_transform.settings) == {} and dict(png_transform.resources) == {}
    assert png_transform.modes == (TransformMode("cli", (f"{NS}/requirement/resvg-cli@1",)),)
    assert png_transform.modes[0].requirements[0].to_id() == CatalogId.parse(CLI_REQUIREMENT_ID)

    compose_transform = catalog.get(SVG_XHTML_TRANSFORM_ID)
    assert isinstance(compose_transform, TransformRecord)
    assert compose_transform.revision == "1"
    assert str(compose_transform.input.to_id()) == SVG_FORMAT_ID
    assert str(compose_transform.output.to_id()) == XHTML_PACKAGE_FORMAT_ID
    assert str(compose_transform.provider.to_id()) == SVG_XHTML_PROVIDER_ID
    assert compose_transform.capability == "compose.svg.xhtml"
    assert compose_transform.required_bindings == ("svg",)
    assert compose_transform.guarantees == ("valid-svg",)
    assert compose_transform.preserves == ("resources",)
    assert dict(compose_transform.settings) == {} and dict(compose_transform.resources) == {}
    assert compose_transform.modes == (TransformMode("in-process"),)

    xhtml_pdf = catalog.get(XHTML_PDF_TRANSFORM_ID)
    assert str(xhtml_pdf.input.to_id()) == XHTML_PACKAGE_FORMAT_ID
    assert str(xhtml_pdf.output.to_id()) == PDF_FORMAT_ID
    assert xhtml_pdf.guarantees == ()
    assert set(xhtml_pdf.preserves) == {"lexical-values", "resources"}
    assert [mode.transport for mode in xhtml_pdf.modes] == ["in-process", "cli", "runner"]

    for formula_id, output_id in (
        (SVG_PNG_FORMULA_ID, PNG_FORMAT_ID),
        (SVG_PDF_FORMULA_ID, PDF_FORMAT_ID),
    ):
        formula = catalog.get(formula_id)
        assert isinstance(formula, FormulaRecord)
        assert formula.revision == "1"
        assert str(formula.input.to_id()) == SVG_FORMAT_ID
        assert str(formula.output.to_id()) == output_id
        assert str(formula.profile.to_id()) == PROFILE_ID
        assert formula.required_bindings == ("svg",)
        assert formula.guarantees == ("valid-svg",)
        assert formula.preserves == (("resources",) if formula_id == SVG_PDF_FORMULA_ID else ())
        assert formula.requirements == ()
        assert dict(formula.resources) == {}
        assert not hasattr(formula, "steps")
        resolved = resolve_formula(catalog, formula_id)
        assert str(resolved.profile.id) == PROFILE_ID
        assert dict(resolved.requirements) == {}
        assert [str(item.id) for item in catalog.schema_source(SCHEMA_ID).closure] == [RESOURCE_ID]
        assert not hasattr(resolved, "implementations")

    assert "implementation" not in {kind.value for kind in CatalogKind}
    assert not any("/implementation/" in str(record_id) for record_id in catalog.records)
    for ref in (
        f"{NS}/implementation/svg-png-resvg@1",
        f"{NS}/implementation/svg-xhtml-package@1",
        f"{NS}/implementation/svg-pdf-weasyprint@1",
    ):
        with pytest.raises(CatalogIdentityError):
            catalog.get(ref)
    with pytest.raises(KeyError):
        catalog.get(FORMULA_SVG_XHTML)
    for transform in (
        record for record in catalog.records.values() if isinstance(record, TransformRecord)
    ):
        assert not hasattr(transform, "steps") and not hasattr(transform, "formula")


def test_old_flat_svg_layout_removed_and_family_modules_present():
    for module in (
        "pyxsd_catalog.adapters.resvg",
        "pyxsd_catalog.adapters.resvg.adapter",
        "pyxsd_catalog.adapters.resvg.cli",
        "pyxsd_catalog.adapters.svg_xhtml",
        "pyxsd_catalog.adapters.svg_xhtml.adapter",
    ):
        try:
            spec = importlib.util.find_spec(module)
        except ModuleNotFoundError:
            spec = None
        assert spec is None, module
    for relative in (
        "adapters/resvg",
        "adapters/svg_xhtml",
        "manifests/svg-publication.toml",
        "manifests/svg.toml",
    ):
        assert not (PACKAGE / relative).exists(), relative
        assert not (ROOT / "src" / "pyxsd_catalog" / relative).exists(), relative
    for relative in (
        "svg/manifests/schema.toml",
        "svg/manifests/operations.toml",
        "svg/manifests/transforms/svg-png-resvg.toml",
        "svg/adapters/__init__.py",
        "svg/adapters/resvg.py",
        "svg/adapters/xhtml.py",
        "png/manifests/format.toml",
        "pdf/manifests/format.toml",
        "xhtml/manifests/format.toml",
        "xhtml/manifests/transforms/xhtml-resources.toml",
    ):
        assert (PACKAGE / relative).is_file(), relative
    assert not (PACKAGE / "png" / "__init__.py").exists()
    assert not (PACKAGE / "pdf" / "__init__.py").exists()
    assert not (PACKAGE / "manifests" / "__init__.py").exists()
    for path in sorted((PACKAGE / "svg").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        assert "pyxsd.official" not in text, path.name
        assert "xhtml-package@2" not in text, path.name
        assert "adapters.svg_xhtml" not in text, path.name
    from pyxsd_catalog.svg import publication

    assert publication.PROFILE_ID == PROFILE_ID
    assert not hasattr(publication, "REQUIREMENT_ID")
    assert "REQUIREMENT_ID" not in publication.__all__
    # src layout is gone from the working tree as well.
    assert not (ROOT / "src" / "pyxsd_catalog" / "adapters" / "resvg").exists()
    assert not (ROOT / "src" / "pyxsd_catalog" / "adapters" / "svg_xhtml").exists()
    assert not (ROOT / "src" / "pyxsd_catalog" / "manifests" / "svg-publication.toml").exists()


def own_points(group: str) -> dict[str, str]:
    return {
        point.name: point.value
        for point in metadata.entry_points(group=group)
        if point.dist is not None and point.dist.name == "pyxsd-catalog"
    }


def test_provider_entry_points_target_family_local_adapters(catalog: Catalog):
    providers = own_points("pyxsd.providers")
    assert providers["resvg"] == "pyxsd_catalog.svg.adapters.resvg:provider"
    assert providers["svg-xhtml"] == "pyxsd_catalog.svg.adapters.xhtml:provider"
    assert not [
        value
        for value in providers.values()
        if value.startswith(("pyxsd_catalog.adapters.resvg", "pyxsd_catalog.adapters.svg_xhtml"))
    ]
    assert own_points("pyxsd.catalog") == {"pyxsd-catalog": "pyxsd_catalog.catalog:source"}
    assert own_points("pyxsd.bindings")["svg"] == ENTRY_VALUE

    import pyxsd_catalog.svg.adapters.resvg as resvg
    import pyxsd_catalog.svg.adapters.xhtml as xhtml

    for module, record_id, entry_point in (
        (resvg, RESVG_PROVIDER_ID, "resvg"),
        (xhtml, SVG_XHTML_PROVIDER_ID, "svg-xhtml"),
    ):
        record = catalog.get(record_id)
        assert record.entry_point == entry_point
        (point,) = [
            point
            for point in metadata.entry_points(group="pyxsd.providers", name=entry_point)
            if point.dist is not None and point.dist.name == "pyxsd-catalog"
        ]
        assert point.load() is module.provider
    assert set(resvg.__all__) == {
        "PNG_FORMAT",
        "RESVG_VERSION",
        "ResvgLimits",
        "ResvgProvider",
        "ResvgTransform",
        "build_profile",
        "observe_version",
        "provider",
        "render_png",
        "resolve_cli",
        "validate_png",
    }
    assert set(xhtml.__all__) == {
        "SvgPackageTransform",
        "SvgXhtmlProvider",
        "XHTML_PACKAGE_FORMAT",
        "provider",
    }
    registry = ProviderRegistry(catalog=catalog)
    names = [entry.name for entry in registry.discover()]
    assert "resvg" in names and "svg-xhtml" in names and "weasyprint" in names

    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    points = config["project"]["entry-points"]["pyxsd.providers"]
    assert points["resvg"] == "pyxsd_catalog.svg.adapters.resvg:provider"
    assert points["svg-xhtml"] == "pyxsd_catalog.svg.adapters.xhtml:provider"
    assert not [
        value
        for value in points.values()
        if value.startswith(("pyxsd_catalog.adapters.resvg", "pyxsd_catalog.adapters.svg_xhtml"))
    ]


def test_inspection_preflight_metadata_and_locks_import_no_adapter_renderer_or_start_process(
    svg_cache, tmp_path
):
    code = textwrap.dedent(
        f"""
        import json, socket, subprocess, sys
        from pyxsd import HttpClientTransport
        from pyxsd.catalog import (
            Catalog, CatalogLock, FormulaPreflight, ResourceCache, VerifiedResourceStore, resolve_formula
        )

        forbidden = (
            "pyxsd_catalog.svg", "pyxsd_catalog.png", "pyxsd_catalog.adapters",
            "weasyprint", "reportlab", "html5lib",
        )

        class Blocker:
            def find_spec(self, fullname, path=None, target=None):
                if any(fullname == p or fullname.startswith(p + ".") for p in forbidden):
                    raise AssertionError("forbidden import during inspection: " + fullname)
                return None

        sys.meta_path.insert(0, Blocker())

        def deny(*args, **kwargs):
            raise AssertionError("network or process started during inspection")

        HttpClientTransport.fetch = deny
        socket.getaddrinfo = deny
        subprocess.Popen = deny
        subprocess.run = deny
        catalog = Catalog.discover()
        resolved = {{}}
        for formula in ({SVG_PNG_FORMULA_ID!r}, {SVG_PDF_FORMULA_ID!r}):
            selected = resolve_formula(catalog, formula)
            resolved[formula] = [str(selected.profile.id), sorted(selected.requirements)]
        preflight = FormulaPreflight(
            catalog, VerifiedResourceStore(ResourceCache({str(tmp_path / "meta-cache")!r}))
        )
        described = {{}}
        for formula in ({SVG_PNG_FORMULA_ID!r}, {SVG_PDF_FORMULA_ID!r}):
            report = preflight.describe(formula)
            described[formula] = {{
                "routes": len(report.routes),
                "candidates": sorted(item.requirement_id for item in report.candidates),
                "resources": sorted(item.resource_id for item in report.resources),
            }}
        CatalogLock.create(
            catalog, {SVG_PNG_FORMULA_ID!r}, transforms=[{SVG_PNG_TRANSFORM_ID!r}]
        ).verify(catalog)
        CatalogLock.create(
            catalog,
            {SVG_PDF_FORMULA_ID!r},
            transforms=[{SVG_XHTML_TRANSFORM_ID!r}, {XHTML_PDF_TRANSFORM_ID!r}],
        ).verify(catalog)
        loaded = sorted(
            name for name in sys.modules
            if any(name == p or name.startswith(p + ".") for p in forbidden)
        )
        print(json.dumps({{
            "resolved": resolved,
            "described": described,
            "loaded": loaded,
            "sources": [s for s in catalog.sources if s == {PUBLICATION_SOURCE!r} or s.endswith((":png/format", ":pdf/format"))],
        }}))
        """
    )
    result = subprocess.run(
        [sys.executable, "-I", "-c", code],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    assert payload["loaded"] == []
    assert payload["sources"] == [
        "installed:pyxsd-catalog:pyxsd-catalog:pdf/format",
        "installed:pyxsd-catalog:pyxsd-catalog:png/format",
        PUBLICATION_SOURCE,
    ]
    for formula in (SVG_PNG_FORMULA_ID, SVG_PDF_FORMULA_ID):
        assert payload["resolved"][formula] == [PROFILE_ID, []]
        assert payload["described"][formula]["resources"] == [RESOURCE_ID]
        assert not any(
            "requirement/svg-tiny-1.2@" in candidate
            for candidate in payload["described"][formula]["candidates"]
        )
        assert payload["described"][formula]["routes"] >= 1
    assert CLI_REQUIREMENT_ID in payload["described"][SVG_PNG_FORMULA_ID]["candidates"]
    assert CLI_REQUIREMENT_ID not in payload["described"][SVG_PDF_FORMULA_ID]["candidates"]
    assert (
        f"{NS}/requirement/weasyprint-python@1"
        in payload["described"][SVG_PDF_FORMULA_ID]["candidates"]
    )


def test_importing_svg_adapters_loads_no_optional_renderer():
    code = textwrap.dedent(
        """
        import json, sys
        import pyxsd_catalog.svg.adapters.resvg
        import pyxsd_catalog.svg.adapters.xhtml
        print(json.dumps(sorted(name for name in sys.modules if name in ("weasyprint", "reportlab", "html5lib"))))
        """
    )
    result = subprocess.run(
        [sys.executable, "-I", "-c", code],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout.strip().splitlines()[-1]) == []


# ---------------------------------------------------------------------------
# Discovered routes, blocked alternatives, and selective probing
# ---------------------------------------------------------------------------


def _chain(route):
    return tuple(step.transform_id.name for step in route.steps)


def _find(routes, chain):
    matches = [route for route in (*routes.available, *routes.blocked) if _chain(route) == chain]
    assert len(matches) == 1, [_chain(route) for route in (*routes.available, *routes.blocked)]
    return matches[0]


def test_svg_pdf_discovers_xhtml_bridge(catalog, svg_cache):
    pipeline = make_pipeline(catalog, svg_cache)
    document = svg_document((FIXTURES / "shapes.svg").read_bytes())
    routes = pipeline.routes(document, PDF_FORMAT, source=SVG_FORMAT, formula=SVG_PDF_FORMULA_ID)
    assert routes.available, [
        item.summary for route in routes.blocked for item in route.remediation
    ]
    assert routes.blocked == ()
    chain = next(route for route in routes.available if len(route.steps) == 2)
    assert [step.transform_id.name for step in chain.steps] == [
        "svg-xhtml-package",
        "xhtml-pdf",
    ]
    assert chain.steps[0].input_format.catalog_id == SVG_FORMAT_ID
    assert chain.steps[0].output_format.catalog_id == XHTML_PACKAGE_FORMAT_ID
    assert chain.steps[1].input_format.catalog_id == XHTML_PACKAGE_FORMAT_ID
    assert chain.steps[1].output_format.catalog_id == PDF_FORMAT_ID
    assert [str(step.transform_id) for step in chain.steps] == [
        SVG_XHTML_TRANSFORM_ID,
        XHTML_PDF_TRANSFORM_ID,
    ]
    assert [str(step.provider_id) for step in chain.steps] == [
        SVG_XHTML_PROVIDER_ID,
        WEASY_PROVIDER_ID,
    ]
    assert chain.formula_id == SVG_PDF_FORMULA_ID
    assert chain.gates == ("svg-valid",)
    assert chain.step_transports == ("in-process", "in-process")
    assert chain.transport == "in-process"
    assert chain.steps[0].requirement_ids == ()
    assert chain.steps[1].requirement_ids == (f"{NS}/requirement/weasyprint-python@1",)
    assert not hasattr(chain, "implementation_id")
    # No authored SVG-to-PDF implementation record or chain exists.
    assert not hasattr(catalog.get(SVG_PDF_FORMULA_ID), "steps")


def test_svg_png_formula_direct_route_and_ordinary_blocked_binding(catalog, svg_cache):
    pipeline = make_pipeline(catalog, svg_cache)
    document = svg_document((FIXTURES / "shapes.svg").read_bytes())
    routes = pipeline.routes(document, PNG_FORMAT, source=SVG_FORMAT, formula=SVG_PNG_FORMULA_ID)
    assert routes.available, [
        item.summary for route in routes.blocked for item in route.remediation
    ]
    (candidate,) = routes.available
    assert _chain(candidate) == ("svg-png-resvg",)
    assert candidate.steps[0].transform_id == CatalogId.parse(SVG_PNG_TRANSFORM_ID)
    assert candidate.steps[0].provider_id == CatalogId.parse(RESVG_PROVIDER_ID)
    assert candidate.steps[0].input_format.catalog_id == SVG_FORMAT_ID
    assert candidate.steps[0].output_format.catalog_id == PNG_FORMAT_ID
    assert candidate.steps[0].requirement_ids == (CLI_REQUIREMENT_ID,)
    assert candidate.formula_id == SVG_PNG_FORMULA_ID
    assert candidate.gates == ("svg-valid",)
    assert candidate.step_transports == ("cli",)
    assert candidate.transport == "cli"
    assert candidate.remediation == ()

    # Without the formula's profile nothing binds svg: the same edge is a
    # blocked candidate with no authored fallback.
    ordinary = pipeline.routes(document, PNG_FORMAT, source=SVG_FORMAT)
    blocked = _find(ordinary, ("svg-png-resvg",))
    assert ordinary.available == ()
    assert blocked.status == "blocked"
    assert blocked.formula_id is None
    assert blocked.gates == ()
    assert any("missing required bindings: svg" in item.summary for item in blocked.remediation), [
        item.summary for item in blocked.remediation
    ]
    # The SVG-to-PDF route without a formula is likewise discovered and blocked
    # only by its missing profile binding.
    pdf_ordinary = pipeline.routes(document, PDF_FORMAT, source=SVG_FORMAT)
    assert pdf_ordinary.available == ()
    blocked_pdf = _find(pdf_ordinary, ("svg-xhtml-package", "xhtml-pdf"))
    assert blocked_pdf.formula_id is None
    assert any("missing required bindings: svg" in item.summary for item in blocked_pdf.remediation)


def test_direct_and_indirect_svg_pdf_candidates_are_all_retained(catalog, svg_cache, tmp_path):
    manifest = tmp_path / "foo.toml"
    manifest.write_text(FOO_MANIFEST, encoding="utf-8")
    extended = Catalog.discover(sources=[FileCatalogSource(manifest)])
    registry = ProviderRegistry(catalog=extended)
    registry.register(extended.get(FOO_PROVIDER_ID), FooProvider)
    pipeline = make_pipeline(extended, svg_cache, registry=registry)
    document = svg_document((FIXTURES / "shapes.svg").read_bytes())
    routes = pipeline.routes(document, PDF_FORMAT, source=SVG_FORMAT, formula=SVG_PDF_FORMULA_ID)
    all_routes = (*routes.available, *routes.blocked)
    chains = {_chain(route) for route in all_routes}
    expected = {
        ("foo-svg-pdf",),
        ("svg-xhtml-package", "xhtml-pdf"),
        ("foo-svg-xhtml", "xhtml-resources", "xhtml-pdf"),
        ("foo-svg-pandoc", "foo-pandoc-pdf"),
    }
    assert expected <= chains, sorted(chains)
    # Every candidate carries the formula goal and validation gate; no
    # provider-specific branch hides a direct or indirect candidate.
    for route in all_routes:
        assert route.formula_id == SVG_PDF_FORMULA_ID
        assert route.gates == ("svg-valid",)
        assert route.status in {"available", "blocked"}
        if route.status == "blocked":
            assert route.remediation
    native = _find(routes, ("svg-xhtml-package", "xhtml-pdf"))
    assert native.eligibility == "eligible"
    # The synthetic alternatives declare validation, but no resource
    # preservation. They remain inspectable and fail the formula constraint.
    for chain in expected - {("svg-xhtml-package", "xhtml-pdf")}:
        candidate = _find(routes, chain)
        assert candidate.eligibility == "ineligible"
        assert any("does not preserve resources" in item.summary for item in candidate.remediation)
    # The installed Pandoc fan-out also discovers SVG input through its writer
    # edges as an independent candidate; availability is truthful to the host.
    docx_format = FormatRef(
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        catalog_id=f"{NS}/format/docx@1",
        representation="binary",
    )
    pandoc_routes = pipeline.routes(document, docx_format, source=SVG_FORMAT)
    pandoc_candidate = _find(pandoc_routes, ("foo-svg-pandoc", "pandoc-xml-ast-docx"))
    assert pandoc_candidate.formula_id is None
    if pandoc_candidate.status == "blocked":
        assert pandoc_candidate.remediation


# Every chain the synthetic Foo edges add to the SVG PDF formula. Each one
# contains an edge without the formula's required ``resources`` preservation,
# so core reports it ineligible while the installed edges fan out normally.
FOO_PDF_CHAINS = {
    ("catalog:foo-catalog/transform/foo-svg-pdf@1",),
    (
        "catalog:foo-catalog/transform/foo-svg-xhtml@1",
        XHTML_RESOURCES_TRANSFORM_ID,
        XHTML_PDF_TRANSFORM_ID,
    ),
    (
        "catalog:foo-catalog/transform/foo-svg-xhtml@1",
        f"{NS}/transform/xhtml-pandoc-xml-ast@1",
        "catalog:foo-catalog/transform/foo-pandoc-pdf@1",
    ),
    (
        "catalog:foo-catalog/transform/foo-svg-pandoc@1",
        "catalog:foo-catalog/transform/foo-pandoc-pdf@1",
    ),
    (
        "catalog:foo-catalog/transform/foo-svg-pandoc@1",
        f"{NS}/transform/pandoc-xml-ast-xhtml@1",
        XHTML_RESOURCES_TRANSFORM_ID,
        XHTML_PDF_TRANSFORM_ID,
    ),
    (
        "catalog:foo-catalog/transform/foo-svg-pandoc@1",
        f"{NS}/transform/pandoc-xml-ast-pandoc-json-ast@1",
        f"{NS}/transform/pandoc-json-ast-xhtml@1",
        XHTML_RESOURCES_TRANSFORM_ID,
        XHTML_PDF_TRANSFORM_ID,
    ),
}


def test_release_selection_uses_complete_core_eligibility_for_svg_routes(
    catalog, svg_cache, tmp_path, monkeypatch
):
    """Release selection keeps every core-eligible SVG route and nothing else.

    With the Foo alternatives installed, core lists an ineligible candidate
    first and one eligible chain fifth for the SVG PDF formula. The release
    builder selects from that complete enumeration, locks only eligible
    routes, leaves unrelated formulas unchanged, and still packages the PNG
    route while its renderer is missing locally. A digest failure aborts.
    """
    manifest = tmp_path / "foo.toml"
    manifest.write_text(FOO_MANIFEST, encoding="utf-8")
    extended = Catalog.discover(sources=[FileCatalogSource(manifest)])
    builder = runpy.run_path(str(ROOT / "scripts" / "build_release_assets.py"))
    limits = builder["STORE_LIMITS"]
    store = VerifiedResourceStore(ResourceCache(svg_cache), limits)
    observed: list[tuple[str, object]] = []
    locks: list[tuple[str, ...]] = []
    describe = FormulaPreflight.describe
    create = CatalogLock.create

    def describing(self, formula, **options):
        report = describe(self, formula, **options)
        observed.extend((report.formula, route) for route in report.routes)
        return report

    def locking(cls, subject, profile, **options):
        locks.append(tuple(str(item) for item in options.get("transforms", ())))
        return create(subject, profile, **options)

    monkeypatch.setattr(FormulaPreflight, "describe", describing)
    monkeypatch.setattr(CatalogLock, "create", classmethod(locking))
    selections = builder["_selected_bundles"](extended, store)
    pdf = [route for formula, route in observed if formula == SVG_PDF_FORMULA_ID]
    assert len(pdf) == 7
    assert pdf[0].state == "ineligible"
    ineligible = [route for route in pdf if route.state == "ineligible"]
    assert {tuple(step.transform_id for step in route.steps) for route in ineligible} == (
        FOO_PDF_CHAINS
    )
    assert all(
        any("does not preserve resources" in item.command for item in route.instructions)
        for route in ineligible
    )
    (eligible,) = [route for route in pdf if route.state != "ineligible"]
    assert eligible.state == "declared"
    assert tuple(step.transform_id for step in eligible.steps) == (
        SVG_XHTML_TRANSFORM_ID,
        XHTML_PDF_TRANSFORM_ID,
    )
    assert all(not any("/transform/foo-" in transform for transform in lock) for lock in locks), (
        locks
    )
    svg = {
        str(item.formula.id): item
        for item in selections
        if str(item.formula.id) in {SVG_PDF_FORMULA_ID, SVG_PNG_FORMULA_ID}
    }
    assert set(svg) == {SVG_PDF_FORMULA_ID, SVG_PNG_FORMULA_ID}
    assert svg[SVG_PDF_FORMULA_ID].route == eligible.id
    assert svg[SVG_PDF_FORMULA_ID].transforms == (
        SVG_XHTML_TRANSFORM_ID,
        XHTML_PDF_TRANSFORM_ID,
    )
    assert svg[SVG_PDF_FORMULA_ID].resources == (RESOURCE_ID,)
    assert svg[SVG_PNG_FORMULA_ID].transforms == (SVG_PNG_TRANSFORM_ID,)
    assert svg[SVG_PNG_FORMULA_ID].resources == (RESOURCE_ID,)

    # Unrelated formulas select exactly as they do from the installed catalog.
    installed = builder["_selected_bundles"](
        catalog, VerifiedResourceStore(ResourceCache(tmp_path / "installed"), limits)
    )

    def unrelated(items):
        return [
            (str(item.formula.id), item.transforms)
            for item in items
            if str(item.formula.id) not in svg
        ]

    assert unrelated(selections) == unrelated(installed)
    assert len(unrelated(installed)) == 7

    # The PNG route is eligible but blocked while resvg is missing locally.
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    monkeypatch.delenv("PYXSD_RESVG_CLI", raising=False)
    monkeypatch.setenv("PATH", str(empty))
    registry = ProviderRegistry(catalog=extended)
    registry.configure(
        RESVG_PROVIDER_ID,
        paths={"resvg-cli": str(tmp_path / "missing-resvg")},
        environment={"PATH": str(empty)},
    )
    checked = FormulaPreflight(
        extended, store, providers=registry, policy=offline_policy(extended, svg_cache)
    ).check(SVG_PNG_FORMULA_ID, extension_policy="off")
    (png,) = checked.routes
    assert png.id == svg[SVG_PNG_FORMULA_ID].route
    assert png.state == "blocked"
    assert any("Provide a compatible resvg CLI" in item.command for item in png.instructions)
    # It still produces its lock and bundle asset without the renderer.
    lock = CatalogLock.create(
        extended,
        extended.get(SVG_PNG_FORMULA_ID),
        transforms=[SVG_PNG_TRANSFORM_ID],
        extension_policy="off",
    )
    assert set(json.loads(lock.to_json())["resources"]) == {RESOURCE_ID}
    out = tmp_path / "assets"
    out.mkdir()
    asset = builder["_build_bundle_asset"](extended, store, out, svg[SVG_PNG_FORMULA_ID], "0.1.0")
    assert asset["transforms"] == [SVG_PNG_TRANSFORM_ID]
    assert asset["core_providers"] == []
    assert [item["resource_id"] for item in asset["resources"]] == [RESOURCE_ID]
    assert (
        asset["name"] == f"pyxsd_catalog-svg-png-1-{png.id.rsplit('-', 1)[-1][:12]}-0.1.0.tar.zst"
    )
    assert (out / asset["name"]).is_file()

    # Cached bytes that no longer match the pinned digest abort the asset.
    tampered = tmp_path / "tampered-cache"
    shutil.copytree(svg_cache, tampered)
    digest = extended.get(RESOURCE_ID).sha256
    (objection,) = list((tampered / "objects").rglob(digest))
    data = bytearray(objection.read_bytes())
    data[0] ^= 0xFF
    objection.write_bytes(bytes(data))
    with pytest.raises(ResourceVerificationError, match=RESOURCE_ID):
        builder["_build_bundle_asset"](
            extended,
            VerifiedResourceStore(ResourceCache(tampered), limits),
            out,
            svg[SVG_PNG_FORMULA_ID],
            "0.1.0",
        )


def test_resvg_availability_is_selective_and_does_not_probe_unrelated_renderers(
    catalog, svg_cache, tmp_path, monkeypatch
):
    pipeline = make_pipeline(catalog, svg_cache)
    document = svg_document((FIXTURES / "shapes.svg").read_bytes())

    # Metadata and route planning for SVG PDF never load or probe resvg.
    def forbidden(name):
        def fail(*args, **kwargs):
            raise AssertionError(f"{name} started during selective discovery")

        return fail

    import pyxsd.providers.local as local_mod

    spawned: list[list[str]] = []
    real_popen = subprocess.Popen
    real_run = subprocess.run

    def guarded_popen(argv, *args, **kwargs):
        parts = [str(part) for part in (argv if isinstance(argv, (list, tuple)) else [argv])]
        spawned.append(parts)
        if any("resvg" in Path(part).name for part in parts[:3]):
            raise AssertionError("resvg started during selective discovery")
        return real_popen(argv, *args, **kwargs)

    def guarded_run(command, *args, **kwargs):
        parts = [str(part) for part in command]
        spawned.append(parts)
        if any("resvg" in Path(part).name for part in parts[:3]):
            raise AssertionError("resvg started during selective discovery")
        return real_run(command, *args, **kwargs)

    with monkeypatch.context() as context:
        context.setattr(subprocess, "Popen", guarded_popen)
        context.setattr(subprocess, "run", guarded_run)
        context.setattr(local_mod, "run_local", forbidden("run_local"))
        pdf_routes = pipeline.routes(
            document, PDF_FORMAT, source=SVG_FORMAT, formula=SVG_PDF_FORMULA_ID
        )
        assert ("svg-xhtml-package", "xhtml-pdf") in {
            _chain(route) for route in pdf_routes.available
        }
        preflight = FormulaPreflight(
            catalog,
            VerifiedResourceStore(ResourceCache(svg_cache)),
            policy=offline_policy(catalog, svg_cache),
        )
        described = preflight.describe(SVG_PDF_FORMULA_ID)
        assert described.routes and all(route.state == "declared" for route in described.routes)
        checked = preflight.check(SVG_PDF_FORMULA_ID)
        assert checked.routes and all(
            route.state in {"available", "blocked"} for route in checked.routes
        )
        # resvg was never a requirement candidate or spawned process for the PDF formula.
        assert CLI_REQUIREMENT_ID not in {item.requirement_id for item in checked.candidates}
        assert not any("resvg" in Path(part).name for call in spawned for part in call[:3]), spawned

    # PNG planning probes the resvg edge but never the unrelated PDF renderer.
    registry = ProviderRegistry(catalog=catalog)
    counter: list[str] = []
    original_load = ProviderRegistry._load_adapter

    def load_spy(self, record):
        counter.append(str(record.id))
        return original_load(self, record)

    monkeypatch.setattr(ProviderRegistry, "_load_adapter", load_spy)
    pipeline = make_pipeline(catalog, svg_cache, registry=registry)
    png_routes = pipeline.routes(
        document, PNG_FORMAT, source=SVG_FORMAT, formula=SVG_PNG_FORMULA_ID
    )
    assert ("svg-png-resvg",) in {
        _chain(route) for route in png_routes.available + png_routes.blocked
    }
    assert RESVG_PROVIDER_ID in counter
    assert WEASY_PROVIDER_ID not in counter


def test_missing_resvg_blocks_only_png_with_truthful_setup(
    catalog, svg_cache, tmp_path, monkeypatch
):
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    missing = tmp_path / "missing-resvg"
    monkeypatch.delenv("PYXSD_RESVG_CLI", raising=False)
    monkeypatch.setenv("PATH", str(empty))
    registry = ProviderRegistry(catalog=catalog)
    registry.configure(
        RESVG_PROVIDER_ID, paths={"resvg-cli": str(missing)}, environment={"PATH": str(empty)}
    )
    pipeline = make_pipeline(catalog, svg_cache, registry=registry)
    document = svg_document((FIXTURES / "shapes.svg").read_bytes())
    png_routes = pipeline.routes(
        document, PNG_FORMAT, source=SVG_FORMAT, formula=SVG_PNG_FORMULA_ID
    )
    assert png_routes.available == ()
    blocked = _find(png_routes, ("svg-png-resvg",))
    summaries = " ".join(item.summary for item in blocked.remediation)
    assert "Provide a compatible resvg CLI (>=0.51.0,<0.52)" in summaries
    assert "resvg is never installed at runtime" in summaries
    # The independent PDF chain is unaffected by the missing PNG renderer.
    pdf_routes = pipeline.routes(
        document, PDF_FORMAT, source=SVG_FORMAT, formula=SVG_PDF_FORMULA_ID
    )
    assert ("svg-xhtml-package", "xhtml-pdf") in {_chain(route) for route in pdf_routes.available}
    preflight = FormulaPreflight(
        catalog,
        VerifiedResourceStore(ResourceCache(svg_cache)),
        providers=registry,
        policy=offline_policy(catalog, svg_cache),
    )
    report = preflight.check(SVG_PNG_FORMULA_ID)
    assert report.routes and all(route.state == "blocked" for route in report.routes)
    commands = [inst.command for route in report.routes for inst in route.instructions]
    assert any(
        "https://github.com/linebender/resvg/releases" in c or "resvg" in c.lower()
        for c in commands
    )


def _raise_import_error():
    raise ImportError("No module named 'weasyprint'")


def test_missing_weasyprint_blocks_only_pdf_edge_with_setup_guidance(
    catalog, svg_cache, tmp_path, monkeypatch
):
    from pyxsd_catalog.xhtml.adapters import _cli as weasy_cli
    from pyxsd_catalog.xhtml.adapters import runner as weasy_runner
    from pyxsd_catalog.xhtml.adapters import weasyprint as weasy_module

    empty = tmp_path / "empty-bin"
    empty.mkdir()
    ambient_path = os.environ.get("PATH", "")
    resvg = shutil.which("resvg", path=ambient_path)
    assert resvg is not None
    monkeypatch.setenv("PATH", str(empty))
    monkeypatch.delenv("PYXSD_WEASYPRINT_CLI", raising=False)
    monkeypatch.delenv("PYXSD_WEASYPRINT_SANDBOX_PROFILE", raising=False)
    monkeypatch.delenv("PYXSD_RUNNER_PYTHON", raising=False)
    monkeypatch.setattr(weasy_module, "find_spec", lambda name: None)
    monkeypatch.setattr(weasy_module, "_load_renderer", _raise_import_error)

    def forbidden(*args, **kwargs):
        raise AssertionError("discovery or preflight started a process")

    pipeline = make_pipeline(catalog, svg_cache)
    document = svg_document((FIXTURES / "shapes.svg").read_bytes())
    with monkeypatch.context() as context:
        context.setattr(subprocess, "run", forbidden)
        context.setattr(subprocess, "Popen", forbidden)
        context.setattr(weasy_cli, "run_local", forbidden)
        context.setattr(weasy_runner, "_invoke_runner", forbidden)
        pdf_routes = pipeline.routes(
            document, PDF_FORMAT, source=SVG_FORMAT, formula=SVG_PDF_FORMULA_ID
        )
        assert pdf_routes.available == ()
        blocked = _find(pdf_routes, ("svg-xhtml-package", "xhtml-pdf"))
        summaries = " ".join(item.summary for item in blocked.remediation)
        assert "Use a Python environment with WeasyPrint" in summaries
        # Composition to the shared package port stays available without the PDF renderer.
        compose_routes = pipeline.routes(
            document,
            XHTML_PACKAGE_FORMAT,
            source=SVG_FORMAT,
            profile=CatalogId.parse(PROFILE_ID),
        )
        assert ("svg-xhtml-package",) in {_chain(route) for route in compose_routes.available}
    # The independent PNG route stays available with the PDF renderer absent;
    # restore the ambient PATH only for its resvg executable check.
    monkeypatch.setenv("PATH", ambient_path)
    registry = ProviderRegistry(catalog=catalog)
    registry.configure(
        RESVG_PROVIDER_ID,
        paths={"resvg-cli": os.path.abspath(resvg)},
        environment={"PATH": ambient_path},
    )
    png_pipeline = make_pipeline(catalog, svg_cache, registry=registry)
    png_routes = png_pipeline.routes(
        document, PNG_FORMAT, source=SVG_FORMAT, formula=SVG_PNG_FORMULA_ID
    )
    assert ("svg-png-resvg",) in {_chain(route) for route in png_routes.available}
    monkeypatch.setenv("PATH", str(empty))
    preflight = FormulaPreflight(
        catalog,
        VerifiedResourceStore(ResourceCache(svg_cache)),
        providers=ProviderRegistry(catalog=catalog),
        policy=offline_policy(catalog, svg_cache),
    )
    report = preflight.check(SVG_PDF_FORMULA_ID)
    assert report.routes and all(route.state == "blocked" for route in report.routes)
    commands = [
        instruction.command for route in report.routes for instruction in route.instructions
    ] + [
        instruction.command
        for candidate in report.candidates
        for instruction in candidate.instructions
    ]
    assert any(host_command(WEASYPRINT_CLI_CHANNELS) in command for command in commands)
    assert any(
        "uvx --with 'pyxsd[mcp]' --with 'pyxsd-catalog[weasyprint]' pyxsd-mcp" in command
        for command in commands
    )


def test_locks_scope_svg_formula_dependencies_and_resources(catalog):
    png_lock = CatalogLock.create(catalog, SVG_PNG_FORMULA_ID, transforms=[SVG_PNG_TRANSFORM_ID])
    assert png_lock.verify(catalog) == ()
    png_doc = json.loads(png_lock.to_json())
    assert png_doc["lock_version"] == 1
    assert png_doc["records"]["formula"] == SVG_PNG_FORMULA_ID
    assert png_doc["records"]["transforms"] == [SVG_PNG_TRANSFORM_ID]
    assert set(png_doc["resources"]) == {RESOURCE_ID}
    manifest_ids = {item["manifest_id"] for item in png_doc["manifests"].values()}
    assert {
        "svg/formulas/svg-png",
        "svg/profiles/svg-tiny-1.2",
        "svg/transforms/svg-png-resvg",
        "svg/schema",
        "png/format",
    } <= manifest_ids
    assert "implementation" not in json.dumps(png_doc)
    assert "resvg-cli" in json.dumps(png_doc)  # declared transform mode dependency
    assert CatalogLock.from_json(png_lock.to_json()).to_json() == png_lock.to_json()

    pdf_lock = CatalogLock.create(
        catalog,
        SVG_PDF_FORMULA_ID,
        transforms=[SVG_XHTML_TRANSFORM_ID, XHTML_PDF_TRANSFORM_ID],
    )
    assert pdf_lock.verify(catalog) == ()
    pdf_doc = json.loads(pdf_lock.to_json())
    assert pdf_doc["lock_version"] == 1
    assert pdf_doc["records"]["formula"] == SVG_PDF_FORMULA_ID
    assert pdf_doc["records"]["transforms"] == [
        SVG_XHTML_TRANSFORM_ID,
        XHTML_PDF_TRANSFORM_ID,
    ]
    assert set(pdf_doc["resources"]) == {RESOURCE_ID}
    pdf_manifests = {item["manifest_id"] for item in pdf_doc["manifests"].values()}
    assert {
        "svg/formulas/svg-pdf",
        "svg/profiles/svg-tiny-1.2",
        "svg/transforms/svg-xhtml-package",
        "svg/schema",
        "xhtml/transforms/xhtml-pdf",
        "pdf/format",
    } <= pdf_manifests
    serialized = pdf_lock.to_json()
    assert "resvg-cli" not in serialized
    assert "format/png@" not in serialized
    assert "implementation" not in serialized


# ---------------------------------------------------------------------------
# Adapter boundaries and ownership (moved publication code)
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session")
def bare_schema(svg_cache):
    trusted_catalog = Catalog.discover()
    return trusted_catalog.schema_source(SCHEMA_ID, cache_root=svg_cache).compile(
        extension_policy="off", fresh=True
    )


def _input_for(schema, xml: bytes, label: str = "drawing.svg") -> TransformInput:
    doc = schema.parse(BytesIO(xml), capture_xdm=True)
    xdm = doc.to_xdm()
    provenance = DocumentProvenance(SourceRef(label))
    view = ValidatedXdmView(
        "svg-rng", xdm, provenance, schema_pool=doc.schema, checked_document=doc
    )
    binding = BindingView(
        "svg", doc.root, Validity.VALID, "svg-rng", validated_view=view, bound_document=doc
    )
    pdoc = PipelineDocument((xdm,), SVG_FORMAT, provenance=provenance)
    return TransformInput(pdoc, {"svg": binding}, {})


def test_drawing_boundary_ownership_checks_preserve_binding_contract(bare_schema, svg_cache):
    shapes = (FIXTURES / "shapes.svg").read_bytes()
    doc = bare_schema.parse(BytesIO(shapes), capture_xdm=True)
    real = _input_for(bare_schema, shapes)
    assert drawing_from_input(real) == static_drawing(doc)
    with pytest.raises(TypeError, match="input must be a TransformInput"):
        drawing_from_input(object())
    with pytest.raises(AdapterExecutionError, match="lacks the required svg binding") as missing:
        drawing_from_input(TransformInput(real.document, {}, {}))
    assert missing.value.adapter_id == "svg-publication"
    assert missing.value.reason == "view"

    binding = real.bindings["svg"]
    doc = binding.bound_document
    view = binding.validated_view
    other_doc = svg_document((FIXTURES / "changed.svg").read_bytes(), "other.svg")
    with pytest.raises(AdapterExecutionError, match="validated from another input document"):
        drawing_from_input(TransformInput(other_doc, {"svg": binding}, {}))

    def reject(b: BindingView, message: str) -> None:
        with pytest.raises(AdapterExecutionError, match=message) as rejected:
            drawing_from_input(TransformInput(real.document, {"svg": b}, {}))
        assert rejected.value.reason == "view"
        assert rejected.value.adapter_id == "svg-publication"

    reject(
        BindingView(
            "svg", doc.root, Validity.VALID, "other-rng", validated_view=view, bound_document=doc
        ),
        "did not originate from svg-rng",
    )
    reject(
        BindingView(
            "svg", doc.root, Validity.INVALID, "svg-rng", validated_view=view, bound_document=doc
        ),
        "svg binding is not valid",
    )
    reject(
        BindingView("svg", object(), Validity.VALID, "svg-rng"),
        "lacks a RelaxNGDocument bound_document",
    )
    reject(
        BindingView("svg", doc.root, Validity.VALID, "svg-rng", bound_document=doc),
        "svg binding lacks its .*validated_view",
    )
    reject(
        BindingView(
            "svg",
            doc.root,
            Validity.VALID,
            "svg-rng",
            validated_view=ValidatedXdmView(
                "other-action",
                view.xdm,
                view.source,
                schema_pool=view.schema_pool,
                checked_document=doc,
            ),
            bound_document=doc,
        ),
        "validated_view is not svg-rng",
    )
    other_checked = bare_schema.parse(
        BytesIO((FIXTURES / "changed.svg").read_bytes()), capture_xdm=True
    )
    reject(
        BindingView(
            "svg",
            doc.root,
            Validity.VALID,
            "svg-rng",
            validated_view=ValidatedXdmView(
                view.action_id,
                view.xdm,
                view.source,
                schema_pool=view.schema_pool,
                checked_document=other_checked,
            ),
            bound_document=doc,
        ),
        "bound_document differs from checked_document",
    )
    other_schema = (
        Catalog.discover()
        .schema_source(SCHEMA_ID, cache_root=svg_cache)
        .compile(extension_policy="off", fresh=True)
    )
    reject(
        BindingView(
            "svg",
            doc.root,
            Validity.VALID,
            "svg-rng",
            validated_view=ValidatedXdmView(
                view.action_id,
                view.xdm,
                view.source,
                schema_pool=other_schema,
                checked_document=doc,
            ),
            bound_document=doc,
        ),
        "binding schema differs from validated_view schema",
    )
    fresh_xdm = XdmDocument.parse(shapes)
    reject(
        BindingView(
            "svg",
            doc.root,
            Validity.VALID,
            "svg-rng",
            validated_view=ValidatedXdmView(
                view.action_id,
                fresh_xdm,
                view.source,
                schema_pool=view.schema_pool,
                checked_document=doc,
            ),
            bound_document=doc,
        ),
        "bound_document does not match the validated XDM view",
    )
    stale_input = _input_for(bare_schema, shapes)
    stale = stale_input.bindings["svg"].bound_document
    stale.root.set_attribute("width", "130")
    with pytest.raises(AdapterExecutionError, match="bound_document interpretations are stale"):
        drawing_from_input(stale_input)


def test_svg_xhtml_provider_composes_exact_package_and_errors(bare_schema, monkeypatch):
    from pyxsd_catalog.svg import adapters
    from pyxsd_catalog.svg.adapters import xhtml as mod

    assert adapters.__doc__
    assert mod.__doc__
    for name in mod.__all__:
        obj = getattr(mod, name)
        if hasattr(obj, "__doc__"):
            assert obj.__doc__
    shapes = (FIXTURES / "shapes.svg").read_bytes()
    bound = _input_for(bare_schema, shapes)
    record = SimpleNamespace(settings={})
    provider = mod.SvgXhtmlProvider()
    probe = provider.probe(SimpleNamespace(provider_id=CatalogId.parse(SVG_XHTML_PROVIDER_ID)))
    assert probe.available and set(probe.capabilities) == {"compose.svg.xhtml"}
    assert provider.supports_transport("in-process") is True
    assert provider.supports_transport("cli") is False
    assert provider.supports_transport("runner") is False
    transform = provider.transform(
        record, resources={}, context=ProviderExecutionContext(transport="in-process")
    )
    package = transform.transform(bound, AdapterContext("compose-svg"))
    assert package.format == XHTML_PACKAGE_FORMAT
    members = {member.uri for member in package.resources.resources}
    assert members == {"drawing.xhtml", "print.css", "drawing.svg"}
    assert package.resources.get("drawing.svg").read_bytes() == static_drawing(
        bound.bindings["svg"].bound_document
    )
    assert package.resources.get("drawing.xhtml").media_type == "application/xhtml+xml"
    assert package.resources.get("print.css").media_type == "text/css"
    assert package.resources.get("drawing.svg").media_type == "image/svg+xml"
    css_text = package.resources.get("print.css").read_bytes().decode("utf-8")
    assert "120px 80px" in css_text and "margin: 0" in css_text
    assert package.provenance.parents == (bound.document.provenance,)

    with pytest.raises(CapabilityUnavailable):
        provider.transform(record, resources={}, context=ProviderExecutionContext(transport="cli"))
    with pytest.raises(CapabilityUnavailable):
        provider.transform(
            record, resources={}, context=ProviderExecutionContext(transport="runner")
        )
    with pytest.raises(AdapterExecutionError, match="settings"):
        provider.transform(
            SimpleNamespace(settings={"unexpected": "1"}),
            resources={},
            context=ProviderExecutionContext(),
        )
    with pytest.raises(AdapterExecutionError, match="resources"):
        provider.transform(
            record, resources={"stylesheet": object()}, context=ProviderExecutionContext()
        )
    for bad in (
        FormatRef("application/pdf", representation="resource-package"),
        FormatRef("application/vnd.pyxsd.xhtml-package", representation="xdm-document"),
    ):
        with pytest.raises(AdapterExecutionError, match="resource-package"):
            provider.transform(
                record, resources={}, context=ProviderExecutionContext(output_format=bad)
            )
    default_t = provider.transform(record, resources={}, context=ProviderExecutionContext())
    explicit_t = provider.transform(
        record, resources={}, context=ProviderExecutionContext(output_format=XHTML_PACKAGE_FORMAT)
    )
    assert default_t.transform(bound, AdapterContext("a")).format == XHTML_PACKAGE_FORMAT
    assert explicit_t.transform(bound, AdapterContext("b")).format == XHTML_PACKAGE_FORMAT
    assert default_t.output_format == mod.XHTML_PACKAGE_FORMAT

    fractional = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="100.5" height="50" viewBox="0 0 100.5 50">'
        b'<rect width="20" height="20" fill="#ff0000"/></svg>'
    )
    from pyxsd_catalog.svg.publication import drawing_viewport

    assert drawing_viewport(fractional) == (100.5, 50.0)
    frac_pkg = mod.SvgPackageTransform().transform(
        _input_for(bare_schema, fractional), AdapterContext("fractional")
    )
    assert "100.5px 50px" in frac_pkg.resources.get("print.css").read_bytes().decode("utf-8")

    negative = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="-20" height="80">'
        b'<rect width="10" height="10"/></svg>'
    )
    with pytest.raises(AdapterExecutionError) as err:
        mod.SvgPackageTransform().transform(
            _input_for(bare_schema, negative), AdapterContext("negative")
        )
    assert err.value.reason == "shape" and isinstance(err.value.__cause__, ValueError)
    with pytest.raises(AdapterExecutionError):
        mod.SvgPackageTransform().transform(
            TransformInput(bound.document, {}, {}), AdapterContext("missing")
        )

    def fail_compose(*args, **kwargs):
        raise XhtmlPackageError("synthetic member failure")

    with monkeypatch.context() as patcher:
        patcher.setattr(mod, "compose_xhtml", fail_compose)
        with pytest.raises(AdapterExecutionError, match="synthetic member failure") as wrapped:
            transform.transform(bound, AdapterContext("compose-svg"))
        assert wrapped.value.reason == "shape" and isinstance(
            wrapped.value.__cause__, XhtmlPackageError
        )


# ---------------------------------------------------------------------------
# Resvg adapter unit boundaries, budgets, process and PNG validation coverage
# ---------------------------------------------------------------------------


def _script(directory: Path, name: str, body: str) -> str:
    script = directory / name
    script.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    script.chmod(0o755)
    return str(script)


def _emit_script(
    directory: Path, name: str, stdout: bytes, *, stderr: bytes = b"", exit_code: int = 0
) -> str:
    parts: list[str] = []
    if stderr:
        err_file = directory / f"{name}.stderr"
        err_file.write_bytes(stderr)
        parts.append(f"/bin/cat {shlex.quote(str(err_file))} >&2")
    if stdout:
        out_file = directory / f"{name}.stdout"
        out_file.write_bytes(stdout)
        parts.append(f"/bin/cat {shlex.quote(str(out_file))}")
    parts.append(f"exit {exit_code}")
    return _script(directory, name, "\n".join(parts))


def _png_chunk(ctype: bytes, body: bytes, *, crc_xor: int = 0) -> bytes:
    crc = (zlib.crc32(ctype + body) & 0xFFFFFFFF) ^ crc_xor
    return struct.pack(">I", len(body)) + ctype + body + struct.pack(">I", crc)


def encode_test_png(
    width: int,
    height: int,
    pixel: tuple[int, ...] = (200, 10, 30, 255),
    *,
    color_type: int = 6,
    bit_depth: int = 8,
    interlace: int = 0,
    compression: int = 0,
    filter_method: int = 0,
    filter_kind: int | None = 0,
    crc_xor: int = 0,
) -> bytes:
    channels = 4 if color_type == 6 else 3
    row = bytes(pixel[:channels]) * width
    raw = b"".join(b"\x00" + row for _ in range(height))
    ihdr = struct.pack(
        ">IIBBBBB", width, height, bit_depth, color_type, compression, filter_method, interlace
    )
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr, crc_xor=crc_xor)
        + _png_chunk(b"IDAT", zlib.compress(raw))
        + _png_chunk(b"IEND", b"")
    )


def _ihdr_chunk(
    w: int,
    h: int,
    depth: int = 8,
    color: int = 6,
    comp: int = 0,
    filt: int = 0,
    inter: int = 0,
) -> bytes:
    return _png_chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, depth, color, comp, filt, inter))


def _minimal_png(w: int = 120, h: int = 80) -> bytes:
    return (
        b"\x89PNG\r\n\x1a\n"
        + _ihdr_chunk(w, h)
        + _png_chunk(b"IDAT", b"compressed-pixels")
        + _png_chunk(b"IEND", b"")
    )


def _resvg_module():
    import pyxsd_catalog.svg.adapters.resvg as mod

    return mod


def _resvg_record(settings=None):
    from dataclasses import replace

    record = Catalog.discover().get(SVG_PNG_TRANSFORM_ID)
    return replace(record, settings=settings or {})


def _provider_ctx(paths=None, environment=None, timeout=5.0):
    return ProviderContext(
        CatalogId.parse(RESVG_PROVIDER_ID),
        paths=paths or {},
        search_paths=(),
        environment=environment or {},
        probe_timeout=timeout,
        token="resvg-test-token",
    )


def _exec_ctx(
    transport="cli", paths=None, environment=None, budgets=None, output_format=PNG_FORMAT
):
    return ProviderExecutionContext(
        budgets=budgets or {},
        paths=paths or {},
        environment=environment or {},
        output_format=output_format,
        transport=transport,
    )


def test_resvg_limits_validate_all_fields_and_timeout():
    mod = _resvg_module()
    for field_name in (
        "max_input_bytes",
        "max_output_bytes",
        "max_stdout_bytes",
        "max_stderr_bytes",
        "max_pixels",
        "max_dimension",
        "max_aspect_ratio",
    ):
        with pytest.raises(TypeError):
            mod.ResvgLimits(**{field_name: True})
        with pytest.raises(TypeError):
            mod.ResvgLimits(**{field_name: "12"})
        with pytest.raises(ValueError):
            mod.ResvgLimits(**{field_name: 0})
        with pytest.raises(ValueError):
            mod.ResvgLimits(**{field_name: -5})
        assert getattr(mod.ResvgLimits(**{field_name: 10}), field_name) == 10
    for bad in (True, "soon", 0, -1.5, float("inf"), float("nan"), 10**400):
        with pytest.raises((TypeError, ValueError)):
            mod.ResvgLimits(timeout_seconds=bad)
    assert mod.ResvgLimits(timeout_seconds=5).timeout_seconds == 5.0
    assert mod.ResvgLimits(timeout_seconds=0.25).timeout_seconds == 0.25
    # All public helpers carry reST parameter documentation.
    for name in mod.__all__:
        obj = getattr(mod, name)
        if callable(obj) and not isinstance(obj, type):
            assert obj.__doc__ and ":param " in obj.__doc__, name


def test_resvg_viewport_budget_and_settings_validation(tmp_path, monkeypatch):
    mod = _resvg_module()
    limits = mod.ResvgLimits()
    for w, h in ((10**80, 10**80), (10**80, 1), (1, 10**80), (0, 10), (-3, 5), (5, 0)):
        with pytest.raises(AdapterExecutionError) as caught:
            mod._check_viewport(w, h, limits)
        assert caught.value.reason == "shape"
    with pytest.raises(AdapterExecutionError):
        mod._check_viewport(120, 80, mod.ResvgLimits(max_dimension=100))
    with pytest.raises(AdapterExecutionError):
        mod._check_viewport(120, 80, mod.ResvgLimits(max_pixels=1000))
    with pytest.raises(AdapterExecutionError):
        mod._check_viewport(120, 80, mod.ResvgLimits(max_aspect_ratio=1))
    with pytest.raises(AdapterExecutionError):
        mod._check_viewport(80, 120, mod.ResvgLimits(max_aspect_ratio=1))

    provider = mod.provider() if isinstance(mod.provider, type) else mod.provider
    for transport in (None, "in-process", "runner"):
        with pytest.raises(CapabilityUnavailable) as caught:
            provider.transform(
                _resvg_record(), resources={}, context=_exec_ctx(transport=transport)
            )
        assert caught.value.remediation is not None
    for fmt in (
        FormatRef("application/pdf", representation="binary"),
        FormatRef("image/png", representation="xdm-document"),
    ):
        with pytest.raises(AdapterExecutionError) as bad_fmt:
            provider.transform(_resvg_record(), resources={}, context=_exec_ctx(output_format=fmt))
        assert bad_fmt.value.reason == "shape"
    for bad_settings in (
        {"extra_args": ["--query-all"]},
        {"executable": "/tmp/evil"},
        {"limits": "not-a-table"},
        {"limits": {"unknown_limit": 5}},
        {"limits": {"timeout_seconds": "soon"}},
        {"limits": {"max_pixels": -3}},
        {"limits": {"max_output_bytes": 1.5}},
    ):
        with pytest.raises(AdapterExecutionError) as bad_s:
            provider.transform(_resvg_record(bad_settings), resources={}, context=_exec_ctx())
        assert bad_s.value.reason == "shape"
    for bad_budgets in ({"max_output_bytes": "bad"}, {"max_output_bytes": 0}, {"max_pixels": -2}):
        with pytest.raises(AdapterExecutionError):
            provider.transform(
                _resvg_record(), resources={}, context=_exec_ctx(budgets=bad_budgets)
            )


def test_resvg_cli_resolution_precedence_and_host_only_selection(tmp_path, monkeypatch):
    mod = _resvg_module()
    monkeypatch.delenv("PYXSD_RESVG_CLI", raising=False)
    bin_a = tmp_path / "bin-a"
    bin_b = tmp_path / "bin-b"
    bin_a.mkdir()
    bin_b.mkdir()
    exe_a = _script(bin_a, "resvg", "exit 0")
    exe_b = _script(bin_b, "resvg", "exit 0")
    plain = tmp_path / "plain"
    plain.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    plain.chmod(0o644)
    path_env = {"PATH": str(bin_b)}

    assert (
        mod.resolve_cli(
            {"resvg-cli": exe_a, "resvg": exe_b}, {**path_env, "PYXSD_RESVG_CLI": exe_b}
        )
        == exe_a
    )
    assert mod.resolve_cli({"resvg": exe_a}, path_env) == exe_a
    monkeypatch.setenv("PYXSD_RESVG_CLI", exe_b)
    assert mod.resolve_cli({}, {"PYXSD_RESVG_CLI": exe_a, **path_env}) == exe_a
    assert mod.resolve_cli({}, path_env) == exe_b
    monkeypatch.setenv("PYXSD_RESVG_CLI", exe_a)
    assert mod.resolve_cli({}, path_env) == exe_a
    for bad in ("relative/resvg", str(tmp_path), str(tmp_path / "missing"), "", 123):
        assert mod.resolve_cli({"resvg-cli": bad}, path_env) is None
        assert mod.resolve_cli({"resvg": bad}, path_env) is None
        assert mod.resolve_cli({}, {"PYXSD_RESVG_CLI": bad, **path_env}) is None
    assert mod.resolve_cli({"resvg-cli": str(plain)}, path_env) is None
    monkeypatch.setenv("PYXSD_RESVG_CLI", "relative/bad")
    assert mod.resolve_cli({}, path_env) is None
    monkeypatch.delenv("PYXSD_RESVG_CLI")

    assert mod.resolve_cli({}, {"PATH": str(tmp_path / "empty")}) is None
    assert mod.resolve_cli({}, {"PATH": ""}) is None
    assert mod.resolve_cli({}, {"PATH": 123}) is None
    monkeypatch.setattr(mod.shutil, "which", lambda name, path=None: "relative/resvg")
    assert mod.resolve_cli({}, {"PATH": str(bin_b)}) is None
    monkeypatch.setattr(mod.shutil, "which", lambda name, path=None: None)
    assert mod.resolve_cli({}, {"PATH": str(bin_b)}) is None
    monkeypatch.undo()
    # The ambient process may export PYXSD_RESVG_CLI (the suite harness does);
    # undo restores it, so remove it again for pure PATH precedence.
    monkeypatch.delenv("PYXSD_RESVG_CLI", raising=False)

    monkeypatch.setenv("PATH", "/ambient/path")
    assert mod._path_env({"PATH": "/given"}) == "/given"
    assert mod._path_env({"PATH": None}) is None
    assert mod._path_env({}) == "/ambient/path"
    monkeypatch.delenv("PATH", raising=False)
    assert mod._path_env({}) is None
    monkeypatch.setenv("PATH", os.environ.get("PATH", "/usr/bin:/bin"))
    work_cwd = tmp_path / "cwd"
    work_cwd.mkdir()
    _script(work_cwd, "resvg", "exit 99")
    monkeypatch.chdir(work_cwd)
    monkeypatch.setattr(mod.shutil, "which", shutil.which)
    assert mod.resolve_cli({}, {"PATH": str(bin_b)}) == os.path.abspath(str(bin_b / "resvg"))


def test_resvg_confinement_profiles_supports_and_probe(tmp_path, monkeypatch):
    mod = _resvg_module()
    provider = mod.ResvgProvider()
    exe = _script(tmp_path, "resvg", "exit 0")
    real_path = os.environ.get("PATH", "")

    assert provider.supports_transport("in-process", None) is False
    assert provider.supports_transport("runner", None, _provider_ctx()) is False
    monkeypatch.delenv("PYXSD_RESVG_CLI", raising=False)
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    monkeypatch.setenv("PATH", str(empty_bin))
    assert provider.supports_transport("cli", None) is False
    assert provider.supports_transport("cli", None, None) is False
    assert (
        provider.supports_transport(
            "cli", None, _provider_ctx(environment={"PATH": str(empty_bin)})
        )
        is False
    )
    monkeypatch.setattr(
        mod, "run_local", lambda *a, **k: pytest.fail("supports_transport must not spawn")
    )
    assert (
        provider.supports_transport(
            "cli", None, _provider_ctx(paths={"resvg-cli": exe}, environment={"PATH": real_path})
        )
        is True
    )
    assert mod._check_confinement(real_path)[0] in ("sandbox-exec", "bwrap")
    monkeypatch.setattr(mod, "_platform_name", lambda: "darwin")
    monkeypatch.setattr(mod, "_SANDBOX_EXEC", str(tmp_path / "absent-sandbox-exec"))
    with pytest.raises(CapabilityUnavailable) as d_conf:
        mod._check_confinement(real_path)
    assert d_conf.value.remediation is not None
    monkeypatch.setattr(mod, "_platform_name", lambda: "linux")
    fake_bwrap = _script(tmp_path, "bwrap", "exit 0")
    monkeypatch.setattr(
        mod.shutil, "which", lambda name, path=None: fake_bwrap if name == "bwrap" else None
    )
    kind, bpath = mod._check_confinement(real_path)
    assert kind == "bwrap" and bpath == os.path.abspath(fake_bwrap)
    assert mod._lookup_path(None) == os.environ.get("PATH")
    assert mod._lookup_path("/explicit") == "/explicit"
    mod._check_confinement(None)
    monkeypatch.setattr(mod.shutil, "which", lambda name, path=None: None)
    with pytest.raises(CapabilityUnavailable):
        mod._check_confinement(real_path)
    assert (
        provider.supports_transport("cli", None, _provider_ctx(paths={"resvg-cli": exe})) is False
    )
    monkeypatch.setattr(mod, "_lookup_path", lambda value: "")
    with pytest.raises(CapabilityUnavailable):
        mod._check_confinement(None)
    monkeypatch.setattr(mod, "_platform_name", lambda: "freebsd13")
    monkeypatch.setattr(mod, "_lookup_path", lambda value: value or "")
    with pytest.raises(CapabilityUnavailable):
        mod._check_confinement(real_path)

    # Probe paths: missing executable, absent confinement, wrong/absent version, success.
    monkeypatch.setattr(mod, "_platform_name", lambda: "darwin")
    monkeypatch.setattr(mod, "_SANDBOX_EXEC", str(_script(tmp_path, "sandbox-exec", "exit 0")))
    missing = str(tmp_path / "missing-resvg")
    p_missing = provider.probe(
        _provider_ctx(paths={"resvg-cli": missing}, environment={"PATH": ""})
    )
    assert not p_missing.available and p_missing.remediation is not None
    monkeypatch.setattr(mod, "_platform_name", lambda: "win32")
    p_conf = provider.probe(_provider_ctx(paths={"resvg-cli": exe}))
    assert not p_conf.available and p_conf.remediation is not None
    monkeypatch.setattr(mod, "_platform_name", lambda: "darwin")
    for observed, expected_available in (
        ("0.50.0", False),
        ("0.51.0", True),
        ("0.51.1", True),
        ("0.52.0", False),
    ):
        monkeypatch.setattr(mod, "observe_version", lambda _o=observed, **kwargs: _o)
        probe = provider.probe(
            _provider_ctx(paths={"resvg-cli": exe}, environment={"PATH": real_path})
        )
        assert probe.available is expected_available
        assert probe.observed_version == observed
        if not expected_available:
            assert probe.remediation is not None
            assert f"requires >=0.51.0,<0.52 (observed {observed})" in probe.remediation.summary
    monkeypatch.setattr(mod, "observe_version", lambda **kwargs: None)
    p_none = provider.probe(
        _provider_ctx(paths={"resvg-cli": exe}, environment={"PATH": real_path})
    )
    assert not p_none.available and "no usable version" in p_none.remediation.summary

    # Confinement profile builders and escape helper.
    workspace = tmp_path / "ws with space"
    workspace.mkdir()
    denied = (str(tmp_path / "secret-a"), str(tmp_path / "secret-b"))
    sb = mod.build_profile(
        workspace=workspace,
        kind="sandbox-exec",
        executable="/usr/bin/sandbox-exec",
        denied_roots=denied,
    )
    assert sb.kind == "sandbox-exec" and sb.network is False and sb.environment == {}
    assert sb.argv_prefix[0] == "/usr/bin/sandbox-exec" and sb.argv_prefix[1] == "-p"
    assert sb.argv_prefix[-1] == "--"
    text = sb.argv_prefix[2]
    assert "(deny network*)" in text and "(allow file-read*)" in text
    assert str(workspace.resolve()) in text and all(root in text for root in denied)
    assert sb.write_roots == (str(workspace.resolve()),)
    assert sb.denied_roots == tuple(str(Path(r).resolve()) for r in denied)
    sb_none = mod.build_profile(
        workspace=workspace, kind="sandbox-exec", executable="/usr/bin/sandbox-exec"
    )
    assert "(deny network*)" in sb_none.argv_prefix[2]
    bw = mod.build_profile(
        workspace=workspace, kind="bwrap", executable="/usr/bin/bwrap", denied_roots=denied
    )
    assert bw.kind == "bwrap" and bw.network is False
    argv = bw.argv_prefix
    assert argv[0] == "/usr/bin/bwrap" and argv[-1] == "--" and "--unshare-net" in argv
    assert argv.count("--tmpfs") == 2 and "--ro-bind" in argv and str(workspace.resolve()) in argv
    bw_none = mod.build_profile(
        workspace=workspace, kind="bwrap", executable="/usr/bin/bwrap", denied_roots=()
    )
    assert "--tmpfs" not in bw_none.argv_prefix
    with pytest.raises(ValueError):
        mod.build_profile(workspace=workspace, kind="chroot", executable="/usr/sbin/chroot")
    with pytest.raises(ValueError):
        mod.build_profile(
            workspace=workspace,
            kind="sandbox-exec",
            executable="/usr/bin/sandbox-exec",
            denied_roots=("relative/root",),
        )
    assert mod._sbpl_escape('a"b\\c\n\r\td') == 'a\\"b\\\\c\\n\\r\\td'


def test_resvg_provider_transform_versions_and_limits(tmp_path, monkeypatch):
    mod = _resvg_module()
    provider = mod.ResvgProvider()
    exe = _script(tmp_path, "resvg", "exit 0")
    path_env = {"PATH": os.environ.get("PATH", "")}
    monkeypatch.setattr(mod, "observe_version", lambda **kwargs: "0.51.1")
    tighter = provider.transform(
        _resvg_record({"limits": {"max_output_bytes": 5_000_000, "timeout_seconds": 12}}),
        resources={},
        context=_exec_ctx(
            paths={"resvg-cli": exe},
            environment=path_env,
            budgets={"max_output_bytes": 2_000_000, "timeout_seconds": 30, "unrelated": 0},
            output_format=None,
        ),
    )
    assert isinstance(tighter, mod.ResvgTransform)
    assert tighter.version == "0.51.1"
    assert tighter.limits.max_output_bytes == 2_000_000
    assert tighter.limits.timeout_seconds == 12.0
    assert tighter.output_format == PNG_FORMAT
    custom_png = FormatRef("image/png", catalog_id=PNG_FORMAT_ID, representation="binary")
    custom = provider.transform(
        _resvg_record(),
        resources={},
        context=_exec_ctx(paths={"resvg-cli": exe}, environment=path_env, output_format=custom_png),
    )
    assert custom.output_format is custom_png
    for observed, needle in (("0.50.0", "0.50.0"), ("0.52.0", "0.52.0"), (None, "unobserved")):
        monkeypatch.setattr(mod, "observe_version", lambda _o=observed, **kwargs: _o)
        with pytest.raises(CapabilityUnavailable) as caught:
            provider.transform(
                _resvg_record(),
                resources={},
                context=_exec_ctx(paths={"resvg-cli": exe}, environment=path_env),
            )
        assert needle in str(caught.value) and caught.value.remediation is not None
    with pytest.raises(CapabilityUnavailable):
        provider.transform(
            _resvg_record(),
            resources={},
            context=_exec_ctx(paths={"resvg-cli": str(tmp_path / "missing")}, environment=path_env),
        )


def test_resvg_execute_observe_render_process_paths(tmp_path, monkeypatch):
    mod = _resvg_module()
    from pyxsd.providers.local import ProcessResult

    calls = []

    def fake_run_local(spec, *, input, limits, cancel=None):
        entries = sorted(p.name for p in spec.workspace.iterdir())
        calls.append((spec, input, limits, cancel, entries))
        return ProcessResult(0, b"0.51.0\n", b"")

    monkeypatch.setattr(mod, "run_local", fake_run_local)
    path_env = os.environ.get("PATH", "")
    assert mod.observe_version(cli="/bin/echo", path_env=path_env, timeout=5.0) == "0.51.0"
    spec, fed, _limits, _cancel, entries = calls[-1]
    assert spec.enforcement in {"sandbox-exec", "bwrap"}
    assert entries == ["cache", "home", "tmp"]
    assert fed == b"" and isinstance(spec.executable, str)
    assert set(spec.environment) == {"TMPDIR", "HOME", "XDG_CACHE_HOME", "LANG", "LC_ALL"}
    sep = spec.argv.index("--")
    assert spec.argv[sep + 1 :] == ("/bin/echo", "--version")
    assert not spec.workspace.exists()

    outputs = [
        (b"0.51.0", 0, "0.51.0"),
        (b"0.51.0\n", 3, None),
        (b"\xff\xfe\n", 0, None),
        (b"resvg 0.51.0\n", 0, None),
        (b"0.51\n", 0, None),
        (b"0.51.0\nextra\n", 0, None),
        (b"\n", 0, None),
    ]
    for stdout, code, expected in outputs:
        monkeypatch.setattr(
            mod, "run_local", lambda *a, _s=stdout, _c=code, **k: ProcessResult(_c, _s, b"")
        )
        assert mod.observe_version(cli="/bin/echo", path_env=path_env, timeout=5.0) == expected

    def raise_spawn(spec, *, input, limits, cancel=None):
        raise ProcessSpawnError("simulated spawn denial")

    monkeypatch.setattr(mod, "run_local", raise_spawn)
    assert mod.observe_version(cli="/bin/echo", path_env=path_env, timeout=5.0) is None
    with pytest.raises(AdapterExecutionError) as render_spawn:
        mod.render_png(
            cli="/bin/echo",
            svg=b"<svg/>",
            width=120,
            height=80,
            path_env=path_env,
            limits=mod.ProcessLimits(timeout_seconds=5.0),
        )
    assert render_spawn.value.reason == "conversion"
    assert isinstance(render_spawn.value.__cause__, ProcessSpawnError)

    png = _minimal_png()
    monkeypatch.setattr(mod, "run_local", fake_run_local)
    monkeypatch.setattr(mod, "run_local", lambda *a, **k: ProcessResult(0, png, b""))
    assert (
        mod.render_png(
            cli="/bin/echo",
            svg=b"<svg/>",
            width=120,
            height=80,
            path_env=path_env,
            limits=mod.ProcessLimits(timeout_seconds=5.0),
        )
        == png
    )
    monkeypatch.setattr(
        mod, "run_local", lambda *a, **k: ProcessResult(4, b"partial", b"fatal render error\n")
    )
    with pytest.raises(AdapterExecutionError) as failed:
        mod.render_png(
            cli="/bin/echo",
            svg=b"<svg/>",
            width=120,
            height=80,
            path_env=path_env,
            limits=mod.ProcessLimits(timeout_seconds=5.0),
        )
    assert failed.value.reason == "conversion" and "fatal render error" in str(failed.value)


def test_resvg_transform_execution_and_failures(bare_schema, tmp_path, monkeypatch):
    mod = _resvg_module()
    shapes = (FIXTURES / "shapes.svg").read_bytes()
    bound = _input_for(bare_schema, shapes)
    png = _minimal_png()
    captured = []

    real_render = mod.render_png

    def fake_render_png(**kwargs):
        captured.append(kwargs)
        return png

    monkeypatch.setattr(mod, "render_png", fake_render_png)
    transform = mod.ResvgTransform(
        cli="/bin/resvg",
        version=TESTED_RESVG_RELEASE,
        limits=mod.ResvgLimits(max_stderr_bytes=50_000),
    )
    out = transform.transform(
        bound,
        AdapterContext(
            "png-step",
            budgets={
                "timeout_seconds": 3,
                "max_output_bytes": 50_000,
                "max_stderr_bytes": 100_000,
                "unrelated_budget": 7,
            },
        ),
    )
    assert out.format == PNG_FORMAT
    assert out.xdm[0].type_name == BASE64_TYPE and isinstance(out.xdm[0].value, Base64Binary)
    assert base64.b64decode(out.xdm[0].lexical, validate=True) == png
    assert out.provenance.parents == (bound.document.provenance,)
    assert out.provenance.action_id == "png-step"
    assert out.provenance.details == {
        "resvg-version": TESTED_RESVG_RELEASE,
        "width": "120",
        "height": "80",
    }
    seen = captured[-1]
    assert seen["width"] == 120 and seen["height"] == 80
    assert seen["limits"].timeout_seconds == 3.0
    assert seen["limits"].max_stdout_bytes == 50_000
    assert seen["limits"].max_stderr_bytes == 50_000

    with pytest.raises(AdapterExecutionError) as too_in:
        mod.ResvgTransform(cli="/bin/resvg", limits=mod.ResvgLimits(max_input_bytes=10)).transform(
            bound, AdapterContext("tiny")
        )
    assert too_in.value.reason == "shape"
    with pytest.raises(AdapterExecutionError):
        mod.ResvgTransform(cli="/bin/resvg").transform(
            bound, AdapterContext("zero", budgets={"max_output_bytes": 0})
        )
    small_svg = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="0.1" height="80">'
        b'<rect width="1" height="1"/></svg>'
    )
    with pytest.raises(AdapterExecutionError):
        mod.ResvgTransform(cli="/bin/resvg").transform(
            _input_for(bare_schema, small_svg), AdapterContext("tiny-view")
        )
    with pytest.raises(AdapterExecutionError):
        mod.ResvgTransform(cli="/bin/resvg", limits=mod.ResvgLimits(max_dimension=100)).transform(
            _input_for(
                bare_schema,
                b'<svg xmlns="http://www.w3.org/2000/svg" width="80" height="120">'
                b'<rect width="1" height="1"/></svg>',
            ),
            AdapterContext("tall"),
        )
    unsupported = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="120" height="80" xml:lang="en">'
        b'<rect width="10" height="10"/></svg>'
    )
    with pytest.raises(AdapterExecutionError) as static_fail:
        mod.ResvgTransform(cli="/bin/resvg").transform(
            _input_for(bare_schema, unsupported), AdapterContext("static")
        )
    assert static_fail.value.reason == "shape"
    with pytest.raises(TypeError):
        mod.ResvgTransform(cli="/bin/resvg").transform(object(), AdapterContext("bad"))
    with pytest.raises(AdapterExecutionError):
        mod.ResvgTransform(cli="/bin/resvg").transform(
            TransformInput(bound.document, {}, {}), AdapterContext("unbound")
        )
    monkeypatch.setattr(mod, "render_png", lambda **kwargs: b"not a png")
    with pytest.raises(AdapterExecutionError) as bad_png:
        mod.ResvgTransform(cli="/bin/resvg").transform(bound, AdapterContext("bad-png"))
    assert bad_png.value.reason == "conversion"
    monkeypatch.setattr(mod, "render_png", real_render)

    # Real confined subprocess failures through render_png.
    real_run = mod.run_local
    monkeypatch.setattr(mod, "run_local", real_run)
    sleeper = _script(tmp_path, "sleeper", "/bin/sleep 5")
    with pytest.raises(AdapterExecutionError) as timeout:
        mod.ResvgTransform(cli=sleeper, limits=mod.ResvgLimits(timeout_seconds=0.2)).transform(
            bound, AdapterContext("timeout")
        )
    assert isinstance(timeout.value.__cause__, ProcessTimeoutError)

    calls = []

    def spy_run(spec, *, input, limits, cancel=None):
        calls.append([str(a) for a in spec.argv])
        return ProcessResult(0, encode_test_png(120, 80), b"")

    monkeypatch.setattr(mod, "run_local", spy_run)
    ok = mod.ResvgTransform(cli="/bin/echo").transform(bound, AdapterContext("fixed"))
    assert ok.format == PNG_FORMAT
    inner = calls[-1]
    sep = inner.index("--")
    assert inner[sep + 1 : sep + 3] == ["/bin/echo", "--skip-system-fonts"]
    assert inner[-6:] == ["-w", "120", "-h", "80", "-", "-c"]

    # Cancellation, stream limits, and spawn failures map to conversion errors.
    sleeper2 = _script(tmp_path, "sleeper2", "/bin/sleep 5")
    monkeypatch.setattr(mod, "run_local", real_run)
    with pytest.raises(AdapterExecutionError) as cancelled:
        mod.ResvgTransform(
            cli=sleeper2, limits=mod.ResvgLimits(timeout_seconds=5.0), cancel=lambda: True
        ).transform(bound, AdapterContext("cancel"))
    assert isinstance(cancelled.value.__cause__, ProcessCancelledError)
    big = b"x" * 200_000
    big_err = _emit_script(tmp_path, "big-err", b"", stderr=big, exit_code=0)
    with pytest.raises(AdapterExecutionError) as limit_err:
        mod.ResvgTransform(cli=big_err, limits=mod.ResvgLimits(max_stderr_bytes=1024)).transform(
            bound, AdapterContext("limit")
        )
    assert isinstance(limit_err.value.__cause__, ProcessLimitError)


def test_validate_png_rejects_every_structural_violation_and_accepts_variants():
    mod = _resvg_module()
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = _ihdr_chunk(120, 80)
    idat = _png_chunk(b"IDAT", b"data")
    iend = _png_chunk(b"IEND", b"")
    valid = _minimal_png()
    cases = [
        b"",
        b"\x89PNG",
        b"\x89PNH\r\n\x1a\n" + valid[8:],
        sig,
        sig + b"\x00\x00\x00\x0d",
        sig + struct.pack(">I", 13) + b"IHDR" + b"abcd",
        sig + struct.pack(">I", 0) + b"IEND" + b"\x00",
        encode_test_png(120, 80, crc_xor=1),
        sig + idat + iend,
        sig + _png_chunk(b"IH1R", b"1234") + idat + iend,
        sig + _png_chunk(b"IHDR", b"123456789012") + idat + iend,
        sig + ihdr + ihdr + idat + iend,
        sig + _ihdr_chunk(0, 80) + idat + iend,
        sig + _ihdr_chunk(120, 0) + idat + iend,
        sig + _ihdr_chunk(2**31, 80) + idat + iend,
        sig + _ihdr_chunk(120, 2**31) + idat + iend,
        sig + _ihdr_chunk(119, 80) + idat + iend,
        sig + _ihdr_chunk(120, 81) + idat + iend,
        sig + _ihdr_chunk(120, 80, 8, 9) + idat + iend,
        sig + _ihdr_chunk(120, 80, 4, 6) + idat + iend,
        sig + _ihdr_chunk(120, 80, 8, 6, 1, 0, 0) + idat + iend,
        sig + _ihdr_chunk(120, 80, 8, 6, 0, 1, 0) + idat + iend,
        sig + _ihdr_chunk(120, 80, 8, 6, 0, 0, 2) + idat + iend,
        sig + ihdr + iend,
        sig + ihdr + idat + _png_chunk(b"IEND", b"x"),
        valid + b"\x00",
        sig + ihdr + idat,
        valid[:-18],
        sig + ihdr + idat + _png_chunk(b"tEXt", b"k\x00v") + idat + iend,
        sig + ihdr + idat + _png_chunk(b"pHYs", b"\x00" * 9) + idat + iend,
        sig + ihdr + idat + _png_chunk(b"PLTE", b"\x00" * 6) + idat + iend,
        sig + ihdr + _png_chunk(b"ZXYL", b"abcd") + idat + iend,
        sig + ihdr + _png_chunk(b"IDaT", b"abcd") + idat + iend,
        sig + ihdr + idat + _png_chunk(b"texT", b"k\x00v") + iend,
    ]
    for data in cases:
        with pytest.raises(ValueError):
            mod.validate_png(data, width=120, height=80)
    for depth, color, interlace in (
        (1, 0, 0),
        (8, 2, 1),
        (8, 3, 0),
        (8, 4, 1),
        (8, 6, 0),
        (16, 6, 1),
    ):
        data = (
            sig
            + _ihdr_chunk(120, 80, depth, color, 0, 0, interlace)
            + _png_chunk(b"IDAT", b"x")
            + _png_chunk(b"IEND", b"")
        )
        assert mod.validate_png(data, width=120, height=80) is None
    ancillary = (
        sig
        + _ihdr_chunk(120, 80)
        + _png_chunk(b"pHYs", b"\x00" * 9)
        + _png_chunk(b"PLTE", b"\x00" * 6)
        + _png_chunk(b"IDAT", b"first-part")
        + _png_chunk(b"IDAT", b"second-part")
        + _png_chunk(b"tEXt", b"key\x00value")
        + _png_chunk(b"sRGB", b"\x00")
        + _png_chunk(b"IEND", b"")
    )
    assert mod.validate_png(ancillary, width=120, height=80) is None
    for kind in ("empty_stdout", "bad_crc", "wrong_viewport", "not_png"):
        payload = {
            "empty_stdout": b"",
            "bad_crc": encode_test_png(120, 80, crc_xor=7),
            "wrong_viewport": encode_test_png(99, 80),
            "not_png": b"this is not a png at all",
        }[kind]
        with pytest.raises(ValueError):
            mod.validate_png(payload, width=120, height=80)
