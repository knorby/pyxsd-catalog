"""Installed shared XHTML records, their ports, providers, and the clean break.

Runs against the installed ``pyxsd-catalog`` wheel through public catalog
interfaces only. Inspection performs no I/O beyond manifest reads: it fetches
no resource, imports no renderer, and starts no transport.
"""

from __future__ import annotations

import ast
import importlib.metadata as metadata
import importlib.util
import json
import subprocess
import sys
import textwrap
import tomllib
from hashlib import sha256
from pathlib import Path

import pytest

import pyxsd_catalog
from pyxsd.catalog import (
    Catalog,
    CatalogIdentityError,
    CatalogKind,
    FormatRecord,
    ManifestReader,
    PackageLocator,
    ProviderRecord,
    RequirementRecord,
    ResourceRecord,
    TransformMode,
    TransformRecord,
)
from pyxsd.providers import ProviderRegistry
from xhtml.conftest import NS, PUBLICATION_SOURCE
from xhtml.fakes import (
    PACKAGE_FORMAT,
    PDF_FORMAT,
    PDF_FORMAT_ID,
    XHTML_FORMAT,
    XHTML_FORMAT_ID,
    XHTML_PACKAGE_FORMAT_ID,
    XHTML_PDF_TRANSFORM_ID,
    XHTML_RESOURCES_PROVIDER_ID,
    XHTML_RESOURCES_TRANSFORM_ID,
    xhtml_source,
)

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = Path(pyxsd_catalog.__file__).resolve().parent
PUBLICATION = PACKAGE / "xhtml" / "manifests" / "transforms" / "xhtml-resources.toml"
XHTML_PACKAGE_CSS = f"{NS}/resource/xhtml-package-css@1"
WEASY_PROVIDER_ID = f"{NS}/provider/weasyprint@1"
XHTML_MODULES = (
    "adapters/__init__.py",
    "adapters/composition.py",
    "adapters/resources.py",
    "adapters/weasyprint.py",
    "adapters/fetch.py",
    "adapters/runner.py",
    "adapters/_cli.py",
    "adapters/_cli_hook.py",
    "adapters/_pdf.py",
    "runners/__init__.py",
    "runners/weasyprint.py",
)
# Pin the public core imports used by the shared XHTML package, including the
# imported names: every ``pyxsd`` import must come from a supported public
# module surface.
PUBLIC_CORE_IMPORTS = {
    "pyxsd.catalog": {
        "CatalogRecord",
        "CatalogResourcePolicy",
        "ResolvedResource",
        "ResourceRecord",
        "TransformRecord",
    },
    "pyxsd.formats.xhtml": {
        "XhtmlPackageError",
        "XhtmlPackageInspection",
        "compose_xhtml",
        "inspect_xhtml_package",
    },
    "pyxsd.pipeline.adapters": {"AdapterContext", "TransformAdapter", "TransformInput"},
    "pyxsd.pipeline.documents": {"PipelineDocument"},
    "pyxsd.pipeline.errors": {
        "AdapterExecutionError",
        "CapabilityUnavailable",
        "Remediation",
        "ResourceLimitError",
        "ResourceUriError",
    },
    "pyxsd.pipeline.providers": {"ProviderExecutionContext"},
    "pyxsd.pipeline.resources": {"PipelineResource", "ResourceBag"},
    "pyxsd.pipeline.values": {"FormatRef", "SourceRef"},
    "pyxsd.providers": {"ProviderContext", "ProviderProbe"},
    "pyxsd.providers.local": {
        "ConfinementProfile",
        "LocalInvocation",
        "LocalProcessError",
        "ProcessLimits",
        "ProcessSpawnError",
        "confine_local",
        "run_local",
    },
    "pyxsd.resource_policy": {"ResourcePolicy", "ResourcePolicyError", "policy_compilation"},
    "pyxsd.xdm": {"as_xdm"},
    "pyxsd.xslt": {"XsltSerializationError"},
}


def canonical(ref) -> str:
    return str(ref.to_id())


