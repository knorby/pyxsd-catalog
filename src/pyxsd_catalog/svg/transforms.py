"""SVG transform lists and exact affine transformations of path geometry."""

from __future__ import annotations

import math
import re
from dataclasses import astuple, dataclass
from itertools import pairwise

from pyxsd_catalog.svg.arcs import center_arc
from pyxsd_catalog.svg.curves import _angle_parameter
from pyxsd_catalog.svg.paths import Arc, Cubic, Line, Path, Quadratic, Segment, Subpath
from pyxsd_catalog.svg.primitives import Box, Point, Vector, _finite
from pyxsd_catalog.svg.units import _NUMBER

_SPACE = " \t\r\n"
_NUMBER_TOKEN = re.compile(_NUMBER)
_FUNCTION = re.compile(r"([a-zA-Z]+)[ \t\r\n]*\(([^()]*)\)")
_SEPARATOR = re.compile(r"[ \t\r\n]*,[ \t\r\n]*|[ \t\r\n]+")


@dataclass(frozen=True, slots=True)
class Affine:
    """The six SVG matrix entries in `matrix(a b c d e f)` order."""

    a: float = 1.0
    b: float = 0.0
    c: float = 0.0
    d: float = 1.0
    e: float = 0.0
    f: float = 0.0

    def __post_init__(self) -> None:
        _finite(self.a, self.b, self.c, self.d, self.e, self.f)

    def __matmul__(self, other: Affine) -> Affine:
        p = self.point(Point(other.e, other.f))
        u = self.vector(Vector(other.a, other.b))
        v = self.vector(Vector(other.c, other.d))
        return Affine(u.x, u.y, v.x, v.y, p.x, p.y)

    def point(self, p: Point) -> Point:
        return Point(self.a * p.x + self.c * p.y + self.e, self.b * p.x + self.d * p.y + self.f)

    def vector(self, v: Vector) -> Vector:
        return Vector(self.a * v.x + self.c * v.y, self.b * v.x + self.d * v.y)

    def enclosure(self, box: Box) -> Box:
        vertices = [
            self.point(Point(x, y)) for x in (box.x, box.right) for y in (box.y, box.bottom)
        ]
        x, y = min(p.x for p in vertices), min(p.y for p in vertices)
        return Box(x, y, max(p.x for p in vertices) - x, max(p.y for p in vertices) - y)

    def inverse(self) -> Affine:
        scale = max(abs(self.a), abs(self.b), abs(self.c), abs(self.d))
        if not scale:
            raise ValueError("singular affine matrix")
        a, b, c, d = (value / scale for value in (self.a, self.b, self.c, self.d))
        det = a * d - b * c
        if not det:
            raise ValueError("singular affine matrix")
        inverse = Affine(
            (d / det) / scale, (-b / det) / scale, (-c / det) / scale, (a / det) / scale
        )
        return inverse @ Affine(e=-self.e, f=-self.f)

    def decompose(self) -> tuple[Affine, Affine, Affine, Affine]:
        """Factor into translation, rotation, x-shear and signed scale."""
        scale_x = math.hypot(self.a, self.b)
        if not scale_x:
            raise ValueError("singular affine matrix")
        c, s = self.a / scale_x, self.b / scale_x
        scale_y = c * self.d - s * self.c
        if not scale_y:
            raise ValueError("singular affine matrix")
        return (
            Affine(e=self.e, f=self.f),
            Affine(c, s, -s, c),
            Affine(c=(c * self.c + s * self.d) / scale_y),
            Affine(a=scale_x, d=scale_y),
        )


def _numbers(text: str) -> tuple[float, ...]:
    text = text.strip(_SPACE)
    pos = 0
    values = []
    while pos < len(text):
        number = _NUMBER_TOKEN.match(text, pos)
        if number is None:
            raise ValueError(f"expected number at offset {pos}")
        values.append(float(number[0]))
        pos = number.end()
        if pos < len(text):
            separator = _SEPARATOR.match(text, pos)
            if separator is None or separator.end() == len(text):
                raise ValueError(f"expected number separator at offset {pos}")
            pos = separator.end()
    _finite(*values)
    return tuple(values)


