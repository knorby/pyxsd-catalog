"""Direct UBL 2.3 Invoice schema operations through the verified catalog policy.

The OASIS-hosted UBL 2.3 archive publishes ``xsd/maindoc/UBL-Invoice-2.3.xsd``,
whose imports of the common aggregate, basic, and extension components are
relative to the archive's ``xsd`` directory. The catalog's verified archive
resource binds those relative imports to sibling members of the same pinned
archive, so compilation reads verified archive bytes without materialization
or a temporary tree. This module owns the archive resource, binding policy,
approved origins, and byte limit; the shared catalog, store, and policy
construction lives in :mod:`pyxsd_catalog._schemas`.
"""

from __future__ import annotations

import os
from functools import cache
from typing import Literal

from pyxsd import BindingPolicy, ExtensionPolicy, Extensions, ParseModes, Schema
from pyxsd.catalog import ResolvedResource
from pyxsd_catalog import _schemas
from pyxsd_catalog.ubl.extensions import ubl_extensions

SCHEMA_ID = "catalog:pyxsd.official/resource/ubl-invoice-2.3-xsd@2021-06-15"
SCHEMA_RESOURCES = (SCHEMA_ID,)
MODE: BindingPolicy = ParseModes.NAMESPACED
# The approved cross-origin redirect origins are the ones the XRechnung example
# authorizes for the family's pinned resources; the UBL archive itself is
# retrieved from its declared docs.oasis-open.org URL.
ORIGINS = (
    "https://codeload.github.com",
    "https://release-assets.githubusercontent.com",
)
SOURCE_BYTES = 80 * 1024 * 1024

__all__ = ["compile_schema", "fetch_schema"]


def fetch_schema(
    *,
    cache_root: str | os.PathLike[str] | None = None,
    refresh: bool = False,
) -> tuple[ResolvedResource, ...]:
    """Fetch and verify the UBL 2.3 Invoice archive resource.

    The returned tuple contains the verified archive view whose
    ``archive_entry`` is ``xsd/maindoc/UBL-Invoice-2.3.xsd``. Cached verified
    resources are reused unless *refresh* requests retrieval again.

    :raises KeyError: The installed catalog lacks the UBL Invoice resource.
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
    return ubl_extensions()


def compile_schema(
    *,
    cache_root: str | os.PathLike[str] | None = None,
    allow_network: bool = False,
    fresh: bool = False,
    extension_policy: ExtensionPolicy | Literal["off"] | None = None,
    extensions: Extensions | None = None,
) -> Schema:
    """Compile the UBL 2.3 Invoice schema with optional extension selection.

    By default the trusted family library (:func:`pyxsd_catalog.ubl.ubl_extensions`)
    supplies the four canonical invoice methods on ``InvoiceType`` without
    additional validation rules. Passing ``extension_policy="off"`` with no
    explicit *extensions* compiles grammar only (no catalog mixins). An explicit
    *extensions* builder opts into that registry directly and is used without a
    second family layer; its builder policy applies when *extension_policy* is
    ``None``.

    ``allow_network=True`` explicitly fetches the declared archive closure into
    the verified store before compiling offline. Compilation itself never
    downloads; the entry schema's relative imports read verified sibling
    members of the same pinned archive, and missing cached resources raise
    :class:`~pyxsd.catalog.ResourceUnavailable`. ``fresh=True`` bypasses the
    process cache and recompiles from the verified store without refreshing
    fetched resources. Process cache keys include the resolved cache root,
    acquisition mode, selected builder identity and *extension_policy*;
    caller-supplied private *extensions* also bypass shared process caching.
    The caller owns the validation verdict in ``schema.report``.

    :param extension_policy: ``ExtensionPolicy``, ``"off"`` or ``None``.
    :param extensions: Optional ``Extensions`` registry for this compile only.
    :raises TypeError: If *extension_policy* or *extensions* has an invalid type.
    :raises ResourceUnavailable: A closure resource is not cached offline.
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

    return _schemas.compile_resource(
        SCHEMA_ID,
        closure=SCHEMA_RESOURCES,
        mode=MODE,
        cache_root=cache_root,
        allow_network=allow_network,
        fresh=fresh,
        origins=ORIGINS,
        source_bytes=SOURCE_BYTES,
        extensions=selected_extensions,
        extension_policy=compile_policy,
        cache_selection=cache_selection,
    )
