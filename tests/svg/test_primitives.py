from math import inf, nan

import pytest

from pyxsd_catalog.svg import primitives


def test_touching_boxes():
    box = primitives.Box(0, 0, 2, 2)
    touching = primitives.Box(2, 0, 1, 1)
    assert box.intersection(touching) == primitives.Box(2, 0, 0, 1)
    assert box.intersection(primitives.Box(3, 0, 1, 1)) is None
    assert box.union(touching) == primitives.Box(0, 0, 3, 2)
    assert box.contains(primitives.Point(2, 2))
    assert not box.contains(primitives.Point(2, 3))
    assert box.center == primitives.Point(1, 1)
    assert box.padded(1) == primitives.Box(-1, -1, 4, 4)
    assert box.padded(-1) == primitives.Box(1, 1, 0, 0)


@pytest.mark.parametrize("size", [-1, inf, nan, 1e308])
def test_invalid_extents(size):
    with pytest.raises(ValueError):
        primitives.Box(1e308, 0, size, 1)
    with pytest.raises(ValueError):
        primitives.Box(0, 0, 1, size if size != 1e308 else -1)


def test_invalid_coordinates_and_padding():
    with pytest.raises(TypeError):
        primitives.Point("2", 0)
    with pytest.raises(ValueError):
        primitives.Vector(0, inf)
    with pytest.raises(ValueError):
        primitives.Box(0, 0, 2, 2).padded(-2)
