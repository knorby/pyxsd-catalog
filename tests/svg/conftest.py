"""Shared fixtures and constants for installed SVG publication tests.

The real renderer tests fail hard when resvg 0.51.0, its OS confinement, or
WeasyPrint is missing: they are the proof that real output changes with the
drawing and that broken assets never publish a blank artifact. Route tests
run over the installed catalog and the verified W3C archive cache fetched
explicitly once per session.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from pyxsd.catalog import (
    Catalog,
    CatalogResourcePolicy,
    ExtensionGrant,
    FetchMode,
    ResourceCache,
    ResourceLimits,
    VerifiedResourceStore,
)
from pyxsd.pipeline import DocumentProvenance, FormatRef, Pipeline, PipelineDocument, SourceRef
from pyxsd.providers import ProviderRegistry
from pyxsd.remote import RemoteResourcePolicy
from pyxsd.xdm import XdmDocument

NAMESPACE = "pyxsd-catalog"
NS = f"catalog:{NAMESPACE}"
SCHEMA_ID = f"{NS}/schema/svg-tiny-1.2@1"
RESOURCE_ID = f"{NS}/resource/svg-tiny-1.2@2008-12-22"
COLLECTION_KEY = f"{NAMESPACE}:svg@1"
ENTRY_VALUE = "pyxsd_catalog.svg.extensions:svg_extensions"
SVG_FORMAT_ID = f"{NS}/format/svg@1"
PNG_FORMAT_ID = f"{NS}/format/png@1"
PDF_FORMAT_ID = f"{NS}/format/pdf@1"
XHTML_FORMAT_ID = f"{NS}/format/xhtml@1"
XHTML_PACKAGE_FORMAT_ID = f"{NS}/format/xhtml-package@1"
PROFILE_ID = f"{NS}/profile/svg-tiny-1.2@1"
DATA_REQUIREMENT_ID = f"{NS}/requirement/svg-tiny-1.2@1"
CLI_REQUIREMENT_ID = f"{NS}/requirement/resvg-cli@1"
RESVG_PROVIDER_ID = f"{NS}/provider/resvg@1"
SVG_XHTML_PROVIDER_ID = f"{NS}/provider/svg-xhtml@1"
WEASY_PROVIDER_ID = f"{NS}/provider/weasyprint@1"
XHTML_RESOURCES_PROVIDER_ID = f"{NS}/provider/xhtml-resources@1"
SVG_PNG_TRANSFORM_ID = f"{NS}/transform/svg-png-resvg@1"
SVG_XHTML_TRANSFORM_ID = f"{NS}/transform/svg-xhtml-package@1"
XHTML_PDF_TRANSFORM_ID = f"{NS}/transform/xhtml-pdf@1"
XHTML_RESOURCES_TRANSFORM_ID = f"{NS}/transform/xhtml-resources@1"
XRECHNUNG_XHTML_PACKAGE_TRANSFORM_ID = f"{NS}/transform/xrechnung-invoice-xhtml-package@1"
SVG_PNG_FORMULA_ID = f"{NS}/formula/svg-png@1"
SVG_PDF_FORMULA_ID = f"{NS}/formula/svg-pdf@1"
PUBLICATION_SOURCE = "installed:pyxsd-catalog:pyxsd-catalog:svg/publication"

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
TESTED_RESVG_RELEASE = "0.51.0"
SOURCE_BYTES = 80 * 1024 * 1024

SVG_FORMAT = FormatRef("image/svg+xml", catalog_id=SVG_FORMAT_ID, representation="xdm-document")
PNG_FORMAT = FormatRef("image/png", catalog_id=PNG_FORMAT_ID, representation="binary")
PDF_FORMAT = FormatRef("application/pdf", catalog_id=PDF_FORMAT_ID, representation="binary")
XHTML_FORMAT = FormatRef(
    "application/xhtml+xml", catalog_id=XHTML_FORMAT_ID, representation="xdm-document"
)
XHTML_PACKAGE_FORMAT = FormatRef(
    "application/vnd.pyxsd.xhtml-package",
    catalog_id=XHTML_PACKAGE_FORMAT_ID,
    representation="resource-package",
)
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "svg"
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="session")
def catalog() -> Catalog:
    """The installed catalog discovered through its single entry point."""
    discovered = Catalog.discover()
    assert PUBLICATION_SOURCE in discovered.sources
    return discovered


@pytest.fixture(scope="session")
def svg_cache() -> Path:
    """Verified store cache holding the pinned W3C SVG Tiny archive."""
    cache = Path(tempfile.gettempdir()) / "pyxsd-catalog-svg-test-cache"
    base = Catalog.discover()
    grant = ExtensionGrant(base, COLLECTION_KEY, entry_point_value=ENTRY_VALUE)
    granted = Catalog.discover(extension_grants=(grant,))
    granted.schema_source(SCHEMA_ID, cache_root=cache).fetch()
    return cache


def offline_store(cache_root: Path) -> VerifiedResourceStore:
    return VerifiedResourceStore(
        ResourceCache(cache_root), ResourceLimits(source_bytes=SOURCE_BYTES)
    )


def offline_policy(catalog: Catalog, cache_root: Path) -> CatalogResourcePolicy:
    return CatalogResourcePolicy(
        catalog,
        RemoteResourcePolicy(allowed_origins=("https://www.w3.org",)),
        store=offline_store(cache_root),
        fetch_mode=FetchMode.OFFLINE,
    )


def make_pipeline(
    catalog: Catalog,
    cache_root: Path,
    *,
    registry: ProviderRegistry | None = None,
) -> Pipeline:
    providers = ProviderRegistry(catalog=catalog) if registry is None else registry
    return Pipeline(
        catalog=catalog,
        providers=providers,
        resource_policy=offline_policy(catalog, cache_root),
    )


def svg_document(xml: bytes, label: str = "drawing.svg") -> PipelineDocument:
    return PipelineDocument(
        (XdmDocument.parse(xml),),
        SVG_FORMAT,
        provenance=DocumentProvenance(SourceRef(label)),
    )
