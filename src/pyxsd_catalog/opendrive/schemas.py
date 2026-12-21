"""Direct ASAM OpenDRIVE 1.4, 1.5, and 1.7 schema operations.

OpenDRIVE ships one entry schema per format revision. The 1.4H and 1.5M
schemas are standalone entries; the 1.7.0 core includes six companion modules
by relative location, which resolve against declared catalog resource URLs.
This module owns the per-variant closures, binding policy, approved origin,
and byte limit; the shared catalog, store, and policy construction lives in
:mod:`pyxsd_catalog._schemas`.
"""

from __future__ import annotations

import os

from pyxsd import BindingPolicy, ParseModes, Schema
from pyxsd.catalog import ResolvedResource
from pyxsd_catalog import _schemas

_COMMIT = "8baf0a5ccd8d7867427d66c874d713af1d8e3491"
_CORE_1_7_ID = f"catalog:pyxsd.official/resource/opendrive-1.7-core-xsd@{_COMMIT}"
_VARIANT_RESOURCES: dict[str, tuple[str, ...]] = {
    "1.4": (f"catalog:pyxsd.official/resource/opendrive-1.4h-xsd@{_COMMIT}",),
    "1.5": (f"catalog:pyxsd.official/resource/opendrive-1.5m-xsd@{_COMMIT}",),
    "1.7": (
        _CORE_1_7_ID,
        *(
            f"catalog:pyxsd.official/resource/opendrive-1.7-{module}-xsd@{_COMMIT}"
            for module in ("junction", "lane", "object", "railroad", "road", "signal")
        ),
    ),
}
MODE: BindingPolicy = ParseModes.LAX
ORIGINS = ("https://raw.githubusercontent.com",)
SOURCE_BYTES = 80 * 1024 * 1024

__all__ = ["compile_schema", "fetch_schema"]


def _resources(variant: str) -> tuple[str, ...]:
    try:
        return _VARIANT_RESOURCES[variant]
    except KeyError:
        variants = ", ".join(_VARIANT_RESOURCES)
        raise KeyError(
            f"unknown OpenDRIVE schema variant: {variant!r}; variants: {variants}"
        ) from None


def fetch_schema(
    variant: str = "1.7",
    *,
    cache_root: str | os.PathLike[str] | None = None,
    refresh: bool = False,
) -> tuple[ResolvedResource, ...]:
    """Fetch and verify the requested OpenDRIVE schema closure in selector order.

    *variant* is ``"1.4"``, ``"1.5"``, or ``"1.7"`` (the default). The 1.4 and
    1.5 closures are their standalone entry schema; the 1.7 closure is the core
    schema plus the junction, lane, object, railroad, road, and signal modules
    it includes. Cached verified resources are reused unless *refresh* requests
    retrieval again.

    :raises KeyError: *variant* is not a supported OpenDRIVE revision, or the
        installed catalog lacks a declared resource.
    :raises ResourceVerificationError: Retrieved bytes fail a pin or limit.
    """
    return _schemas.fetch_resources(
        _resources(variant),
        cache_root=cache_root,
        refresh=refresh,
        origins=ORIGINS,
        source_bytes=SOURCE_BYTES,
    )


def compile_schema(
    variant: str = "1.7",
    *,
    cache_root: str | os.PathLike[str] | None = None,
    allow_network: bool = False,
    fresh: bool = False,
) -> Schema:
    """Compile the requested OpenDRIVE schema as a process-cached :class:`Schema`.

    *variant* is ``"1.4"``, ``"1.5"``, or ``"1.7"`` (the default).
    ``allow_network=True`` explicitly fetches the variant's complete closure
    into the verified store before compiling offline. Compilation itself never
    downloads; without cached resources it raises
    :class:`~pyxsd.catalog.ResourceUnavailable`. ``fresh=True`` bypasses the
    process cache and recompiles from the verified store without refreshing
    fetched resources. The caller owns the validation verdict in
    ``schema.report``; the 1.7 closure carries its stock circular-include
    warning.
    """
    resources = _resources(variant)
    return _schemas.compile_resource(
        resources[0],
        closure=resources,
        mode=MODE,
        cache_root=cache_root,
        allow_network=allow_network,
        fresh=fresh,
        origins=ORIGINS,
        source_bytes=SOURCE_BYTES,
        variant=variant,
    )
