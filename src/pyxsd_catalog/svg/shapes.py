"""Read equivalent local paths from authoritative SVG attributes."""

import re
from collections.abc import Mapping
from itertools import pairwise

from pyxsd import XmlView, lexical_attribute
from pyxsd.nodes import expanded_name

from .paths import Arc, Line, Path, Profile, Subpath, parse_path
from .primitives import Point, _finite
from .units import _NUMBER, Axis, LengthContext, parse_length, resolve_length

_NS = "{http://www.w3.org/2000/svg}"
_SHAPES = frozenset({"path", "rect", "circle", "ellipse", "line", "polyline", "polygon"})
_SPACE = " \t\r\n"
_POINT_TOKEN = re.compile(rf"({_NUMBER})|([ \t\r\n]+)|,")


def _points(text: str) -> tuple[Point, ...]:
    offset = 0
    comma = False
    values: list[float] = []
    while offset < len(text):
        match = _POINT_TOKEN.match(text, offset)
        if match is None:
            raise ValueError(f"invalid SVG points at offset {offset}")
        number, space = match.groups()
        if number is not None:
            values.append(float(number))
            comma = False
        elif space is None:
            if comma or not values:
                raise ValueError(f"invalid SVG points comma at offset {offset}")
            comma = True
        offset = match.end()
    if comma or len(values) % 2:
        raise ValueError("SVG points require complete coordinate pairs")
    return tuple(Point(x, y) for x, y in zip(values[::2], values[1::2], strict=True))


def _polygon(points: tuple[Point, ...], *, closed: bool) -> Path:
    if not points:
        return Path()
    edges = tuple(Line(start, end) for start, end in pairwise(points))
    return Path((Subpath(points[0], edges, closed),))


def _ellipse(cx: float, cy: float, rx: float, ry: float) -> Path:
    if not rx or not ry:
        return Path()
    _finite(2 * rx, 2 * ry)
    start, end = Point(cx + rx, cy), Point(cx - rx, cy)
    edges = (Arc(start, rx, ry, 0, True, True, end), Arc(end, rx, ry, 0, True, True, start))
    return Path((Subpath(start, edges, True),))


def _rectangle(x: float, y: float, width: float, height: float, rx: float, ry: float) -> Path:
    if not width or not height:
        return Path()
    right, bottom = x + width, y + height
    if not rx or not ry:
        return _polygon(
            (Point(x, y), Point(right, y), Point(right, bottom), Point(x, bottom)), closed=True
        )
    start = Point(x + rx, y)
    top_right = Point(right - rx, y)
    right_top = Point(right, y + ry)
    right_bottom = Point(right, bottom - ry)
    bottom_right = Point(right - rx, bottom)
    bottom_left = Point(x + rx, bottom)
    left_bottom = Point(x, bottom - ry)
    left_top = Point(x, y + ry)
    return Path(
        (
            Subpath(
                start,
                (
                    Line(start, top_right),
                    Arc(top_right, rx, ry, 0, False, True, right_top),
                    Line(right_top, right_bottom),
                    Arc(right_bottom, rx, ry, 0, False, True, bottom_right),
                    Line(bottom_right, bottom_left),
                    Arc(bottom_left, rx, ry, 0, False, True, left_bottom),
                    Line(left_bottom, left_top),
                    Arc(left_top, rx, ry, 0, False, True, start),
                ),
                True,
            ),
        )
    )


def shape_name(receiver: object) -> str:
    """Return the local name of a supported SVG geometry element."""
    name = receiver.name if isinstance(receiver, XmlView) else expanded_name(receiver)
    if not isinstance(name, str) or not name.startswith(_NS) or name[len(_NS) :] not in _SHAPES:
        raise ValueError(f"expected an SVG geometry element, got {name!r}")
    return name[len(_NS) :]


def as_path(
    receiver: object,
    *,
    profile: Profile = "svg2",
    context: LengthContext | None = None,
    overrides: Mapping[str, str] | None = None,
) -> Path:
    """Snapshot an SVG shape in local user units without changing its XML."""
    if profile not in ("svg2", "tiny"):
        raise ValueError(f"unknown SVG profile {profile!r}")
    kind = shape_name(receiver)

    def attribute(name: str) -> str | None:
        if overrides is not None and name in overrides:
            return overrides[name]
        return lexical_attribute(receiver, name)

    def length(
        name: str,
        axis: Axis,
        *,
        nonnegative: bool = False,
        fallback: str | None = None,
    ) -> float:
        raw = attribute(name)
        if raw is None or (
            profile == "svg2"
            and raw.strip(_SPACE) == "auto"
            and name in {"width", "height", "rx", "ry"}
        ):
            raw = fallback
        if raw is None:
            return 0.0
        parsed = parse_length(raw)
        if profile == "tiny" and parsed.unit:
            raise ValueError(f"Tiny {name} must be a unitless length")
        if nonnegative and parsed.value < 0:
            raise ValueError(f"SVG {name} must be non-negative")
        return resolve_length(parsed, axis, context)

    def radii() -> tuple[float, float]:
        rx, ry = attribute("rx"), attribute("ry")
        if profile == "svg2":
            rx = None if rx is None or rx.strip(_SPACE) == "auto" else rx
            ry = None if ry is None or ry.strip(_SPACE) == "auto" else ry
        copy = kind == "rect" or profile == "svg2"
        return (
            length("rx", "x", nonnegative=True, fallback=ry if copy else None),
            length("ry", "y", nonnegative=True, fallback=rx if copy else None),
        )

    if kind == "path":
        return parse_path(attribute("d") or "", profile=profile)
    if kind in ("polyline", "polygon"):
        return _polygon(_points(attribute("points") or ""), closed=kind == "polygon")
    if kind == "line":
        start = Point(length("x1", "x"), length("y1", "y"))
        end = Point(length("x2", "x"), length("y2", "y"))
        return Path((Subpath(start, (Line(start, end),), False),))
    if kind == "rect":
        width = length("width", "x", nonnegative=True)
        height = length("height", "y", nonnegative=True)
        rx, ry = radii()
        return _rectangle(
            length("x", "x"),
            length("y", "y"),
            width,
            height,
            min(rx, width / 2),
            min(ry, height / 2),
        )

    if kind == "circle":
        rx = ry = length("r", "diagonal", nonnegative=True)
    else:
        rx, ry = radii()
    return _ellipse(length("cx", "x"), length("cy", "y"), rx, ry)
