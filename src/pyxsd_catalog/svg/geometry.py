"""Local-user-unit SVG Tiny 1.2 shape geometry and layout-neutral mixins.

Implements sections 9.2-9.4 bounds, enclosed area and closed-boundary point
containment before stroke, paint, clipping, transforms, animation or layout.
Only finite unitless lengths are accepted; missing coordinates default to zero,
zero-size or zero-radius shapes are empty and contain no point, and a lone
rounded-rectangle radius is copied with each radius clamped independently to half
the corresponding dimension. Negative dimensions, unsupported unit-bearing or
non-finite lengths and non-finite results raise ``ValueError`` explicitly.
"""

from __future__ import annotations

import math
import re
from typing import Any

from pyxsd import lexical_attribute, operation
from pyxsd_catalog.svg.validation import negative_dimensions_rule

_NUMBER_RE = re.compile(r"^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$")

__all__ = [
    "CircleMixin",
    "EllipseMixin",
    "RectangleMixin",
    "circle_area",
    "circle_contains_point",
    "circle_local_bounds",
    "ellipse_area",
    "ellipse_contains_point",
    "ellipse_local_bounds",
    "rectangle_area",
    "rectangle_contains_point",
    "rectangle_local_bounds",
]


def _parse_length(raw: str, name: str, *, non_negative: bool = False) -> float:
    text = raw.strip()
    if not _NUMBER_RE.fullmatch(text):
        raise ValueError(f"{name} must be a finite unitless length, got {raw!r}")
    value = float(text)
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite, got {raw!r}")
    if non_negative and value < 0.0:
        raise ValueError(f"{name} must be non-negative, got {raw!r}")
    return value


def _attr_length(receiver: Any, name: str, *, non_negative: bool = False) -> float:
    raw = lexical_attribute(receiver, name)
    if raw is None:
        return 0.0
    return _parse_length(raw, name, non_negative=non_negative)


def _query_point(x: float, y: float) -> tuple[float, float]:
    try:
        px = float(x)
        py = float(y)
    except (TypeError, ValueError) as exc:
        raise TypeError(f"point coordinates must be real numbers, got {x!r}, {y!r}") from exc
    if not (math.isfinite(px) and math.isfinite(py)):
        raise ValueError(f"point coordinates must be finite, got {x!r}, {y!r}")
    return px, py


def _finite_result(values: tuple[float, ...]) -> None:
    if not all(math.isfinite(value) for value in values):
        raise ValueError("geometry result overflowed to a non-finite value")


def _rect_radii(rect: Any, width: float, height: float) -> tuple[float, float]:
    raw_rx = lexical_attribute(rect, "rx")
    raw_ry = lexical_attribute(rect, "ry")
    if raw_rx is None and raw_ry is None:
        return 0.0, 0.0
    if raw_rx is None:
        text_rx = raw_ry
        text_ry = raw_ry
    elif raw_ry is None:
        text_rx = raw_rx
        text_ry = raw_rx
    else:
        text_rx = raw_rx
        text_ry = raw_ry
    rx = min(_parse_length(text_rx, "rx", non_negative=True), width / 2.0)
    ry = min(_parse_length(text_ry, "ry", non_negative=True), height / 2.0)
    return rx, ry


def _rect_params(rect: Any) -> tuple[float, float, float, float, float, float]:
    x = _attr_length(rect, "x")
    y = _attr_length(rect, "y")
    width = _attr_length(rect, "width", non_negative=True)
    height = _attr_length(rect, "height", non_negative=True)
    _finite_result((width, height, x + width, y + height))
    rx, ry = _rect_radii(rect, width, height)
    return x, y, width, height, rx, ry


def rectangle_local_bounds(rect: Any) -> tuple[float, float, float, float]:
    """Return ``(x, y, width, height)`` in local user units for an SVG ``rect``.

    :param rect: Bound, lexical or view receiver carrying SVG ``rect`` attributes.
    :returns: Four finite floats; omitted ``x`` and ``y`` default to ``0.0``.
    :raises ValueError: On negative dimensions or radii, unit-bearing or non-finite
        lengths, or non-finite bounds extents.
    """
    x, y, width, height, _, _ = _rect_params(rect)
    return (x, y, width, height)


