"""SVG path syntax and immutable absolute path geometry."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from pyxsd_catalog.svg.primitives import Point, _finite
from pyxsd_catalog.svg.units import _NUMBER

Profile = Literal["tiny", "svg2"]
_NUM = re.compile(_NUMBER)
_WSP = re.compile(r"[ \t\r\n]*")
_ARITY = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "T": 2, "A": 7, "Z": 0}
_LETTERS = frozenset(_ARITY) | frozenset(letter.lower() for letter in _ARITY)
_ORIGIN = Point(0.0, 0.0)


@dataclass(frozen=True, slots=True)
class Command:
    letter: str
    operands: tuple[float, ...]
    offset: int


@dataclass(frozen=True, slots=True)
class Line:
    start: Point
    end: Point


@dataclass(frozen=True, slots=True)
class Quadratic:
    start: Point
    control: Point
    end: Point


@dataclass(frozen=True, slots=True)
class Cubic:
    start: Point
    control1: Point
    control2: Point
    end: Point


@dataclass(frozen=True, slots=True)
class Arc:
    start: Point
    rx: float
    ry: float
    rotation: float
    large: bool
    sweep: bool
    end: Point

    def __post_init__(self) -> None:
        _finite(self.rx, self.ry, self.rotation)


Segment = Line | Quadratic | Cubic | Arc


@dataclass(frozen=True, slots=True)
class Subpath:
    start: Point
    segments: tuple[Segment, ...]
    closed: bool = False

    def edges(self) -> tuple[Segment, ...]:
        if not self.closed:
            return self.segments
        end = self.segments[-1].end if self.segments else self.start
        return (*self.segments, Line(end, self.start))


@dataclass(frozen=True, slots=True)
class Path:
    subpaths: tuple[Subpath, ...] = ()


def parse_commands(text: str, *, profile: Profile = "svg2") -> tuple[Command, ...]:
    """Read complete path data, expanding repeated operand groups."""
    if not isinstance(text, str):
        raise TypeError("path data must be a string")
    if profile not in ("tiny", "svg2"):
        raise ValueError(f"unknown SVG profile: {profile!r}")
    commands: list[Command] = []
    letter = ""
    pos = _WSP.match(text).end()
    while pos < len(text):
        offset = pos
        explicit = text[pos] in _LETTERS
        if explicit:
            letter = text[pos]
            pos += 1
        elif not letter or letter.upper() == "Z":
            raise ValueError(f"expected a path command at offset {pos}")
        if not commands and letter.upper() != "M":
            raise ValueError(f"expected moveto, got {letter} at offset {offset}")
        if profile == "tiny" and letter.upper() == "A":
            raise ValueError(f"{letter} is outside the SVG Tiny path grammar at offset {offset}")
        operands, pos = _read_operands(text, pos, letter, explicit)
        commands.append(Command(letter, operands, offset))
        if letter in ("M", "m"):
            letter = "L" if letter == "M" else "l"
        pos = _WSP.match(text, pos).end()
    return tuple(commands)


def _read_operands(
    text: str, pos: int, letter: str, explicit: bool
) -> tuple[tuple[float, ...], int]:
    upper = letter.upper()
    values = []
    for index in range(_ARITY[upper]):
        pos = _WSP.match(text, pos).end()
        if (index or not explicit) and text.startswith(",", pos):
            pos = _WSP.match(text, pos + 1).end()
        if upper == "A" and index in (3, 4):
            flag = text[pos : pos + 1]
            if flag not in ("0", "1"):
                raise ValueError(f"{letter}: expected arc flag at offset {pos}")
            values.append(float(flag))
            pos += 1
            continue
        token = _NUM.match(text, pos)
        if token is None:
            raise ValueError(f"{letter}: expected number at offset {pos}")
        value = float(token[0])
        try:
            _finite(value)
        except ValueError as exc:
            raise ValueError(f"{letter}: non-finite number at offset {pos}") from exc
        values.append(value)
        pos = token.end()
    return tuple(values), pos


def _segment(command: Command, current: Point, previous: Segment | None) -> Segment | None:
    letter = command.letter.upper()
    v = command.operands
    offset = current if command.letter.islower() else _ORIGIN

    def point(index: int) -> Point:
        return Point(v[index] + offset.x, v[index + 1] + offset.y)

    if letter == "H":
        return Line(current, Point(v[0] + offset.x, current.y))
    if letter == "V":
        return Line(current, Point(current.x, v[0] + offset.y))
    end = point(len(v) - 2)
    if letter == "L":
        return Line(current, end)
    if letter == "C":
        return Cubic(current, point(0), point(2), end)
    if letter == "S":
        control = (
            _reflection(current, previous.control2) if isinstance(previous, Cubic) else current
        )
        return Cubic(current, control, point(0), end)
    if letter == "Q":
        return Quadratic(current, point(0), end)
    if letter == "T":
        control = (
            _reflection(current, previous.control) if isinstance(previous, Quadratic) else current
        )
        return Quadratic(current, control, end)
    if current == end:
        return None
    if v[0] == 0 or v[1] == 0:
        return Line(current, end)
    return Arc(current, abs(v[0]), abs(v[1]), v[2], bool(v[3]), bool(v[4]), end)


def _reflection(origin: Point, control: Point) -> Point:
    return Point(origin.x + (origin.x - control.x), origin.y + (origin.y - control.y))


def normalize(commands: tuple[Command, ...]) -> Path:
    """Resolve relative coordinates and shorthand without losing contour boundaries."""
    contours: list[Subpath] = []
    segments: list[Segment] = []
    start = None
    current = _ORIGIN
    previous = None
    for command in commands:
        letter = command.letter.upper()
        if letter == "M":
            if start is not None:
                contours.append(Subpath(start, tuple(segments)))
            x, y = command.operands
            if command.letter == "m":
                x += current.x
                y += current.y
            start = current = Point(x, y)
            segments.clear()
            previous = None
        elif letter == "Z":
            if start is not None:
                contours.append(Subpath(start, tuple(segments), closed=True))
                current = start
            start = None
            segments.clear()
            previous = None
        else:
            if start is None:
                start = current
            previous = _segment(command, current, previous)
            if previous is not None:
                segments.append(previous)
                current = previous.end
    if start is not None:
        contours.append(Subpath(start, tuple(segments)))
    return Path(tuple(contours))


def parse_path(text: str, *, profile: Profile = "svg2") -> Path:
    return normalize(parse_commands(text, profile=profile))


def _xy(point: Point) -> str:
    return f"{point.x!r} {point.y!r}"


def path_data(path: Path) -> str:
    """Serialize geometry to deterministic absolute SVG 2 path data."""
    commands = []
    for subpath in path.subpaths:
        commands.append(f"M{_xy(subpath.start)}")
        for segment in subpath.segments:
            end = _xy(segment.end)
            if isinstance(segment, Line):
                commands.append(f"L{end}")
            elif isinstance(segment, Quadratic):
                commands.append(f"Q{_xy(segment.control)} {end}")
            elif isinstance(segment, Cubic):
                commands.append(f"C{_xy(segment.control1)} {_xy(segment.control2)} {end}")
            else:
                commands.append(
                    f"A{segment.rx!r} {segment.ry!r} {segment.rotation!r} "
                    f"{int(segment.large)} {int(segment.sweep)} {end}"
                )
        if subpath.closed:
            commands.append("Z")
    return " ".join(commands)
