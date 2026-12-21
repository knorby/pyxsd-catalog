"""Enforce the public core import boundary for runtime and typing code."""

import ast
from importlib import import_module
from pathlib import Path

import pytest

from test_core_wheel_xhtml import core_imports

CATALOG_PACKAGE = Path(__file__).resolve().parents[2] / "src" / "pyxsd_catalog"
SUPPORTED_CORE_MODULES = {
    "pyxsd",
    "pyxsd.catalog",
    "pyxsd.formats.xhtml",
    "pyxsd.locations",
    "pyxsd.pipeline.adapters",
    "pyxsd.pipeline.documents",
    "pyxsd.pipeline.errors",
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
    "pyxsd.xslt",
}


def assert_public_imports(source: str, filename: str) -> None:
    for module, names in core_imports(source, filename):
        assert module in SUPPORTED_CORE_MODULES, f"{filename}: unsupported module {module}"
        missing = set(names).difference(import_module(module).__all__)
        assert not missing, f"{filename}: non-public names in {module}: {sorted(missing)}"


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
        ("if TYPE_CHECKING:\n    from pyxsd.xdm.nodes import XdmNode", "unsupported module"),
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
