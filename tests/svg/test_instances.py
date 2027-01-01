import pytest

from pyxsd.schemaless import parse_xml
from pyxsd_catalog.svg.curves import bounds
from pyxsd_catalog.svg.instances import instance_paths

NS = "http://www.w3.org/2000/svg"


def root(body):
    doc = parse_xml(f'<svg xmlns="{NS}">{body}</svg>'.encode())
    return doc, doc.view_at(f"/{{{NS}}}svg")


def test_repeated_target():
    doc, view = root(
        '<defs transform="translate(99)"><rect id="r" x="1" width="2" height="2"/>'
        '<g id="group"><use href="#r" x="3"/><use href="#r" x="6"/></g></defs>'
        '<g transform="scale(2)"><use href="#group"/></g>'
    )
    original = len(doc.querySelectorAll("*"))
    paths = instance_paths(doc, view.children[-1].children[0])
    assert [bounds(path).x for path in paths] == [8, 14]
    assert len(doc.querySelectorAll("*")) == original


def test_symbol_viewport():
    doc, view = root(
        '<symbol id="s" viewBox="0 0 10 10"><rect width="100%" height="100%"/></symbol>'
        '<use href="#s" x="3" width="20" height="20"/>'
    )
    box = bounds(instance_paths(doc, view.children[-1])[0])
    assert (box.x, box.width, box.height) == (3, 20, 20)


def test_svg_instance_auto_size_keeps_target_viewport():
    doc, view = root(
        '<svg id="s" width="30" height="10" viewBox="0 0 30 10">'
        '<rect width="100%" height="100%"/></svg>'
        '<use href="#s" width=" auto "/>'
    )
    assert bounds(instance_paths(doc, view.children[-1])[0]).width == 30


@pytest.mark.parametrize(
    ("body", "diagnostic"),
    [
        ('<use href="#missing"/>', "missing"),
        ('<use href="external.svg#r"/>', "external"),
        ('<g id="a"><use href="#a"/></g><use href="#a"/>', "cycle"),
        ('<g id="a"><text>unsupported</text></g><use href="#a"/>', "unsupported"),
    ],
)
def test_invalid_instances(body, diagnostic):
    doc, view = root(body)
    with pytest.raises(ValueError, match=diagnostic):
        instance_paths(doc, view.children[-1])


def test_skip_definitions_and_empty_viewport():
    doc, view = root(
        '<g id="a"><defs><text/></defs><symbol/><svg width="0" height="10"><rect/></svg>'
        '<rect width="1" height="2"/></g><use href="#a"/>'
    )
    assert len(instance_paths(doc, view.children[-1])) == 1
    with pytest.raises(ValueError, match="use occurrence"):
        instance_paths(doc, view.children[0])


def test_depth_limit_is_not_a_partial_result():
    doc, view = root(
        '<g id="a"><rect width="1" height="1"/>'
        + "<g>" * 129
        + '<circle r="1"/>'
        + "</g>" * 129
        + '</g><use href="#a"/>'
    )
    with pytest.raises(ValueError, match="limit"):
        instance_paths(doc, view.children[-1])
