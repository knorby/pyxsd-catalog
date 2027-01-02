"""Adapter package structure, family-local provider modules, and entry points."""

from __future__ import annotations

import ast
import importlib
import re
import shutil
import sys
from pathlib import Path

import pytest

import pyxsd_catalog
from pyxsd.catalog import Catalog
from source_inventory import (
    declared_entry_points,
    entry_points,
    example_notices,
    family_names,
    manifests,
    root_manifests,
)

ROOT = Path(__file__).resolve().parents[2]
PACKAGE_ROOT = ROOT / "src" / "pyxsd_catalog"


def test_installed_source_is_recursive_family_manifests_only():
    package = Path(pyxsd_catalog.__file__).resolve().parent
    assert package.is_relative_to(Path(sys.prefix).resolve())
    expected = manifests(PACKAGE_ROOT)
    assert manifests(package) == expected
    assert family_names(package) == family_names(PACKAGE_ROOT)
    assert root_manifests(package) == root_manifests(PACKAGE_ROOT)
    assert not (package / "adapters").exists()
    assert not list(package.glob("**/manifests/__init__.py"))
    catalog = Catalog.discover(installed=True)
    catalog_sources = tuple(
        source for source in catalog.sources if source.startswith("installed:pyxsd-catalog:")
    )
    assert catalog_sources == tuple(
        f"installed:pyxsd-catalog:pyxsd-catalog:{item['manifest_id']}" for item in expected.values()
    )


def test_family_directories_and_example_notices():
    for root in (PACKAGE_ROOT, Path(pyxsd_catalog.__file__).resolve().parent):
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
        assert not (PACKAGE_ROOT / "manifests" / retired).exists(), retired


def _assert_package_layout(package: Path) -> None:
    for item in ("svg/adapters/binding.py", "xhtml/adapters/composition.py"):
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


@pytest.fixture
def package_copy(tmp_path: Path) -> Path:
    return shutil.copytree(
        PACKAGE_ROOT, tmp_path / "pyxsd_catalog", ignore=shutil.ignore_patterns("__pycache__")
    )


def test_source_package_layout():
    _assert_package_layout(PACKAGE_ROOT)


def test_package_layout_accepts_data_only_and_python_families(package_copy: Path):
    schema = package_copy / "foo/manifests/schema.toml"
    schema.parent.mkdir(parents=True)
    schema.write_text(
        'catalog_version = 1\nnamespace = "pyxsd-catalog"\n'
        'manifest_id = "foo/schema"\nmanifest_revision = "1"\n',
        encoding="utf-8",
    )
    _assert_package_layout(package_copy)
    (package_copy / "foo/__init__.py").touch()
    (package_copy / "foo/operations.py").write_text('"""Family operations."""\n', encoding="utf-8")
    _assert_package_layout(package_copy)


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
def test_package_layout_rejects_invalid_source(
    package_copy: Path, relative: str, contents: str, error: str
):
    path = package_copy / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents, encoding="utf-8")
    with pytest.raises(AssertionError, match=re.escape(error)):
        _assert_package_layout(package_copy)


def _module(name: str):
    return importlib.import_module(name)


def _find_spec(name: str):
    """Return the module spec, treating a missing parent package as absent."""
    try:
        return importlib.util.find_spec(name)
    except ModuleNotFoundError:
        return None


def test_flat_adapter_and_manifest_packages_are_gone():
    package_root = Path(_module("pyxsd_catalog").__file__).resolve().parent
    assert importlib.util.find_spec("pyxsd_catalog.adapters") is None
    manifest_module = _find_spec("pyxsd_catalog.manifests")
    assert manifest_module is None or manifest_module.origin is None
    assert not (package_root / "adapters").exists()
    assert not list(package_root.glob("**/manifests/__init__.py"))
    assert root_manifests(package_root) == {
        path.relative_to(package_root).as_posix()
        for path in (package_root / "manifests").glob("*.toml")
    }
    for retired in ("core.toml", "html5lib.toml", "providers.toml"):
        assert not (package_root / "manifests" / retired).exists()
    # The generic runner protocol stays shared by the family runners.
    assert importlib.util.find_spec("pyxsd_catalog.runners._protocol") is not None


