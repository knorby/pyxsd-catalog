"""Keep catalog-owned provider, resource, and recipe documentation accurate."""

import os
import re
import shutil
import subprocess
import sys
import tomllib
from dataclasses import fields
from importlib import import_module
from importlib.metadata import distribution
from importlib.resources import files
from pathlib import Path

import pytest

from pandoc_fixtures import (
    PANDOC_COMPONENT_ID,
    PANDOC_COMPONENT_URL,
    local_component_archive,
)
from pyxsd.catalog import (
    Catalog,
    CatalogResourcePolicy,
    FetchMode,
    ResourceCache,
    VerifiedResourceStore,
)
from pyxsd.remote import RemoteResourcePolicy, RemoteResponse
from pyxsd.resource_policy import ResourcePolicyError
from pyxsd_catalog.adapters.pandoc import PandocLimits

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")
GUIDANCE_DOCUMENTS = ("README.md", "AGENTS.md", "docs/architecture.md")
OLD_PACKAGE_IDENTITY = "Declarative catalog manifests for pyxsd."
NS = "catalog:pyxsd.official"
ADAPTER_EXPORTS = {
    "html5lib": {
        "HTML_FORMAT",
        "Html5libProvider",
        "HtmlImportAdapter",
        "HtmlImportIssue",
        "HtmlImportReport",
        "provider",
    },
    "pandoc": {
        "PANDOC_AST_FORMAT",
        "PANDOC_XML_AST_FORMAT",
        "PandocExportAdapter",
        "PandocImportAdapter",
        "PandocLimits",
        "PandocProvider",
        "provider",
    },
}


def test_readme_describes_the_official_families_and_provisioning():
    text = " ".join(README.split())
    for phrase in (
        "MusicXML",
        "BPMN",
        "CityGML",
        "OpenDRIVE",
        "XRechnung",
        "sources.toml",
        "no dependencies of its own",
        "never installed automatically",
        "never installs",
        "html5lib>=1.1",
        "pyxsd-catalog[html5lib]",
        "Pandoc 3 or later",
        "Pandoc 3.8 or later",
    ):
        assert phrase in text, phrase


def test_readme_names_installed_import_adapters_and_their_records(catalog):
    text = " ".join(README.split())
    points = {
        point.name: point
        for point in distribution("pyxsd-catalog").entry_points
        if point.group == "pyxsd.providers"
    }
    for provider, format_id, requirement, capability in (
        ("html5lib", "html@1", "html5lib-python@1", "parse.html5.xdm"),
        ("pandoc", "pandoc-ast@1", "pandoc@1", "transform.pandoc"),
    ):
        declared_provider = catalog.get(f"{NS}/provider/{provider}@adapter-1")
        format_record = catalog.get(f"{NS}/format/{format_id}")
        setup = catalog.get(f"{NS}/requirement/{requirement}")
        point = points[declared_provider.entry_point]
        adapter = import_module(point.module)
        assert set(adapter.__all__) == ADAPTER_EXPORTS[provider]
        for token in (
            str(declared_provider.id),
            str(format_record.id),
            format_record.media_type,
            format_record.representation,
            *format_record.extensions,
            str(setup.id),
            capability,
            point.value,
            *(name for name in adapter.__all__ if name != "provider"),
        ):
            assert token in text, token


