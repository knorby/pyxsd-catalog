import pytest

from pyxsd import PyXSDError
from pyxsd.schemaless import parse_xml
from pyxsd_catalog.svg.curves import bounds
from pyxsd_catalog.svg.geometry import local_bounds
from pyxsd_catalog.svg.styles import inspect_styles, styled_path

NS = "http://www.w3.org/2000/svg"


def document(body):
    return parse_xml(f'<svg xmlns="{NS}">{body}</svg>'.encode())


def test_matching_branch_specificity():
    doc = document(
        "<style>#first, circle { r: 8px } .other { r: 6px }</style>"
        '<circle id="first" r="4"/><circle class="other" r="4"/>'
    )
    styles = inspect_styles(doc)
    first, other = doc.view_at(f"/{{{NS}}}svg").children[1:]
    assert bounds(styled_path(first, styles)).right == 8
    assert bounds(styled_path(other, styles)).right == 6
    assert local_bounds(first) == local_bounds(other) == (-4, -4, 8, 8)
    with pytest.raises(ValueError, match="snapshot"):
        styles.at(document("<circle/>").view_at(f"/{{{NS}}}svg").children[0])


def test_cascade_inheritance_and_invalid_values():
    doc = document(
        "<style>g > circle {fill: currentColor !important; stroke: blue; stroke: ???;"
        " stroke-width: 2; stroke-width: 3; fill-opacity: inherit}</style>"
        '<g color="red" fill-opacity=".4" opacity=".2">'
        '<circle fill="black" style="fill: green; opacity: .8" r="2"/></g>'
    )
    view = doc.view_at(f"/{{{NS}}}svg").children[-1].children[0]
    style = inspect_styles(doc).at(view)
    assert style.value("stroke") == "blue"
    assert style.value("fill") == "currentColor"
    assert style.paint("fill").color.coordinates == (1, 0, 0)
    assert style.value("opacity") == ".8"
    assert style.value("fill-opacity") == ".4"
    assert style.value("stroke-width") == "3"


@pytest.mark.parametrize(
    "content",
    [
        "<style>circle:hover {r: 10px}</style>",
        "<style>@media screen {circle {r:10px}}</style>",
        "<style>circle {r: var(--radius)}</style>",
        "<style>circle {transform: scale(2)}</style>",
    ],
)
def test_unsupported_only_blocks_affected_query(content):
    doc = document(content + '<circle r="4" fill="red"/>')
    view = doc.view_at(f"/{{{NS}}}svg").children[-1]
    styles = inspect_styles(doc)
    assert styles.issues
    assert styles.at(view).value("fill") == "red"
    assert local_bounds(view) == (-4, -4, 8, 8)
    with pytest.raises(ValueError, match="unresolved"):
        styled_path(view, styles)


def test_paint_fallback_and_property_values():
    doc = document(
        '<g color="red"><circle r="2" fill="url(#server) blue" stroke="url(#missing)"'
        " style=\"stroke-dasharray: 2, 3px; font-family: 'A B', sans-serif; font-size: medium;"
        " font-weight: 550; marker-start: url(#a); marker-mid: none; filter: url(#f);"
        " mask: initial; clip-path: unset; stop-color: currentColor; opacity: 50%;"
        ' color: currentColor; custom: retained; broken"/></g>'
    )
    circle = doc.view_at(f"/{{{NS}}}svg").children[0].children[0]
    styles = inspect_styles(doc)
    style = styles.at(circle)
    assert {
        name: style.value(name)
        for name in (
            "stroke-dasharray",
            "font-family",
            "font-size",
            "font-weight",
            "marker-start",
            "marker-mid",
            "filter",
            "mask",
            "clip-path",
            "opacity",
        )
    } == {
        "stroke-dasharray": "2, 3px",
        "font-family": '"A B", sans-serif',
        "font-size": "medium",
        "font-weight": "550",
        "marker-start": "url(#a)",
        "marker-mid": "none",
        "filter": "url(#f)",
        "mask": "none",
        "clip-path": "none",
        "opacity": "50%",
    }
    assert style.paint("fill", available=True).fragment == "server"
    assert style.paint("fill").color.coordinates == (0, 0, 1)
    assert style.paint("stroke").kind == "none"
    assert style.paint("stop-color").color.coordinates == (1, 0, 0)
    assert style.paint("fill").kind == "color"
    assert any(item.name == "custom" for item in style.declarations)
    assert styles.issues[0].line == 1


def test_stylesheet_diagnostics_and_path():
    doc = document('<style>bad</style><path d="M0 0L2 3"/>')
    view = doc.view_at(f"/{{{NS}}}svg").children[-1]
    styles = inspect_styles(doc)
    assert styles.issues[0].path.endswith("style[1]")
    assert bounds(styled_path(view, styles)).height == 3
    doc = document('<style>@import "external.css";</style><path d="M0 0L2 3"/>')
    view = doc.view_at(f"/{{{NS}}}svg").children[-1]
    styles = inspect_styles(doc)
    assert styles.issues[0].message == "unsupported CSS @import"
    with pytest.raises(ValueError, match="unresolved"):
        styled_path(view, styles)


def test_snapshot_rejects_replaced_occurrence():
    doc = document('<circle r="4"/><circle r="5"/>')
    original = doc.view_at(f"/{{{NS}}}svg").children[0]
    snapshot = inspect_styles(doc)
    doc.root.remove_child(original.node)
    with pytest.raises(PyXSDError, match="stale"):
        snapshot.at(original)