def test_provider_and_binding_entry_points_resolve_through_family_modules():
    points = entry_points(ROOT)
    declared = declared_entry_points(PACKAGE_ROOT)
    assert set(points["pyxsd.providers"]) == declared["pyxsd.providers"]
    assert set(points["pyxsd.bindings"]) == declared["pyxsd.bindings"]
    package_root = Path(_module("pyxsd_catalog").__file__).resolve().parent
    families = family_names(PACKAGE_ROOT)
    for name, target in points["pyxsd.providers"].items():
        module_name, attribute = target.split(":")
        assert attribute == "provider" and name, target
        parts = module_name.split(".")
        assert parts[0] == "pyxsd_catalog" and len(parts) >= 3, target
        family = parts[1]
        assert family in families and family not in {"adapters", "manifests"}, target
        module = _module(module_name)
        assert getattr(module, attribute) is module.provider, target
        relative = Path(module.__file__).resolve().relative_to(package_root)
        assert relative.parts[0] == family and relative.parts[1] == "adapters", relative
        if relative.name == "__init__.py":
            assert len(relative.parts) == 3
        else:
            assert relative.name == f"{parts[-1]}.py", relative
    for name, target in points["pyxsd.bindings"].items():
        module_name, attribute = target.split(":")
        assert attribute == f"{name}_extensions", target
        parts = module_name.split(".")
        assert parts[0] == "pyxsd_catalog" and len(parts) >= 3, target
        family = parts[1]
        assert family in families and family not in {"adapters", "manifests"}, target
        module = _module(module_name)
        assert callable(getattr(module, attribute)), target
        relative = Path(module.__file__).resolve().relative_to(package_root)
        assert relative.parts[0] == family, relative
    assert not [
        target
        for group in ("pyxsd.providers", "pyxsd.bindings")
        for target in points[group].values()
        if target.startswith("pyxsd_catalog.adapters")
    ]


def test_html5lib_is_a_family_local_adapter_module():
    package_root = Path(_module("pyxsd_catalog").__file__).resolve().parent
    adapter = _module("pyxsd_catalog.html.adapters.html5lib")
    recovery = _module("pyxsd_catalog.html.recovery")
    assert Path(adapter.__file__).resolve().relative_to(package_root) == Path(
        "html/adapters/html5lib.py"
    )
    assert adapter.provider is adapter.Html5libProvider
    assert adapter.HTML_FORMAT.media_type == "text/html"
    assert adapter.HtmlImportIssue is recovery.HtmlImportIssue
    assert adapter.HtmlImportReport is recovery.HtmlImportReport
    assert adapter._import_html5lib is recovery._import_html5lib
    assert adapter._html5lib_version is recovery._html5lib_version
    assert set(adapter.__all__) == {
        "HTML_FORMAT",
        "Html5libProvider",
        "HtmlImportAdapter",
        "HtmlImportIssue",
        "HtmlImportReport",
        "provider",
    }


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
    assert package.PANDOC_JSON_AST_FORMAT is adapter.PANDOC_JSON_AST_FORMAT
    assert package.PANDOC_XML_AST_FORMAT is adapter.PANDOC_XML_AST_FORMAT
    assert package.PandocLimits is direct.PandocLimits
    assert package.PandocXmlValidator is adapter.PandocXmlValidator
    assert conversion._Conversion is adapter._Conversion
    assert _find_spec("pyxsd_catalog.adapters.pandoc") is None
    assert _find_spec("pyxsd_catalog.pandoc.schemas") is None


def test_svg_adapters_are_family_local_modules():
    package_root = Path(_module("pyxsd_catalog").__file__).resolve().parent
    resvg = _module("pyxsd_catalog.svg.adapters.resvg")
    xhtml = _module("pyxsd_catalog.svg.adapters.xhtml")
    assert Path(resvg.__file__).resolve().relative_to(package_root) == Path("svg/adapters/resvg.py")
    assert Path(xhtml.__file__).resolve().relative_to(package_root) == Path("svg/adapters/xhtml.py")
    assert resvg.provider is resvg.ResvgProvider
    assert resvg.ResvgTransform.__name__ == "ResvgTransform"
    assert resvg.ResvgLimits(timeout_seconds=1).timeout_seconds == 1.0
    assert resvg.PNG_FORMAT.media_type == "image/png"
    assert resvg.RESVG_VERSION == "0.51.0"
    assert xhtml.provider is xhtml.SvgXhtmlProvider
    assert xhtml.XHTML_PACKAGE_FORMAT.media_type == "application/vnd.pyxsd.xhtml-package"
    assert set(xhtml.__all__) == {
        "SvgPackageTransform",
        "SvgXhtmlProvider",
        "XHTML_PACKAGE_FORMAT",
        "provider",
    }
    for old in (
        "pyxsd_catalog.adapters.resvg",
        "pyxsd_catalog.adapters.resvg.adapter",
        "pyxsd_catalog.adapters.resvg.cli",
        "pyxsd_catalog.adapters.svg_xhtml",
        "pyxsd_catalog.adapters.svg_xhtml.adapter",
    ):
        assert _find_spec(old) is None, old


