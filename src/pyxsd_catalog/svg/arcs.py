"""Endpoint-to-center conversion for SVG elliptical arcs."""

from __future__ import annotations

import math
from dataclasses import dataclass

from pyxsd_catalog.svg.paths import Arc
from pyxsd_catalog.svg.primitives import Point, Vector


@dataclass(frozen=True, slots=True)
class CenterArc:
    center: Point
    u: Vector
    v: Vector
    start_angle: float
    delta: float

    def at_angle(self, angle: float) -> Point:
        c, s = math.cos(angle), math.sin(angle)
        return Point(
            self.center.x + self.u.x * c + self.v.x * s,
            self.center.y + self.u.y * c + self.v.y * s,
        )


def center_arc(arc: Arc) -> CenterArc:
    """Resolve the actual ellipse and directed sweep specified by an endpoint arc."""
    rx, ry = abs(arc.rx), abs(arc.ry)
    if not rx or not ry or arc.start == arc.end:
        raise ValueError("center form requires a nondegenerate arc")
    phi = math.radians(arc.rotation % 360)
    c, s = math.cos(phi), math.sin(phi)
    dx = arc.start.x / 2 - arc.end.x / 2
    dy = arc.start.y / 2 - arc.end.y / 2
    x = (c * dx + s * dy) / rx
    y = (-s * dx + c * dy) / ry
    scale = math.hypot(x, y)
    if not 0 < scale < math.inf:
        raise ValueError("arc cannot be represented at this coordinate scale")
    if scale >= 1:
        rx *= scale
        ry *= scale
        ox = oy = 0.0
        x /= scale
        y /= scale
    else:
        sign = -1 if arc.large == arc.sweep else 1
        factor = sign * math.sqrt((1 - scale) * (1 + scale))
        ox, oy = factor * y / scale, -factor * x / scale
    u, v = Vector(rx * c, rx * s), Vector(-ry * s, ry * c)
    center = Point(
        arc.start.x / 2 + arc.end.x / 2 + u.x * ox + v.x * oy,
        arc.start.y / 2 + arc.end.y / 2 + u.y * ox + v.y * oy,
    )
    start = math.atan2(y - oy, x - ox)
    end = math.atan2(-y - oy, -x - ox)
    delta = (end - start) % math.tau if arc.sweep else -((start - end) % math.tau)
    return CenterArc(center, u, v, start, delta)
