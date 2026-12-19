"""Keep catalog-owned provider, resource, and recipe documentation accurate."""

import tomllib
from dataclasses import fields
from importlib import import_module
from importlib.metadata import distribution
from importlib.resources import files
from pathlib import Path

import pytest

from pyxsd_catalog.adapters.pandoc import PandocLimits

README = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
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