@pytest.mark.parametrize("name", ["html5lib.toml", "pandoc.toml", "pandoc-xml.toml"])
def test_readme_documents_the_installed_import_manifests(name, catalog):
    manifest = tomllib.loads(files("pyxsd_catalog.manifests").joinpath(name).read_text("utf-8"))
    assert manifest["catalog_version"] == 2
    assert manifest["namespace"] == "pyxsd.official"
    text = " ".join(README.split())
    for section in (
        "formats",
        "providers",
        "requirements",
        "resources",
        "transforms",
        "formulas",
        "implementations",
    ):
        for key, declaration in manifest.get(section, {}).items():
            record = catalog.get(f"{NS}/{section[:-1]}/{key}@{declaration['revision']}")
            tokens = [str(record.id)]
            if section == "formats":
                tokens.extend([record.media_type, record.representation, *record.extensions])
            elif section == "providers":
                tokens.extend([record.entry_point, record.distribution, *record.capabilities])
            elif section == "requirements":
                if "extra" in record.requires:
                    tokens.append(record.requires["extra"])
                if "executable" in record.requires:
                    version = record.requires["version"].removeprefix(">=")
                    tokens.extend([record.requires["executable"], f"Pandoc {version} or later"])
            elif section == "resources":
                tokens.extend([record.media_type, record.license])
            for token in tokens:
                assert token in text, (name, str(record.id), token)


def test_readme_states_html_and_pandoc_boundaries():
    html, pandoc = README.split("## HTML recovery", 1)[1].split(
        "## Sandboxed Pandoc conversions", 1
    )
    html = " ".join(html.split())
    pandoc = " ".join(pandoc.split("## Extend the catalog", 1)[0].split())
    for phrase in ("no script is executed", "does not fetch subresources", "or validate DTDs"):
        assert phrase in html
    assert "all recovered elements" not in html.lower()
    for phrase in (
        "--sandbox",
        "--from=",
        "--to=",
        "-o -",
        "--standalone",
        "--version",
        "--list-input-formats",
        "--list-output-formats",
        "never installs",
    ):
        assert phrase in pandoc
    rejection = pandoc.split("Filters, ", 1)[1].split(" are rejected before a process starts.", 1)[
        0
    ]
    for phrase in (
        "PDF",
        "Lua",
        "template",
        "defaults",
        "extract-media",
        "resource path",
        "URL",
        "chunkedhtml",
    ):
        assert phrase in rejection
    assert "string atomic for text, XHTML, or document targets" not in pandoc


def test_readme_describes_import_and_export_shapes():
    assert "HTML elements use the XHTML namespace" in README
    assert "elements and XLink attributes retain their own namespaces" in README
    assert "`application/xhtml+xml` document targets require an `html` root" in README
    for representation, output in (
        ("`xdm-sequence` or unspecified", "One `xs:string` atomic decoded from UTF-8"),
        ("`binary`", "One `xs:base64Binary` atomic"),
        ("`xdm-document`", "One parsed `XdmDocument`; XML fragments are rejected"),
    ):
        assert f"| {representation} | {output} |" in README
    limits = PandocLimits()
    for field in fields(limits):
        assert f"| `{field.name}` |" in README
        assert str(getattr(limits, field.name)) in README.replace(",", "")


def test_documented_html_recovery_executes():
    section = README.split("## Sandboxed Pandoc conversions", 1)[0]
    example = section.rsplit("```python\n", 1)[1].split("```", 1)[0]
    namespace = {}
    exec(compile(example, "README.md (HTML recovery)", "exec"), namespace)
    assert namespace["HtmlImportAdapter"]().adapter_id == "import.html5.xdm"


@pytest.mark.parametrize("hide_pandoc", [True, False])
def test_documented_pandoc_probe_executes(hide_pandoc, monkeypatch, tmp_path):
    if hide_pandoc:
        monkeypatch.setenv("PATH", str(tmp_path))
    section = README.split("## Sandboxed Pandoc conversions", 1)[1]
    example = section.split("```python\n", 1)[1].split("```", 1)[0]
    namespace = {}
    exec(compile(example, "README.md (Pandoc probe)", "exec"), namespace)
    if hide_pandoc:
        assert not namespace["probe"].available


def _guidance_text(document):
    return " ".join((ROOT / document).read_text(encoding="utf-8").split()).lower()