def rectangle_area(rect: Any) -> float:
    """Return the enclosed area of a (possibly rounded) SVG ``rect`` in square units.

    For rounded corners the area is ``width * height - (4 - pi) * rx * ry`` using
    copied and independently clamped radii.

    :raises ValueError: On negative dimensions, unsupported lengths or non-finite results.
    """
    _, _, width, height, rx, ry = _rect_params(rect)
    area = width * height - (4.0 - math.pi) * rx * ry
    _finite_result((area,))
    return area


def rectangle_contains_point(rect: Any, x: float, y: float) -> bool:
    """Return whether ``(x, y)`` lies in the closed (possibly rounded) ``rect``.

    Empty rectangles (zero width or height) contain no point. Boundary points are
    inside; corner points outside the rounded quarter-ellipse are outside.

    :raises ValueError: On invalid shape lengths, non-finite shape extents or non-finite query points.
    :raises TypeError: If ``x`` or ``y`` cannot be interpreted as a real number.
    """
    px, py = _query_point(x, y)
    bx, by, width, height, rx, ry = _rect_params(rect)
    if width == 0.0 or height == 0.0:
        return False
    if not (bx <= px <= bx + width and by <= py <= by + height):
        return False
    if rx == 0.0 or ry == 0.0:
        return True
    corners = (
        (bx + rx, by + ry, px < bx + rx and py < by + ry),
        (bx + width - rx, by + ry, px > bx + width - rx and py < by + ry),
        (bx + rx, by + height - ry, px < bx + rx and py > by + height - ry),
        (
            bx + width - rx,
            by + height - ry,
            px > bx + width - rx and py > by + height - ry,
        ),
    )
    for cx, cy, in_corner in corners:
        if in_corner:
            distance = math.hypot((px - cx) / rx, (py - cy) / ry)
            if distance > 1.0:
                return False
    return True


def _circle_params(circle: Any) -> tuple[float, float, float]:
    cx = _attr_length(circle, "cx")
    cy = _attr_length(circle, "cy")
    radius = _attr_length(circle, "r", non_negative=True)
    _finite_result((cx - radius, cy - radius, cx + radius, cy + radius, 2.0 * radius))
    return cx, cy, radius


def circle_local_bounds(circle: Any) -> tuple[float, float, float, float]:
    """Return ``(cx - r, cy - r, 2r, 2r)`` for an SVG ``circle`` in local units.

    :raises ValueError: On negative ``r``, unit-bearing or non-finite lengths or overflow.
    """
    cx, cy, radius = _circle_params(circle)
    return (cx - radius, cy - radius, 2.0 * radius, 2.0 * radius)


def circle_area(circle: Any) -> float:
    """Return the enclosed area ``pi * r * r`` of an SVG ``circle``.

    :raises ValueError: On negative ``r``, unsupported lengths or non-finite area.
    """
    _, _, radius = _circle_params(circle)
    area = math.pi * radius * radius
    _finite_result((area,))
    return area


def circle_contains_point(circle: Any, x: float, y: float) -> bool:
    """Return whether ``(x, y)`` lies in the closed disk of an SVG ``circle``.

    A zero-radius circle is empty and contains no point, including its center.

    :raises ValueError: On invalid circle lengths or non-finite query coordinates.
    :raises TypeError: If ``x`` or ``y`` cannot be interpreted as a real number.
    """
    px, py = _query_point(x, y)
    cx, cy, radius = _circle_params(circle)
    if radius == 0.0:
        return False
    return math.hypot(px - cx, py - cy) <= radius


def _ellipse_params(ellipse: Any) -> tuple[float, float, float, float]:
    cx = _attr_length(ellipse, "cx")
    cy = _attr_length(ellipse, "cy")
    rx = _attr_length(ellipse, "rx", non_negative=True)
    ry = _attr_length(ellipse, "ry", non_negative=True)
    _finite_result((cx - rx, cy - ry, cx + rx, cy + ry, 2.0 * rx, 2.0 * ry))
    return cx, cy, rx, ry


