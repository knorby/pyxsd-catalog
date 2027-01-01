"""Project markdown-it's GFM-like tokens into the CommonMark XML vocabulary."""

from __future__ import annotations

import re
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from typing import TYPE_CHECKING
from xml.etree import ElementTree as ET

from pyxsd import PyXSDError, XmlParserPolicy
from pyxsd.source_spans import SourceIndex
from pyxsd.xdm import XdmDocument

if TYPE_CHECKING:
    from markdown_it import MarkdownIt
    from markdown_it.token import Token

COMMONMARK_NS = "urn:pyxsd-catalog:commonmark:1"
PRESET = "gfm-like"
_INVALID_XML = re.compile(r"[^\t\n\r\x20-\uD7FF\uE000-\uFFFD\U00010000-\U0010FFFF]")
_BLOCK_CONTAINERS = {
    "heading": "heading",
    "paragraph": "paragraph",
    "blockquote": "blockquote",
    "bullet_list": "bullet-list",
    "ordered_list": "ordered-list",
    "list_item": "list-item",
    "table": "table",
    "thead": "table-head",
    "tbody": "table-body",
    "tr": "table-row",
    "th": "table-heading",
    "td": "table-data",
}
_INLINE_CONTAINERS = {"em": "emphasis", "strong": "strong", "s": "strikethrough", "link": "link"}
_BLOCK_LEAVES = {
    "hr": "thematic-break",
    "code_block": "code-block",
    "fence": "fence",
    "html_block": "html-block",
}
_INLINE_LEAVES = {
    "text": "text",
    "code_inline": "code-inline",
    "image": "image",
    "softbreak": "softbreak",
    "hardbreak": "hardbreak",
    "html_inline": "html-inline",
}
_TEXT_LEAVES = {"text", "code_inline", "html_inline", "code_block", "fence", "html_block"}
_INLINE_PARENTS = {"heading", "paragraph", "th", "td"}
_BLOCKS = {"heading", "paragraph", "blockquote", "bullet_list", "ordered_list", "table"}
_ALLOWED_BLOCK_CHILDREN = {
    "document": _BLOCKS,
    "blockquote": _BLOCKS,
    "list_item": _BLOCKS,
    "bullet_list": {"list_item"},
    "ordered_list": {"list_item"},
    "table": {"thead", "tbody"},
    "thead": {"tr"},
    "tbody": {"tr"},
    "tr": {"th", "td"},
}
_ALIGNMENTS = {f"text-align:{align}": align for align in ("left", "center", "right")}
_ATTRIBUTES = {
    "ordered_list": {"start"},
    "th": {"style"},
    "td": {"style"},
    "link": {"href", "title"},
    "image": {"src", "title", "alt"},
}


class CommonMarkError(ValueError):
    """A CommonMark parse could not be produced."""


class CommonMarkUnavailableError(CommonMarkError):
    """The selected Python parser backend is unavailable."""


class CommonMarkConversionError(CommonMarkError):
    """The Markdown or resulting token stream could not be represented."""


@dataclass(frozen=True, slots=True)
class CommonMarkParseResult:
    """The XDM tree, its exact XML serialization, and parser evidence."""

    document: XdmDocument
    xml: bytes
    markdown_it_version: str
    linkify_it_version: str
    preset: str


def parser_backend() -> tuple[type[MarkdownIt], str, str]:
    """Load the selected dependencies without parsing any input."""
    try:
        import linkify_it  # noqa: F401
        from markdown_it import MarkdownIt

        return MarkdownIt, version("markdown-it-py"), version("linkify-it-py")
    except (ImportError, PackageNotFoundError) as error:
        raise CommonMarkUnavailableError(f"Markdown parser backend unavailable: {error}") from error


def _invalid_text(value: object) -> bool:
    return not isinstance(value, str) or _INVALID_XML.search(value) is not None


def _attributes(token: Token, kind: str, where: str) -> dict[str, str]:
    unknown = token.attrs.keys() - _ATTRIBUTES.get(kind, set())
    if unknown:
        raise CommonMarkConversionError(f"{where}: unsupported attributes {sorted(unknown)!r}")
    result = {}
    if kind == "heading":
        if token.tag not in ("h1", "h2", "h3", "h4", "h5", "h6"):
            raise CommonMarkConversionError(f"{where}: invalid heading tag {token.tag!r}")
        result["level"] = token.tag[1]
    if token.hidden:
        if kind != "paragraph":
            raise CommonMarkConversionError(f"{where}: unexpected hidden token")
        result["hidden"] = "true"
    if kind == "ordered_list":
        start = token.attrs.get("start", 1)
        if type(start) is not int or start < 0:
            raise CommonMarkConversionError(f"{where}: invalid ordered-list start {start!r}")
        if start != 1:
            result["start"] = str(start)
    if "style" in token.attrs:
        style = token.attrs["style"]
        if not isinstance(style, str) or style not in _ALIGNMENTS:
            raise CommonMarkConversionError(f"{where}: unsupported table alignment {style!r}")
        result["align"] = _ALIGNMENTS[style]
    if kind in {"link", "image"}:
        key = "href" if kind == "link" else "src"
        result[key] = token.attrs.get(key)
        if "title" in token.attrs:
            result["title"] = token.attrs["title"]
        if kind == "image" and token.attrs.get("alt", "") != "":
            raise CommonMarkConversionError(f"{where}: image alt text must come from child tokens")
    if kind in {"link", "fence"}:
        if token.markup or kind == "fence":
            result["markup"] = token.markup
        if token.info:
            result["info"] = token.info
    if (kind == "fence" and not token.markup) or any(
        _invalid_text(value) for value in result.values()
    ):
        raise CommonMarkConversionError(f"{where}: missing or invalid XML attribute value")
    return result


