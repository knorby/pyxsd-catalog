"""XRechnung schema compilation and validation-resource acquisition.

XRechnung UBL invoices validate against the UBL 2.3 Invoice schema, so
:func:`compile_schema` delegates to :mod:`pyxsd_catalog.ubl` instead of
duplicating schema selection. The EN 16931 and XRechnung Schematron rule
archives are separately selectable catalog resources acquired through
:func:`fetch_validation`; each can also be fetched individually by its resource
ID. Acquiring validation rules never fetches the schema archive, and compiling
the schema never fetches validation rules.
"""

from __future__ import annotations

import os

from pyxsd import Schema
from pyxsd.catalog import ResolvedResource
from pyxsd_catalog import _schemas, ubl

EN16931_VALIDATION_ID = "catalog:pyxsd.official/resource/en16931-ubl-validation@validation-1.3.16"
XRECHNUNG_VALIDATION_ID = "catalog:pyxsd.official/resource/xrechnung-ubl-validation@2.6.0"
VALIDATION_RESOURCES = (
    EN16931_VALIDATION_ID,
    XRECHNUNG_VALIDATION_ID,
)
ORIGINS = (
    "https://codeload.github.com",
    "https://release-assets.githubusercontent.com",
)
SOURCE_BYTES = 80 * 1024 * 1024

__all__ = ["compile_schema", "fetch_validation"]


def compile_schema(
    *,
    cache_root: str | os.PathLike[str] | None = None,
    allow_network: bool = False,
    fresh: bool = False,
) -> Schema:
    """Compile the UBL 2.3 Invoice schema for XRechnung as a cached :class:`Schema`.

    The operation delegates to :func:`pyxsd_catalog.ubl.compile_schema` with the
    same arguments and shares its process cache. It provisions only the UBL
    schema archive; EN 16931 and XRechnung validation rules are acquired
    separately through :func:`fetch_validation`.
    """
    return ubl.compile_schema(
        cache_root=cache_root,
        allow_network=allow_network,
        fresh=fresh,
    )


def fetch_validation(
    *,
    cache_root: str | os.PathLike[str] | None = None,
    refresh: bool = False,
) -> tuple[ResolvedResource, ...]:
    """Fetch and verify the EN 16931 and XRechnung UBL validation rule archives.

    The returned tuple contains the EN 16931 UBL Schematron archive view
    followed by the XRechnung UBL Schematron archive view. Cached verified
    resources are reused unless *refresh* requests retrieval again.

    :raises KeyError: The installed catalog lacks a validation resource.
    :raises ResourceVerificationError: Retrieved bytes fail a pin or limit.
    """
    return _schemas.fetch_resources(
        VALIDATION_RESOURCES,
        cache_root=cache_root,
        refresh=refresh,
        origins=ORIGINS,
        source_bytes=SOURCE_BYTES,
    )
