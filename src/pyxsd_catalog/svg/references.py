"""Inspect literal same-document SVG references without following external URLs."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from pyxsd import Document, XmlView, lexical_attribute
from pyxsd.nodes import expanded_name, index_by_id

if TYPE_CHECKING:
    from .paths import Profile
    from .styles import SpecifiedStyle

import pyxsd.xlink as xlink
from pyxsd.xlink import (
    XLINK_HREF,
    ReferenceAnalysis,
    UnresolvedReference,
    classify_reference,
    local_fragment,
)
from pyxsd.xlink import (
    XLINK_NS as XLINK_NAMESPACE,
)
from pyxsd.xlink import (
    ReferenceCycle as UseCycle,
)

SVG_NAMESPACE = "http://www.w3.org/2000/svg"
_USE_TAG = f"{{{SVG_NAMESPACE}}}use"
_BASE = "{http://www.w3.org/XML/1998/namespace}base"
_GRADIENTS = ("linearGradient", "radialGradient")
_ID = r"[-_a-zA-Z][-_.a-zA-Z0-9]*"
_REWRITE = re.compile(
    rf"""[ \t\r\n]*(?:\#(?P<bare>{_ID})[ \t\r\n]*|"""
    rf"""url\([ \t\r\n]*(?P<q>['"]?)\#(?P<url>{_ID})(?P=q)[ \t\r\n]*\)"""
    r"""(?P<tail>.*))""",
    re.IGNORECASE | re.DOTALL,
)

__all__ = [
    "SVG_NAMESPACE",
    "XLINK_HREF",
    "XLINK_NAMESPACE",
    "ReferenceAnalysis",
    "UnresolvedReference",
    "UseCycle",
    "analyze_use_references",
    "classify_reference",
    "local_fragment",
    "resources",
    "rewrite_fragment",
]


def _hrefs(profile: Profile) -> tuple[str, ...]:
    if profile == "tiny":
        return (XLINK_HREF,)
    if profile == "svg2":
        return ("href", XLINK_HREF)
    raise ValueError(f"unknown SVG profile {profile!r}")


def analyze_use_references(document: Document, *, profile: Profile = "tiny") -> ReferenceAnalysis:
    """Inspect same-document ``use`` expansions with profile-specific href precedence."""
    if getattr(document, "root", None) is None:
        return ReferenceAnalysis((), ())
    return xlink.analyze_expansions(
        document, element_names=(_USE_TAG,), href_attributes=_hrefs(profile), ids=("id",)
    )


@dataclass(frozen=True, slots=True)
class Target:
    status: str
    fragment: str | None
    kind: str | None = None
    view: XmlView | None = None
    source: XmlView | None = None


@dataclass(frozen=True, slots=True)
class Stop:
    view: XmlView
    offset: str | None
    style: SpecifiedStyle


@dataclass(frozen=True, slots=True)
class Gradient:
    target: Target
    chain: tuple[Target, ...]
    stops: tuple[Stop, ...]


class Resources:
    """Snapshot local resource occurrences; rebuild after editing the document."""

    def __init__(self, document: Document, profile: Profile):
        self._document = document
        self._hrefs = _hrefs(profile)
        self._index = xlink.LocalIndex(document.root, ids=("id",))
        self._ids = index_by_id(document.root, attribute="id")
        self._views: dict[int, XmlView] = {}
        self._based: set[int] = set()
        root = document.view_at(f"/{expanded_name(document.root)}")
        stack = [(root, False)]
        while stack:
            view, inherited_base = stack.pop()
            key = id(view.node)
            self._views[key] = view
            based = inherited_base or bool(lexical_attribute(view, _BASE))
            if based:
                self._based.add(key)
            stack.extend((child, based) for child in reversed(view.children))

    def _resolve(self, href: str | None, kinds: tuple[str, ...], source: XmlView | None) -> Target:
        resolution = self._index.resolve(href)
        fragment = resolution.fragment
        if fragment is not None and source is not None and id(source.node) in self._based:
            return Target("ambiguous-base", fragment, source=source)
        if resolution.target is None:
            status = "missing" if resolution.kind == "unresolved" else resolution.kind
            return Target(status, fragment, source=source)
        view = self._views[id(resolution.target)]
        namespace = f"{{{SVG_NAMESPACE}}}"
        kind = view.name.removeprefix(namespace)
        if not view.name.startswith(namespace) or kind not in kinds:
            return Target("wrong-kind", fragment, kind, view, source)
        return Target("resolved", fragment, kind, view, source)

    def resolve(self, fragment: str, *, kinds: tuple[str, ...]) -> Target:
        """Resolve a literal fragment ID, supplied without its leading hash."""
        return self._resolve(f"#{fragment}", kinds, None)

    def linked(self, view: XmlView, *, kinds: tuple[str, ...]) -> Target:
        """Resolve the effective href on an occurrence in this document."""
        if view.document is not self._document or id(view.node) not in self._views:
            raise ValueError("SVG reference occurrence is outside this resource snapshot")
        selected = xlink.select_href(view, href_attributes=self._hrefs)
        return self._resolve(None if selected is None else selected[1], kinds, view)

    def gradient(self, fragment: str) -> Gradient:
        """Follow a local gradient template chain and retain the first supplied stops."""
        from .styles import inspect_styles

        first = current = self.resolve(fragment, kinds=_GRADIENTS)
        chain: list[Target] = []
        visits: set[int] = set()
        stops: tuple[XmlView, ...] = ()
        while current.status != "absent":
            if current.status != "resolved" or current.view is None:
                raise ValueError(f"SVG gradient reference: {current.status}")
            view = current.view
            key = id(view.node)
            if key in visits:
                raise ValueError("SVG gradient reference: cycle")
            visits.add(key)
            chain.append(current)
            if not stops:
                stops = tuple(
                    child for child in view.children if child.name == f"{{{SVG_NAMESPACE}}}stop"
                )
            current = self.linked(view, kinds=_GRADIENTS)
        styles = inspect_styles(self._document)
        return Gradient(
            first,
            tuple(chain),
            tuple(Stop(view, lexical_attribute(view, "offset"), styles.at(view)) for view in stops),
        )

    def unused_id(self, stem: str) -> str:
        """Suggest a free literal ID without reserving it or changing the XML."""
        _check_id(stem)
        candidate = stem
        suffix = 0
        while candidate in self._ids:
            suffix += 1
            candidate = f"{stem}-{suffix}"
        return candidate


def resources(document: Document, *, profile: Profile = "svg2") -> Resources:
    return Resources(document, profile)


def _check_id(value: str) -> None:
    if re.fullmatch(_ID, value) is None:
        raise ValueError(f"expected a safe literal SVG ID: {value!r}")


def rewrite_fragment(text: str, old: str, new: str) -> str:
    """Replace one exact local fragment or paint URL, retaining all other text."""
    from .properties import DYNAMIC

    _check_id(old)
    _check_id(new)
    match = _REWRITE.fullmatch(text)
    if match is None:
        raise ValueError("expected a literal SVG fragment or local paint URL")
    group = "url" if match["url"] else "bare"
    tail = match["tail"] or ""
    if "\\" in tail or DYNAMIC.search(tail) or re.search(r"\burl\s*\(", tail, re.IGNORECASE):
        raise ValueError("ambiguous SVG paint fallback")
    if match[group] != old:
        return text
    start, end = match.span(group)
    return text[:start] + new + text[end:]
