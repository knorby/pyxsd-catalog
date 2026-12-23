"""Direct SVG Tiny 1.2 schema operations through the verified catalog policy.

The dated W3C SVG Tiny 1.2 Recommendation archive carries the RELAX NG
grammar and every module it includes by relative href. This module owns the
archive closure, approved origins, and byte limit; the shared catalog, store,
and policy construction lives in :mod:`pyxsd_catalog._schemas`, whose RELAX NG
plumbing re-anchors the loader's bare sibling reads to the pinned archive so
the complete closure resolves offline from verified bytes. The grammar is
compiled unmodified.
"""

from __future__ import annotations

import os

from pyxsd.catalog import ResolvedResource
from pyxsd.relaxng import RelaxNGSchema
from pyxsd_catalog import _schemas

RESOURCE_ID = "catalog:pyxsd.official/resource/svg-tiny-1.2@2008-12-22"
SCHEMA_RESOURCES = (RESOURCE_ID,)
ORIGINS = ("https://www.w3.org",)
SOURCE_BYTES = 80 * 1024 * 1024

__all__ = ["compile_schema", "fetch_schema"]


def fetch_schema(
    *,
    cache_root: str | os.PathLike[str] | None = None,
    refresh: bool = False,
) -> tuple[ResolvedResource, ...]:
    """Fetch and verify the dated SVG Tiny 1.2 archive in selector order.

    The returned tuple contains the pinned W3C archive resource with its
    RELAX NG driver entry. Cached verified resources are reused unless
    *refresh* requests retrieval again.

    :raises KeyError: The installed catalog lacks the declared SVG resource.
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
) -> RelaxNGSchema:
    """Compile the SVG Tiny 1.2 grammar as a process-cached ``RelaxNGSchema``.

    ``allow_network=True`` explicitly fetches the pinned archive into the
    verified store before compiling offline. Compilation itself never
    downloads; every relative include resolves inside the verified archive
    bytes, and missing cached resources raise
    :class:`~pyxsd.catalog.ResourceUnavailable`. ``fresh=True`` bypasses the
    process cache and recompiles from the verified store without refreshing
    fetched resources. The caller owns the validation verdict in
    ``schema.report``.
    """
    return _schemas.compile_relaxng_resource(
        RESOURCE_ID,
        closure=SCHEMA_RESOURCES,
        archive=RESOURCE_ID,
        cache_root=cache_root,
        allow_network=allow_network,
        fresh=fresh,
        origins=ORIGINS,
        source_bytes=SOURCE_BYTES,
    )
