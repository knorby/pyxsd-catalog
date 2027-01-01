"""Interpret SVG paint while retaining specified Color 4 values."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

_CSS_SPACE = " \t\n\r\f"
_LOCAL_PAINT = re.compile(
    r"""url\([ \t\n\r\f]*(?P<quote>['"]?)#(?P<fragment>[^#()'"\\ \t\n\r\f]+)"""
    r"""(?P=quote)[ \t\n\r\f]*\)(?P<fallback>.*)""",
    re.IGNORECASE | re.DOTALL,
)


@dataclass(frozen=True, slots=True)
class SpecifiedColor:
    """A Color 4 space, components (including missing ones), and alpha."""

    space: str
    coordinates: tuple[float | None, ...]
    alpha: float | None


@dataclass(frozen=True, slots=True)
class Paint:
    """A specified paint and its unchanged source spelling."""

    text: str
    kind: Literal["none", "currentcolor", "color", "url"]
    color: SpecifiedColor | None = None
    fragment: str | None = None
    fallback: Paint | None = None


def _literal(text: str) -> Paint:
    normalized = text.strip(_CSS_SPACE)
    if normalized.lower() == "none":
        return Paint(text, "none")
    if normalized.lower() == "currentcolor":
        return Paint(text, "currentcolor")
    if normalized.lower().startswith("url("):
        raise ValueError(f"unsupported SVG paint reference: {text!r}")
    try:
        from tinycss2.color4 import parse_color
    except ImportError as exc:
        raise ImportError("SVG literal paint requires pyxsd-catalog[tinycss2]") from exc
    color = parse_color(normalized)
    if color == "currentcolor":
        return Paint(text, "currentcolor")
    if color is None:
        raise ValueError(f"invalid SVG paint: {text!r}")
    return Paint(text, "color", SpecifiedColor(color.space, tuple(color.coordinates), color.alpha))


def parse_paint(text: str) -> Paint:
    """Parse a paint keyword, literal color or local URL with optional fallback."""
    match = _LOCAL_PAINT.fullmatch(text.strip(_CSS_SPACE))
    if match is None:
        return _literal(text)
    fallback = match["fallback"].strip(_CSS_SPACE)
    return Paint(
        text, "url", fragment=match["fragment"], fallback=_literal(fallback) if fallback else None
    )


def resolve_paint(paint: Paint, *, current: SpecifiedColor, available: bool) -> Paint:
    """Resolve currentColor or an unavailable local server without accessing it."""
    selected = paint
    if paint.kind == "url" and not available:
        selected = paint.fallback or Paint(paint.text, "none")
    if selected.kind == "currentcolor":
        return Paint(selected.text, "color", current)
    return selected
