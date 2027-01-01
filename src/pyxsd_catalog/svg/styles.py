"""Static SVG author styles over a snapshot of authoritative XML."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass

from pyxsd import Document, XmlView, lexical_attribute

from .paint import Paint, parse_paint, resolve_paint
from .paths import Path
from .properties import DYNAMIC, GEOMETRY, PROPERTIES, UNSUPPORTED_GEOMETRY, valid
from .shapes import as_path, shape_name
from .units import LengthContext

_NS = "http://www.w3.org/2000/svg"
_IDENT = r"[-_a-zA-Z][-_a-zA-Z0-9]*"
_SUFFIX = rf"[.#]{_IDENT}"
_COMPOUND = rf"(?:(?:{_IDENT}|\*)(?:{_SUFFIX})*|(?:{_SUFFIX})+)"
_SELECTOR = re.compile(rf"{_COMPOUND}(?:(?:\s*>\s*|\s+){_COMPOUND})*", re.ASCII)
_TYPE = re.compile(rf"(?:^|[\s>]){_IDENT}", re.ASCII)
_PROPERTY_NAME = re.compile(r"(?<![-\w])([-a-zA-Z][-\w]*)\s*:")


@dataclass(frozen=True, slots=True)
class StyleIssue:
    path: str
    line: int
    column: int
    message: str


@dataclass(frozen=True, slots=True)
class Declaration:
    name: str
    text: str
    source: str
    line: int
    column: int
    priority: tuple[bool, int, int, int, int, int]
    unresolved: bool = False


class SpecifiedStyle:
    """Specified values and winning declarations for one XML occurrence."""

    def __init__(self, snapshot: StyleSnapshot, key: int):
        self._snapshot = snapshot
        self._key = key

    @property
    def declarations(self) -> tuple[Declaration, ...]:
        return tuple(self._snapshot._declarations[self._key])

    def winner(self, name: str) -> Declaration | None:
        if name in self._snapshot._blocked[self._key]:
            raise ValueError(f"unresolved SVG style: {name}")
        if name not in PROPERTIES:
            return None
        candidates = sorted(
            (entry for entry in self.declarations if entry.name == name),
            key=lambda entry: entry.priority,
            reverse=True,
        )
        for entry in candidates:
            if entry.unresolved:
                raise ValueError(f"unresolved SVG style: {name} at {entry.source}:{entry.line}")
            if valid(name, entry.text):
                return entry
        return None

    def value(self, name: str) -> str:
        initial, inherited = PROPERTIES[name]
        declaration = self.winner(name)
        value = declaration.text if declaration else "unset"
        keyword = value.lower()
        if (
            keyword == "inherit"
            or (keyword == "unset" and inherited)
            or (name == "color" and keyword == "currentcolor")
        ):
            parent = self._snapshot._parents[self._key]
            return initial if parent is None else SpecifiedStyle(self._snapshot, parent).value(name)
        return initial if keyword in {"initial", "unset"} else value

    def paint(self, name: str, *, available: bool = False) -> Paint:
        """Resolve a symbolic paint against cascaded color."""
        paint = parse_paint(self.value(name))
        if paint.kind == "currentcolor" or (
            paint.kind == "url"
            and paint.fallback is not None
            and paint.fallback.kind == "currentcolor"
        ):
            current = parse_paint(self.value("color")).color
            assert current is not None
            return resolve_paint(paint, current=current, available=available)
        if paint.kind == "url" and not available:
            return paint.fallback or Paint(paint.text, "none")
        return paint


class StyleSnapshot:
    """Ordered author declarations and diagnostic locations from one document."""

    def __init__(self, document: Document):
        self._document = document
        self._nodes: dict[int, XmlView] = {}
        self._parents: dict[int, int | None] = {}
        self._declarations: dict[int, list[Declaration]] = {}
        self._blocked: dict[int, set[str]] = {}
        self._issues: list[StyleIssue] = []

    @property
    def issues(self) -> tuple[StyleIssue, ...]:
        return tuple(self._issues)

    def at(self, view: XmlView) -> SpecifiedStyle:
        key = id(view.node)
        if view.document is not self._document or key not in self._nodes:
            raise ValueError("SVG view is outside the style snapshot")
        return SpecifiedStyle(self, key)


def _address(view: XmlView) -> str:
    return "".join(f"/{part.name}[{part.index}]" for part in view.location.path)


def _walk(root: XmlView) -> Iterator[tuple[XmlView, int | None]]:
    stack = [(root, None)]
    while stack:
        view, parent = stack.pop()
        yield view, parent
        stack.extend((child, id(view.node)) for child in reversed(view.children))


def inspect_styles(document: Document) -> StyleSnapshot:
    """Inspect embedded and inline author styles; never load stylesheet URLs."""
    from pyxsd.css import inspect_declarations, inspect_stylesheet
    from pyxsd.nodes import expanded_name

    snapshot = StyleSnapshot(document)
    root = document.view_at(f"/{expanded_name(document.root)}")
    order = 0

    def entry(keys, name, text, important, specificity, path, line, column):
        nonlocal order
        order += 1
        unresolved = bool(DYNAMIC.search(text)) or name in UNSUPPORTED_GEOMETRY
        if unresolved:
            snapshot._issues.append(StyleIssue(path, line, column, f"unsupported value for {name}"))
        declaration = Declaration(
            name, text.strip(), path, line, column, (important, *specificity, order), unresolved
        )
        for key in keys:
            snapshot._declarations[key].append(declaration)
            if name in UNSUPPORTED_GEOMETRY:
                snapshot._blocked[key].add(name)

    def declarations(keys, text, specificity, path, line=1, column=1):
        result = inspect_declarations(text)
        for issue in result.issues:
            snapshot._issues.append(
                StyleIssue(path, line + issue.line - 1, issue.column, issue.message)
            )
        for item in result.declarations:
            entry(
                keys,
                item.name,
                item.value,
                item.important,
                specificity,
                path,
                line + item.line - 1,
                column + item.column - 1,
            )

    def block(text, path, line, column, message):
        snapshot._issues.append(StyleIssue(path, line, column, message))
        names = {name.lower() for name in _PROPERTY_NAME.findall(text)}
        for blocked in snapshot._blocked.values():
            blocked.update(names & (PROPERTIES.keys() | UNSUPPORTED_GEOMETRY))

    for view, parent in _walk(root):
        key = id(view.node)
        snapshot._nodes[key] = view
        snapshot._parents[key] = parent
        snapshot._declarations[key] = []
        snapshot._blocked[key] = set()
        for name in PROPERTIES:
            value = lexical_attribute(view, name)
            if value is not None:
                entry((key,), name, value, False, (0, 0, 0, 0), _address(view), 1, 1)

    for key, view in snapshot._nodes.items():
        path = _address(view)
        if view.name == f"{{{_NS}}}style":
            sheet = inspect_stylesheet(view.text or "")
            for issue in sheet.issues:
                snapshot._issues.append(StyleIssue(path, issue.line, issue.column, issue.message))
            for rule in sheet.rules:
                if rule.kind != "qualified-rule":
                    affected = rule.content or ""
                    if rule.name == "import":
                        affected = " ".join(
                            f"{name}:" for name in PROPERTIES | dict.fromkeys(UNSUPPORTED_GEOMETRY)
                        )
                    block(affected, path, rule.line, rule.column, f"unsupported CSS @{rule.name}")
                    continue
                for branch in rule.prelude.split(","):
                    selector = branch.strip()
                    if not _SELECTOR.fullmatch(selector):
                        block(
                            rule.content,
                            path,
                            rule.line,
                            rule.column,
                            f"unsupported selector {selector!r}",
                        )
                        continue
                    matches = document.querySelectorAll(selector, namespaces={None: _NS})
                    specificity = (
                        0,
                        selector.count("#"),
                        selector.count("."),
                        len(_TYPE.findall(selector)),
                    )
                    declarations(
                        tuple(map(id, matches)),
                        rule.content,
                        specificity,
                        path,
                        rule.line,
                        rule.column,
                    )
        inline = lexical_attribute(view, "style")
        if inline is not None:
            declarations((key,), inline, (1, 0, 0, 0), path)
    return snapshot


def styled_path(
    view: XmlView, styles: StyleSnapshot, *, context: LengthContext | None = None
) -> Path:
    """Read an SVG 2 shape with its supported static author geometry lengths."""
    style = styles.at(view)
    for name in sorted(UNSUPPORTED_GEOMETRY - {"d"}):
        style.winner(name)
    kind = shape_name(view)
    if kind == "path":
        style.winner("d")
    overrides = {
        name: style.value(name)
        for name in GEOMETRY[kind]
        if style.winner(name) is not None or lexical_attribute(view, name) is not None
    }
    return as_path(view, context=context, overrides=overrides)
