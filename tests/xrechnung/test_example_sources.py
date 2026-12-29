"""XRechnung example formatting helpers."""


def test_xrechnung_render_module_exposes_esc_only():
    from examples.xrechnung.common import render

    assert not hasattr(render, "num") and not hasattr(render, "svg")
