from xml.etree import ElementTree as ET

import pytest

from commonmark.fixtures import NS
from pyxsd_catalog.commonmark import parse_commonmark
from pyxsd_catalog.commonmark.ast import CommonMarkConversionError


def tree(text):
    result = parse_commonmark(text, source_name="input.md")
    assert result.document.root_element.name == f"{{{NS}}}document"
    assert result.markdown_it_version and result.linkify_it_version
    assert result.preset == "gfm-like"
    root = ET.fromstring(result.xml)
    for element in root.iter():
        element.tag = element.tag.removeprefix(f"{{{NS}}}")
        assert element.tail is None
    return root


def test_commonmark_parser_preserves_empty_maps_and_zero_list_start():
    root = tree("#\n\n>\n\n0. zero\n\n1. one")
    assert root.find("heading").attrib == {"level": "1", "map-start": "0", "map-end": "1"}
    assert root.find("blockquote").find("paragraph") is None
    assert root.find("ordered-list").get("start") == "0"
    assert tree("1. one").find("ordered-list").get("start") is None


def test_commonmark_optional_attributes_and_empty_image_alt():
    root = tree("```\nx\n```\n\n[x](y) ![](x)")
    assert root.find("fence").get("markup") == "```"
    assert root.find("fence").get("info") is None
    assert root.find("paragraph/link").attrib == {"href": "y"}
    assert root.find("paragraph/image").attrib == {"src": "x"}
    assert len(root.find("paragraph/image")) == 0


def test_commonmark_tight_and_loose_lists_and_element_only_inline_order():
    root = tree("- tight *em* rest\n\n---\n\n- loose\n\n- loose")
    tight, loose = root.findall("bullet-list")
    paragraph = tight.find("list-item/paragraph")
    assert paragraph.get("hidden") == "true"
    assert paragraph.text is None
    assert [(child.tag, "".join(child.itertext())) for child in paragraph] == [
        ("text", "tight "),
        ("emphasis", "em"),
        ("text", " rest"),
    ]
    assert all("hidden" not in p.attrib for p in loose.findall("list-item/paragraph"))


def test_commonmark_token_inventory_matches_gfm_like():
    root = tree(
        "> quoted\n\n    indented\n\n```python\ncode\n```\n\n<div>raw</div>\n\n"
        "| a | b | c |\n| :- | :-: | -: |\n| x | y | z |\n\n"
        "**bold** ~~strike~~ [refer][r] https://example.org <https://example.org> "
        '![a *b*](img "title") `code` <b> &amp; 😀  \nhard\nsoft\n\n[r]: /ref "tip"\n'
    )
    assert root.find("blockquote/paragraph/text").text == "quoted"
    assert root.find("code-block").text == "indented\n"
    assert root.find("fence").text == "code\n"
    assert root.find("fence").get("info") == "python"
    assert root.find("html-block").text == "<div>raw</div>\n"
    assert [c.get("align") for c in root.findall("table/table-head/table-row/table-heading")] == [
        "left",
        "center",
        "right",
    ]
    assert [c.findtext("text") for c in root.findall("table/table-body/table-row/table-data")] == [
        "x",
        "y",
        "z",
    ]
    p = root.find("paragraph")
    assert [link.get("markup") for link in p.findall("link")] == [None, "linkify", "autolink"]
    assert p.find("link").attrib == {"href": "/ref", "title": "tip"}
    assert p.find("image").attrib == {"src": "img", "title": "title"}
    assert p.findtext("image/emphasis/text") == "b"
    assert p.findtext("strong/text") == "bold"
    assert p.findtext("strikethrough/text") == "strike"
    assert p.findtext("code-inline") == "code"
    assert p.findtext("html-inline") == "<b>"
    assert " & 😀" in [child.text for child in p.findall("text")]
    assert p.find("hardbreak") is not None and p.find("softbreak") is not None


@pytest.mark.parametrize("value", [b"x", "\x00", "\x0b", "\x0c", "\ud800"])
def test_commonmark_rejects_input_that_is_not_xml_text(value):
    with pytest.raises(CommonMarkConversionError, match=r"invalid\.md"):
        parse_commonmark(value, source_name="invalid.md")


@pytest.mark.parametrize(
    ("text", "token_type", "changes"),
    [
        ("text", "paragraph_open", {"type": "plugin_open"}),
        ("text", "paragraph_open", {"attrs": {"other": "value"}}),
        ("text", "paragraph_open", {"map": [2, 1]}),
        ("text", "paragraph_open", {"map": [True, 1]}),
        ("text", "paragraph_open", {"map": [0]}),
        ("text", "paragraph_open", {"map": "01"}),
        ("text", "paragraph_open", {"children": []}),
        ("text", "paragraph_open", {"content": "unexpected"}),
        ("text", "paragraph_close", {"type": "heading_close"}),
        ("text", "paragraph_close", {"nesting": 0}),
        ("text", "inline", {"children": None}),
        ("text", "inline/text", {"content": "\x0b"}),
        ("text", "inline/text", {"map": [0, 1]}),
        ("text", "paragraph_open", {"type": "list_item_open"}),
        ("text", "inline", {"type": "hr", "children": None}),
        ("# text", "heading_open", {"tag": "h9"}),
        ("# text", "heading_open", {"hidden": True}),
        ("0. text", "ordered_list_open", {"attrs": {"start": -1}}),
        ("0. text", "ordered_list_open", {"attrs": {"start": False}}),
        ("[x](y)", "inline/link_open", {"attrs": {}}),
        ("![x](y)", "inline/image", {"attrs": {"src": "y", "alt": "renderer text"}}),
        ("```\n```", "fence", {"markup": ""}),
        ("| a |\n| -: |", "th_open", {"attrs": {"style": "text-align:justify"}}),
        ("| a |\n| -: |", "th_open", {"attrs": {"style": 1}}),
    ],
)
def test_commonmark_rejects_unknown_or_malformed_tokens(monkeypatch, text, token_type, changes):
    from markdown_it import MarkdownIt

    tokens = MarkdownIt("gfm-like").parse(text)
    parent, _, child = token_type.partition("/")
    token = next(token for token in tokens if token.type == parent)
    if child:
        token = next(token for token in token.children if token.type == child)
    for name, value in changes.items():
        setattr(token, name, value)
    monkeypatch.setattr(MarkdownIt, "parse", lambda self, text: tokens)
    with pytest.raises(
        CommonMarkConversionError,
        match=rf"bad\.md: (?:token \d+ \(inline\): )?token \d+ \({token.type}\)",
    ):
        parse_commonmark("text", source_name="bad.md")


def test_commonmark_rejects_unclosed_token_stream(monkeypatch):
    from markdown_it import MarkdownIt

    tokens = MarkdownIt("gfm-like").parse("text")[:-1]
    monkeypatch.setattr(MarkdownIt, "parse", lambda self, text: tokens)
    with pytest.raises(CommonMarkConversionError, match=r"bad\.md: unclosed paragraph token"):
        parse_commonmark("text", source_name="bad.md")


def test_commonmark_maps_backend_recursion_failure(monkeypatch):
    from markdown_it import MarkdownIt

    def too_deep(*args):
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(MarkdownIt, "parse", too_deep)
    with pytest.raises(CommonMarkConversionError, match=r"bad\.md: could not represent Markdown"):
        parse_commonmark("text", source_name="bad.md")
