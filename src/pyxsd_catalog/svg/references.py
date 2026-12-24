"""Same-document SVG ``xlink:href`` interpretation and local ``use`` cycles.

References resolve only against same-document ``#fragment`` identifiers. External
resource references are classified and never dereferenced or fetched. Ambiguous,
unresolved and malformed fragments are recorded separately from proven cycles.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, replace
from typing import Any

from pyxsd import lexical_attribute
from pyxsd.locations import IssueLocation, PathStep

SVG_NAMESPACE = "http://www.w3.org/2000/svg"
XLINK_NAMESPACE = "http://www.w3.org/1999/xlink"
XLINK_HREF = f"{{{XLINK_NAMESPACE}}}href"

_USE_TAG = f"{{{SVG_NAMESPACE}}}use"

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
]


@dataclass(frozen=True, slots=True)
class UseCycle:
    """One proven local ``use`` cycle in document-edge order.

    ``chain`` repeats the starting ``#id`` at the end (for example
    ``("#a", "#b", "#a")``). ``primary_location`` is the ``xlink:href`` attribute
    location of the edge closing the cycle, ``related_locations`` are the other
    referencing edges' ``xlink:href`` locations, and ``sequence`` is the smallest
    document-order sequence number among the cycle's referencing elements.
    """

    chain: tuple[str, ...]
    primary_location: IssueLocation
    related_locations: tuple[IssueLocation, ...]
    sequence: int


@dataclass(frozen=True, slots=True)
class UnresolvedReference:
    """A reference whose target is not a single unambiguous local element.

    ``kind`` is ``"ambiguous"``, ``"unresolved"``, ``"malformed"`` or
    ``"external"``. ``location`` is the referencing ``xlink:href`` attribute;
    ``related_locations`` holds candidate target element locations for
    ``"ambiguous"`` and is empty otherwise. ``sequence`` is the referencing
    element's pre-order sequence number in the document.
    """

    kind: str
    fragment: str
    location: IssueLocation
    related_locations: tuple[IssueLocation, ...]
    sequence: int


@dataclass(frozen=True, slots=True)
class ReferenceAnalysis:
    """Proven local ``use`` cycles and non-graph reference records.

    Both tuples are ordered deterministically by document occurrence. Only
    uniquely resolved same-document references participate in ``cycles``.
    """

    cycles: tuple[UseCycle, ...]
    unresolved: tuple[UnresolvedReference, ...]


def classify_reference(href: str | None) -> str:
    """Classify an ``xlink:href`` value without dereferencing it.

    Returns ``"absent"`` for ``None``, ``"local"`` for a well-formed ``#fragment``
    (nonempty, without whitespace or extra ``#`` characters), ``"malformed"`` for
    empty or malformed fragment spellings, and ``"external"`` for any non-fragment
    reference (absolute URI, relative path or scheme-relative URI).
    """
    if href is None:
        return "absent"
    text = href.strip()
    if not text.startswith("#"):
        return "external" if text else "malformed"
    fragment = text[1:]
    if not fragment or any(ch.isspace() or ch == "#" for ch in fragment):
        return "malformed"
    return "local"


def local_fragment(href: str | None) -> str | None:
    """Return the fragment identifier of a local ``#fragment`` reference, else ``None``."""
    if href is None or classify_reference(href) != "local":
        return None
    return href.strip()[1:]


@dataclass(frozen=True, slots=True)
class _Edge:
    target_id: str
    href_location: IssueLocation
    sequence: int


def _location_for_path(document: Any, path: tuple[PathStep, ...]) -> IssueLocation:
    address = "".join(f"/{step.name}[{step.index}]" for step in path)
    return document.view_at(address).location


def analyze_use_references(document: Any) -> ReferenceAnalysis:
    """Index document IDs once and find proven local ``use`` cycles and notes.

    Element ``id`` attributes (unprefixed SVG ``id``) and nested group membership
    of ``<use>`` elements are collected in one iterative pre-order walk. A ``use``
    with an ``id`` also references its target in its own expansion, so its edges
    belong to its enclosing ``id`` scopes including itself. Only local fragments
    resolving to exactly one element create graph edges. Cycles are traversed
    iteratively with an active path and a completed set, and external links are
    never fetched. No public document model is retained after this call.
    """
    root = getattr(document, "root", None)
    if root is None:
        return ReferenceAnalysis((), ())

    id_order: list[str] = []
    id_paths: dict[str, list[tuple[PathStep, ...]]] = {}
    uses: list[tuple[tuple[PathStep, ...], tuple[str, ...], str | None, int]] = []

    # LexicalElement documents ``_name_`` as its expanded Clark name store and
    # exposes no public live expanded-name property (recorded source_location is
    # stale after renames); tracked as a core accessor follow-up.
    counter = 0
    stack: list[tuple[Any, tuple[PathStep, ...], tuple[str, ...]]] = [
        (root, (PathStep(root._name_, 1),), ())
    ]
    while stack:
        node, path, enclosing = stack.pop()
        counter += 1
        node_id = lexical_attribute(node, "id")
        ids_here = enclosing
        if node_id:
            if node_id not in id_paths:
                id_order.append(node_id)
                id_paths[node_id] = []
            id_paths[node_id].append(path)
            ids_here = (*enclosing, node_id)
        if node._name_ == _USE_TAG:
            uses.append((path, ids_here, lexical_attribute(node, XLINK_HREF), counter))
        children = node.children
        if children:
            counts: dict[str, int] = {}
            next_items = []
            for child in children:
                cname = child._name_
                cindex = counts.get(cname, 0) + 1
                counts[cname] = cindex
                next_items.append((child, (*path, PathStep(cname, cindex)), ids_here))
            stack.extend(reversed(next_items))

    adjacency: dict[str, list[_Edge]] = {node_id: [] for node_id in id_order}
    unresolved: list[UnresolvedReference] = []
    for path, ids_here, raw_href, seq in uses:
        element_location = _location_for_path(document, path)
        href_location = replace(element_location, attribute=XLINK_HREF, span=None)
        if raw_href is None:
            continue
        kind = classify_reference(raw_href)
        if kind == "external" or kind == "malformed":
            unresolved.append(UnresolvedReference(kind, raw_href, href_location, (), seq))
            continue
        fragment = raw_href.strip()[1:]
        candidates = id_paths.get(fragment, [])
        if not candidates:
            unresolved.append(UnresolvedReference("unresolved", fragment, href_location, (), seq))
        elif len(candidates) > 1:
            unresolved.append(
                UnresolvedReference(
                    "ambiguous",
                    fragment,
                    href_location,
                    tuple(_location_for_path(document, item) for item in candidates),
                    seq,
                )
            )
        else:
            for source_id in dict.fromkeys(ids_here):
                adjacency[source_id].append(_Edge(fragment, href_location, seq))

    color: dict[str, int] = {}
    cycles: list[UseCycle] = []
    for start in id_order:
        if color.get(start, 0):
            continue
        color[start] = 1
        active_ids = [start]
        active_edges: list[_Edge] = []
        active_stack: list[tuple[str, Iterator[_Edge]]] = [(start, iter(adjacency[start]))]
        while active_stack:
            node_id, edge_iter = active_stack[-1]
            advanced = False
            for edge in edge_iter:
                target = edge.target_id
                state = color.get(target, 0)
                if state == 1:
                    position = active_ids.index(target)
                    cycle_ids = active_ids[position:]
                    chain = tuple(f"#{item}" for item in (*cycle_ids, target))
                    cycle_edges = (*active_edges[position:], edge)
                    cycles.append(
                        UseCycle(
                            chain,
                            edge.href_location,
                            tuple(item.href_location for item in cycle_edges[:-1]),
                            min(item.sequence for item in cycle_edges),
                        )
                    )
                    continue
                if state == 2:
                    continue
                color[target] = 1
                active_ids.append(target)
                active_edges.append(edge)
                active_stack.append((target, iter(adjacency[target])))
                advanced = True
                break
            if not advanced:
                active_stack.pop()
                active_ids.pop()
                if active_edges:
                    active_edges.pop()
                color[node_id] = 2

    cycles.sort(key=lambda item: item.sequence)
    return ReferenceAnalysis(tuple(cycles), tuple(unresolved))
