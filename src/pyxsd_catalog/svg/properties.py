"""Initial values and supported syntax for static SVG author properties."""

import math
import re

from .paint import parse_paint
from .units import parse_length

GEOMETRY = {
    "path": (),
    "rect": ("x", "y", "width", "height", "rx", "ry"),
    "circle": ("cx", "cy", "r"),
    "ellipse": ("cx", "cy", "rx", "ry"),
    "line": (),
    "polyline": (),
    "polygon": (),
}
UNSUPPORTED_GEOMETRY = frozenset({"d", "transform", "transform-origin", "transform-box"})
PROPERTIES = {
    "color": ("black", True),
    "fill": ("black", True),
    "stroke": ("none", True),
    "fill-rule": ("nonzero", True),
    "stroke-width": ("1", True),
    "stroke-dasharray": ("none", True),
    "opacity": ("1", False),
    "fill-opacity": ("1", True),
    "stroke-opacity": ("1", True),
    "font-family": ("serif", True),
    "font-size": ("medium", True),
    "font-style": ("normal", True),
    "font-weight": ("normal", True),
    "marker-start": ("none", True),
    "marker-mid": ("none", True),
    "marker-end": ("none", True),
    "filter": ("none", False),
    "clip-path": ("none", False),
    "mask": ("none", False),
    "stop-color": ("black", False),
    "stop-opacity": ("1", False),
    "x": ("0", False),
    "y": ("0", False),
    "cx": ("0", False),
    "cy": ("0", False),
    "r": ("0", False),
    "rx": ("auto", False),
    "ry": ("auto", False),
    "width": ("auto", False),
    "height": ("auto", False),
}
_SIGNED_LENGTHS = {"x", "y", "cx", "cy"}
_LENGTHS = {prop for properties in GEOMETRY.values() for prop in properties} | {
    "stroke-width",
    "font-size",
}
_KEYWORDS = {
    "fill-rule": {"nonzero", "evenodd"},
    "font-style": {"normal", "italic", "oblique"},
    "font-weight": {"normal", "bold", "bolder", "lighter"},
    "font-size": {
        "xx-small",
        "x-small",
        "small",
        "medium",
        "large",
        "x-large",
        "xx-large",
        "xxx-large",
        "larger",
        "smaller",
    },
    **dict.fromkeys(("width", "height", "rx", "ry"), frozenset({"auto"})),
}
WIDE = {"initial", "inherit", "unset"}
DYNAMIC = re.compile(r"\b(?:var|calc|env|attr|min|max|clamp)\(", re.IGNORECASE)


def valid(name: str, value: str) -> bool:
    """Check supported literal syntax; dynamic values are classified by the caller."""
    keyword = value.lower()
    if keyword in WIDE or keyword in _KEYWORDS.get(name, ()):
        return True
    try:
        if name in {"fill", "stroke", "color", "stop-color"}:
            paint = parse_paint(value)
            return name in {"fill", "stroke"} or paint.kind in {"color", "currentcolor"}
        if name in _LENGTHS:
            return parse_length(value).value >= 0 or name in _SIGNED_LENGTHS
        if name.endswith("opacity"):
            return math.isfinite(float(value.removesuffix("%")))
        if name == "stroke-dasharray":
            return keyword == "none" or all(
                parse_length(part).value >= 0 for part in re.split(r"\s*,\s*|\s+", value)
            )
        if name == "font-weight":
            return 1 <= float(value) <= 1000
        if name == "font-family":
            return bool(
                re.fullmatch(
                    r"""(?:[\w -]+|'[^']+'|"[^"]+")(?:\s*,\s*(?:[\w -]+|'[^']+'|"[^"]+"))*""", value
                )
            )
        paint = parse_paint(value)
        return paint.kind == "none" or (paint.kind == "url" and paint.fallback is None)
    except ValueError:
        return False
