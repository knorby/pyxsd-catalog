"""Internal verified acquisition and compilation for concrete family schemas.

This module is shared plumbing, not a public registry. Family modules own
their resource closure, binding mode, allowed origins, byte limits, and OASIS
mapping. Here we only construct the catalog, verified store, and resource
policy, perform explicit verified fetching, and compile one catalog schema
through the public ``Schema.compile(..., resource_policy=...)`` interface.

RELAX NG grammars compiled from an archive entry share the same plumbing:
:meth:`RelaxNGSchema.compile` receives the offline catalog policy wrapped so
the loader's base-free sibling reads are re-anchored to the pinned archive
record (see :class:`_ArchiveMemberPolicy`).

Compiled schemas are process-cached and shared across calls. A ``Schema`` must
not be parsed concurrently or reentrantly; concurrent callers must request
``fresh=True`` or compile separate ``Schema`` instances for each parser.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from functools import cache
from pathlib import Path
from typing import Literal, Protocol
from urllib.parse import urljoin

from pyxsd import (
    BindingPolicy,
    ExtensionPolicy,
    Extensions,
    RemoteLimits,
    RemoteResourcePolicy,
    Schema,
)
from pyxsd.catalog import (
    Catalog,
    CatalogDefinitionError,
    CatalogResourcePolicy,
    CatalogSettings,
    FetchMode,
    ResolvedResource,
    ResourceCache,
    ResourceLimits,
    ResourceRecord,
    VerifiedResourceStore,
    resolve_cache_root,
)
from pyxsd.relaxng import RelaxNGSchema
from pyxsd.resource_policy import ResourceData, ResourcePurpose


class _LocationResolver(Protocol):
    """The resolver methods public :class:`CatalogResourcePolicy` consumes."""

    def resolve_uri(self, uri: str) -> str | None:
        """Return an alternate location for *uri*, or ``None``."""

    def resolve_system(self, system: str) -> str | None:
        """Return an alternate location for *system*, or ``None``."""


ResolverFactory = Callable[[Catalog, CatalogResourcePolicy], _LocationResolver]


def resolve_root(cache_root: str | os.PathLike[str] | None) -> Path:
    """Return the absolute verified cache root for *cache_root*."""
    override = None if cache_root is None else os.fspath(cache_root)
    return resolve_cache_root(CatalogSettings(), override)


def _store(root: Path, *, source_bytes: int) -> VerifiedResourceStore:
    return VerifiedResourceStore(
        ResourceCache(root),
        ResourceLimits(source_bytes=source_bytes),
    )


def _policy(
    catalog: Catalog,
    store: VerifiedResourceStore,
    *,
    origins: tuple[str, ...],
    source_bytes: int,
    location_resolver: _LocationResolver | None = None,
) -> CatalogResourcePolicy:
    remote = RemoteResourcePolicy(
        allowed_origins=origins,
        limits=RemoteLimits(response_bytes=source_bytes),
    )
    return CatalogResourcePolicy(
        catalog,
        remote,
        store=store,
        fetch_mode=FetchMode.OFFLINE,
        location_resolver=location_resolver,
    )


def fetch_resources(
    refs: tuple[str, ...],
    *,
    cache_root: str | os.PathLike[str] | None,
    refresh: bool,
    origins: tuple[str, ...],
    source_bytes: int,
) -> tuple[ResolvedResource, ...]:
    """Fetch and verify *refs* in order through the official catalog."""
    catalog = Catalog.discover()
    store = _store(resolve_root(cache_root), source_bytes=source_bytes)
    policy = _policy(catalog, store, origins=origins, source_bytes=source_bytes)
    return catalog.fetch(refs, store, policy, refresh=refresh)


def _compile(
    schema_id: str,
    *,
    variant: str | None,
    closure: tuple[str, ...],
    mode: BindingPolicy,
    root: Path,
    allow_network: bool,
    origins: tuple[str, ...],
    source_bytes: int,
    location_resolver: ResolverFactory | None,
    extensions: Extensions | None = None,
    extension_policy: ExtensionPolicy | Literal["off"] | None = None,
) -> Schema:
    catalog = Catalog.discover()
    store = _store(root, source_bytes=source_bytes)
    policy = _policy(catalog, store, origins=origins, source_bytes=source_bytes)
    if allow_network:
        catalog.fetch(closure, store, policy)
        policy = _policy(catalog, store, origins=origins, source_bytes=source_bytes)
    if location_resolver is not None:
        resolver = location_resolver(catalog, policy)
        policy = _policy(
            catalog,
            store,
            origins=origins,
            source_bytes=source_bytes,
            location_resolver=resolver,
        )
    return Schema.compile(
        schema_id,
        mode=mode,
        resource_policy=policy,
        extensions=extensions,
        extension_policy=extension_policy,
    )


@cache
def _cached_compile(
    schema_id: str,
    variant: str | None,
    closure: tuple[str, ...],
    mode: BindingPolicy,
    root: Path,
    allow_network: bool,
    origins: tuple[str, ...],
    source_bytes: int,
    location_resolver: ResolverFactory | None,
    extensions: Extensions | None = None,
    extension_policy: ExtensionPolicy | Literal["off"] | None = None,
) -> Schema:
    return _compile(
        schema_id,
        variant=variant,
        closure=closure,
        mode=mode,
        root=root,
        allow_network=allow_network,
        origins=origins,
        source_bytes=source_bytes,
        location_resolver=location_resolver,
        extensions=extensions,
        extension_policy=extension_policy,
    )


def compile_resource(
    schema_id: str,
    *,
    closure: tuple[str, ...],
    mode: BindingPolicy,
    cache_root: str | os.PathLike[str] | None = None,
    allow_network: bool = False,
    fresh: bool = False,
    origins: tuple[str, ...],
    source_bytes: int,
    variant: str | None = None,
    location_resolver: ResolverFactory | None = None,
    extensions: Extensions | None = None,
    extension_policy: ExtensionPolicy | Literal["off"] | None = None,
    cache_selection: bool = False,
) -> Schema:
    """Compile *schema_id* from verified catalog resources, with process caching.

    ``allow_network=True`` fetches the complete declared *closure* first. The
    compile itself always uses an offline policy, so only the explicit fetch
    step may reach the network. Process cache keys include the family
    *variant*, resolved cache root, acquisition mode, *extensions* identity and
    *extension_policy*. ``fresh=True`` or a caller-supplied *extensions* with
    ``cache_selection=False`` bypasses shared process caching and compiles a
    fresh ``Schema`` from the verified store.

    *extensions* and *extension_policy* are passed to
    :meth:`~pyxsd.Schema.compile`. The returned ``Schema`` may be shared through
    the process cache. A ``Schema`` must not be parsed concurrently or
    reentrantly; concurrent callers request ``fresh=True`` or compile separate
    ``Schema`` instances.
    """
    root = resolve_root(cache_root)
    if fresh or (extensions is not None and not cache_selection):
        return _compile(
            schema_id,
            variant=variant,
            closure=closure,
            mode=mode,
            root=root,
            allow_network=allow_network,
            origins=origins,
            source_bytes=source_bytes,
            location_resolver=location_resolver,
            extensions=extensions,
            extension_policy=extension_policy,
        )
    return _cached_compile(
        schema_id,
        variant,
        closure,
        mode,
        root,
        allow_network,
        origins,
        source_bytes,
        location_resolver,
        extensions,
        extension_policy,
    )


class _ArchiveMemberPolicy(CatalogResourcePolicy):
    """Offline catalog policy that re-anchors bare archive-member reads.

    The RELAX NG loader resolves include hrefs to absolute member URLs and
    reads them without a base, while catalog policy binds an archive-relative
    lookup through the including member's identity. A read naming a URL under
    *member_prefix* with no base is delegated with *member_identity* — the
    pinned archive entry's identity — so only the bound archive answers and
    every member is verified again. Every other read delegates unchanged.
    """

    def __init__(
        self,
        catalog: Catalog,
        policy: RemoteResourcePolicy,
        *,
        store: VerifiedResourceStore,
        fetch_mode: FetchMode,
        member_identity: str,
        member_prefix: str,
    ) -> None:
        super().__init__(catalog, policy, store=store, fetch_mode=fetch_mode)
        object.__setattr__(self, "_member_identity", member_identity)
        object.__setattr__(self, "_member_prefix", member_prefix)

    def read(self, source: str, *, base: str | None, purpose: ResourcePurpose) -> ResourceData:
        if base is None and source.startswith(self._member_prefix):
            return super().read(source, base=self._member_identity, purpose=purpose)
        return super().read(source, base=base, purpose=purpose)


def _archive_member_policy(
    catalog: Catalog,
    store: VerifiedResourceStore,
    *,
    origins: tuple[str, ...],
    source_bytes: int,
    archive: str,
) -> _ArchiveMemberPolicy:
    """Build the offline catalog policy bound to *archive*'s verified members.

    *archive* names the resource record whose archive answers the grammar's
    relative includes; the record must carry a ``url`` and an
    ``archive_entry``.

    :raises CatalogDefinitionError: The reference is not an archive resource.
    """
    record = catalog.resolve(archive)
    if not isinstance(record, ResourceRecord) or record.url is None or record.archive_entry is None:
        raise CatalogDefinitionError(
            "relaxng sibling resolution requires an archive resource with url and archive_entry",
        )
    return _ArchiveMemberPolicy(
        catalog,
        RemoteResourcePolicy(
            allowed_origins=origins,
            limits=RemoteLimits(response_bytes=source_bytes),
        ),
        store=store,
        fetch_mode=FetchMode.OFFLINE,
        member_identity=f"{urljoin(record.url, record.archive_entry)}#{record.id}",
        member_prefix=urljoin(record.url, "."),
    )


def _compile_relaxng(
    schema_id: str,
    *,
    closure: tuple[str, ...],
    archive: str,
    root: Path,
    allow_network: bool,
    origins: tuple[str, ...],
    source_bytes: int,
    extensions: Extensions | None = None,
    extension_policy: ExtensionPolicy | Literal["off"] | None = None,
    syntax: Literal["auto", "xml", "compact"] = "auto",
) -> RelaxNGSchema:
    catalog = Catalog.discover()
    store = _store(root, source_bytes=source_bytes)
    policy = _archive_member_policy(
        catalog, store, origins=origins, source_bytes=source_bytes, archive=archive
    )
    if allow_network:
        catalog.fetch(closure, store, policy)
        policy = _archive_member_policy(
            catalog, store, origins=origins, source_bytes=source_bytes, archive=archive
        )
    return RelaxNGSchema.compile(
        schema_id,
        syntax=syntax,
        resource_policy=policy,
        extensions=extensions,
        extension_policy=extension_policy,
    )


@cache
def _cached_relaxng_compile(
    schema_id: str,
    closure: tuple[str, ...],
    archive: str,
    root: Path,
    allow_network: bool,
    origins: tuple[str, ...],
    source_bytes: int,
    extensions: Extensions | None,
    extension_policy: ExtensionPolicy | Literal["off"] | None,
    syntax: Literal["auto", "xml", "compact"],
) -> RelaxNGSchema:
    return _compile_relaxng(
        schema_id,
        closure=closure,
        archive=archive,
        root=root,
        allow_network=allow_network,
        origins=origins,
        source_bytes=source_bytes,
        extensions=extensions,
        extension_policy=extension_policy,
        syntax=syntax,
    )


def compile_relaxng_resource(
    schema_id: str,
    *,
    closure: tuple[str, ...],
    archive: str,
    cache_root: str | os.PathLike[str] | None = None,
    allow_network: bool = False,
    fresh: bool = False,
    origins: tuple[str, ...],
    source_bytes: int,
    extensions: Extensions | None = None,
    extension_policy: ExtensionPolicy | Literal["off"] | None = None,
    cache_selection: bool = False,
    syntax: Literal["auto", "xml", "compact"] = "auto",
) -> RelaxNGSchema:
    """Compile the RELAX NG archive-entry schema *schema_id* with process caching.

    ``allow_network=True`` fetches the complete declared *closure* first. The
    compile itself always uses an offline policy, so only the explicit fetch
    step may reach the network. *archive* names the verified archive resource
    whose members answer the grammar's relative includes. *syntax* selects the
    root grammar frontend (``"auto"`` by name, ``"xml"`` or ``"compact"``) and
    applies to the root and every included module per RELAX NG compilation.

    *extensions* and *extension_policy* are passed to
    :meth:`~pyxsd.relaxng.RelaxNGSchema.compile`. Process cache keys include the
    resolved cache root, acquisition mode, *syntax*, *extensions* identity and
    *extension_policy*, and are used when ``fresh=False`` and either
    *extensions* is ``None`` or *cache_selection* is true. Private builders
    (``cache_selection=False`` with non-``None`` *extensions*) and ``fresh=True``
    bypass shared process caching and compile fresh schema instances.

    The returned ``RelaxNGSchema`` may be shared through the process cache.
    One schema must not parse concurrently or reentrantly; concurrent callers
    request ``fresh=True`` or compile separate schema instances.

    :raises CatalogDefinitionError: *archive* is not an archive resource.
    :raises ResourceUnavailable: A closure resource is not cached offline.
    :raises ResourceVerificationError: Retrieved bytes fail a pin or limit.
    """
    root = resolve_root(cache_root)
    if fresh or (extensions is not None and not cache_selection):
        return _compile_relaxng(
            schema_id,
            closure=closure,
            archive=archive,
            root=root,
            allow_network=allow_network,
            origins=origins,
            source_bytes=source_bytes,
            extensions=extensions,
            extension_policy=extension_policy,
            syntax=syntax,
        )
    return _cached_relaxng_compile(
        schema_id,
        closure,
        archive,
        root,
        allow_network,
        origins,
        source_bytes,
        extensions,
        extension_policy,
        syntax,
    )