@pytest.mark.parametrize("document", GUIDANCE_DOCUMENTS)
def test_guidance_presents_three_first_class_deliverables(document):
    text = _guidance_text(document)
    for concept, phrases in {
        "schema and resource collections": ("schema and resource collections",),
        "vocabulary operations": ("vocabulary-specific python operations and extensions",),
        "declarative formulas": (
            "declarative transformation formulas",
            "declarative formulas",
        ),
        "equal deliverables": ("first-class deliverables",),
    }.items():
        assert any(phrase in text for phrase in phrases), (document, concept)


@pytest.mark.parametrize("document", GUIDANCE_DOCUMENTS)
def test_guidance_establishes_family_ownership_and_thin_boundaries(document):
    text = _guidance_text(document)
    for concept, phrases in {
        "family ownership": ("family ownership", "family owns", "families own", "family-owned"),
        "ordinary python operations": (
            "ordinary python operations",
            "ordinary python functions",
            "ordinary functions",
            "plain python operations",
        ),
        "thin adapters": (
            "thin providers, adapters, and runners",
            "thin adapter",
            "thin translation",
        ),
        "canonical interpretation": (
            "canonical document interpretation",
            "canonical interpretation",
        ),
        "presentation": ("presentation",),
        "projections": ("projections",),
        "public core interfaces": (
            "supported public core interfaces",
            "supported public `pyxsd` interfaces",
            "supported public pyxsd interfaces",
            "public pyxsd interfaces",
            "public `pyxsd` interfaces",
        ),
        "direct schema consumption": (
            "direct schema consumption",
            "schema consumption",
            "pyxsd.schema",
        ),
    }.items():
        assert any(phrase in text for phrase in phrases), (document, concept)


@pytest.mark.parametrize("document", GUIDANCE_DOCUMENTS)
def test_guidance_covers_declarative_and_private_authoring(document):
    text = _guidance_text(document)
    for concept, phrases in {
        "toml plus stylesheet": ("toml-plus-stylesheet", "toml manifest plus stylesheet"),
        "no python wrapper": ("no python module or wrapper", "no python wrapper"),
        "private local path": ("path=",),
        "private authoring": ("private local", "private author", "private contributor"),
        "exact-id overrides": ("exact-id override", "exact override"),
    }.items():
        assert any(phrase in text for phrase in phrases), (document, concept)


@pytest.mark.parametrize("document", GUIDANCE_DOCUMENTS)
def test_guidance_covers_acquisition_modes_and_selected_dependency_scope(document):
    text = _guidance_text(document)
    for concept, phrases in {
        "ahead-of-time acquisition": ("ahead-of-time", "ahead of time"),
        "on-demand acquisition": ("on-demand", "on demand"),
        "explicit authorization": (
            "explicitly authorized",
            "explicit authorization",
            "explicitly authorizes",
        ),
        "never implicit": ("never implicit",),
        "verified store": ("verified store",),
        "offline": ("offline",),
        "selected dependency scope": ("selected dependency scope",),
        "selected resource closure": ("selected resource closure",),
    }.items():
        assert any(phrase in text for phrase in phrases), (document, concept)


@pytest.mark.parametrize("document", ["AGENTS.md", "docs/architecture.md"])
def test_guidance_separates_components_licensing_and_future_extensions(document):
    text = _guidance_text(document)
    for concept, phrases in {
        "independently managed components": ("independently managed", "independently distributed"),
        "downloadable components": ("downloadable",),
        "offline-bundleable components": ("offline-bundleable", "offline bundle"),
        "licensing evidence": ("licensing evidence",),
        "future extension framework": ("future core extension framework",),
        "binding mixins": ("mixin",),
        "no invented framework": ("do not invent",),
    }.items():
        assert any(phrase in text for phrase in phrases), (document, concept)


def test_package_metadata_and_docstring_name_the_three_deliverables():
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    description = " ".join(config["project"]["description"].split())
    module = import_module("pyxsd_catalog")
    assert module.__doc__ is not None
    docstring = " ".join(module.__doc__.split())
    for identity in (description, docstring):
        assert identity != OLD_PACKAGE_IDENTITY
        assert not identity.lower().startswith(OLD_PACKAGE_IDENTITY.lower())
        lowered = identity.lower()
        for token in ("schema", "resource", "vocabulary", "formula", "declarative"):
            assert token in lowered, (identity, token)