def _source_map(token: Token, block: bool, where: str) -> dict[str, str]:
    span = token.map
    if span is None:
        return {}
    if (
        not block
        or not isinstance(span, (list, tuple))
        or len(span) != 2
        or any(type(line) is not int for line in span)
        or not 0 <= span[0] <= span[1]
    ):
        raise CommonMarkConversionError(f"{where}: invalid source map {span!r}")
    return {"map-start": str(span[0]), "map-end": str(span[1])}


def _project(tokens: list[Token], root: ET.Element, where: str, *, block: bool) -> None:
    containers = _BLOCK_CONTAINERS if block else _INLINE_CONTAINERS
    leaves = _BLOCK_LEAVES if block else _INLINE_LEAVES
    stack = [("document", "", root)]
    for index, token in enumerate(tokens):
        location = f"{where}: token {index} ({token.type})"
        parent_kind, parent_tag, parent = stack[-1]
        kind, _, suffix = token.type.rpartition("_")
        if kind in containers and suffix == "close":
            if (
                token.nesting != -1
                or kind != parent_kind
                or token.tag != parent_tag
                or token.attrs
                or token.map is not None
                or token.content
                or token.children is not None
            ):
                raise CommonMarkConversionError(f"{location}: mismatched closing token")
            stack.pop()
            continue

        source_map = _source_map(token, block, location)
        if block and token.type == "inline":
            if (
                parent_kind not in _INLINE_PARENTS
                or token.nesting != 0
                or token.attrs
                or token.children is None
            ):
                raise CommonMarkConversionError(f"{location}: malformed inline wrapper")
            _project(token.children, parent, location, block=False)
            continue

        opens = kind in containers and suffix == "open"
        kind = kind if opens else token.type
        name = containers[kind] if opens else leaves.get(kind)
        if name is None or token.nesting != int(opens):
            raise CommonMarkConversionError(f"{location}: unsupported token or nesting")
        if block and (
            (opens and kind not in _ALLOWED_BLOCK_CHILDREN.get(parent_kind, ()))
            or (not opens and parent_kind not in {"document", "blockquote", "list_item"})
        ):
            raise CommonMarkConversionError(f"{location}: unexpected child of {parent_kind}")
        if kind != "image" and token.children is not None:
            raise CommonMarkConversionError(f"{location}: unexpected child token stream")

        element = ET.SubElement(parent, name, source_map | _attributes(token, kind, location))
        if opens:
            stack.append((kind, token.tag, element))
        if kind in _TEXT_LEAVES:
            if _invalid_text(token.content):
                raise CommonMarkConversionError(f"{location}: invalid XML character data")
            element.text = token.content
        elif kind == "image" and token.children is not None:
            _project(token.children, element, location, block=False)
        elif token.content:
            raise CommonMarkConversionError(f"{location}: unexpected token text")
    if len(stack) != 1:
        raise CommonMarkConversionError(f"{where}: unclosed {stack[-1][0]} token")


def parse_commonmark(text: str, *, source_name: str = "<markdown>") -> CommonMarkParseResult:
    """Parse Markdown text as an element-only, namespace-qualified GFM-like AST."""
    if _invalid_text(text):
        raise CommonMarkConversionError(f"{source_name}: expected a string containing XML 1.0 text")
    parser, markdown_it_version, linkify_it_version = parser_backend()
    root = ET.Element("document", {"xmlns": COMMONMARK_NS, "preset": PRESET})
    try:
        _project(parser(PRESET).parse(text), root, source_name, block=True)
        # XML parsing normalizes literal CR, but preserves a character reference.
        xml = ET.tostring(root, encoding="utf-8").replace(b"\r", b"&#13;")
        source = SourceIndex(source_name, xml, policy=XmlParserPolicy.protected())
        document = XdmDocument.parse(xml, source_index=source)
    except (PyXSDError, RecursionError) as error:
        raise CommonMarkConversionError(
            f"{source_name}: could not represent Markdown: {error}"
        ) from error
    return CommonMarkParseResult(document, xml, markdown_it_version, linkify_it_version, PRESET)
