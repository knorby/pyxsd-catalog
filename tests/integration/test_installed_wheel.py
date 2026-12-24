"""Discover installed records and preflight without either source checkout."""

import subprocess
import sys
from importlib.resources import files

import pytest

from candidate_wheels import candidate_wheels
from pyxsd.catalog import CatalogCompatibilityError, CatalogDefinitionError, ManifestReader


def test_manifest_reader_reports_invalid_official_manifest():
    data = files("pyxsd_catalog.manifests").joinpath("core.toml").read_bytes()
    source_id = "catalog:pyxsd.official"
    with pytest.raises(CatalogDefinitionError) as caught:
        ManifestReader.read(data + b'unexpected = "value"\n', source_id=source_id)
    assert caught.value.pointer == "/unexpected"
    with pytest.raises(CatalogCompatibilityError, match=r"at /catalog_version$"):
        ManifestReader.read(
            data.replace(b"catalog_version = 1", b"catalog_version = 3", 1), source_id=source_id
        )


def test_installed_wheel_discovery_and_preflight(tmp_path):
    core, catalog = candidate_wheels()
    venv = tmp_path / "installed"

    def run(*argv):
        completed = subprocess.run(
            argv, cwd=tmp_path, capture_output=True, text=True, timeout=120, check=False
        )
        assert completed.returncode == 0, completed.stdout + completed.stderr

    run("uv", "--no-config", "venv", "--python", sys.executable, str(venv))
    python = str(venv / "bin" / "python")
    run("uv", "--no-config", "pip", "install", "--python", python, str(core), str(catalog))
    run(
        python,
        "-I",
        "-c",
        """
import sys
from pathlib import Path
from importlib.util import find_spec

import pyxsd
import pyxsd_catalog
from pyxsd.catalog import Catalog, FormulaPreflight, ResourceCache, VerifiedResourceStore

for package in (pyxsd, pyxsd_catalog):
    assert Path(package.__file__).resolve().is_relative_to(Path(sys.prefix))
optional = {"html5lib", "reportlab", "weasyprint"}
assert all(find_spec(name) is None for name in optional)
catalog = Catalog.discover()
names = [
    "bpmn", "citygml", "core", "formats", "formulas", "html5lib", "musicxml", "opendrive",
    "pandoc-extensions", "pandoc-xml", "pandoc", "profiles", "providers", "svg-publication", "svg",
    "transforms", "ubl-extensions", "ubl-methods", "ubl", "xhtml-publication", "xrechnung",
]
assert catalog.sources == tuple(f"installed:pyxsd-catalog:official:{name}.toml" for name in names)
assert not catalog.aliases
assert not any(name.startswith("pyxsd.providers") for name in sys.modules)
assert not any(name.startswith("pyxsd_catalog.adapters") for name in sys.modules)

from pyxsd.providers import ProviderRegistry

preflight = FormulaPreflight(
    catalog,
    VerifiedResourceStore(ResourceCache(Path("cache"))),
    providers=ProviderRegistry(catalog=catalog),
)
formula = "catalog:pyxsd.official/formula/xhtml-pdf@1"
requirement = "catalog:pyxsd.official/requirement/weasyprint-python@1"
declared = preflight.describe(formula)
assert requirement in {str(item.requirement_id) for item in declared.candidates}
assert not any(name.startswith("pyxsd_catalog.adapters") for name in sys.modules)
checked = preflight.check(formula, transport="in-process")
(provider,) = checked.providers
assert provider.provider_id == "catalog:pyxsd.official/provider/weasyprint@adapter-1"
assert provider.state == "incompatible", provider
assert "WeasyPrint and its native libraries" in provider.evidence
assert checked.modes and all(mode.state == "blocked" for mode in checked.modes)
assert optional.isdisjoint(sys.modules)
""",
    )
