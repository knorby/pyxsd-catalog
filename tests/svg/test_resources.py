import pytest

from pyxsd.schemaless import parse_xml
from pyxsd_catalog.svg.references import analyze_use_references, resources, rewrite_fragment

NS = "http://www.w3.org/2000/svg"


def document(body):
    return parse_xml(
        f'<svg xmlns="{NS}" xmlns:xlink="http://www.w3.org/1999/xlink">{body}</svg>'.encode()
    )


def test_empty_href_wins():
    doc = document('<rect id="ok"/><use href="" xlink:href="#ok"/>')
    assert not analyze_use_references(doc).unresolved
    assert analyze_use_references(doc, profile="svg2").unresolved


def test_exact_rewrite():
    assert rewrite_fragment("url(#a) red", "a", "b") == "url(#b) red"
    assert rewrite_fragment(" url( '#a' ) none ", "a", "b") == " url( '#b' ) none "
    assert rewrite_fragment("url(#ab)", "a", "b") == "url(#ab)"
    assert rewrite_fragment("\t#a ", "a", "b") == "\t#b "
    for text in ["url(#a) url(#b)", 'url("#a") var(--fallback)', r"url(#\61)", "other.svg#a"]:
        with pytest.raises(ValueError):
            rewrite_fragment(text, "a", "b")
    with pytest.raises(ValueError):
        rewrite_fragment("#a", "a", "bad id")


def test_resources_and_inherited_stops():
    doc = document(
        '<defs><linearGradient id="a"><stop offset=".3" stop-color="red"/>'
        '<stop offset="75%" stop-opacity=".4"/></linearGradient>'
        '<radialGradient id="b" href="#a"/><pattern id="shape"/><filter id="shape-1"/></defs>'
    )
    index = resources(doc)
    assert index.resolve("shape", kinds=("pattern",)).kind == "pattern"
    assert index.resolve("shape", kinds=("filter",)).status == "wrong-kind"
    assert index.resolve("missing", kinds=("pattern",)).status == "missing"
    assert index.unused_id("shape") == "shape-2"
    assert index.unused_id("free") == "free"
    gradient = index.gradient("b")
    assert gradient.target.kind == "radialGradient"
    assert [stop.offset for stop in gradient.stops] == [".3", "75%"]
    assert gradient.stops[0].style.value("stop-color") == "red"
    assert gradient.stops[1].style.value("stop-opacity") == ".4"


def test_gradient_failures():
    doc = document(
        '<linearGradient id="a" href="#b"/><linearGradient id="b" href="#a"/>'
        '<linearGradient id="c" href="elsewhere.svg#x"/>'
        '<linearGradient id="d" xml:base="other.svg" href="#b"/>'
        '<linearGradient id="e"/><linearGradient id="e"/>'
    )
    index = resources(doc)
    assert index.resolve("e", kinds=("linearGradient",)).status == "ambiguous"
    for fragment, status in [("a", "cycle"), ("c", "external"), ("d", "ambiguous-base")]:
        with pytest.raises(ValueError, match=status):
            index.gradient(fragment)


def test_local_gradient_stops_replace_template():
    doc = document(
        '<linearGradient id="a"><stop offset=".3"/></linearGradient>'
        '<linearGradient id="b" href="#a"><stop offset=".5"/></linearGradient>'
    )
    index = resources(doc)
    assert [stop.offset for stop in index.gradient("b").stops] == [".5"]
    other = document('<use href="#a"/>').view_at(f"/{{{NS}}}svg").children[0]
    with pytest.raises(ValueError, match="snapshot"):
        index.linked(other, kinds=("linearGradient",))
    with pytest.raises(ValueError, match="profile"):
        resources(doc, profile="unknown")
    assert index.resolve("invalid name", kinds=("pattern",)).status == "malformed"
