"""Local geometry operations and mixins for SVG Tiny 1.2 and SVG 2."""

from __future__ import annotations

from typing import ClassVar

from pyxsd import operation

from .curves import bounds
from .measure import measure
from .paths import Path, Profile, path_data
from .primitives import Point
from .regions import contains, signed_area
from .shapes import as_path, shape_name
from .validation import negative_dimensions_rule


def area(receiver: object, *, profile: Profile = "svg2") -> float:
    """Return the unsigned local area of a rectangle, circle or ellipse."""
    if shape_name(receiver) not in {"rect", "circle", "ellipse"}:
        raise ValueError("area requires an SVG rect, circle or ellipse")
    return abs(signed_area(as_path(receiver, profile=profile)))


def total_length(receiver: object, *, profile: Profile = "svg2") -> float:
    """Measure the local outline without applying pathLength calibration."""
    return measure(as_path(receiver, profile=profile)).length


def point_at_length(
    receiver: object, distance: float, *, profile: Profile = "svg2"
) -> tuple[float, float]:
    """Return a local point at the clamped measured distance."""
    point = measure(as_path(receiver, profile=profile)).point_at_length(distance)
    return point.x, point.y


def local_bounds(
    receiver: object, *, profile: Profile = "svg2"
) -> tuple[float, float, float, float]:
    """Return local x, y, width and height before paint or transforms."""
    box = bounds(as_path(receiver, profile=profile))
    if box is None:
        raise ValueError("SVG geometry has no drawable bounds")
    return box.x, box.y, box.width, box.height


def contains_point(receiver: object, x: float, y: float, *, profile: Profile = "svg2") -> bool:
    """Test the local nonzero fill, including its boundary."""
    return contains(as_path(receiver, profile=profile), Point(x, y))


class GeometryMixin:
    """Attribute-based local geometry, independent of styles and transforms."""

    __slots__ = ()
    _geometry_profile: ClassVar[Profile] = "svg2"

    def as_path(self) -> Path:
        """Return an immutable snapshot of the equivalent local path."""
        return as_path(self, profile=self._geometry_profile)

    @operation
    def total_length(self) -> float:
        """Return the measured length in local user units.

        :example: total_length()
        """
        return total_length(self, profile=self._geometry_profile)

    @operation
    def point_at_length(self, distance: float) -> tuple[float, float]:
        """Return the local point at a measured distance.

        :param distance: Distance in local user units, clamped to the outline.
        :example: point_at_length(distance=5)
        """
        return point_at_length(self, distance, profile=self._geometry_profile)

    @operation
    def local_bounds(self) -> tuple[float, float, float, float]:
        """Return local x, y, width and height before paint or transforms.

        :example: local_bounds()
        """
        return local_bounds(self, profile=self._geometry_profile)

    @operation
    def contains_point(self, x: float, y: float) -> bool:
        """Test the local nonzero fill, including its boundary.

        :param x: Local x coordinate in user units.
        :param y: Local y coordinate in user units.
        :example: contains_point(x=14, y=8)
        """
        return contains_point(self, x, y, profile=self._geometry_profile)

    @operation
    def path_data(self) -> str:
        """Serialize normalized equivalent geometry as SVG 2 path data.

        :example: path_data()
        """
        return path_data(as_path(self, profile=self._geometry_profile))


class AreaMixin(GeometryMixin):
    """Add unsigned area for closed primitives."""

    __slots__ = ()

    @operation
    def area(self) -> float:
        """Return the enclosed area in square local user units.

        :example: area()
        """
        return area(self, profile=self._geometry_profile)


class TinyGeometryMixin(GeometryMixin):
    """Interpret source attributes using the Tiny 1.2 profile."""

    __slots__ = ()
    _geometry_profile: ClassVar[Profile] = "tiny"


class TinyAreaMixin(AreaMixin):
    """Interpret Tiny closed primitives and check lexical dimensions."""

    __slots__ = ()
    _geometry_profile: ClassVar[Profile] = "tiny"
    _negative_dimensions = negative_dimensions_rule