def ellipse_local_bounds(ellipse: Any) -> tuple[float, float, float, float]:
    """Return ``(cx - rx, cy - ry, 2rx, 2ry)`` for an SVG ``ellipse`` in local units.

    :raises ValueError: On negative radii, unit-bearing lengths or overflow.
    """
    cx, cy, rx, ry = _ellipse_params(ellipse)
    return (cx - rx, cy - ry, 2.0 * rx, 2.0 * ry)


def ellipse_area(ellipse: Any) -> float:
    """Return the enclosed area ``pi * rx * ry`` of an SVG ``ellipse``.

    :raises ValueError: On negative radii, unsupported lengths or non-finite area.
    """
    _, _, rx, ry = _ellipse_params(ellipse)
    area = math.pi * rx * ry
    _finite_result((area,))
    return area


def ellipse_contains_point(ellipse: Any, x: float, y: float) -> bool:
    """Return whether ``(x, y)`` lies in the closed region of an SVG ``ellipse``.

    If either radius is zero the ellipse is empty and contains no point.

    :raises ValueError: On invalid ellipse radii or non-finite query coordinates.
    :raises TypeError: If ``x`` or ``y`` cannot be interpreted as a real number.
    """
    px, py = _query_point(x, y)
    cx, cy, rx, ry = _ellipse_params(ellipse)
    if rx == 0.0 or ry == 0.0:
        return False
    return math.hypot((px - cx) / rx, (py - cy) / ry) <= 1.0


class RectangleMixin:
    """Layout-neutral geometry methods for SVG ``rect`` receivers."""

    __slots__ = ()

    @operation
    def area(self) -> float:
        """Return the enclosed local area of this rectangle.

        :example: area()
        """
        return rectangle_area(self)

    @operation
    def local_bounds(self) -> tuple[float, float, float, float]:
        """Return local ``(x, y, width, height)`` bounds of this rectangle.

        :example: local_bounds()
        """
        return rectangle_local_bounds(self)

    @operation
    def contains_point(self, x: float, y: float) -> bool:
        """Return whether local point ``(x, y)`` lies in this closed rectangle.

        :param x: Local x coordinate in user units.
        :param y: Local y coordinate in user units.
        :example: contains_point(x=14, y=8)
        """
        return rectangle_contains_point(self, x, y)

    _negative_dimensions = negative_dimensions_rule


class CircleMixin:
    """Layout-neutral geometry methods for SVG ``circle`` receivers."""

    __slots__ = ()

    @operation
    def area(self) -> float:
        """Return the enclosed local area of this circle.

        :example: area()
        """
        return circle_area(self)

    @operation
    def local_bounds(self) -> tuple[float, float, float, float]:
        """Return local ``(cx - r, cy - r, 2r, 2r)`` bounds of this circle.

        :example: local_bounds()
        """
        return circle_local_bounds(self)

    @operation
    def contains_point(self, x: float, y: float) -> bool:
        """Return whether local point ``(x, y)`` lies in this closed circle.

        :param x: Local x coordinate in user units.
        :param y: Local y coordinate in user units.
        :example: contains_point(x=50, y=40)
        """
        return circle_contains_point(self, x, y)

    _negative_dimensions = negative_dimensions_rule


class EllipseMixin:
    """Layout-neutral geometry methods for SVG ``ellipse`` receivers."""

    __slots__ = ()

    @operation
    def area(self) -> float:
        """Return the enclosed local area of this ellipse.

        :example: area()
        """
        return ellipse_area(self)

    @operation
    def local_bounds(self) -> tuple[float, float, float, float]:
        """Return local ``(cx - rx, cy - ry, 2rx, 2ry)`` bounds of this ellipse.

        :example: local_bounds()
        """
        return ellipse_local_bounds(self)

    @operation
    def contains_point(self, x: float, y: float) -> bool:
        """Return whether local point ``(x, y)`` lies in this closed ellipse.

        :param x: Local x coordinate in user units.
        :param y: Local y coordinate in user units.
        :example: contains_point(x=70, y=40)
        """
        return ellipse_contains_point(self, x, y)

    _negative_dimensions = negative_dimensions_rule
