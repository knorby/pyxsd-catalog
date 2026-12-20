"""Direct BPMN 2.0 schema operations through the verified catalog policy.

The BPMN 2.0 XSD set resolves its relative imports through declared catalog
resources. This module owns the five-resource closure, binding policy,
approved origins, and byte limit; the shared catalog, store, and policy
construction lives in :mod:`pyxsd_catalog._schemas`.
"""

from __future__ import annotations

import os

from pyxsd import BindingPolicy, ParseModes, Schema
from pyxsd.catalog import ResolvedResource
from pyxsd_catalog import _schemas

_COMMIT = "ee4826e5e76c2348a1510ef46a2f4ccd3b080e48"
SCHEMA_ID = f"catalog:pyxsd.official/resource/bpmn-2.0-bpmn20-xsd@{_COMMIT}"
SCHEMA_RESOURCES = (
    SCHEMA_ID,
    f"catalog:pyxsd.official/resource/bpmn-2.0-bpmndi-xsd@{_COMMIT}",
    f"catalog:pyxsd.official/resource/bpmn-2.0-dc-xsd@{_COMMIT}",
    f"catalog:pyxsd.official/resource/bpmn-2.0-di-xsd@{_COMMIT}",
    f"catalog:pyxsd.official/resource/bpmn-2.0-semantic-xsd@{_COMMIT}",
)
MODE: BindingPolicy = ParseModes.NAMESPACED
ORIGINS = ("https://raw.githubusercontent.com",)
SOURCE_BYTES = 80 * 1024 * 1024

__all__ = ["compile_schema", "fetch_schema"]


def fetch_schema(
    *,
    cache_root: str | os.PathLike[str] | None = None,
    refresh: bool = False,
) -> tuple[ResolvedResource, ...]:
    """Fetch and verify the complete BPMN 2.0 schema closure in selector order.

    Cached verified resources are reused unless *refresh* requests retrieval
    again. The returned tuple contains the BPMN20 entry schema and its
    BPMNDI, DC, DI, and Semantic companions.

    :raises KeyError: The installed catalog lacks a declared BPMN resource.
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
    """Compile the BPMN 2.0 schema and return a process-cached :class:`Schema`.

    ``allow_network=True`` explicitly fetches the complete five-resource
    closure into the verified store before compiling offline. Compilation
    itself never downloads; without cached resources it raises
    :class:`~pyxsd.catalog.ResourceUnavailable`. ``fresh=True`` bypasses the
    process cache and recompiles from the verified store without refreshing
    fetched resources. The caller owns the validation verdict in
    ``schema.report``.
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
    )