def test_tests_run_against_the_installed_catalog_distribution():
    assert PACKAGE.is_relative_to(Path(sys.prefix).resolve())


def test_xhtml_package_and_renderer_have_independent_owners(catalog: Catalog):
    assert catalog.get(XHTML_PACKAGE_FORMAT_ID).provenance.manifest_id == "xhtml/format"
    assert catalog.get(XHTML_PACKAGE_CSS).provenance.manifest_id == (
        "xhtml/transforms/xhtml-resources"
    )
    assert catalog.get(XHTML_RESOURCES_TRANSFORM_ID).provenance.manifest_id == (
        "xhtml/transforms/xhtml-resources"
    )
    renderer = catalog.get(XHTML_PDF_TRANSFORM_ID)
    assert renderer.provenance.manifest_id == "xhtml/transforms/xhtml-pdf"
    assert not renderer.resources


def test_installed_catalog_discovers_the_shared_publication_records(catalog: Catalog):
    assert PUBLICATION_SOURCE in catalog.sources
    owners = {
        XHTML_PACKAGE_FORMAT_ID: "format",
        XHTML_PACKAGE_CSS: "transforms/xhtml-resources",
        XHTML_RESOURCES_PROVIDER_ID: "providers/xhtml-resources",
        XHTML_RESOURCES_TRANSFORM_ID: "transforms/xhtml-resources",
        WEASY_PROVIDER_ID: "providers/weasyprint",
        f"{NS}/requirement/weasyprint-python@1": "providers/weasyprint",
        f"{NS}/requirement/weasyprint-runner@1": "providers/weasyprint",
        f"{NS}/requirement/weasyprint-cli@1": "providers/weasyprint",
        XHTML_PDF_TRANSFORM_ID: "transforms/xhtml-pdf",
    }
    for ref, owner in owners.items():
        record = catalog.get(ref)
        assert record.namespace == "pyxsd-catalog", ref
        assert record.provenance is not None, ref
        assert record.provenance.manifest_id == f"xhtml/{owner}", ref
        assert record.provenance.manifest_path == f"xhtml/manifests/{owner}.toml", ref
        assert record.provenance.source_id == f"installed:pyxsd-catalog:pyxsd-catalog:xhtml/{owner}"
        assert record.provenance.distribution == "pyxsd-catalog"
        assert record.provenance.entry_point == "pyxsd-catalog"
        assert record.provenance.base_directory is None
        assert record.provenance.package == PackageLocator("pyxsd_catalog", "")


def test_publication_manifest_is_version_1_with_a_logical_identity():
    raw = tomllib.loads(PUBLICATION.read_text(encoding="utf-8"))
    assert raw["catalog_version"] == 1
    assert raw["manifest_id"] == "xhtml/transforms/xhtml-resources"
    assert raw["namespace"] == "pyxsd-catalog"
    assert raw["manifest_revision"] == "1"
    assert set(raw) == {
        "catalog_version",
        "manifest_id",
        "namespace",
        "manifest_revision",
        "resources",
        "transforms",
    }
    assert not set(raw) & {
        "extensions",
        "aliases",
        "required_extensions",
        "implementations",
        "formulas",
    }
    manifest = ManifestReader.read(
        PUBLICATION.read_bytes(),
        source_id="package:pyxsd_catalog:xhtml/manifests/transforms/xhtml-resources.toml",
    )
    assert manifest.manifest_id == "xhtml/transforms/xhtml-resources"
    assert manifest.required_extensions == ()
    assert {record.id.kind.plural for record in manifest.records.values()} == {
        "resources",
        "transforms",
    }


