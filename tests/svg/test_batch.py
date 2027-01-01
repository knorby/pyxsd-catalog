import builtins

import pytest

from pyxsd_catalog.svg.batch import map_points, points_at_lengths, sample
from pyxsd_catalog.svg.curves import point
from pyxsd_catalog.svg.measure import measure
from pyxsd_catalog.svg.paths import parse_path
from pyxsd_catalog.svg.primitives import Point
from pyxsd_catalog.svg.transforms import Affine


def test_ordered_batches(monkeypatch):
    original = builtins.__import__

    def guarded(name, *args, **kwargs):
        assert name.split(".")[0] not in {"numpy", "scipy"}
        return original(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded)
    path = parse_path("M0 0L3 4 M6 8Q7 14 13 12")
    measurement = measure(path)
    curve = path.subpaths[-1].segments[0]
    parameters = [1, 0.5, 0, 0.5]
    points = [Point(3, 4), Point(0, 0), Point(3, 4)]
    distances = [measurement.length, 5, 0, 5]
    matrix = Affine(a=2, e=3)
    assert map_points(matrix, []) == sample(curve, []) == points_at_lengths(measurement, []) == ()
    assert map_points(matrix, points) == tuple(matrix.point(item) for item in points)
    assert sample(curve, parameters) == tuple(point(curve, t) for t in parameters)
    assert points_at_lengths(measurement, distances) == tuple(
        measurement.point_at_length(distance) for distance in distances
    )
    for call, args in [
        (map_points, (matrix, points)),
        (sample, (curve, parameters)),
        (points_at_lengths, (measurement, distances)),
    ]:
        with pytest.raises(ValueError, match="backend"):
            call(*args, backend="unknown")
