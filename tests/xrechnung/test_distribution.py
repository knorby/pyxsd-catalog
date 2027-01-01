"""Distribution metadata for the XRechnung family: backend extras and entry points.

Reads the installed ``pyxsd-catalog`` distribution metadata and the source
``pyproject.toml``: extras name installable Python backends only, the ReportLab
provider entry point targets the family-local adapter, and the base
distribution stays importable and discoverable without any optional backend.
"""

from __future__ import annotations

import importlib.metadata as metadata
import json
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from pyxsd.catalog import Catalog
from pyxsd.providers import ProviderRegistry
from pyxsd_catalog.release import SUPPORTED_CORE_RANGE
from pyxsd_catalog.xrechnung.adapters import reportlab as rl
from source_inventory import root_manifests
from xrechnung.conftest import REPORTLAB_PROVIDER

ROOT = Path(__file__).resolve().parents[2]
BACKENDS = {
    "html5lib": ["html5lib>=1.1"],
    "markdown-it": ["markdown-it-py>=4,<5", "linkify-it-py>=1,<3"],
    "numpy": ["numpy>=2,<3"],
    "reportlab": ["reportlab>=5,<6"],
    "scipy": ["scipy>=1.14,<2"],
    "tinycss2": ["tinycss2>=1.5.1,<2"],
    "weasyprint": ["weasyprint>=70,<71"],
}
REQUIRES = [
    "pyxsd<2,>=1.6",
    "html5lib>=1.1; extra == 'html5lib'",
    "linkify-it-py<3,>=1; extra == 'markdown-it'",
    "markdown-it-py<5,>=4; extra == 'markdown-it'",
    "numpy<3,>=2; extra == 'numpy'",
    "reportlab<6,>=5; extra == 'reportlab'",
    "scipy<2,>=1.14; extra == 'scipy'",
    "tinycss2<2,>=1.5.1; extra == 'tinycss2'",
    "weasyprint<71,>=70; extra == 'weasyprint'",
]


def own_points(group: str) -> dict[str, str]:
    return {
        point.name: point.value
        for point in metadata.entry_points(group=group)
        if point.dist is not None and point.dist.name == "pyxsd-catalog"
    }


def test_extras_name_backends_only():
    dist = metadata.distribution("pyxsd-catalog")
    extras = dist.metadata.get_all("Provides-Extra") or []
    requires = dist.metadata.get_all("Requires-Dist") or []
    assert sorted(extras) == sorted(BACKENDS)
    assert sorted(requires) == sorted(REQUIRES)
    assert all(f"extra == '{name}'" in " ".join(requires) for name in BACKENDS)
    assert "extra == 'xrechnung'" not in " ".join(requires)


def test_optional_dependencies_declare_no_vocabulary_or_tool_extra():
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert config["project"]["dependencies"] == [f"pyxsd{SUPPORTED_CORE_RANGE}"]
    assert config["project"]["optional-dependencies"] == BACKENDS
    assert "xrechnung" not in config["project"]["optional-dependencies"]
    assert not {"pandoc", "resvg", "svg", "ubl", "pdf", "xhtml"} & set(
        config["project"]["optional-dependencies"]
    )


def test_provider_entry_point_targets_the_family_local_adapter(catalog: Catalog):
    providers = own_points("pyxsd.providers")
    assert providers["xrechnung-reportlab"] == "pyxsd_catalog.xrechnung.adapters.reportlab:provider"
    assert not [value for value in providers.values() if "xrechnung_reportlab" in value]
    assert own_points("pyxsd.catalog") == {"pyxsd-catalog": "pyxsd_catalog.catalog:source"}
    bindings = own_points("pyxsd.bindings")
    assert "xrechnung" not in bindings
    assert bindings["ubl"] == "pyxsd_catalog.ubl.extensions:ubl_extensions"

    record = catalog.get(REPORTLAB_PROVIDER)
    assert record.entry_point in providers
    (point,) = [
        point
        for point in metadata.entry_points(group="pyxsd.providers", name=record.entry_point)
        if point.dist is not None and point.dist.name == record.distribution
    ]
    assert point.load() is rl.provider
    registry = ProviderRegistry(catalog=catalog)
    assert record.entry_point in [entry.name for entry in registry.discover()]


def test_pyproject_entry_points_match_the_installed_metadata():
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    points = config["project"]["entry-points"]
    assert points["pyxsd.catalog"] == {"pyxsd-catalog": "pyxsd_catalog.catalog:source"}
    assert (
        points["pyxsd.providers"]["xrechnung-reportlab"]
        == "pyxsd_catalog.xrechnung.adapters.reportlab:provider"
    )
    assert "xrechnung" not in points["pyxsd.providers"]
    assert "xrechnung" not in points["pyxsd.bindings"]


def test_wheel_build_config_ships_the_whole_family_package():
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    wheel = config["tool"]["hatch"]["build"]["targets"]["wheel"]
    # No transitional exclusion remains: every family ships its own manifests
    # and assets, and the flat packages are gone from the source tree.
    assert wheel == {"packages": ["src/pyxsd_catalog"]}
    source = ROOT / "src" / "pyxsd_catalog"
    assert root_manifests(source)
    assert not list(source.glob("**/manifests/__init__.py"))
    assert not (source / "adapters").exists()


def test_base_distribution_imports_and_discovers_without_any_backend(tmp_path):
    code = """
import importlib, json, socket, sys
from pyxsd import HttpClientTransport
from pyxsd.catalog import Catalog, resolve_formula
from pyxsd.providers import ProviderRegistry

optional = ("reportlab", "weasyprint", "html5lib")


class Blocker:
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split(".")[0] in optional:
            raise AssertionError("optional backend imported: " + fullname)
        return None


sys.meta_path.insert(0, Blocker())


def deny(*args, **kwargs):
    raise AssertionError("network access attempted")


HttpClientTransport.fetch = deny
socket.getaddrinfo = deny
for name in (
    "pyxsd_catalog",
    "pyxsd_catalog.catalog",
    "pyxsd_catalog.xrechnung",
    "pyxsd_catalog.xrechnung.adapters.reportlab",
    "pyxsd_catalog.xrechnung.runners.reportlab",
    "pyxsd_catalog.xrechnung.presentation",
):
    importlib.import_module(name)
catalog = Catalog.discover()
resolved = resolve_formula(catalog, "catalog:pyxsd-catalog/formula/xrechnung-invoice-pdf@1")
registry = ProviderRegistry(catalog=catalog)
names = sorted(entry.name for entry in registry.discover())
loaded = sorted(name for name in sys.modules if name.split(".")[0] in optional)
print(json.dumps({"profile": str(resolved.profile.id), "providers": names, "loaded": loaded}))
"""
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
    assert payload["profile"] == "catalog:pyxsd-catalog/profile/xrechnung-invoice@1"
    assert "xrechnung-reportlab" in payload["providers"]
    assert payload["loaded"] == []


@pytest.mark.parametrize(
    "module", ["pyxsd_catalog.xrechnung.schemas", "pyxsd_catalog.xrechnung.reportlab"]
)
def test_deleted_family_modules_are_not_importable(module):
    with pytest.raises(ModuleNotFoundError):
        __import__(module)
