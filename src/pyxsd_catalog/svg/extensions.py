"""Separate geometry extension collections for Tiny 1.2 and lexical SVG 2."""

from __future__ import annotations

from pyxsd import Extensions
from pyxsd_catalog.svg.geometry import (
    AreaMixin,
    GeometryMixin,
    TinyAreaMixin,
    TinyGeometryMixin,
)
from pyxsd_catalog.svg.references import SVG_NAMESPACE
from pyxsd_catalog.svg.validation import circular_use

COLLECTION_NAME = "pyxsd-catalog:svg"
COLLECTION_REVISION = "1"
COLLECTION_KEY = f"{COLLECTION_NAME}@{COLLECTION_REVISION}"

__all__ = ["svg2_extensions", "svg_extensions"]


def svg_extensions() -> Extensions:
    """Build the Tiny 1.2 geometry methods and additive validation rules."""
    extensions = Extensions(
        collection=COLLECTION_NAME,
        revision=COLLECTION_REVISION,
    )
    for name in ("rect", "circle", "ellipse"):
        extensions.for_element(f"{{{SVG_NAMESPACE}}}{name}", fallback="view", mixin=TinyAreaMixin)
    for name in ("path", "line", "polyline", "polygon"):
        extensions.for_element(
            f"{{{SVG_NAMESPACE}}}{name}", fallback="view", mixin=TinyGeometryMixin
        )
    extensions.for_document(circular_use)
    return extensions


def svg2_extensions() -> Extensions:
    """Build explicitly selected SVG 2 geometry methods for lexical XML."""
    extensions = Extensions(collection="pyxsd-catalog:svg2", revision="1")
    for name in ("rect", "circle", "ellipse"):
        extensions.for_element(f"{{{SVG_NAMESPACE}}}{name}", mixin=AreaMixin)
    for name in ("path", "line", "polyline", "polygon"):
        extensions.for_element(f"{{{SVG_NAMESPACE}}}{name}", mixin=GeometryMixin)
    return extensions
