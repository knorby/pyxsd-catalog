"""Direct CityGML 2.0 schema operations through the verified catalog policy.

The CityGML 2.0 modules import CityGML, GML 3.1.1, W3C XML/XLink, and OASIS
xAL schemas by absolute legacy URLs. The catalog's pinned OASIS mapping
resolves those URLs to declared catalog resources, while relative GML includes
resolve against declared catalog resource URLs. This module owns the selected
closure, OASIS mapping, binding policy, approved origins, and byte limit; the
shared catalog, store, and policy construction lives in
:mod:`pyxsd_catalog._schemas`.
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

_ARCHIVE = "2012-03-09"
_COMMON = "2026-11-03"
SCHEMA_ID = f"catalog:pyxsd.official/resource/citygml-2.0-building-xsd@{_ARCHIVE}"
_ARCHIVE_COMPANIONS = (
    "citygml-2.0-citygmlbase-xsd",
    "citygml-2.0-appearance-xsd",
    "citygml-2.0-bridge-xsd",
    "citygml-2.0-cityfurniture-xsd",
    "citygml-2.0-cityobjectgroup-xsd",
    "citygml-2.0-noise-ade-xsd",
    "citygml-2.0-robotics-stdop-xsd",
    "citygml-2.0-robotics-unr-xsd",
    "citygml-2.0-generics-xsd",
    "citygml-2.0-landuse-xsd",
    "citygml-2.0-profile-base-xsd",
    "citygml-2.0-relief-xsd",
    "citygml-2.0-texturedsurface-xsd",
    "citygml-2.0-transportation-xsd",
    "citygml-2.0-tunnel-xsd",
    "citygml-2.0-vegetation-xsd",
    "citygml-2.0-waterbody-xsd",
    "citygml-2.0-xal-xsd",
)
_COMMON_RESOURCES = (
    "citygml-w3c-xlink-xsd",
    "citygml-w3c-xml-2001-xsd",
    "citygml-w3c-xml-2009-01-xsd",
    "citygml-oasis-xal-xsd",
    "citygml-gml-basictypes-xsd",
    "citygml-gml-coordinateoperations-xsd",
    "citygml-gml-coordinatereferencesystems-xsd",
    "citygml-gml-coordinatesystems-xsd",
    "citygml-gml-coverage-xsd",
    "citygml-gml-dataquality-xsd",
    "citygml-gml-datums-xsd",
    "citygml-gml-defaultstyle-xsd",
    "citygml-gml-dictionary-xsd",
    "citygml-gml-direction-xsd",
    "citygml-gml-dynamicfeature-xsd",
    "citygml-gml-feature-xsd",
    "citygml-gml-geometryaggregates-xsd",
    "citygml-gml-geometrybasic0d1d-xsd",
    "citygml-gml-geometrybasic2d-xsd",
    "citygml-gml-geometrycomplexes-xsd",
    "citygml-gml-geometryprimitives-xsd",
    "citygml-gml-gml-xsd",
    "citygml-gml-gmlbase-xsd",
    "citygml-gml-grids-xsd",
    "citygml-gml-measures-xsd",
    "citygml-gml-observation-xsd",
    "citygml-gml-referencesystems-xsd",
    "citygml-gml-temporal-xsd",
    "citygml-gml-temporalreferencesystems-xsd",
    "citygml-gml-temporaltopology-xsd",
    "citygml-gml-topology-xsd",
    "citygml-gml-units-xsd",
    "citygml-gml-valueobjects-xsd",
    "citygml-gml-smil20-language-xsd",
    "citygml-gml-smil20-xsd",
)
OASIS_CATALOG_ID = "catalog:pyxsd.official/resource/citygml-oasis-catalog@1"
OASIS_CATALOG_URI = "https://schemas.opengis.net/citygml/catalog.xml"
SCHEMA_RESOURCES = (
    SCHEMA_ID,
    *(f"catalog:pyxsd.official/resource/{name}@{_ARCHIVE}" for name in _ARCHIVE_COMPANIONS),
    *(f"catalog:pyxsd.official/resource/{name}@{_COMMON}" for name in _COMMON_RESOURCES),
    OASIS_CATALOG_ID,
)
MODE: BindingPolicy = ParseModes.NAMESPACED
ORIGINS = (
    "https://schemas.opengis.net",
    "https://www.w3.org",
    "https://docs.oasis-open.org",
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
    """Fetch and verify the selected CityGML 2.0 schema closure in selector order.

    The returned tuple contains the selected CityGML 2.0 modules, the GML
    3.1.1, W3C XML/XLink, and OASIS xAL schemas they import, and the pinned
    OASIS mapping. Cached verified resources are reused unless *refresh*
    requests retrieval again.

    :raises KeyError: The installed catalog lacks a declared CityGML resource.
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
    """Compile the CityGML 2.0 building schema as a process-cached :class:`Schema`.

    ``allow_network=True`` explicitly fetches the complete declared closure
    into the verified store before compiling offline. Compilation itself
    never downloads; absolute CityGML, GML, W3C, and xAL imports resolve
    through the pinned OASIS mapping to declared catalog resources, and
    missing cached resources raise :class:`~pyxsd.catalog.ResourceUnavailable`.
    ``fresh=True`` bypasses the process cache and recompiles from the verified
    store without refreshing fetched resources. The caller owns the validation
    verdict in ``schema.report``; the upstream closure carries its stock
    circular-include findings.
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
