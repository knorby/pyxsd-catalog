"""Policy-mediated resource fetching and package inspection for WeasyPrint.

WeasyPrint renders an XHTML resource package against its verified in-memory
resource bag and the caller's resource policy under the caller's budgets and
denials. Relative requests resolve from the package origin and its bag
members; misses at the reserved ``pyxsd.invalid`` package origin are denied
rather than fetched, and there is no default renderer fetcher.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Literal, cast
from urllib.parse import SplitResult, unquote, urldefrag, urljoin, urlsplit
from urllib.request import url2pathname

from pyxsd.catalog import CatalogResourcePolicy, ResourceRecord
from pyxsd.formats.xhtml import (
    XhtmlPackageError,
    XhtmlPackageInspection,
    inspect_xhtml_package,
)
from pyxsd.pipeline.errors import AdapterExecutionError, ResourceLimitError, ResourceUriError
from pyxsd.resource_policy import ResourcePolicyError
from pyxsd.xslt import XsltSerializationError

if TYPE_CHECKING:
    from pyxsd.catalog import CatalogRecord
    from pyxsd.pipeline.documents import PipelineDocument
    from pyxsd.pipeline.resources import PipelineResource, ResourceBag
    from pyxsd.resource_policy import ResourcePolicy

# A base makes relative requests reach the fetcher even for an anonymous input.
# Misses at this reserved origin are never passed to the underlying policy.
_MEMORY_BASE = "https://pyxsd.invalid/"
# A one-letter designator is a Windows drive, not a URI scheme.
_URI_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]+:")
_NON_FILE_SOURCE = re.compile(r"<memory>\Z|" + _URI_SCHEME.pattern)
_RESOURCE_TYPES = {".css": "text/css", ".svg": "image/svg+xml"}


def _check_budget(budgets: Mapping[str, int], name: str, value: int) -> None:
    limit = budgets.get(name, value)
    if value > limit:
        raise ResourceLimitError(f"{name}={limit} exceeded ({value})")


def _media_type(path: str) -> str:
    return _RESOURCE_TYPES.get(Path(path).suffix.lower(), "application/octet-stream")


def _origin(parts: SplitResult) -> tuple[str, str | None, int | None]:
    """Return the origin key package inspection compares, with default ports."""
    port = parts.port
    if port is None:
        port = {"https": 443, "http": 80}.get(parts.scheme.lower())
    return parts.scheme.lower(), parts.hostname, port


def _local_path(uri: str) -> str:
    parts = urlsplit(uri)
    decoded = unquote(parts.path)
    if (
        parts.netloc
        or parts.query
        or decoded.startswith("//")
        or "\\" in decoded
        or "\0" in decoded
    ):
        raise ResourcePolicyError(f"WeasyPrint denied nonlocal or ambiguous file URI {uri!r}")
    path = url2pathname(parts.path)
    if not Path(path).is_absolute():
        raise ResourcePolicyError(f"WeasyPrint denied nonlocal or ambiguous file URI {uri!r}")
    return path


@dataclass(kw_only=True, slots=True)
class PolicyUrlFetcher:
    """Resolve URLs through one document's in-memory bag and resource policy.

    Relative requests use ``base_uri``, or a reserved in-memory base when no
    URI is given. Bag members are addressed by their member paths below the
    origin of that base, whatever directory the primary member sits in, and a
    matching member takes precedence over every other source. Remaining local
    file reads require an explicit policy; remote reads require a matching
    pinned record in a catalog resource policy.

    ``max_resource_fetches`` counts requests, ``max_resource_bytes`` caps
    each response, and ``max_total_resource_bytes`` caps all returned
    bytes, when supplied in ``budgets``. Use a separate fetcher for each
    standalone run.
    """

    policy: ResourcePolicy | None = None
    resource_bag: ResourceBag | None = None
    base_uri: str | None = None
    budgets: Mapping[str, int] = field(default_factory=dict)
    _fetches: int = field(default=0, init=False)
    _bytes: int = field(default=0, init=False)

    @property
    def base_url(self) -> str:
        """Return the URI used for renderer-relative resource requests."""
        base = self.base_uri
        if base is None or base == "<memory>":
            return _MEMORY_BASE
        if not _URI_SCHEME.match(base):
            return Path(base).absolute().as_uri()
        return base

    def _bag_member(self, url: str) -> PipelineResource | None:
        """Return the bag member *url* names below the package origin root.

        Member paths are relative to that root, not to the primary member's
        directory, so a nested document's ``..`` references stay in the bag.
        Origin equality matches package inspection: an explicit default port
        equals an omitted one, and a query names no different member.
        """
        if self.resource_bag is None:
            return None
        parts = urlsplit(url)
        try:
            if _origin(parts) != _origin(urlsplit(self.base_url)):
                return None
        except ValueError:
            return None
        try:
            return self.resource_bag.get(unquote(parts.path.removeprefix("/")))
        except (KeyError, ResourceUriError):
            return None

    def _read(self, url: str) -> tuple[bytes, str, str]:
        parts = urlsplit(url)
        policy = self.policy
        allowed_schemes = {"file", "http", "https", "catalog"}
        if (
            policy is None
            or parts.scheme not in allowed_schemes
            or parts.hostname == "pyxsd.invalid"
        ):
            raise ResourcePolicyError(f"WeasyPrint denied resource {url!r}")
        base = self.base_uri
        if self.base_url == _MEMORY_BASE:
            base = None
        elif urlsplit(self.base_url).scheme == "file":
            base = _local_path(self.base_url)
        if parts.scheme == "file":
            if base is not None and _URI_SCHEME.match(base):
                raise ResourcePolicyError(
                    f"WeasyPrint denied local file URI from remote input: {url!r}"
                )
            path = _local_path(url)
            data = policy.read(path, base=base, purpose="text")
            return data.content, _media_type(path), url
        if not isinstance(policy, CatalogResourcePolicy):
            raise ResourcePolicyError(
                f"WeasyPrint denied resource {url!r} without a catalog policy"
            )
        record: CatalogRecord | None
        if parts.scheme == "catalog":
            record = policy.catalog.resolve(url)
        else:
            record = min(
                (
                    record
                    for record in policy.catalog.records.values()
                    if isinstance(record, ResourceRecord) and record.url == url
                ),
                key=lambda record: str(record.id),
                default=None,
            )
        if not isinstance(record, ResourceRecord):
            raise ResourcePolicyError(f"WeasyPrint denied resource {url!r} without a catalog pin")
        data = policy.read(str(record.id), base=base, purpose="text")
        final_url = data.source_id
        if not _NON_FILE_SOURCE.match(final_url):
            final_url = Path(final_url).as_uri()
        return data.content, record.media_type, final_url

    def fetch(self, url: str) -> Mapping[str, object]:
        """Return verified or authorized bytes, a media type, and their final URI.

        :raises ~pyxsd.ResourcePolicyError: A URL is denied.
        :raises ~pyxsd.pipeline.ResourceLimitError: A request exceeds a budget.
        :raises ~pyxsd.catalog.CatalogError: Catalog resolution or verification fails.
        :raises OSError: A policy cannot read an authorized resource.
        """
        self._fetches += 1
        _check_budget(self.budgets, "max_resource_fetches", self._fetches)
        # urljoin treats some references with an explicit scheme as relative
        # when the base uses that same scheme. Keep those references distinct.
        target = urldefrag(url if urlsplit(url).scheme else urljoin(self.base_url, url)).url
        member = self._bag_member(target)
        if member is None:
            content, media_type, final_url = self._read(target)
        else:
            content = member.read_bytes()
            media_type = member.media_type or _media_type(member.uri)
            final_url = target
        _check_budget(self.budgets, "max_resource_bytes", len(content))
        self._bytes += len(content)
        _check_budget(self.budgets, "max_total_resource_bytes", self._bytes)
        return {"string": content, "mime_type": media_type, "redirected_url": final_url}


def _inspect_package(document: object, adapter_id: str) -> XhtmlPackageInspection:
    """Verify *document* is one coherent XHTML package for a transport boundary.

    This is the only place a transport reads the primary bytes, member path,
    logical base, and bag. A stale tree, a package without its bag or
    primary member, or a missing reserved-origin reference fails here,
    before any renderer, process, or staging directory exists.

    :raises AdapterExecutionError: ``shape`` when the input is not an
        inspectable XHTML package; ``conversion`` when the retained tree
        cannot be serialized.
    """
    try:
        return inspect_xhtml_package(cast("PipelineDocument", document))
    except XhtmlPackageError as exc:
        reason: Literal["shape", "conversion"] = (
            "conversion" if isinstance(exc.__cause__, XsltSerializationError) else "shape"
        )
        raise AdapterExecutionError(
            f"WeasyPrint requires an inspected XHTML package: {exc}",
            adapter_id=adapter_id,
            reason=reason,
        ) from exc
