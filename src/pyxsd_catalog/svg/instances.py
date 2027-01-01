"""Measure selected local SVG use instances without changing the XML."""

from pyxsd import Document, XmlView, lexical_attribute

from .paths import Path, Profile
from .references import SVG_NAMESPACE, resources
from .shapes import as_path
from .transforms import Affine, parse_transform, transform_path
from .units import LengthContext
from .viewport import _position, _viewport, coordinates

_NS = f"{{{SVG_NAMESPACE}}}"
_SHAPES = ("path", "rect", "circle", "ellipse", "line", "polyline", "polygon")
_TARGETS = (*_SHAPES, "g", "svg", "symbol", "use")
_DEFINITIONS = {
    "defs",
    "linearGradient",
    "radialGradient",
    "pattern",
    "marker",
    "mask",
    "clipPath",
    "filter",
    "title",
    "desc",
    "metadata",
    "style",
}
_MAX_DEPTH = 128
_MAX_OCCURRENCES = 100_000


def instance_paths(
    document: Document,
    use: XmlView,
    *,
    profile: Profile = "svg2",
    outer: LengthContext | None = None,
) -> tuple[Path, ...]:
    """Return the selected instance's raw shape paths in root user space."""
    if use.name != f"{_NS}use" or use.document is not document:
        raise ValueError("expected a use occurrence in the SVG document")
    index = resources(document, profile=profile)
    location = coordinates(document, use, outer=outer)
    result: list[Path] = []
    active: set[int] = set()
    visits = 0

    def expand(view: XmlView, context: LengthContext, matrix: Affine, depth: int) -> None:
        reference = index.linked(view, kinds=_TARGETS)
        target = reference.view
        if reference.status != "resolved" or target is None:
            raise ValueError(f"SVG use reference: {reference.status}")
        key = id(target.node)
        if key in active:
            raise ValueError("SVG use reference: cycle")
        active.add(key)
        matrix = matrix @ Affine(e=_position(view, "x", context), f=_position(view, "y", context))
        visit(target, context, matrix, depth + 1, instance=view)
        active.remove(key)

    def visit(
        view: XmlView,
        context: LengthContext,
        matrix: Affine,
        depth: int,
        *,
        instance: XmlView | None = None,
    ) -> None:
        nonlocal visits
        visits += 1
        if depth > _MAX_DEPTH or visits > _MAX_OCCURRENCES:
            raise ValueError("SVG use instance traversal limit exceeded")
        name = view.name.removeprefix(_NS)
        if (
            not view.name.startswith(_NS)
            or name in _DEFINITIONS
            or (name == "symbol" and instance is None)
        ):
            return
        matrix = matrix @ parse_transform(lexical_attribute(view, "transform") or "")
        if name in _SHAPES:
            result.append(transform_path(as_path(view, context=context, profile=profile), matrix))
            return
        if name == "use":
            expand(view, context, matrix, depth)
            return
        if name in {"svg", "symbol"}:
            context, viewport = _viewport(view, context, instance=instance)
            if context.width == 0 or context.height == 0 or not viewport.a or not viewport.d:
                return
            matrix = matrix @ viewport
        elif name != "g":
            raise ValueError(f"unsupported SVG instance element {name!r}")
        for child in view.children:
            visit(child, context, matrix, depth + 1)

    expand(use, location.lengths, location.to_root, 0)
    return tuple(result)
