"""Recover malformed HTML text into an XHTML-namespaced XDM document.

html5lib is an optional dependency of the ``pyxsd-catalog[html5lib]`` extra and
is imported lazily, only when :func:`recover_html` is called; importing this
module never imports html5lib or a renderer. The HTML5 parser uses its
ElementTree tree builder with XHTML namespacing, and the recovered tree is
converted through the existing XML/XDM parser. Parser recovery errors are
returned as native report evidence rather than validation results. No script is
executed, no subresource is fetched, and an HTML doctype never triggers DTD
validation.
"""

from __future__ import annotations

from dataclasses import dataclass
from importlib import import_module
from importlib.metadata import PackageNotFoundError, version
from typing import Any
from xml.etree import ElementTree as ET

from pyxsd.xdm import XdmDocument

__all__ = [
    "HtmlImportIssue",
    "HtmlImportReport",
    "HtmlRecoveryUnavailable",
    "recover_html",
]

_XHTML_NS = "http://www.w3.org/1999/xhtml"
_XMLNS = "{http://www.w3.org/2000/xmlns/}"
_REMEDIATION_SUMMARY = "Install html5lib with the pyxsd-catalog[html5lib] extra."
_UNAVAILABLE_MESSAGE = f"HTML recovery is unavailable. {_REMEDIATION_SUMMARY}"


@dataclass(frozen=True, slots=True)
class HtmlImportIssue:
    """One HTML5 parser recovery diagnostic with its source location.

    ``message`` describes the parser error; ``line`` and ``column`` are the
    parser's one-based line and column where the parser reports them.
    """

    message: str
    line: int | None = None
    column: int | None = None


@dataclass(frozen=True, slots=True)
class HtmlImportReport:
    """Native html5lib evidence returned with one recovered HTML document.

    ``parser_version`` is the observed html5lib distribution version,
    ``encoding`` is the encodings evidence detected from declarations or the
    text input, and ``issues`` is the parser's recovery diagnostics in parser
    order. Recovery issues are evidence, not a validation verdict.
    """

    parser_version: str
    encoding: str | None
    issues: tuple[HtmlImportIssue, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "issues", tuple(self.issues))


class HtmlRecoveryUnavailable(RuntimeError):
    """HTML recovery requires the optional html5lib package.

    Raised by :func:`recover_html` when html5lib cannot be imported. The message
    names the ``pyxsd-catalog[html5lib]`` extra; pipeline adapter callers map
    this failure to ``CapabilityUnavailable`` with provider remediation.
    """


class _HtmlConversionError(RuntimeError):
    """Carry a recovered-tree conversion failure for adapter error mapping."""


def _import_html5lib() -> Any:
    """Import and validate the optional html5lib package."""
    module = import_module("html5lib")
    parser = getattr(module, "HTMLParser", None)
    if not callable(parser):
        raise ImportError("html5lib.HTMLParser is unavailable")
    builder = getattr(module, "getTreeBuilder", None)
    if not callable(builder):
        raise ImportError("html5lib.getTreeBuilder is unavailable")
    return module


def _load_html5lib() -> Any:
    """Return html5lib or raise :class:`HtmlRecoveryUnavailable` with remediation."""
    try:
        return _import_html5lib()
    except (ImportError, OSError) as exc:
        raise HtmlRecoveryUnavailable(_UNAVAILABLE_MESSAGE) from exc


def _html5lib_version(module: Any) -> str | None:
    try:
        return version("html5lib")
    except PackageNotFoundError:
        candidate = getattr(module, "__version__", None)
        return candidate if isinstance(candidate, str) and candidate else None


def _parser_version(module: Any) -> str:
    value = _html5lib_version(module)
    return "unknown" if value is None else value


def _make_parser(module: Any) -> Any:
    return module.HTMLParser(
        tree=module.getTreeBuilder("etree"),
        namespaceHTMLElements=True,
    )


def _issue_message(code: str, datavars: Any) -> str:
    if not datavars:
        return code
    details = ", ".join(f"{key}={value}" for key, value in sorted(datavars.items()))
    return f"{code}: {details}"


def _issues(errors: Any) -> tuple[HtmlImportIssue, ...]:
    issues: list[HtmlImportIssue] = []
    for position, code, datavars in errors:
        line, column = position
        issues.append(
            HtmlImportIssue(_issue_message(str(code), datavars), line=line, column=column)
        )
    return tuple(issues)


def _has_meta_encoding(tree: ET.Element) -> bool:
    for element in tree.iter(f"{{{_XHTML_NS}}}meta"):
        if element.attrib.get("charset"):
            return True
        http_equiv = element.attrib.get("http-equiv", "").strip().casefold()
        content = element.attrib.get("content", "").casefold()
        if http_equiv == "content-type" and "charset" in content:
            return True
    return False


def _encoding_evidence(module: Any, text: str, tree: ET.Element) -> str:
    probe = _make_parser(module)
    probe.parse(text.encode("utf-8"))
    encoding, certainty = probe.tokenizer.stream.charEncoding
    name = encoding.name
    if certainty == "certain" or _has_meta_encoding(tree):
        return name
    return "utf-8"