def test_package_format_keeps_its_exact_port(catalog: Catalog):
    package = catalog.get(XHTML_PACKAGE_FORMAT_ID)
    assert isinstance(package, FormatRecord)
    assert package.revision == "1"
    assert package.representation == "resource-package"
    assert package.media_type == "application/vnd.pyxsd.xhtml-package"
    assert package.package_members == ()
    assert package.importer is None and package.exporter is None
    assert package.resource_bag == ()
    # One definition of each shared port; the old development revisions and
    # the fixed invoice member list are gone.
    names = [record.name for record in catalog.records.values() if isinstance(record, FormatRecord)]
    assert names.count("xhtml-package") == 1
    for ref in (
        f"{NS}/format/xhtml-package@2",
        "catalog:pyxsd.official/format/xhtml-package@1",
        "catalog:pyxsd.official/format/xhtml-package@2",
    ):
        with pytest.raises(KeyError):
            catalog.get(ref)
    for ref in (XHTML_FORMAT_ID, PDF_FORMAT_ID):
        assert names.count(catalog.get(ref).name) == 1


def test_composition_edge_is_atomic_and_vocabulary_neutral(catalog: Catalog):
    transform = catalog.get(XHTML_RESOURCES_TRANSFORM_ID)
    assert isinstance(transform, TransformRecord)
    assert transform.revision == "1"
    assert canonical(transform.input) == XHTML_FORMAT_ID
    assert canonical(transform.output) == XHTML_PACKAGE_FORMAT_ID
    assert canonical(transform.provider) == XHTML_RESOURCES_PROVIDER_ID
    assert transform.capability == "compose.xhtml.resources"
    assert transform.required_bindings == ()
    assert dict(transform.settings) == {
        "document_uri": "document.xhtml",
        "stylesheet_uri": "styles/package.css",
    }
    assert {name: canonical(ref) for name, ref in transform.resources.items()} == {
        "stylesheet": XHTML_PACKAGE_CSS
    }
    assert transform.guarantees == ()
    assert set(transform.preserves) == {"lexical-values", "resources"}
    assert transform.modes == (TransformMode("in-process"),)
    assert (transform.fidelity, transform.loss, transform.cost) == (None, None, None)
    # Nothing vocabulary-specific lives in the shared manifest: no invoice
    # member, stylesheet, or family resource is named or pinned here.
    text = PUBLICATION.read_text(encoding="utf-8")
    for token in ("invoice", "xrechnung", "svg", "drawing", "print.css"):
        assert token not in text, token


def test_default_package_stylesheet_is_a_pinned_package_asset(catalog: Catalog):
    record = catalog.get(XHTML_PACKAGE_CSS)
    assert isinstance(record, ResourceRecord)
    assert record.revision == "1"
    assert record.url is None
    assert record.path == "xhtml/assets/package.css"
    data = (PACKAGE / "xhtml" / "assets" / "package.css").read_bytes()
    assert (
        record.sha256
        == sha256(data).hexdigest()
        == ("32e7cf101b62f644a6113ae15d86ae130ff645d3e890476e3a4050e6182d0cbb")
    )
    assert record.byte_size == len(data) == 291
    assert record.media_type == "text/css"
    assert record.license == "Apache-2.0"
    assert record.role == "Default package stylesheet"
    assert record.archive_entry is None and record.entry_sha256 is None
    # The default stylesheet declares no rules of its own.
    assert b"{" not in data and b"url(" not in data and b"@import" not in data
    assert sorted(path.name for path in (PACKAGE / "xhtml" / "assets").iterdir()) == ["package.css"]


def test_pdf_edge_owns_its_three_transport_modes(catalog: Catalog):
    transform = catalog.get(XHTML_PDF_TRANSFORM_ID)
    assert isinstance(transform, TransformRecord)
    assert transform.revision == "1"
    assert canonical(transform.input) == XHTML_PACKAGE_FORMAT_ID
    assert canonical(transform.output) == PDF_FORMAT_ID
    assert canonical(transform.provider) == WEASY_PROVIDER_ID
    assert transform.capability == "render.xhtml.pdf"
    assert transform.required_bindings == ()
    assert dict(transform.settings) == {}
    assert dict(transform.resources) == {}
    assert transform.guarantees == ()
    assert set(transform.preserves) == {"lexical-values", "resources"}
    assert [
        (mode.transport, [str(item.to_id()) for item in mode.requirements])
        for mode in transform.modes
    ] == [
        ("in-process", [f"{NS}/requirement/weasyprint-python@1"]),
        ("cli", [f"{NS}/requirement/weasyprint-cli@1"]),
        ("runner", [f"{NS}/requirement/weasyprint-runner@1"]),
    ]
    assert all(isinstance(mode, TransformMode) for mode in transform.modes)


