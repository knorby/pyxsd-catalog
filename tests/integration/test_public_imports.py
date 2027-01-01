"""Enforce the public core import boundary for runtime and typing code.

The boundary is checked against the installed core wheel: every ``pyxsd``
module the catalog imports must be a supported public module of the installed
``pyxsd`` distribution, and every imported name must be exported by it.
"""

import ast
import sys
from importlib import import_module
from pathlib import Path

import pytest

import pyxsd

ROOT = Path(__file__).resolve().parents[2]
CATALOG_PACKAGE = ROOT / "src" / "pyxsd_catalog"
SUPPORTED_CORE_MODULES = {
    "pyxsd",
    "pyxsd.catalog",
    "pyxsd.css",
    "pyxsd.formats.xhtml",
    "pyxsd.locations",
    "pyxsd.nodes",
    "pyxsd.pipeline",
    "pyxsd.pipeline.adapters",
    "pyxsd.pipeline.documents",
    "pyxsd.pipeline.errors",
    "pyxsd.pipeline.native",
    "pyxsd.pipeline.providers",
    "pyxsd.pipeline.resources",
    "pyxsd.pipeline.values",
    "pyxsd.providers",
    "pyxsd.providers.local",
    "pyxsd.relaxng",
    "pyxsd.resource_policy",
    "pyxsd.schemaless",
    "pyxsd.source_spans",
    "pyxsd.xdm",
    "pyxsd.xlink",
    "pyxsd.xslt",
}
# Core modules that declare no ``__all__``; only these public helpers are used.
SUPPORTED_CORE_MODULE_SYMBOLS = {
    "pyxsd.dict_export": frozenset({"bound_to_dict"}),
    "pyxsd.validation": frozenset({"IssueSeverity", "ValidationIssue", "ValidationReport"}),
}


def core_imports(source: str, filename: str) -> list[tuple[str, tuple[str, ...]]]:
    """Return every ``pyxsd`` module that ``source`` imports with its names."""
    imports = []
    for node in ast.walk(ast.parse(source, filename=filename)):
        if isinstance(node, ast.Import):
            imports.extend((alias.name, ()) for alias in node.names)
        if isinstance(node, ast.ImportFrom) and node.module:
            imports.append((node.module, tuple(alias.name for alias in node.names)))
    return [(module, names) for module, names in imports if module.partition(".")[0] == "pyxsd"]


def assert_public_imports(source: str, filename: str) -> None:
    for module, names in core_imports(source, filename):
        supported = module in SUPPORTED_CORE_MODULES or module in SUPPORTED_CORE_MODULE_SYMBOLS
        assert supported, f"{filename}: unsupported module {module}"
        imported = import_module(module)
        allowed = (
            imported.__all__
            if hasattr(imported, "__all__")
            else SUPPORTED_CORE_MODULE_SYMBOLS[module]
        )
        missing = set(names).difference(allowed)
        absent = [name for name in allowed if not hasattr(imported, name)]
        assert not missing and not absent, (
            f"{filename}: non-public names in {module}: {sorted(missing or absent)}"
        )


def test_the_installed_core_wheel_is_the_import_boundary():
    assert Path(pyxsd.__file__).resolve().is_relative_to(Path(sys.prefix)), pyxsd.__file__
    assert SUPPORTED_CORE_MODULES or SUPPORTED_CORE_MODULE_SYMBOLS
    assert SUPPORTED_CORE_MODULES.isdisjoint(SUPPORTED_CORE_MODULE_SYMBOLS)


def test_catalog_package_uses_only_supported_core_imports():
    sources = sorted(CATALOG_PACKAGE.rglob("*.py"))
    assert sources, "catalog sources are missing"
    for path in sources:
        assert_public_imports(
            path.read_text(encoding="utf-8"), str(path.relative_to(CATALOG_PACKAGE))
        )


@pytest.mark.parametrize(
    ("source", "violation"),
    [
        ("import pyxsd.xdm.nodes", "unsupported module"),
        ("from pyxsd.catalog import records", "non-public names"),
        ("from pyxsd.css import not_a_public_helper", "non-public names"),
        ("if TYPE_CHECKING:\n    from pyxsd.xdm.nodes import XdmNode", "unsupported module"),
        ("from pyxsd.pipeline.native import NotAValidator", "non-public names"),
        ("from pyxsd.validation import NotAnIssueClass", "non-public names"),
        ("from pyxsd.dict_export import not_a_public_helper", "non-public names"),
    ],
)
def test_guard_rejects_private_module_and_symbol_imports(source, violation):
    with pytest.raises(AssertionError, match=violation):
        assert_public_imports(source, "synthetic.py")


def test_catalog_tests_do_not_depend_on_the_core_test_package():
    tests = Path(__file__).resolve().parents[1]
    for path in tests.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                assert (node.module or "").partition(".")[0] != "tests", path
            elif isinstance(node, ast.Import):
                assert all(alias.name.partition(".")[0] != "tests" for alias in node.names), path
