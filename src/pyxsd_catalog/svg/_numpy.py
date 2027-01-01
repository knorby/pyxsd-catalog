"""Vectorized de Casteljau and ellipse evaluation for ordered SVG sampling."""

from collections.abc import Sequence

from .arcs import center_arc
from .curves import _controls, _parameter
from .paths import Arc, Segment
from .primitives import Point


def sample(segment: Segment, parameters: Sequence[float]) -> tuple[Point, ...]:
    try:
        import numpy as np
    except ImportError as exc:
        raise ImportError("SVG NumPy sampling requires pyxsd-catalog[numpy]") from exc

    interior = []
    for t in parameters:
        _parameter(t)
        if 0 < t < 1:
            interior.append(t)
    if not interior:
        return tuple(segment.start if t == 0 else segment.end for t in parameters)

    t = np.asarray(interior, dtype=float)[:, None]
    with np.errstate(over="ignore", invalid="ignore"):
        if isinstance(segment, Arc):
            arc = center_arc(segment)
            angle = arc.start_angle + t * arc.delta
            values = (arc.center.x, arc.center.y) + np.cos(angle) * (arc.u.x, arc.u.y)
            values += np.sin(angle) * (arc.v.x, arc.v.y)
        else:
            values = np.array([(p.x, p.y) for p in _controls(segment)])
            weight = t[:, :, None]
            for _ in range(len(values) - 1):
                values = (1 - weight) * values[..., :-1, :] + weight * values[..., 1:, :]
            values = values[:, 0]
    evaluated = (Point(x, y) for x, y in values.tolist())
    return tuple(segment.start if t == 0 else segment.end if t == 1 else next(evaluated)
                 for t in parameters)