def test_contributing_covers_every_contribution_mode():
    text = _guidance_text("CONTRIBUTING.md")
    for concept, phrases in {
        "schemas and resources alone": (
            "schemas and resources alone",
            "schema and resource collections",
        ),
        "declarative formulas alone": ("declarative formulas alone",),
        "python operations alone": ("python operations alone",),
        "combined contribution": ("any combination", "combination of"),
        "no unrelated adapter edit": ("unrelated adapter", "unrelated provider"),
        "private local paths": ("path=",),
        "private overrides": ("override",),
        "licensing evidence": ("licensing evidence",),
    }.items():
        assert any(phrase in text for phrase in phrases), (concept, phrases)


def test_changelog_records_vocabulary_oriented_guidance():
    text = _guidance_text("CHANGELOG.md")
    for phrase in (
        "first-class deliverables",
        "vocabulary",
        "family ownership",
        "selected dependency scope",
        "acquisition",
    ):
        assert phrase in text, phrase


def test_release_docs_describe_selected_bundles_standalone_index_and_component_notices():
    docs = _guidance_text("docs/releasing.md")
    readme = _guidance_text("README.md")
    changelog = _guidance_text("CHANGELOG.md")
    for text in (docs, readme, changelog):
        for phrase in (
            "selected implementation",
            "default",
            "alternative",
            "release.json",
            "release-index.json",
            "standalone",
        ):
            assert phrase in text, phrase
    for text in (docs, readme):
        for phrase in (
            "python and toml",
            "does not embed",
            "component",
            "notice",
        ):
            assert phrase in text, phrase
    assert "wheel retains the package `notice`, `license`, and `licenses/` files" not in docs
    for phrase in (
        "does not embed",
        "release.json",
        "default",
        "manually",
        "unpublished",
        "publication gate",
    ):
        assert phrase in docs, phrase
    for phrase in ("xrechnung-reportlab", "xrechnung-xhtml-weasyprint"):
        assert phrase in docs, phrase
    for text in (docs, readme, changelog):
        assert "schema version 2" in text
        assert "version 1" in text or "version-1" in text


def test_release_docs_do_not_claim_package_install_reads_the_standalone_index():
    readme = _guidance_text("README.md")
    docs = _guidance_text("docs/releasing.md")
    for text in (readme, docs):
        assert "pyxsd catalog import <selected bundle>" in text
        assert "package-based `pyxsd catalog install` discovery is blocked" in text
        assert (
            "both package-based release discovery and the actual release-host "
            "redirect gate are blocked"
        ) in text
    assert "`pyxsd catalog install` reads" not in readme
    assert "generic `catalog install` reads" not in docs
    assert "has no release index to install from" in docs


def test_guidance_documents_process_cached_schema_concurrency():
    from pyxsd_catalog import _schemas

    texts = (
        " ".join((_schemas.__doc__ or "").split()),
        " ".join((_schemas.compile_resource.__doc__ or "").split()),
        _guidance_text("docs/architecture.md"),
        _guidance_text("README.md"),
    )
    for text in texts:
        lowered = text.lower()
        assert "must not be parsed concurrently" in lowered
        assert "fresh=true" in lowered
        assert "separate" in lowered


def _private_section() -> str:
    return README.split("### Local records plus installed records", 1)[1].split(
        "### Replace one record", 1
    )[0]


def _private_python_blocks() -> list[str]:
    section = _private_section()
    return re.findall(r"```python\n(.*?)```", section, flags=re.DOTALL)


def _private_records_example() -> str:
    return next(
        block
        for block in _private_python_blocks()
        if "resolve_formula" in block and "pipeline.routes" not in block
    )


