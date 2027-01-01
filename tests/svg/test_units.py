from math import inf, sqrt

import pytest

from pyxsd_catalog.svg import units


@pytest.mark.parametrize("text", ["1in", "25.4mm", "2.54cm", "101.6Q", "96px", "72pt", "6pc", "96"])
def test_absolute_units(text):
    length = units.parse_length(text)
    assert units.resolve_length(length, "x") == pytest.approx(96)
    assert units.parse_length(units.format_length(length)) == length


def test_length_bases():
    context = units.LengthContext(300, 400, 16, 8)
    percent = units.parse_length("50%")
    assert units.resolve_length(percent, "x", context) == 150
    assert units.resolve_length(percent, "y", context) == 200
    assert units.resolve_length(percent, "diagonal", context) == pytest.approx(250 / sqrt(2))
    assert units.resolve_length(units.parse_length(".5em"), "x", context) == 8
    assert units.resolve_length(units.parse_length("2e0ex"), "x", context) == 16
    with pytest.raises(ValueError, match="ex"):
        units.resolve_length(units.parse_length("1ex"), "x", units.LengthContext())
    with pytest.raises(ValueError, match="diagonal"):
        units.resolve_length(percent, "diagonal", units.LengthContext(width=20))
    with pytest.raises(ValueError, match="x percentage"):
        units.resolve_length(percent, "x")
    with pytest.raises(ValueError, match="axis"):
        units.resolve_length(percent, "z", context)
    assert units.resolve_length(percent, "x", units.LengthContext(width=0)) == 0


@pytest.mark.parametrize("text", ["", "2 px", "1e", "4p", "1e400px"])
def test_invalid_lengths(text):
    with pytest.raises(ValueError):
        units.parse_length(text)


def test_invalid_length_arguments():
    with pytest.raises(TypeError):
        units.parse_length(1)
    with pytest.raises(ValueError):
        units.Length(1, "vw")
    with pytest.raises(ValueError):
        units.LengthContext(width=-1)
    with pytest.raises(ValueError):
        units.LengthContext(em=inf)
    with pytest.raises(ValueError):
        units.resolve_length(units.parse_length("1e308in"), "x")
