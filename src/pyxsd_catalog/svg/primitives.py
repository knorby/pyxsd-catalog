"""Immutable geometry values in SVG user units."""

from __future__ import annotations

import math
from dataclasses import dataclass
from numbers import Real


def _finite(*values: float) -> None:
    for value in values:
        if not isinstance(value, Real):
            raise TypeError("geometry values must be real numbers")
        if not math.isfinite(value):
            raise ValueError("geometry values must be finite")


@dataclass(frozen=True, slots=True)
class Point:
    x: float
    y: float

    def __post_init__(self) -> None:
        _finite(self.x, self.y)


@dataclass(frozen=True, slots=True)
class Vector:
    x: float
    y: float

    def __post_init__(self) -> None:
        _finite(self.x, self.y)


@dataclass(frozen=True, slots=True)
class Box:
    """An axis-aligned, closed box; zero extent is permitted."""

    x: float
    y: float
    width: float
    height: float

    def __post_init__(self) -> None:
        _finite(self.x, self.y, self.width, self.height)
        if min(self.width, self.height) < 0:
            raise ValueError("box extents must be nonnegative")
        _finite(self.right, self.bottom)

    @property
    def right(self) -> float:
        return self.x + self.width

    @property
    def bottom(self) -> float:
        return self.y + self.height

    @property
    def center(self) -> Point:
        return Point(self.x + self.width / 2, self.y + self.height / 2)

    def contains(self, point: Point) -> bool:
        return self.x <= point.x <= self.right and self.y <= point.y <= self.bottom

    def union(self, other: Box) -> Box:
        x = min(self.x, other.x)
        y = min(self.y, other.y)
        return Box(x, y, max(self.right, other.right) - x, max(self.bottom, other.bottom) - y)

    def intersection(self, other: Box) -> Box | None:
        x = max(self.x, other.x)
        y = max(self.y, other.y)
        width = min(self.right, other.right) - x
        height = min(self.bottom, other.bottom) - y
        if min(width, height) < 0:
            return None
        return Box(x, y, width, height)

    def padded(self, amount: float) -> Box:
        _finite(amount)
        return Box(
            self.x - amount, self.y - amount, self.width + 2 * amount, self.height + 2 * amount
        )