def test_svg_publication_exposes_only_document_operations_and_profile_id():
    publication = _module("pyxsd_catalog.svg.publication")
    assert set(publication.__all__) == {"PROFILE_ID", "drawing_viewport", "static_drawing"}
    for name in ("svg_rng_factory", "_SchemaStream", "drawing_from_input", "_binding_view_error"):
        assert not hasattr(publication, name), name
    tree = ast.parse(Path(publication.__file__).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            imports = (node.module or "",)
        elif isinstance(node, ast.Import):
            imports = tuple(alias.name for alias in node.names)
        else:
            continue
        assert not any(
            name == prefix or name.startswith(f"{prefix}.")
            for name in imports
            for prefix in ("pyxsd.pipeline", "pyxsd_catalog.svg.adapters")
        ), imports


def test_svg_adapters_share_the_adapter_owned_binding_check():
    name = "pyxsd_catalog.svg.adapters.binding"
    assert _find_spec(name) is not None
    binding = _module(name)
    assert binding.drawing_from_input.__module__ == name
    for adapter_name in ("resvg", "xhtml"):
        adapter = _module(f"pyxsd_catalog.svg.adapters.{adapter_name}")
        assert adapter.drawing_from_input is binding.drawing_from_input
        assert "drawing_from_input" not in adapter.__all__


def test_xhtml_resources_uses_adapter_owned_composition():
    assert _find_spec("pyxsd_catalog.xhtml.composition") is None
    composition = _module("pyxsd_catalog.xhtml.adapters.composition")
    resources = _module("pyxsd_catalog.xhtml.adapters.resources")
    assert resources.build_package is composition.build_package
    assert resources.build_package.__module__ == composition.__name__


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
    assert _find_spec("pyxsd_catalog.adapters.xrechnung_reportlab") is None
    assert _find_spec("pyxsd_catalog.runners.reportlab") is None


@pytest.mark.parametrize(
    "module_name",
    ["pyxsd_catalog.adapters.xhtml", "pyxsd_catalog.adapters.weasyprint"],
)
def test_shared_xhtml_adapters_left_the_flat_layout(module_name):
    assert _find_spec(module_name) is None
    assert _find_spec("pyxsd_catalog.runners.weasyprint") is None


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


FAMILY_MODULES_WITHOUT_OPTIONAL_RENDERERS = (
    "pyxsd_catalog.bpmn",
    "pyxsd_catalog.catalog",
    "pyxsd_catalog.citygml",
    "pyxsd_catalog.commonmark",
    "pyxsd_catalog.commonmark.adapters",
    "pyxsd_catalog.commonmark.adapters.adapter",
    "pyxsd_catalog.commonmark.ast",
    "pyxsd_catalog.html",
    "pyxsd_catalog.html.adapters",
    "pyxsd_catalog.html.adapters.html5lib",
    "pyxsd_catalog.html.recovery",
    "pyxsd_catalog.musicxml",
    "pyxsd_catalog.opendrive",
    "pyxsd_catalog.pandoc",
    "pyxsd_catalog.pandoc.adapters",
    "pyxsd_catalog.pandoc.adapters.adapter",
    "pyxsd_catalog.pandoc.adapters.conversion",
    "pyxsd_catalog.pandoc.ast",
    "pyxsd_catalog.pandoc.conversion",
    "pyxsd_catalog.pandoc.extensions",
    "pyxsd_catalog.runners",
    "pyxsd_catalog.runners._protocol",
    "pyxsd_catalog.svg",
    "pyxsd_catalog.svg.adapters",
    "pyxsd_catalog.svg.adapters.binding",
    "pyxsd_catalog.svg.adapters.resvg",
    "pyxsd_catalog.svg.adapters.xhtml",
    "pyxsd_catalog.svg.extensions",
    "pyxsd_catalog.svg.geometry",
    "pyxsd_catalog.svg.publication",
    "pyxsd_catalog.svg.references",
    "pyxsd_catalog.svg.validation",
    "pyxsd_catalog.ubl",
    "pyxsd_catalog.ubl.extensions",
    "pyxsd_catalog.ubl.invoice",
    "pyxsd_catalog.ubl.projections",
    "pyxsd_catalog.xhtml",
    "pyxsd_catalog.xhtml.adapters",
    "pyxsd_catalog.xhtml.adapters._cli",
    "pyxsd_catalog.xhtml.adapters._cli_hook",
    "pyxsd_catalog.xhtml.adapters._pdf",
    "pyxsd_catalog.xhtml.adapters.composition",
    "pyxsd_catalog.xhtml.adapters.fetch",
    "pyxsd_catalog.xhtml.adapters.resources",
    "pyxsd_catalog.xhtml.adapters.runner",
    "pyxsd_catalog.xhtml.adapters.weasyprint",
    "pyxsd_catalog.xhtml.runners",
    "pyxsd_catalog.xhtml.runners.weasyprint",
    "pyxsd_catalog.xrechnung",
    "pyxsd_catalog.xrechnung.adapters",
    "pyxsd_catalog.xrechnung.adapters.reportlab",
    "pyxsd_catalog.xrechnung.presentation",
    "pyxsd_catalog.xrechnung.runners",
    "pyxsd_catalog.xrechnung.runners.reportlab",
)


def test_family_modules_import_without_optional_renderers():
    import subprocess
    import sys

    script = (
        "import importlib, json, sys\n"
        f"for name in {FAMILY_MODULES_WITHOUT_OPTIONAL_RENDERERS!r}:\n"
        "    importlib.import_module(name)\n"
        "loaded = sorted(\n"
        "    name\n"
        "    for name in sys.modules\n"
        "    if name.split('.')[0] in {'reportlab', 'weasyprint', 'html5lib', 'mcp', 'pypdfium2', "
        "'markdown_it', 'linkify_it'}\n"
        ")\n"
        "print(json.dumps({'loaded': loaded}))\n"
    )
    completed = subprocess.run(
        [sys.executable, "-I", "-c", script],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert '"loaded": []' in completed.stdout, completed.stdout
