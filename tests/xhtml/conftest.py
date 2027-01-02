"""Shared fixtures for the shared XHTML family tests.

The unit tests run over transport doubles; the real-renderer tests fail hard
when WeasyPrint or its CLI is missing rather than skipping, because the real
output is the proof that no broken or blank PDF is ever published.
"""

from __future__ import annotations

import importlib.util
import shutil
import sys
from pathlib import Path

import pytest

from pyxsd.catalog import (
    Catalog,
    CatalogResourcePolicy,
    FetchMode,
    ResourceCache,
    VerifiedResourceStore,
)
from pyxsd.pipeline import Pipeline
from pyxsd.providers import ProviderRegistry
from pyxsd.remote import RemoteResourcePolicy

NS = "catalog:pyxsd-catalog"
PUBLICATION_SOURCE = "installed:pyxsd-catalog:pyxsd-catalog:xhtml/transforms/xhtml-resources"


@pytest.fixture(scope="session")
def catalog() -> Catalog:
    """The installed catalog, discovered through its single entry point."""
    discovered = Catalog.discover()
    assert PUBLICATION_SOURCE in discovered.sources, "installed catalog lacks the XHTML records"
    return discovered


@pytest.fixture(scope="session")
def renderer_python() -> str:
    """This interpreter, which must carry the WeasyPrint extra."""
    assert importlib.util.find_spec("weasyprint") is not None, (
        "the real XHTML publication proof needs the WeasyPrint extra in the test environment "
        "(missing: weasyprint); rerun with 'pyxsd-catalog[weasyprint]' installed"
    )
    assert Path(sys.executable).is_absolute()
    return sys.executable


@pytest.fixture(scope="session")
def real_weasyprint_cli() -> str:
    """The WeasyPrint CLI of the test environment."""
    found = shutil.which("weasyprint") or str(Path(sys.executable).with_name("weasyprint"))
    assert Path(found).is_file(), (
        "the real confined CLI proof needs the weasyprint executable on PATH or beside the "
        "test interpreter; rerun the catalog suite in the provisioned environment"
    )
    return str(Path(found).resolve())


@pytest.fixture
def pipeline(catalog: Catalog, tmp_path: Path) -> Pipeline:
    """An offline pipeline over the installed catalog and an empty verified store."""
    policy = CatalogResourcePolicy(
        catalog,
        RemoteResourcePolicy(),
        store=VerifiedResourceStore(ResourceCache(tmp_path / "cache")),
        fetch_mode=FetchMode.OFFLINE,
    )
    return Pipeline(
        catalog=catalog, providers=ProviderRegistry(catalog=catalog), resource_policy=policy
    )