def test_requirements_are_display_only_data(catalog: Catalog):
    weasyprint_uvx = "uvx --with 'pyxsd[mcp]' --with 'pyxsd-catalog[weasyprint]' pyxsd-mcp"
    expected = {
        "weasyprint-python": (
            "python",
            "extra",
            {"distribution": "pyxsd-catalog", "extra": "weasyprint"},
            {"summary", "extra", "uvx"},
        ),
        "weasyprint-runner": (
            "python",
            "runner",
            {
                "distribution": "pyxsd-catalog",
                "extra": "weasyprint",
                "module": "pyxsd_catalog.xhtml.runners.weasyprint",
                "protocol": "1",
            },
            {"summary", "extra", "uvx"},
        ),
        "weasyprint-cli": (
            "non-python",
            "executable",
            {"executable": "weasyprint", "version": ">=70,<71"},
            {"summary", "package", "channels"},
        ),
    }
    for name, (layer, kind, requires, setup_keys) in expected.items():
        record = catalog.get(f"{NS}/requirement/{name}@1")
        assert isinstance(record, RequirementRecord)
        assert record.revision == "1"
        assert (record.layer, record.kind) == (layer, kind)
        assert dict(record.requires) == requires
        assert set(record.setup) == setup_keys
        assert record.setup["summary"]
    for name in ("weasyprint-python", "weasyprint-runner"):
        record = catalog.get(f"{NS}/requirement/{name}@1")
        assert record.setup["extra"] == "weasyprint"
        assert record.setup["uvx"] == weasyprint_uvx
    cli = catalog.get(f"{NS}/requirement/weasyprint-cli@1")
    assert cli.setup["package"] == "weasyprint"
    assert dict(cli.setup["channels"]) == {
        "homebrew": "brew install weasyprint",
        "apt": "apt-get install weasyprint",
        "manual": "https://doc.courtbouillon.org/weasyprint/stable/first_steps.html",
    }


def test_provider_records(catalog: Catalog):
    resources = catalog.get(XHTML_RESOURCES_PROVIDER_ID)
    assert isinstance(resources, ProviderRecord)
    assert resources.revision == "1"
    assert resources.kind == "python"
    assert resources.distribution == "pyxsd-catalog"
    assert resources.entry_point == "xhtml-resources"
    assert resources.capabilities == ("compose.xhtml.resources",)
    assert resources.requirements == () and dict(resources.settings) == {}
    assert resources.remediation is None

    weasyprint = catalog.get(WEASY_PROVIDER_ID)
    assert isinstance(weasyprint, ProviderRecord)
    assert weasyprint.revision == "1"
    assert weasyprint.kind == "python"
    assert weasyprint.distribution == "pyxsd-catalog"
    assert weasyprint.entry_point == "weasyprint"
    assert weasyprint.capabilities == ("render.xhtml.pdf",)
    assert weasyprint.requirements == () and dict(weasyprint.settings) == {}
    assert weasyprint.remediation is None


def test_no_authored_chains_or_implementation_records(catalog: Catalog):
    assert "implementation" not in {kind.value for kind in CatalogKind}
    assert not any("/implementation/" in str(record_id) for record_id in catalog.records)
    for ref in (
        f"{NS}/implementation/xhtml-pdf-weasyprint@1",
        f"{NS}/implementation/svg-pdf-weasyprint@1",
        "catalog:pyxsd.official/implementation/xhtml-pdf-weasyprint@adapter-1",
    ):
        with pytest.raises(CatalogIdentityError):
            catalog.get(ref)
    # The shared PDF edge needs no formula: it is an ordinary format route.
    for ref in (f"{NS}/formula/xhtml-pdf@1", f"{NS}/formula/xhtml-pdf@2"):
        with pytest.raises(KeyError):
            catalog.get(ref)
    for transform in (
        record for record in catalog.records.values() if isinstance(record, TransformRecord)
    ):
        assert not hasattr(transform, "steps")
        assert not hasattr(transform, "formula")


