"""Parse SVG lengths and resolve them against explicit user-space bases."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Literal

from pyxsd_catalog.svg.primitives import _finite

_NUMBER = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?"
_TOKEN = re.compile(rf"({_NUMBER})([a-zA-Z]*|%)")
_ABSOLUTE = {
    "": 1.0,
    "px": 1.0,
    "in": 96.0,
    "cm": 96.0 / 2.54,
    "mm": 96.0 / 25.4,
    "q": 96.0 / 101.6,
    "pt": 96.0 / 72.0,
    "pc": 96.0 / 6.0,
}
_RELATIVE = {"%", "em", "ex"}
Axis = Literal["x", "y", "diagonal"]


@dataclass(frozen=True, slots=True)
class Length:
    value: float
    unit: str = ""

    def __post_init__(self) -> None:
        _finite(self.value)
        unit = self.unit.lower()
        if unit not in _ABSOLUTE and unit not in _RELATIVE:
            raise ValueError(f"unsupported SVG length unit: {self.unit!r}")
        object.__setattr__(self, "unit", "Q" if unit == "q" else unit)


@dataclass(frozen=True, slots=True)
class LengthContext:
    """Viewport extents and font metrics in current user units."""

    width: float | None = None
    height: float | None = None
    em: float | None = None
    ex: float | None = None

    def __post_init__(self) -> None:
        for basis in (self.width, self.height, self.em, self.ex):
            if basis is not None:
                _finite(basis)
                if basis < 0:
                    raise ValueError("length bases must be nonnegative")


def parse_length(text: str) -> Length:
    if not isinstance(text, str):
        raise TypeError("length text must be a string")
    match = _TOKEN.fullmatch(text.strip(" \t\r\n"))
    if match is None:
        raise ValueError(f"invalid SVG length: {text!r}")
    return Length(float(match[1]), match[2])


def format_length(value: Length) -> str:
    return f"{value.value!r}{value.unit}"


def resolve_length(value: Length, axis: Axis, context: LengthContext | None = None) -> float:
    if axis not in ("x", "y", "diagonal"):
        raise ValueError(f"unknown length axis: {axis!r}")
    unit = value.unit.lower()
    if unit in _ABSOLUTE:
        result = value.value * _ABSOLUTE[unit]
    else:
        context = LengthContext() if context is None else context
        if unit == "%":
            basis = _percentage_basis(axis, context)
            result = (value.value / 100.0) * basis
        else:
            basis = context.em if unit == "em" else context.ex
            if basis is None:
                raise ValueError(f"missing {unit} length basis")
            result = value.value * basis
    _finite(result)
    return result


def _percentage_basis(axis: Axis, context: LengthContext) -> float:
    if axis == "diagonal":
        if context.width is not None and context.height is not None:
            scale = math.sqrt(2.0)
            return math.hypot(context.width / scale, context.height / scale)
    else:
        basis = context.width if axis == "x" else context.height
        if basis is not None:
            return basis
    raise ValueError(f"missing {axis} percentage basis")
