"""Resolve SVG user coordinate systems without consulting a renderer."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from pyxsd import lexical_attribute
from pyxsd_catalog.svg.primitives import Box
from pyxsd_catalog.svg.references import SVG_NAMESPACE
from pyxsd_catalog.svg.transforms import Affine, _numbers, parse_transform
from pyxsd_catalog.svg.units import Axis, LengthContext, parse_length, resolve_length

if TYPE_CHECKING:
    from pyxsd import Document, XmlView

_SVG = f"{{{SVG_NAMESPACE}}}svg"
_ALIGN = {"Min": 0.0, "Mid": 0.5, "Max": 1.0}
_ALIGNMENTS = {f"x{x}Y{y}": (ax, ay) for x, ax in _ALIGN.items() for y, ay in _ALIGN.items()}


@dataclass(frozen=True, slots=True)
class Coordinates:
    lengths: LengthContext
    to_root: Affine
    to_viewport: Affine


def viewport_map(view_box: Box, viewport: Box, aspect: str = "xMidYMid meet") -> Affine:
    if min(view_box.width, view_box.height) <= 0:
        raise ValueError("viewBox dimensions must be positive")
    parts = aspect.split()
    if not 1 <= len(parts) <= 2 or (len(parts) == 2 and parts[1] not in ("meet", "slice")):
        raise ValueError("invalid preserveAspectRatio")
    alignment = parts[0]
    sx, sy = viewport.width / view_box.width, viewport.height / view_box.height
    x, y = viewport.x, viewport.y
    if alignment != "none":
        if alignment not in _ALIGNMENTS:
            raise ValueError("invalid preserveAspectRatio alignment")
        ax, ay = _ALIGNMENTS[alignment]
        scale = max(sx, sy) if parts[-1] == "slice" else min(sx, sy)
        sx = sy = scale
        x += ax * (viewport.width - sx * view_box.width)
        y += ay * (viewport.height - sy * view_box.height)
    return Affine(a=sx, d=sy, e=x - sx * view_box.x, f=y - sy * view_box.y)


def _size(
    view: XmlView, name: str, context: LengthContext, instance: XmlView | None = None
) -> float | None:
    text = lexical_attribute(view, name)
    if instance is not None:
        override = lexical_attribute(instance, name)
        if override is not None and override.strip() != "auto":
            text = override
    axis: Axis = "x" if name == "width" else "y"
    if text is None or text.strip() == "auto":
        return context.width if axis == "x" else context.height
    value = resolve_length(parse_length(text), axis, context)
    if value < 0:
        raise ValueError(f"SVG viewport {name} must be nonnegative")
    return value


def _position(view: XmlView, name: Axis, context: LengthContext) -> float:
    text = lexical_attribute(view, name)
    return resolve_length(parse_length(text), name, context) if text is not None else 0.0


def _viewport(
    view: XmlView, parent: LengthContext, *, root: bool = False, instance: XmlView | None = None
) -> tuple[LengthContext, Affine]:
    width = _size(view, "width", parent, instance)
    height = _size(view, "height", parent, instance)
    x, y = (0.0, 0.0) if root else (_position(view, "x", parent), _position(view, "y", parent))
    text = lexical_attribute(view, "viewBox")
    if text is None:
        return LengthContext(width, height, parent.em, parent.ex), Affine(e=x, f=y)
    values = _numbers(text)
    if len(values) != 4 or min(values[2:]) <= 0:
        raise ValueError("viewBox requires four numbers and positive dimensions")
    if width is None or height is None:
        raise ValueError("viewBox requires resolved viewport width and height")
    box = Box(*values)
    aspect = lexical_attribute(view, "preserveAspectRatio")
    matrix = viewport_map(
        box, Box(x, y, width, height), "xMidYMid meet" if aspect is None else aspect
    )
    return LengthContext(box.width, box.height, parent.em, parent.ex), matrix


def _ancestors(document: Document, view: XmlView) -> tuple[XmlView, ...]:
    if view.document is not document:
        raise ValueError("SVG occurrence belongs to another document")
    steps = view.location.path
    address = ""
    result = []
    for step in steps:
        address += f"/{step.name}[{step.index}]"
        result.append(document.view_at(address))
    return tuple(result)


def coordinates(
    document: Document, view: XmlView, *, outer: LengthContext | None = None
) -> Coordinates:
    """Map the occurrence's local user units to root and outer viewport units."""
    chain = _ancestors(document, view)
    if chain[0].name != _SVG:
        raise ValueError("coordinate traversal requires an SVG document root")
    context, root_map = _viewport(chain[0], outer or LengthContext(), root=True)
    root_transform = parse_transform(lexical_attribute(chain[0], "transform") or "")
    to_root = Affine()
    for current in chain[1:]:
        transform = parse_transform(lexical_attribute(current, "transform") or "")
        to_root = to_root @ transform
        if current.name == _SVG:
            context, mapping = _viewport(current, context)
            to_root = to_root @ mapping
    return Coordinates(context, to_root, root_transform @ root_map @ to_root)