def test_old_flat_xhtml_files_and_layout_are_absent():
    assert importlib.util.find_spec("pyxsd_catalog.adapters") is None
    assert importlib.util.find_spec("pyxsd_catalog.runners.weasyprint") is None
    for relative in (
        "adapters/xhtml",
        "adapters/weasyprint",
        "adapters/_cli.py",
        "adapters/_cli_hook.py",
        "adapters/_pdf.py",
        "runners/weasyprint.py",
        "manifests/formulas.toml",
        "manifests/providers.toml",
        "manifests/transforms.toml",
        "manifests/xhtml-publication.toml",
    ):
        assert not (PACKAGE / relative).exists(), relative
    source = ROOT / "src" / "pyxsd_catalog"
    assert not list((source / "manifests").glob("*.toml"))
    assert not list(source.glob("**/manifests/__init__.py"))
    for path in sorted((PACKAGE / "xhtml").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        assert "pyxsd.official" not in text, path.name
        assert "xhtml-package@2" not in text, path.name
        assert "invoice" not in text, path.name


def own_points(group: str) -> dict[str, str]:
    return {
        point.name: point.value
        for point in metadata.entry_points(group=group)
        if point.dist is not None and point.dist.name == "pyxsd-catalog"
    }


def test_provider_entry_points_are_family_local(catalog: Catalog):
    providers = own_points("pyxsd.providers")
    assert providers["xhtml-resources"] == "pyxsd_catalog.xhtml.adapters.resources:provider"
    assert providers["weasyprint"] == "pyxsd_catalog.xhtml.adapters.weasyprint:provider"
    assert not [
        value
        for value in providers.values()
        if value.startswith(("pyxsd_catalog.adapters.xhtml", "pyxsd_catalog.adapters.weasyprint"))
    ]
    assert own_points("pyxsd.catalog") == {"pyxsd-catalog": "pyxsd_catalog.catalog:source"}
    assert "xhtml" not in own_points("pyxsd.bindings")

    import pyxsd_catalog.xhtml.adapters.resources as resources
    import pyxsd_catalog.xhtml.adapters.weasyprint as weasyprint

    for module, record_id in (
        (resources, XHTML_RESOURCES_PROVIDER_ID),
        (weasyprint, WEASY_PROVIDER_ID),
    ):
        record = catalog.get(record_id)
        assert record.entry_point in providers
        (point,) = [
            point
            for point in metadata.entry_points(group="pyxsd.providers", name=record.entry_point)
            if point.dist is not None and point.dist.name == record.distribution
        ]
        assert point.load() is module.provider
    assert resources.__all__ == ["XhtmlPackageTransform", "XhtmlResourcesProvider", "provider"]
    assert set(weasyprint.__all__) == {
        "PolicyUrlFetcher",
        "WeasyPrintCliTransform",
        "WeasyPrintProvider",
        "WeasyPrintRunnerTransform",
        "WeasyPrintTransform",
        "provider",
    }
    registry = ProviderRegistry(catalog=catalog)
    names = [entry.name for entry in registry.discover()]
    assert "xhtml-resources" in names and "weasyprint" in names


def test_pyproject_entry_points_match_the_installed_metadata():
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    points = config["project"]["entry-points"]
    assert points["pyxsd.catalog"] == {"pyxsd-catalog": "pyxsd_catalog.catalog:source"}
    providers = points["pyxsd.providers"]
    assert providers["xhtml-resources"] == "pyxsd_catalog.xhtml.adapters.resources:provider"
    assert providers["weasyprint"] == "pyxsd_catalog.xhtml.adapters.weasyprint:provider"
    assert not [
        value
        for value in providers.values()
        if value.startswith("pyxsd_catalog.adapters.weasyprint")
    ]
    assert not [
        value for value in providers.values() if value.startswith("pyxsd_catalog.adapters.xhtml")
    ]


def test_runner_requirement_names_the_family_runner_module(catalog: Catalog):
    import pyxsd_catalog.xhtml.runners.weasyprint as runner

    assert runner.__name__ == "pyxsd_catalog.xhtml.runners.weasyprint"
    assert runner.CAPABILITY == "render.xhtml.pdf"
    requirement = catalog.get(f"{NS}/requirement/weasyprint-runner@1")
    assert requirement.requires["module"] == runner.__name__


def test_record_inspection_imports_no_adapter_or_renderer_and_starts_no_transport(
    catalog: Catalog, tmp_path, monkeypatch
):
    code = textwrap.dedent(
        """
        import json, socket, sys
        from pyxsd.catalog import Catalog
        from pyxsd import HttpClientTransport

        forbidden = ("pyxsd_catalog.xhtml", "pyxsd_catalog.adapters", "reportlab", "weasyprint", "html5lib")

        class Blocker:
            def find_spec(self, fullname, path=None, target=None):
                if any(fullname == p or fullname.startswith(p + ".") for p in forbidden):
                    raise AssertionError("forbidden import during inspection: " + fullname)
                return None

        sys.meta_path.insert(0, Blocker())

        def deny(*args, **kwargs):
            raise AssertionError("network access or process start attempted during inspection")

        HttpClientTransport.fetch = deny
        socket.getaddrinfo = deny
        catalog = Catalog.discover()
        ids = sorted(str(r.id) for r in catalog.records.values() if r.provenance.manifest_id.startswith("xhtml/"))
        prefix = "installed:pyxsd-catalog:pyxsd-catalog:xhtml/"
        print(json.dumps({"ids": ids, "sources": [s for s in catalog.sources if s.startswith(prefix)]}))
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
    assert payload["sources"] == [
        "installed:pyxsd-catalog:pyxsd-catalog:xhtml/format",
        "installed:pyxsd-catalog:pyxsd-catalog:xhtml/providers/weasyprint",
        "installed:pyxsd-catalog:pyxsd-catalog:xhtml/providers/xhtml-resources",
        "installed:pyxsd-catalog:pyxsd-catalog:xhtml/transforms/xhtml-pdf",
        "installed:pyxsd-catalog:pyxsd-catalog:xhtml/transforms/xhtml-resources",
    ]
    assert set(payload["ids"]) == {
        XHTML_FORMAT_ID,
        XHTML_PACKAGE_FORMAT_ID,
        XHTML_PACKAGE_CSS,
        XHTML_RESOURCES_PROVIDER_ID,
        XHTML_RESOURCES_TRANSFORM_ID,
        WEASY_PROVIDER_ID,
        f"{NS}/requirement/weasyprint-python@1",
        f"{NS}/requirement/weasyprint-runner@1",
        f"{NS}/requirement/weasyprint-cli@1",
        XHTML_PDF_TRANSFORM_ID,
    }


def test_provider_discovery_loads_the_adapters_but_no_renderer():
    code = textwrap.dedent(
        """
        import json, sys
        from pyxsd.catalog import Catalog
        from pyxsd.providers import ProviderRegistry

        optional = ("reportlab", "weasyprint", "html5lib")

        class Blocker:
            def find_spec(self, fullname, path=None, target=None):
                if fullname.split(".")[0] in optional:
                    raise AssertionError("optional backend imported: " + fullname)
                return None

        sys.meta_path.insert(0, Blocker())
        registry = ProviderRegistry(catalog=Catalog.discover())
        names = sorted(entry.name for entry in registry.discover())
        loaded = sorted(name for name in sys.modules if name.split(".")[0] in optional)
        print(json.dumps({"providers": names, "loaded": loaded}))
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
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    assert {"xhtml-resources", "weasyprint"} <= set(payload["providers"])
    assert payload["loaded"] == []


def test_route_discovery_starts_no_transport(pipeline, monkeypatch):
    """Listing routes probes availability but never renders or starts a process.

    Probing may import the renderer to report whether the in-process transport
    is available; it must not convert, stage a confined CLI run, or invoke a
    prepared runner.
    """
    import pyxsd_catalog.xhtml.adapters._cli as cli_adapter
    import pyxsd_catalog.xhtml.adapters.runner as runner_transport
    import pyxsd_catalog.xhtml.adapters.weasyprint as weasyprint

    def forbidden(name):
        def fail(*args, **kwargs):
            raise AssertionError(f"{name} started during route discovery")

        return fail

    for owner, attribute in (
        (weasyprint.WeasyPrintTransform, "transform"),
        (weasyprint.WeasyPrintCliTransform, "transform"),
        (weasyprint.WeasyPrintRunnerTransform, "transform"),
        (runner_transport, "_invoke_runner"),
        (runner_transport, "_convert_with_runner"),
        (cli_adapter, "run_cli_conversion"),
        (cli_adapter, "probe_cli"),
        (cli_adapter, "run_local"),
        (subprocess, "run"),
        (subprocess, "Popen"),
    ):
        monkeypatch.setattr(owner, attribute, forbidden(f"{attribute}"))
    document = xhtml_source(b"<html xmlns='http://www.w3.org/1999/xhtml'/>")
    routes = pipeline.routes(document, PACKAGE_FORMAT, source=XHTML_FORMAT)
    assert "xhtml-resources" in {
        route.steps[0].transform_id.name
        for route in (*routes.available, *routes.blocked)
        if len(route.steps) == 1
    }
    pdf_routes = pipeline.routes(document, PDF_FORMAT, source=XHTML_FORMAT)
    assert pdf_routes.available
    assert all(route.steps[-1].transform_id.name == "xhtml-pdf" for route in pdf_routes.available)


# ---------------------------------------------------------------------------
# Import audit
# ---------------------------------------------------------------------------


def core_imports(source: str, filename: str) -> list[tuple[str, tuple[str, ...]]]:
    imports = []
    for node in ast.walk(ast.parse(source, filename=filename)):
        if isinstance(node, ast.Import):
            imports.extend((alias.name, ()) for alias in node.names)
        if isinstance(node, ast.ImportFrom) and node.module:
            imports.append((node.module, tuple(alias.name for alias in node.names)))
    return [(module, names) for module, names in imports if module.partition(".")[0] == "pyxsd"]


def assert_public_core_imports(source: str, filename: str) -> None:
    for module, names in core_imports(source, filename):
        unsupported = set(names) - PUBLIC_CORE_IMPORTS.get(module, set())
        assert module in PUBLIC_CORE_IMPORTS and not unsupported, (
            f"{filename}: unsupported import from {module}: {sorted(unsupported)}"
        )


@pytest.mark.parametrize(
    "source",
    [
        "import pyxsd.catalog.records as records",
        "from pyxsd import resource_refs",
        "from pyxsd.catalog import records as pinned_records",
        "from pyxsd.providers import *",
        "if TYPE_CHECKING:\n    from pyxsd.xslt.serialization.serializer import Serializer",
    ],
)
def test_import_audit_rejects_private_imports(source: str) -> None:
    with pytest.raises(AssertionError, match="unsupported import"):
        assert_public_core_imports(source, "adapter.py")


@pytest.mark.parametrize("filename", XHTML_MODULES)
def test_xhtml_modules_use_public_core_modules(filename: str) -> None:
    assert_public_core_imports((PACKAGE / "xhtml" / filename).read_text(encoding="utf-8"), filename)


def test_xhtml_adapters_and_runner_import_no_renderer_at_import_time():
    code = textwrap.dedent(
        """
        import json, sys
        import pyxsd_catalog.xhtml.adapters.resources
        import pyxsd_catalog.xhtml.adapters.weasyprint
        import pyxsd_catalog.xhtml.adapters.fetch
        import pyxsd_catalog.xhtml.adapters.runner
        import pyxsd_catalog.xhtml.adapters._cli
        import pyxsd_catalog.xhtml.runners.weasyprint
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
