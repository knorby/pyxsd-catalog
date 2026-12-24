"""Adapter package structure, compatibility re-exports, and entry points."""

from __future__ import annotations

import importlib
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ADAPTERS = ROOT / "src" / "pyxsd_catalog" / "adapters"
PACKAGES = {
    "html5lib": ("adapter",),
    "pandoc": ("adapter", "conversion"),
    "resvg": ("adapter", "cli"),
    "svg_xhtml": ("adapter",),
    "weasyprint": ("adapter", "fetch", "runner"),
    "xhtml": ("adapter", "composition"),
    "xrechnung_reportlab": ("adapter", "binding", "runner"),
}
ENTRY_POINTS = {
    "html5lib": "pyxsd_catalog.adapters.html5lib:provider",
    "pandoc": "pyxsd_catalog.adapters.pandoc:provider",
    "resvg": "pyxsd_catalog.adapters.resvg:provider",
    "svg-xhtml": "pyxsd_catalog.adapters.svg_xhtml:provider",
    "xhtml-resources": "pyxsd_catalog.adapters.xhtml:provider",
    "weasyprint": "pyxsd_catalog.adapters.weasyprint:provider",
    "xrechnung-reportlab": "pyxsd_catalog.adapters.xrechnung_reportlab:provider",
}


def _module(name: str):
    return importlib.import_module(name)


@pytest.mark.parametrize(("name", "modules"), PACKAGES.items())
def test_adapter_is_a_package_with_named_concrete_modules(name, modules):
    package = _module(f"pyxsd_catalog.adapters.{name}")
    path = Path(package.__file__).resolve()
    assert path.name == "__init__.py"
    assert path.parent.name == name
    assert not (ADAPTERS / f"{name}.py").exists()
    for submodule in modules:
        module = _module(f"pyxsd_catalog.adapters.{name}.{submodule}")
        assert Path(module.__file__).resolve().name == f"{submodule}.py"


def test_provider_entry_points_resolve_through_package_and_adapter():
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert config["project"]["entry-points"]["pyxsd.providers"] == ENTRY_POINTS
    for target in ENTRY_POINTS.values():
        module_name, attribute = target.split(":")
        package = _module(module_name)
        adapter = _module(f"{module_name}.adapter")
        assert getattr(package, attribute) is package.provider
        assert package.provider is adapter.provider
        assert getattr(package, attribute) is adapter.provider


def test_html5lib_package_reexports_adapter_and_report_interface():
    package = _module("pyxsd_catalog.adapters.html5lib")
    adapter = _module("pyxsd_catalog.adapters.html5lib.adapter")
    recovery = _module("pyxsd_catalog.html.recovery")
    assert package.provider is adapter.provider
    assert package.Html5libProvider is adapter.Html5libProvider
    assert package.HtmlImportAdapter is adapter.HtmlImportAdapter
    assert package.HTML_FORMAT is adapter.HTML_FORMAT
    assert package.HtmlImportIssue is recovery.HtmlImportIssue
    assert package.HtmlImportReport is recovery.HtmlImportReport
    assert package._import_html5lib is recovery._import_html5lib
    assert package._html5lib_version is recovery._html5lib_version


def test_pandoc_package_reexports_provider_adapters_and_conversion_types():
    package = _module("pyxsd_catalog.adapters.pandoc")
    adapter = _module("pyxsd_catalog.adapters.pandoc.adapter")
    conversion = _module("pyxsd_catalog.adapters.pandoc.conversion")
    direct = _module("pyxsd_catalog.pandoc.conversion")
    assert package.provider is adapter.provider
    assert package.PandocProvider is adapter.PandocProvider
    assert package.PandocImportAdapter is adapter.PandocImportAdapter
    assert package.PandocExportAdapter is adapter.PandocExportAdapter
    assert package.PANDOC_AST_FORMAT is adapter.PANDOC_AST_FORMAT
    assert package.PANDOC_XML_AST_FORMAT is adapter.PANDOC_XML_AST_FORMAT
    assert package.PandocLimits is direct.PandocLimits
    assert package.PandocXmlValidator is adapter.PandocXmlValidator
    assert conversion._Conversion is adapter._Conversion


