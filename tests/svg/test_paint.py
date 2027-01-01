import builtins

import pytest

from pyxsd_catalog.svg import paint
from pyxsd_catalog.svg.measure import measure
from pyxsd_catalog.svg.paths import parse_path


def test_paint_fallback():
    current = paint.SpecifiedColor("srgb", (1, 0, 0), 1)
    parsed = paint.parse_paint("url(#missing) currentColor")
    assert parsed.text == "url(#missing) currentColor"
    assert parsed.fragment == "missing"
    assert paint.resolve_paint(parsed, current=current, available=True) is parsed
    assert paint.resolve_paint(parsed, current=current, available=False).color == current
    assert (
        paint.resolve_paint(
            paint.parse_paint("url('#missing')"), current=current, available=False
        ).kind
        == "none"
    )
    assert (
        paint.resolve_paint(
            paint.parse_paint("url(#missing) none"), current=current, available=False
        ).kind
        == "none"
    )
    plain = paint.parse_paint("red")
    assert paint.resolve_paint(plain, current=current, available=False) is plain


def test_keep_space():
    assert paint.parse_paint("color(display-p3 1 0 0)").color == paint.SpecifiedColor(
        "display-p3", (1, 0, 0), 1
    )
    assert paint.parse_paint("oklch(0.6 none 90 / 50%)").color == paint.SpecifiedColor(
        "oklch", (0.6, None, 90), 0.5
    )
    assert paint.parse_paint("NoNe").kind == "none"
    assert paint.parse_paint(r"current\43 olor").kind == "currentcolor"


@pytest.mark.parametrize(
    "text",
    ["not-a-color", "url(example.svg#x)", "url(#a) url(#b)", "url(# )", "red blue"],
)
def test_invalid_paints(text):
    with pytest.raises(ValueError, match="paint"):
        paint.parse_paint(text)


def test_missing_color_backend(monkeypatch):
    original = builtins.__import__

    def without_tinycss2(name, *args, **kwargs):
        if name == "tinycss2.color4":
            raise ModuleNotFoundError(name, name="tinycss2")
        return original(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", without_tinycss2)
    assert paint.parse_paint("none").kind == "none"
    assert paint.parse_paint("url(#a)").fragment == "a"
    assert measure(parse_path("M0 0L3 4")).length == 5
    with pytest.raises(ImportError, match=r"pyxsd-catalog\[tinycss2\]"):
        paint.parse_paint("red")
