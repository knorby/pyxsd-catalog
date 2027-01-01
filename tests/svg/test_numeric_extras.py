import builtins
import math

import pytest

from pyxsd_catalog.svg.batch import points_at_lengths, sample
from pyxsd_catalog.svg.measure import measure
from pyxsd_catalog.svg.paths import parse_path


@pytest.mark.parametrize(
    "data",
    [
        "M0 0L3 4",
        "M0 0Q1 -1 3 4",
        "M0 0C3 -4 1 5 3 4",
        "M0 0A5 3 20 0 1 3 4",
    ],
)
def test_numpy_parity(data):
    segment = parse_path(data).subpaths[0].segments[0]
    parameters = (1.0, 0.123, 0.5, 0.0, 0.123, True)
    expected = sample(segment, parameters)
    actual = sample(segment, parameters, backend="numpy")
    assert sample(segment, (), backend="numpy") == ()
    assert actual[0] is segment.end and actual[3] is segment.start
    assert actual[1] == actual[4]
    for a, b in zip(actual, expected, strict=True):
        assert (a.x, a.y) == pytest.approx((b.x, b.y), abs=1e-12)
    for invalid, error in [(math.nan, ValueError), (-0.01, ValueError), ("0.5", TypeError)]:
        with pytest.raises(error):
            sample(segment, [invalid], backend="numpy")


def test_scipy_parity():
    measurement = measure(parse_path("M0 0L3 4 M8 8C10 11 14 9 15 10A4 2 20 0 1 21 12"))
    distances = (measurement.length * 0.95, 0, 5, 6, measurement.length + 2, -0.2, 6)
    expected = points_at_lengths(measurement, distances)
    actual = points_at_lengths(measurement, distances, backend="scipy")
    assert points_at_lengths(measurement, (), backend="scipy") == ()
    assert [actual[i] for i in (1, 2, 4, 5)] == [expected[i] for i in (1, 2, 4, 5)]
    assert actual[3] == actual[6]
    for a, b in zip(actual, expected, strict=True):
        assert math.hypot(a.x - b.x, a.y - b.y) <= 2e-9 * measurement.length
    with pytest.raises(ValueError, match="finite"):
        points_at_lengths(measurement, [math.inf], backend="scipy")


def test_scipy_near_endpoint_honors_length_tolerance():
    measurement = measure(parse_path("M0 0Q0 0 100 0"))
    assert points_at_lengths(measurement, [100 - 1e-10], backend="scipy")[0].x == 100


@pytest.mark.parametrize("solver_fails", [False, True])
def test_scipy_rejects_unconverged_inversion(monkeypatch, solver_fails):
    from scipy import optimize

    def lose_convergence(*args, **kwargs):
        if solver_fails:
            raise RuntimeError("iteration limit")
        return 0.25

    monkeypatch.setattr(optimize, "brentq", lose_convergence)
    measurement = measure(parse_path("M0 0Q0 0 100 0"))
    with pytest.raises(ValueError, match="inversion exceeds the iteration limit"):
        points_at_lengths(measurement, [50], backend="scipy")


@pytest.mark.parametrize("backend", ["numpy", "scipy"])
def test_missing_optional_backend(monkeypatch, backend):
    original = builtins.__import__

    def without_backend(name, *args, **kwargs):
        if name.split(".")[0] == backend:
            raise ModuleNotFoundError(name, name=backend)
        return original(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", without_backend)
    path = parse_path("M0 0L3 4")
    measurement = measure(path)
    with pytest.raises(ImportError, match=rf"pyxsd-catalog\[{backend}\]"):
        if backend == "numpy":
            sample(path.subpaths[0].segments[0], [0.5], backend=backend)
        else:
            points_at_lengths(measurement, [0.5], backend=backend)
    assert points_at_lengths(measurement, (5,))[0].x == 3
