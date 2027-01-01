"""Ordered geometry batches with an explicit numerical backend."""

from collections.abc import Sequence

from .curves import point
from .measure import Measurement
from .paths import Segment
from .primitives import Point
from .transforms import Affine


def _require_python(backend: str) -> None:
    if backend != "python":
        raise ValueError(f"unsupported SVG geometry backend {backend!r}")


def map_points(
    matrix: Affine, points: Sequence[Point], *, backend: str = "python"
) -> tuple[Point, ...]:
    """Map points in input order, retaining duplicates."""
    _require_python(backend)
    return tuple(matrix.point(item) for item in points)


def sample(
    segment: Segment, parameters: Sequence[float], *, backend: str = "python"
) -> tuple[Point, ...]:
    """Sample one segment at the supplied parameters, in input order."""
    if backend == "numpy":
        from ._numpy import sample as vectorized_sample

        return vectorized_sample(segment, parameters)
    _require_python(backend)
    return tuple(point(segment, parameter) for parameter in parameters)


def points_at_lengths(
    measurement: Measurement, distances: Sequence[float], *, backend: str = "python"
) -> tuple[Point, ...]:
    """Locate ordered distances in an existing measurement snapshot."""
    if backend == "scipy":
        from ._scipy import points_at_lengths as scipy_points

        return scipy_points(measurement, distances)
    _require_python(backend)
    return tuple(measurement.point_at_length(distance) for distance in distances)
