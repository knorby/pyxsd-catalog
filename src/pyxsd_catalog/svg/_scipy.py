"""Accelerate distance inversion while sharing scalar arc-length quadrature."""

from collections.abc import Sequence

from .curves import point
from .measure import Measurement, _length
from .paths import Segment
from .primitives import Point


def points_at_lengths(measurement: Measurement, distances: Sequence[float]) -> tuple[Point, ...]:
    try:
        from scipy.optimize import brentq
    except ImportError as exc:
        raise ImportError("SVG SciPy distance inversion requires pyxsd-catalog[scipy]") from exc

    def invert(segment: Segment, target: float, absolute: float, relative: float) -> float:
        def residual(t: float) -> float:
            return _length(segment, t, absolute / 4, relative / 4) - target

        tolerance = max(absolute, relative * target)
        if residual(1) <= tolerance:
            return 1.0
        try:
            t = brentq(residual, 0, 1, xtol=5e-324, maxiter=64)
        except RuntimeError as exc:
            raise ValueError("arc-length inversion exceeds the iteration limit") from exc
        if abs(residual(t)) > tolerance:
            raise ValueError("arc-length inversion exceeds the iteration limit")
        return t

    return tuple(
        point(edge.segment, t)
        for edge, t in (measurement._locate(distance, invert=invert) for distance in distances)
    )