def _private_local_provisioning() -> str:
    return next(
        block
        for block in _private_python_blocks()
        if "pandoc-xml-validation-rnc-2.zip" in block and "store.put" in block
    )


def _private_offline_block() -> str:
    common = next(
        block
        for block in _private_python_blocks()
        if "FetchMode.OFFLINE" in block and "pipeline.routes" in block
    )
    assert "pandoc-xml-validation-rnc-2.zip" not in common
    assert "store.put" not in common
    assert "https://release-assets.githubusercontent.com" in common
    return common


def _private_common_example() -> str:
    return _private_records_example() + "\n" + _private_offline_block()


def _private_example() -> str:
    return (
        _private_records_example()
        + "\n"
        + _private_local_provisioning()
        + "\n"
        + _private_offline_block()
    )


def test_private_documentation_provisions_grammar_before_offline_routes():
    section = _private_section()
    assert "deliberately unpublished" in " ".join(section.split())
    assert "pandoc-xml-validation-rnc@2" in section
    shell_blocks = [
        block.replace("\\\n", " ").split()
        for block in re.findall(r"```sh\n(.*?)```", section, flags=re.DOTALL)
    ]
    (fetch,) = [command for command in shell_blocks if command[:3] == ["pyxsd", "catalog", "fetch"]]
    assert fetch[fetch.index("--cache-root") + 1] == ".cache"
    assert "--allow-network" in fetch
    assert fetch[fetch.index("--allow-origin") + 1] == (
        "https://release-assets.githubusercontent.com"
    )
    (cli,) = [command for command in shell_blocks if command[:3] == ["pyxsd", "pipeline", "routes"]]
    assert cli[cli.index("--cache-root") + 1] == ".cache"
    assert "--offline" in cli
    assert cli[cli.index("--allow-origin") + 1] == ("https://release-assets.githubusercontent.com")
    local = _private_local_provisioning()
    _private_common_example()
    assert "pandoc-xml-validation-rnc-2.zip" in local
    assert section.index(local) < section.index(_private_offline_block())
    assert "ROUTE_ID" not in section


def _require_real_pandoc() -> None:
    executable = shutil.which("pandoc")
    reason = "Pandoc 3.8 or later with XML reader and writer is required"
    if executable is None:
        if os.environ.get("PYXSD_REQUIRE_PANDOC") == "1":
            pytest.fail(reason)
        pytest.skip(reason)
    try:
        version = subprocess.check_output([executable, "--version"], text=True, timeout=15)
        inputs = subprocess.check_output(
            [executable, "--list-input-formats"], text=True, timeout=15
        ).split()
        outputs = subprocess.check_output(
            [executable, "--list-output-formats"], text=True, timeout=15
        ).split()
    except (OSError, subprocess.SubprocessError):
        if os.environ.get("PYXSD_REQUIRE_PANDOC") == "1":
            pytest.fail(reason)
        pytest.skip(reason)
    match = re.match(r"pandoc (\d+)\.(\d+)", version)
    if match is None or tuple(int(part) for part in match.groups()) < (3, 8):
        if os.environ.get("PYXSD_REQUIRE_PANDOC") == "1":
            pytest.fail(reason)
        pytest.skip(reason)
    if "xml" not in inputs or "xml" not in outputs:
        if os.environ.get("PYXSD_REQUIRE_PANDOC") == "1":
            pytest.fail(reason)
        pytest.skip(reason)