def _valid_xml_char(char: str) -> bool:
    code = ord(char)
    return (
        code in (0x9, 0xA, 0xD)
        or 0x20 <= code <= 0xD7FF
        or 0xE000 <= code <= 0xFFFD
        or 0x10000 <= code <= 0x10FFFF
    )


def _xml_text(value: str) -> str:
    return "".join(char for char in value if _valid_xml_char(char))


def _valid_name_start(char: str) -> bool:
    code = ord(char)
    return (
        code == 0x5F
        or 0x41 <= code <= 0x5A
        or 0x61 <= code <= 0x7A
        or 0xC0 <= code <= 0xD6
        or 0xD8 <= code <= 0xF6
        or 0xF8 <= code <= 0x2FF
        or 0x370 <= code <= 0x37D
        or 0x37F <= code <= 0x1FFF
        or 0x200C <= code <= 0x200D
        or 0x2070 <= code <= 0x218F
        or 0x2C00 <= code <= 0x2FEF
        or 0x3001 <= code <= 0xD7FF
        or 0xF900 <= code <= 0xFDCF
        or 0xFDF0 <= code <= 0xFFFD
        or 0x10000 <= code <= 0xEFFFF
    )


def _valid_name_char(char: str) -> bool:
    code = ord(char)
    return (
        _valid_name_start(char)
        or code in (0x2D, 0x2E)
        or 0x30 <= code <= 0x39
        or code == 0xB7
        or 0x300 <= code <= 0x36F
        or 0x203F <= code <= 0x2040
    )


def _xml_ncname(name: str) -> str:
    if not name:
        return "_"
    cleaned: list[str] = []
    for index, char in enumerate(name):
        if index == 0:
            if _valid_name_start(char):
                cleaned.append(char)
            else:
                cleaned.append("_")
                if _valid_name_char(char):
                    cleaned.append(char)
        elif _valid_name_char(char):
            cleaned.append(char)
        else:
            cleaned.append("_")
    return "".join(cleaned)


def _xml_tag(tag: str) -> str:
    if tag.startswith("{") and "}" in tag:
        uri, _, local = tag[1:].partition("}")
        return f"{{{_xml_text(uri)}}}{_xml_ncname(local)}"
    return _xml_ncname(tag)


def _unique_attribute(attributes: dict[str, str], name: str) -> str:
    if name not in attributes:
        return name
    suffix = 2
    while f"{name}_{suffix}" in attributes:
        suffix += 1
    return f"{name}_{suffix}"


def _comment_text(value: str) -> str:
    text = _xml_text(value)
    while "--" in text:
        text = text.replace("--", "- -")
    if text.endswith("-"):
        text += " "
    return text


def _sanitize_tree(tree: ET.Element) -> None:
    stack = [tree]
    while stack:
        element = stack.pop()
        if element.tag is ET.Comment:
            element.text = _comment_text(element.text or "")
        else:
            element.tag = _xml_tag(element.tag)
            attributes: dict[str, str] = {}
            for key, value in element.attrib.items():
                # ElementTree writes declarations from expanded element and attribute names.
                if key.startswith(_XMLNS):
                    continue
                name = _unique_attribute(attributes, _xml_tag(key))
                attributes[name] = _xml_text(value)
            element.attrib.clear()
            element.attrib.update(attributes)
            if element.text is not None:
                element.text = _xml_text(element.text)
        if element.tail is not None:
            element.tail = _xml_text(element.tail)
        stack.extend(reversed(list(element)))


def _parse_html(module: Any, text: str, source_name: str) -> tuple[XdmDocument, HtmlImportReport]:
    original_text = text
    if text.startswith("\ufeff"):
        text = text[1:]
    parser = _make_parser(module)
    tree = parser.parse(text)
    issues = _issues(parser.errors)
    encoding = _encoding_evidence(module, original_text, tree)
    report = HtmlImportReport(_parser_version(module), encoding, issues)
    _sanitize_tree(tree)
    try:
        xml = ET.tostring(tree, encoding="utf-8")
        xdm = XdmDocument.parse(xml, source_name=source_name)
    except Exception as exc:
        raise _HtmlConversionError(str(exc)) from exc
    return xdm, report


def recover_html(
    text: str, *, source_name: str = "<string>"
) -> tuple[XdmDocument, HtmlImportReport]:
    """Recover HTML text into an XHTML-namespaced XDM document and report.

    Uses html5lib's HTML5 parser with the ElementTree tree builder and XHTML
    namespacing, then converts the sanitized recovered tree through the XDM XML
    parser. No script is executed, no subresource is fetched, and an HTML
    doctype never triggers DTD validation.

    :param text: HTML source text; a leading byte-order mark is ignored.
    :param source_name: Source name recorded on the returned XDM document.
    :returns: The recovered XDM document and native html5lib recovery evidence.
    :raises HtmlRecoveryUnavailable: If html5lib is not importable; the message
        names the ``pyxsd-catalog[html5lib]`` extra.
    :raises RuntimeError: If the sanitized recovered tree cannot be converted
        to an XDM document.
    """
    module = _load_html5lib()
    return _parse_html(module, text, source_name)
