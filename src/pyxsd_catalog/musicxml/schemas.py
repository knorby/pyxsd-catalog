"""Direct MusicXML 4.0 schema operations through the verified catalog policy.

MusicXML's archive imports the XML and XLink schemas by absolute URL. The
catalog's pinned OASIS mapping resolves those URLs to declared catalog
resources, so this module owns the archive closure, OASIS mapping, binding
policy, approved origins, and byte limit; the shared catalog, store, and
policy construction lives in :mod:`pyxsd_catalog._schemas`.
"""

from __future__ import annotations

import os

from pyxsd import BindingPolicy, ParseModes, Schema
from pyxsd.catalog import (
    Catalog,
    CatalogResourcePolicy,
    ResolvedResource,
    XmlCatalog,
    XmlCatalogResolver,
)
from pyxsd_catalog import _schemas

SCHEMA_ID = "catalog:pyxsd.official/resource/musicxml-4.0-xsd@4.0"
XML_SCHEMA_ID = "catalog:pyxsd.official/resource/musicxml-4.0-xml-xsd@4.0"
XLINK_SCHEMA_ID = "catalog:pyxsd.official/resource/musicxml-4.0-xlink-xsd@4.0"
OASIS_CATALOG_ID = "catalog:pyxsd.official/resource/musicxml-oasis-catalog@1"
OASIS_CATALOG_URI = "https://www.musicxml.org/xsd/catalog.xml"
SCHEMA_RESOURCES = (
    SCHEMA_ID,
    XML_SCHEMA_ID,
    XLINK_SCHEMA_ID,
    OASIS_CATALOG_ID,
)
MODE: BindingPolicy = ParseModes.LAX_NAMESPACED
ORIGINS = (
    "https://codeload.github.com",
    "https://release-assets.githubusercontent.com",
)
SOURCE_BYTES = 80 * 1024 * 1024

__all__ = ["compile_schema", "fetch_schema"]


def _oasis_resolver(
    _catalog: Catalog,
    policy: CatalogResourcePolicy,
) -> XmlCatalogResolver:
    mapping = policy.read(OASIS_CATALOG_ID, base=None, purpose="schema")
    return XmlCatalogResolver(XmlCatalog.parse(mapping.content, uri=OASIS_CATALOG_URI))


def fetch_schema(
    *,
    cache_root: str | os.PathLike[str] | None = None,
    refresh: bool = False,
) -> tuple[ResolvedResource, ...]:
    """Fetch and verify the MusicXML 4.0 score schema closure in selector order.

    The returned tuple contains the MusicXML entry schema, its XML and XLink
    schema companions, and the pinned OASIS mapping. Cached verified
    resources are reused unless *refresh* requests retrieval again.

    :raises KeyError: The installed catalog lacks a declared MusicXML resource.
    :raises ResourceVerificationError: Retrieved bytes fail a pin or limit.
    """
    return _schemas.fetch_resources(
        SCHEMA_RESOURCES,
        cache_root=cache_root,
        refresh=refresh,
        origins=ORIGINS,
        source_bytes=SOURCE_BYTES,
    )


def compile_schema(
    *,
    cache_root: str | os.PathLike[str] | None = None,
    allow_network: bool = False,
    fresh: bool = False,
) -> Schema:
    """Compile the MusicXML 4.0 score schema as a process-cached :class:`Schema`.

    ``allow_network=True`` explicitly fetches the complete archive and OASIS
    mapping closure into the verified store before compiling offline.
    Compilation itself never downloads; absolute XML/XLink imports resolve
    through the pinned OASIS mapping to declared catalog resources, and
    missing cached resources raise :class:`~pyxsd.catalog.ResourceUnavailable`.
    ``fresh=True`` bypasses the process cache and recompiles from the verified
    store without refreshing fetched resources. The caller owns the validation
    verdict in ``schema.report``.
    """
    return _schemas.compile_resource(
        SCHEMA_ID,
        closure=SCHEMA_RESOURCES,
        mode=MODE,
        cache_root=cache_root,
        allow_network=allow_network,
        fresh=fresh,
        origins=ORIGINS,
        source_bytes=SOURCE_BYTES,
        location_resolver=_oasis_resolver,
    )
