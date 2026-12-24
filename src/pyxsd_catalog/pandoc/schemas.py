"""Direct Pandoc XML AST schema operations through the verified catalog policy.

The schema record ``schema/pandoc-xml@1`` binds the pinned validation derivative
archive ``resource/pandoc-xml-validation-rnc@2`` as compact RELAX NG (``rnc``).
The archive member is compiled unmodified from verified bytes through the
shared offline catalog policy in :mod:`pyxsd_catalog._schemas`; compilation and
the bound :meth:`~pyxsd_catalog.pandoc.ast.PandocMixin.api_version` method need
no Pandoc executable and never download implicitly.
"""

from __future__ import annotations

import os
from functools import cache
from typing import Literal

from pyxsd import ExtensionPolicy, Extensions
from pyxsd.catalog import ResolvedResource
from pyxsd.relaxng import RelaxNGSchema
from pyxsd_catalog import _schemas
from pyxsd_catalog.pandoc.extensions import pandoc_extensions

SCHEMA_ID = "catalog:pyxsd.official/schema/pandoc-xml@1"
RESOURCE_ID = "catalog:pyxsd.official/resource/pandoc-xml-validation-rnc@2"
SCHEMA_RESOURCES = (RESOURCE_ID,)
ORIGINS = (
    "https://github.com",
    "https://release-assets.githubusercontent.com",
)
SOURCE_BYTES = 16 * 1024 * 1024

__all__ = ["compile_schema", "fetch_schema"]


def fetch_schema(
    *,
    cache_root: str | os.PathLike[str] | None = None,
    refresh: bool = False,
) -> tuple[ResolvedResource, ...]:
    """Fetch and verify the pinned Pandoc XML validation grammar resource.

    The returned tuple contains the verified archive view whose
    ``archive_entry`` is ``pandoc-xml-validation.rnc``. Cached verified
    resources are reused offline unless *refresh* requests retrieval again.

    :param cache_root: Optional verified store root override.
    :param refresh: Whether to retrieve the pinned archive again.
    :returns: The verified grammar ``ResolvedResource`` views.
    :raises KeyError: The installed catalog lacks the Pandoc grammar resource.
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
    return pandoc_extensions()


def compile_schema(
    *,
    cache_root: str | os.PathLike[str] | None = None,
    allow_network: bool = False,
    fresh: bool = False,
    extension_policy: ExtensionPolicy | Literal["off"] | None = None,
    extensions: Extensions | None = None,
) -> RelaxNGSchema:
    """Compile the Pandoc XML AST compact grammar with optional extensions.

    By default the trusted family library (:func:`pyxsd_catalog.pandoc.pandoc_extensions`)
    supplies ``api_version()`` on the unnamespaced ``Pandoc`` root with no
    additional validation rules, so ``doc.report`` and grammar verdicts are
    unchanged. Passing ``extension_policy="off"`` with no explicit *extensions*
    compiles grammar only (no catalog mixins). An explicit ``Extensions``
    builder via *extensions* opts into that registry directly (without a
    second family layer), and its builder policy applies when
    *extension_policy* is ``None``.

    ``allow_network=True`` explicitly fetches the pinned validation archive
    into the verified store before compiling offline. Compilation itself
    never downloads; missing cached resources raise
    :class:`~pyxsd.catalog.ResourceUnavailable`.

    Process caching is partitioned by resolved cache root, acquisition mode,
    grammar syntax, selected builder identity and *extension_policy*.
    ``fresh=True`` and any caller-supplied private *extensions* bypass shared
    process caching. One ``RelaxNGSchema`` must not parse concurrently or
    reentrantly; concurrent callers pass ``fresh=True`` or a private builder.
    Use ``typed=True`` (the default) on ``parse`` to bind ``api_version()`` on
    the root; ``typed=False`` returns generic lexical elements.

    :param cache_root: Optional verified store root override.
    :param allow_network: Whether to explicitly fetch the archive first.
    :param fresh: Whether to bypass shared process caching and recompile.
    :param extension_policy: ``ExtensionPolicy``, ``"off"`` or ``None``.
    :param extensions: Optional private ``Extensions`` registry for this compile only.
    :returns: The compiled :class:`~pyxsd.relaxng.RelaxNGSchema`.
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
        syntax="compact",
    )