def test_documented_private_offline_example_runs_from_a_fresh_cache(tmp_path):
    _require_real_pandoc()
    work = tmp_path / "private-example"
    shutil.copytree(
        ROOT / "tests" / "fixtures" / "private-ingredient",
        work / "tests" / "fixtures" / "private-ingredient",
    )
    (work / "pandoc-xml-validation-rnc-2.zip").write_bytes(local_component_archive())
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    completed = subprocess.run(
        [sys.executable, "-I", "-c", _private_example()],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert (work / "ingredient.docx").read_bytes().startswith(b"PK\x03\x04")
    grammar = Catalog.discover().get("catalog:pyxsd.official/resource/pandoc-xml-validation-rnc@2")
    assert VerifiedResourceStore(ResourceCache(work / ".cache")).contains(grammar)


REDIRECT_ORIGIN = "https://release-assets.githubusercontent.com"
REDIRECT_URL = f"{REDIRECT_ORIGIN}/github-production-release-asset/pandoc-xml-validation-rnc-2.zip"


class _RedirectTransport:
    def __init__(self, archive: bytes) -> None:
        self.archive = archive
        self.requests: list[str] = []

    def fetch(self, url: str, *, limits):
        del limits
        self.requests.append(url)
        if url == PANDOC_COMPONENT_URL:
            return RemoteResponse(url, 302, {"Location": REDIRECT_URL}, b"")
        if url == REDIRECT_URL:
            return RemoteResponse(url, 200, {}, self.archive)
        raise AssertionError(f"unexpected URL {url}")


def _resolve_public(_host: str, _port: int) -> list[str]:
    return ["93.184.216.34"]


def _installed_executable() -> Path:
    candidate = Path(sys.executable).with_name("pyxsd")
    if candidate.is_file():
        return candidate
    found = shutil.which("pyxsd")
    assert found is not None
    return Path(found)


def _run_documented(command: list[str], cwd: Path, env: dict[str, str]):
    completed = subprocess.run(
        [str(_installed_executable()), *command[1:]],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    return completed


def test_documented_cached_private_workflow_works_after_redirected_fetch_without_zip(tmp_path):
    _require_real_pandoc()
    work = tmp_path / "cached-private-example"
    shutil.copytree(
        ROOT / "tests" / "fixtures" / "private-ingredient",
        work / "tests" / "fixtures" / "private-ingredient",
    )
    assert not (work / "pandoc-xml-validation-rnc-2.zip").exists()

    catalog = Catalog.discover()
    record = catalog.get(PANDOC_COMPONENT_ID)
    store = VerifiedResourceStore(ResourceCache(work / ".cache"))
    transport = _RedirectTransport(local_component_archive())
    policy = CatalogResourcePolicy(
        catalog,
        RemoteResourcePolicy(
            transport=transport,
            resolver=_resolve_public,
            allowed_origins=(REDIRECT_ORIGIN,),
        ),
        store=store,
        fetch_mode=FetchMode.OFFLINE,
    )
    catalog.fetch([str(record.id)], store, policy)
    assert transport.requests == [PANDOC_COMPONENT_URL, REDIRECT_URL]
    with pytest.raises(ResourcePolicyError, match="release-assets"):
        CatalogResourcePolicy(
            catalog,
            RemoteResourcePolicy(),
            store=store,
            fetch_mode=FetchMode.OFFLINE,
        ).read(str(record.id), base=None, purpose="schema")

    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    completed = subprocess.run(
        [sys.executable, "-I", "-c", _private_common_example()],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert not (work / "pandoc-xml-validation-rnc-2.zip").exists()
    assert (work / "ingredient.docx").read_bytes().startswith(b"PK\x03\x04")

    section = _private_section()
    shell_blocks = [
        block.replace("\\\n", " ").split()
        for block in re.findall(r"```sh\n(.*?)```", section, flags=re.DOTALL)
    ]
    (routes,) = [
        command for command in shell_blocks if command[:3] == ["pyxsd", "pipeline", "routes"]
    ]
    listed = _run_documented(routes, work, env)
    assert "ingredient-docx-standard@1" in listed.stdout
    without_origin = routes.copy()
    origin_index = without_origin.index("--allow-origin")
    del without_origin[origin_index : origin_index + 2]
    unauthorized = subprocess.run(
        [str(_installed_executable()), *without_origin[1:]],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert unauthorized.returncode == 0
    assert "release-assets" in unauthorized.stdout + unauthorized.stderr
