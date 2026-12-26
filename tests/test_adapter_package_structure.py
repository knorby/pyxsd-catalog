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
    "resvg": ("adapter", "cli"),
    "svg_xhtml": ("adapter",),
}
# Provider entry points that target one concrete family-local module each.
FAMILY_MODULES = {
    "xhtml-resources": "pyxsd_catalog.xhtml.adapters.resources",
    "weasyprint": "pyxsd_catalog.xhtml.adapters.weasyprint",
    "xrechnung-reportlab": "pyxsd_catalog.xrechnung.adapters.reportlab",
}
ENTRY_POINTS = {
    "html5lib": "pyxsd_catalog.adapters.html5lib:provider",
    "pandoc": "pyxsd_catalog.pandoc.adapters:provider",
    "resvg": "pyxsd_catalog.adapters.resvg:provider",
    "svg-xhtml": "pyxsd_catalog.adapters.svg_xhtml:provider",
    "xhtml-resources": "pyxsd_catalog.xhtml.adapters.resources:provider",
    "weasyprint": "pyxsd_catalog.xhtml.adapters.weasyprint:provider",
    "xrechnung-reportlab": "pyxsd_catalog.xrechnung.adapters.reportlab:provider",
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
    for name, target in ENTRY_POINTS.items():
        module_name, attribute = target.split(":")
        package = _module(module_name)
        assert getattr(package, attribute) is package.provider
        if name in FAMILY_MODULES:
            # A family-local provider is one concrete adapter module that
            # owns discovery, transports, and invocation; no flat package
            # re-exports it.
            assert module_name == FAMILY_MODULES[name]
            assert Path(package.__file__).resolve().name == f"{module_name.rpartition('.')[2]}.py"
            continue
        if name == "pandoc":
            # The Pandoc provider is family-local under pandoc/adapters/.
            assert module_name == "pyxsd_catalog.pandoc.adapters"
            assert Path(package.__file__).resolve().name == "__init__.py"
            assert Path(package.__file__).resolve().parent.name == "adapters"
            assert not (ADAPTERS / "pandoc").exists()
            adapter = _module("pyxsd_catalog.pandoc.adapters.adapter")
            _module("pyxsd_catalog.pandoc.adapters.conversion")
            assert package.provider is adapter.provider
            assert getattr(package, attribute) is adapter.provider
            continue
        adapter = _module(f"{module_name}.adapter")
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
    package = _module("pyxsd_catalog.pandoc.adapters")
    adapter = _module("pyxsd_catalog.pandoc.adapters.adapter")
    conversion = _module("pyxsd_catalog.pandoc.adapters.conversion")
    direct = _module("pyxsd_catalog.pandoc.conversion")
    assert package.provider is adapter.provider
    assert package.PandocProvider is adapter.PandocProvider
    assert package.PandocImportAdapter is adapter.PandocImportAdapter
    assert package.PandocExportAdapter is adapter.PandocExportAdapter
    assert package.PandocJsonToXmlAdapter is adapter.PandocJsonToXmlAdapter
    assert package.PandocXmlToJsonAdapter is adapter.PandocXmlToJsonAdapter
    assert package.PANDOC_AST_FORMAT is adapter.PANDOC_AST_FORMAT
    assert package.PANDOC_XML_AST_FORMAT is adapter.PANDOC_XML_AST_FORMAT
    assert package.PandocLimits is direct.PandocLimits
    assert package.PandocXmlValidator is adapter.PandocXmlValidator
    assert conversion._Conversion is adapter._Conversion
    assert importlib.util.find_spec("pyxsd_catalog.adapters.pandoc") is None
    assert importlib.util.find_spec("pyxsd_catalog.pandoc.schemas") is None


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


def test_xrechnung_reportlab_is_a_family_local_adapter_and_runner():
    adapter = _module("pyxsd_catalog.xrechnung.adapters.reportlab")
    presentation = _module("pyxsd_catalog.xrechnung.presentation")
    runner = _module("pyxsd_catalog.xrechnung.runners.reportlab")
    projections = _module("pyxsd_catalog.ubl.projections")
    package_root = Path(_module("pyxsd_catalog").__file__).resolve().parent
    assert Path(adapter.__file__).resolve().relative_to(package_root) == Path(
        "xrechnung/adapters/reportlab.py"
    )
    assert Path(runner.__file__).resolve().relative_to(package_root) == Path(
        "xrechnung/runners/reportlab.py"
    )
    assert adapter.provider is adapter.ReportLabProvider
    assert adapter._load_reportlab is presentation._load_reportlab
    assert adapter._render_facts_pdf_bytes is presentation._render_facts_pdf_bytes
    assert adapter._Renderer is presentation._Renderer
    assert adapter.invoice_facts is projections.invoice_facts
    assert adapter.selected_invoice_facts is projections.selected_invoice_facts
    assert runner.__name__ == adapter._RUNNER_MODULE
    assert runner.render_facts_pdf_bytes is presentation.render_facts_pdf_bytes
    assert runner._load_reportlab is presentation._load_reportlab
    assert set(adapter.__all__) == {
        "ReportLabProvider",
        "ReportLabRunnerTransform",
        "ReportLabTransform",
        "provider",
    }
    assert importlib.util.find_spec("pyxsd_catalog.adapters.xrechnung_reportlab") is None
    assert importlib.util.find_spec("pyxsd_catalog.runners.reportlab") is None


@pytest.mark.parametrize(
    "module_name",
    ["pyxsd_catalog.adapters.xhtml", "pyxsd_catalog.adapters.weasyprint"],
)
def test_shared_xhtml_adapters_left_the_flat_layout(module_name):
    assert importlib.util.find_spec(module_name) is None
    assert importlib.util.find_spec("pyxsd_catalog.runners.weasyprint") is None


@pytest.mark.parametrize(
    "module_name",
    [
        "pyxsd_catalog.xhtml.adapters.runner",
        "pyxsd_catalog.xrechnung.adapters.reportlab",
    ],
)
def test_runner_package_root_points_at_the_import_root(module_name):
    catalog = _module("pyxsd_catalog")
    runner = _module(module_name)
    expected = Path(catalog.__file__).resolve().parents[1]
    assert runner._runner_package_root().resolve() == expected