def _matrix(name: str, v: tuple[float, ...]) -> Affine:
    if name == "matrix" and len(v) == 6:
        return Affine(*v)
    if name == "translate" and len(v) in (1, 2):
        return Affine(e=v[0], f=v[1] if len(v) == 2 else 0.0)
    if name == "scale" and len(v) in (1, 2):
        return Affine(a=v[0], d=v[-1])
    if name == "rotate" and len(v) in (1, 3):
        angle = math.radians(v[0] % 360)
        c, s = math.cos(angle), math.sin(angle)
        rotation = Affine(c, s, -s, c)
        if len(v) == 3:
            return Affine(e=v[1], f=v[2]) @ rotation @ Affine(e=-v[1], f=-v[2])
        return rotation
    if name in ("skewX", "skewY") and len(v) == 1:
        value = math.tan(math.radians(v[0] % 180))
        return Affine(c=value) if name == "skewX" else Affine(b=value)
    raise ValueError(f"invalid SVG transform {name} with {len(v)} operands")


def parse_transform(text: str) -> Affine:
    if not isinstance(text, str):
        raise TypeError("transform text must be a string")
    text = text.strip(_SPACE)
    result = Affine()
    pos = 0
    while pos < len(text):
        function = _FUNCTION.match(text, pos)
        if function is None:
            raise ValueError(f"expected transform at offset {pos}")
        result = result @ _matrix(function[1], _numbers(function[2]))
        pos = function.end()
        if pos < len(text):
            separator = _SEPARATOR.match(text, pos)
            if separator is None or separator.end() == len(text):
                raise ValueError(f"expected transform separator at offset {pos}")
            pos = separator.end()
    return result


def format_transform(matrix: Affine) -> str:
    return "matrix(" + " ".join(repr(x) for x in astuple(matrix)) + ")"


def _transform_arc(segment: Arc, matrix: Affine) -> tuple[Segment, ...]:
    arc = center_arc(segment)
    u, v = matrix.vector(arc.u), matrix.vector(arc.v)
    start, end = matrix.point(segment.start), matrix.point(segment.end)
    scale = max(abs(u.x), abs(u.y), abs(v.x), abs(v.y))
    if not scale:
        return (Line(start, end),)
    a, b, c, d = u.x / scale, u.y / scale, v.x / scale, v.y / scale
    det = a * d - b * c
    if not det:
        theta = math.atan2(c, a) if math.hypot(a, c) >= math.hypot(b, d) else math.atan2(d, b)
        turns = sorted(
            t
            for angle in (theta, theta + math.pi)
            if 0 < (t := _angle_parameter(angle, arc.start_angle, arc.delta)) < 1
        )
        vertices = [
            start,
            *(matrix.point(arc.at_angle(arc.start_angle + t * arc.delta)) for t in turns),
            end,
        ]
        return tuple(Line(p, q) for p, q in pairwise(vertices))
    xx, yy, xy = a * a + c * c, b * b + d * d, a * b + c * d
    phi = 0.5 * math.atan2(2 * xy, xx - yy)
    major = math.sqrt((xx + yy + math.hypot(xx - yy, 2 * xy)) / 2)
    return (
        Arc(
            start,
            scale * major,
            scale * abs(det / major),
            math.degrees(phi),
            segment.large,
            segment.sweep == (det > 0),
            end,
        ),
    )


def _transform_segment(segment: Segment, matrix: Affine) -> tuple[Segment, ...]:
    if isinstance(segment, Arc):
        return _transform_arc(segment, matrix)
    start, end = matrix.point(segment.start), matrix.point(segment.end)
    if isinstance(segment, Line):
        return (Line(start, end),)
    if isinstance(segment, Quadratic):
        return (Quadratic(start, matrix.point(segment.control), end),)
    return (Cubic(start, matrix.point(segment.control1), matrix.point(segment.control2), end),)


def transform_path(path: Path, matrix: Affine) -> Path:
    return Path(
        tuple(
            Subpath(
                matrix.point(contour.start),
                tuple(
                    piece
                    for segment in contour.segments
                    for piece in _transform_segment(segment, matrix)
                ),
                contour.closed,
            )
            for contour in path.subpaths
        )
    )
