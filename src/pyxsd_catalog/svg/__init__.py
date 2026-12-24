"""SVG Tiny 1.2 schema operations, local geometry and trusted extensions."""

from __future__ import annotations

from pyxsd_catalog.svg.extensions import svg_extensions
from pyxsd_catalog.svg.geometry import (
    CircleMixin,
    EllipseMixin,
    RectangleMixin,
    circle_area,
    circle_contains_point,
    circle_local_bounds,
    ellipse_area,
    ellipse_contains_point,
    ellipse_local_bounds,
    rectangle_area,
    rectangle_contains_point,
    rectangle_local_bounds,
)
from pyxsd_catalog.svg.schemas import compile_schema, fetch_schema

__all__ = [
    "CircleMixin",
    "EllipseMixin",
    "RectangleMixin",
    "circle_area",
    "circle_contains_point",
    "circle_local_bounds",
    "compile_schema",
    "ellipse_area",
    "ellipse_contains_point",
    "ellipse_local_bounds",
    "fetch_schema",
    "rectangle_area",
    "rectangle_contains_point",
    "rectangle_local_bounds",
    "svg_extensions",
]
