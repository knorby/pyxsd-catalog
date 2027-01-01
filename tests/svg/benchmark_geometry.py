"""Manual benchmark for optional numerical backends; run with both installed."""

import math
import platform
import statistics
import subprocess
import sys
from functools import partial
from time import perf_counter

import numpy as np
import scipy

from pyxsd_catalog.svg import Affine, Point, parse_path
from pyxsd_catalog.svg.batch import map_points, points_at_lengths, sample
from pyxsd_catalog.svg.measure import measure


def numpy_map(matrix, points):
    xy = np.array([(p.x, p.y) for p in points])
    x, y = xy.T
    mapped = zip(
        matrix.a * x + matrix.c * y + matrix.e, matrix.b * x + matrix.d * y + matrix.f, strict=True
    )
    return tuple(Point(float(u), float(v)) for u, v in mapped)


def compare(label, scalar, accelerated):
    def timed(call):
        times = []
        for _ in range(5):
            start = perf_counter()
            values = call()
            times.append(perf_counter() - start)
        return statistics.median(times), values

    base, expected = timed(scalar)
    fast, actual = timed(accelerated)
    error = max(math.hypot(a.x - b.x, a.y - b.y) for a, b in zip(expected, actual, strict=True))
    print(f"{label:>15}: python={base:.6f}s candidate={fast:.6f}s error={error:.3g}", flush=True)


def main():
    print(platform.platform(), platform.processor(), sys.version, np.__version__, scipy.__version__)
    for package in ("numpy", "scipy.optimize"):
        times = []
        for _ in range(5):
            start = perf_counter()
            subprocess.run([sys.executable, "-c", f"import {package}"], check=True)
            times.append(perf_counter() - start)
        print(f"{package} cold process/import median: {statistics.median(times):.4f}s", flush=True)
    path = parse_path("M0 0L3 4C9 3 11 12 15 8A9 3 23 0 1 26 13")
    snapshot = measure(path)
    segments = path.subpaths[0].segments
    matrix = Affine(2, 1, -1, 0.5, 3, 2)
    for count in (1, 1_000, 100_000):
        ts = tuple((i % 1003) / 1002 for i in range(count))
        points = tuple(Point(t, 1 - t) for t in ts)
        compare(
            f"affine {count}",
            partial(map_points, matrix, points),
            partial(numpy_map, matrix, points),
        )
        compare(
            f"sample {count}",
            lambda ts=ts: sum((sample(segment, ts) for segment in segments), ()),
            lambda ts=ts: sum((sample(segment, ts, backend="numpy") for segment in segments), ()),
        )
        # At the largest size mix 1,000 curve queries with cheap line queries.
        ds = tuple(
            (snapshot.length if i % max(1, count // 1000) == 0 else 5) * t for i, t in enumerate(ts)
        )
        compare(
            f"distance {count}",
            partial(points_at_lengths, snapshot, ds),
            partial(points_at_lengths, snapshot, ds, backend="scipy"),
        )


if __name__ == "__main__":
    main()
