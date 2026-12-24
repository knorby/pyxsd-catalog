"""Direct SVG Tiny 1.2 schema operations through the verified catalog policy.

The dated W3C SVG Tiny 1.2 Recommendation archive carries the RELAX NG
grammar and every module it includes by relative href. This module owns the
archive closure, approved origins, byte limit, and family compile defaults; the
shared catalog, store, and policy construction lives in
:mod:`pyxsd_catalog._schemas`, whose RELAX NG plumbing re-anchors the loader's
bare sibling reads to the pinned archive so the complete closure resolves
offline from verified bytes. The grammar is compiled unmodified.
"""

from __future__ import annotations

import os
from functools import cache
from typing import Literal

from pyxsd import ExtensionPolicy, Extensions
from pyxsd.catalog import ResolvedResource
from pyxsd.relaxng import RelaxNGSchema
from pyxsd_catalog import _schemas
from pyxsd_catalog.svg.extensions import svg_extensions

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


@cache
def _family_builder() -> Extensions:
    return svg_extensions()


def compile_schema(
    *,
    cache_root: str | os.PathLike[str] | None = None,
    allow_network: bool = False,
    fresh: bool = False,
    extension_policy: ExtensionPolicy | Literal["off"] | None = None,
    extensions: Extensions | None = None,
) -> RelaxNGSchema:
    """Compile the unmodified SVG Tiny 1.2 grammar with optional extensions.

    By default the trusted family library (:func:`pyxsd_catalog.svg.svg_extensions`)
    supplies geometry methods with additive rules in ``report`` mode, so extra
    rule findings never change the grammar verdict in ``schema.report``. Passing
    ``extension_policy="off"`` with no explicit *extensions* compiles grammar
    only: no catalog mixins and no extra checks. An explicit ``Extensions``
    builder via *extensions* opts into that registry directly (without adding a
    second family layer), and its builder policy applies when
    *extension_policy* is ``None``.

    ``allow_network=True`` explicitly fetches the pinned archive into the
    verified store before compiling offline. Compilation itself never
    downloads; every relative include resolves inside the verified archive
    bytes, and missing cached resources raise
    :class:`~pyxsd.catalog.ResourceUnavailable`.

    Process caching is partitioned by resolved cache root, acquisition mode,
    selected builder identity and *extension_policy*. ``fresh=True`` and any
    caller-supplied private *extensions* bypass shared process caching. One
    ``RelaxNGSchema`` must not parse concurrently or reentrantly; concurrent
    callers pass ``fresh=True`` or a private builder.

    :param extension_policy: ``ExtensionPolicy``, ``"off"`` or ``None``.
    :param extensions: Optional private ``Extensions`` registry for this compile only.
    :raises TypeError: If *extension_policy* or *extensions* has an invalid type.
    :raises CatalogDefinitionError: The archive record is not an archive resource.
    :raises ResourceUnavailable: A closure resource is not cached offline.
    :raises ResourceVerificationError: Retrieved bytes fail a pin or limit.
    """
    if (
        extension_policy is not None
        and not isinstance(extension_policy, ExtensionPolicy)
        and extension_policy != "off"
    ):
        raise TypeError("extension_policy must be an ExtensionPolicy, 'off', or None")
    if extensions is not None and not isinstance(extensions, Extensions):
        raise TypeError("extensions must be an Extensions builder or None")

    cache_selection = True
    selected_extensions = extensions
    if selected_extensions is None:
        if extension_policy == "off":
            compile_policy: ExtensionPolicy | Literal["off"] | None = "off"
        else:
            selected_extensions = _family_builder()
            compile_policy = extension_policy
    else:
        cache_selection = False
        compile_policy = extension_policy

    return _schemas.compile_relaxng_resource(
        RESOURCE_ID,
        closure=SCHEMA_RESOURCES,
        archive=RESOURCE_ID,
        cache_root=cache_root,
        allow_network=allow_network,
        fresh=fresh,
        origins=ORIGINS,
        source_bytes=SOURCE_BYTES,
        extensions=selected_extensions,
        extension_policy=compile_policy,
        cache_selection=cache_selection,
    )