def test_weasyprint_package_reexports_transports_fetcher_and_runner_interface():
    package = _module("pyxsd_catalog.adapters.weasyprint")
    adapter = _module("pyxsd_catalog.adapters.weasyprint.adapter")
    fetch = _module("pyxsd_catalog.adapters.weasyprint.fetch")
    runner = _module("pyxsd_catalog.adapters.weasyprint.runner")
    public_runner = _module("pyxsd_catalog.runners.weasyprint")
    assert package.provider is adapter.provider
    assert package.WeasyPrintProvider is adapter.WeasyPrintProvider
    assert package.WeasyPrintTransform is adapter.WeasyPrintTransform
    assert package.WeasyPrintCliTransform is adapter.WeasyPrintCliTransform
    assert package.WeasyPrintRunnerTransform is runner.WeasyPrintRunnerTransform
    assert package.PolicyUrlFetcher is fetch.PolicyUrlFetcher
    assert package._load_renderer is adapter._load_renderer
    assert package._StopRendering is adapter._StopRendering
    assert public_runner.PolicyUrlFetcher is fetch.PolicyUrlFetcher
    assert public_runner._load_renderer is adapter._load_renderer
    assert public_runner._StopRendering is adapter._StopRendering


def test_resvg_package_reexports_provider_transform_limits_and_png_format():
    package = _module("pyxsd_catalog.adapters.resvg")
    adapter = _module("pyxsd_catalog.adapters.resvg.adapter")
    cli = _module("pyxsd_catalog.adapters.resvg.cli")
    assert package.provider is adapter.provider
    assert package.ResvgProvider is adapter.ResvgProvider
    assert package.ResvgTransform is adapter.ResvgTransform
    assert package.ResvgLimits is adapter.ResvgLimits
    assert package.PNG_FORMAT is adapter.PNG_FORMAT
    assert cli.RESVG_VERSION == "0.51.0"


def test_svg_xhtml_package_reexports_provider_transform_and_format():
    package = _module("pyxsd_catalog.adapters.svg_xhtml")
    adapter = _module("pyxsd_catalog.adapters.svg_xhtml.adapter")
    assert package.provider is adapter.provider
    assert package.SvgXhtmlProvider is adapter.SvgXhtmlProvider
    assert package.SvgPackageTransform is adapter.SvgPackageTransform
    assert package.XHTML_PACKAGE_FORMAT is adapter.XHTML_PACKAGE_FORMAT
    assert set(package.__all__) == {
        "SvgPackageTransform",
        "SvgXhtmlProvider",
        "XHTML_PACKAGE_FORMAT",
        "provider",
    }


def test_xhtml_package_reexports_provider_transforms_and_composition_types():
    package = _module("pyxsd_catalog.adapters.xhtml")
    adapter = _module("pyxsd_catalog.adapters.xhtml.adapter")
    composition = _module("pyxsd_catalog.adapters.xhtml.composition")
    assert package.provider is adapter.provider
    assert package.XhtmlResourcesProvider is adapter.XhtmlResourcesProvider
    assert package.XhtmlResourcesTransform is adapter.XhtmlResourcesTransform
    assert package.XhtmlPackageTransform is adapter.XhtmlPackageTransform
    assert package._LEGACY_PACKAGE_FORMAT is composition._LEGACY_PACKAGE_FORMAT
    assert package._PACKAGE_FORMAT is composition._PACKAGE_FORMAT


def test_xrechnung_reportlab_package_reexports_transforms_binding_and_compat():
    package = _module("pyxsd_catalog.adapters.xrechnung_reportlab")
    adapter = _module("pyxsd_catalog.adapters.xrechnung_reportlab.adapter")
    binding = _module("pyxsd_catalog.adapters.xrechnung_reportlab.binding")
    runner = _module("pyxsd_catalog.adapters.xrechnung_reportlab.runner")
    presentation = _module("pyxsd_catalog.xrechnung.reportlab")
    projections = _module("pyxsd_catalog.ubl.projections")
    invoice = _module("pyxsd_catalog.ubl.invoice")
    assert package.provider is adapter.provider
    assert package.ReportLabProvider is adapter.ReportLabProvider
    assert package.ReportLabTransform is adapter.ReportLabTransform
    assert package.ReportLabRunnerTransform is runner.ReportLabRunnerTransform
    assert package._load_reportlab is presentation._load_reportlab
    assert package._load_reportlab is adapter._load_reportlab
    assert package._Renderer is presentation._Renderer
    assert package._invoice_facts is projections.invoice_facts
    assert package._mapping is invoice._mapping
    assert package._elements is invoice._elements
    assert package.money is presentation.money
    assert package.percent is presentation.percent
    assert package.render_pdf_bytes is presentation.render_pdf_bytes
    assert package.render_facts_pdf_bytes is presentation.render_facts_pdf_bytes
    assert package._bind_document is binding._bind_document
    assert package._bound_document is binding._bound_document


@pytest.mark.parametrize(
    "module_name",
    [
        "pyxsd_catalog.adapters.weasyprint.runner",
        "pyxsd_catalog.adapters.xrechnung_reportlab.runner",
    ],
)
def test_runner_package_root_points_at_the_import_root(module_name):
    catalog = _module("pyxsd_catalog")
    runner = _module(module_name)
    expected = Path(catalog.__file__).resolve().parents[1]
    assert runner._runner_package_root().resolve() == expected
