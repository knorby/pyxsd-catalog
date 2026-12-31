"""Validate Pandoc JSON AST versions and schema-backed XML AST documents.

This module owns representation and version validation for both Pandoc AST
routes. XML AST validation derives its RELAX NG grammar from the byte-exact
upstream Pandoc XML grammar, compiles it in memory, serializes grammar parsing
with a lock, and reports source-indexed locations. Vendor resource acquisition
and provenance stay in :mod:`pyxsd_catalog.pandoc.adapters`.
"""

from __future__ import annotations

import re
from _thread import LockType
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from io import BytesIO
from threading import Lock
from typing import TYPE_CHECKING, Any

from pyxsd import PyXSDError, operation
from pyxsd.relaxng import compile as compile_relaxng
from pyxsd.xdm import NodeKind, XdmDocument, element_from_xdm

if TYPE_CHECKING:
    from pyxsd import ExtensionPolicy, Extensions
    from pyxsd.locations import IssueLocation, PathStep
    from pyxsd.relaxng import RelaxNGSchema
    from pyxsd.schemaless import NativeJsonValue

__all__ = [
    "PandocAstError",
    "PandocMixin",
    "PandocXmlValidator",
    "derive_validation_grammar",
    "validate_ast_version",
]

_XML_GRAMMAR_ID = "catalog:pyxsd-catalog/resource/pandoc-xml-rnc@3.8"
_XML_GRAMMAR_SHA256 = "294e5160e2f2eed05f5bbab53b872ccb8509137522df1fc43b6c4c333af697ae"
_XML_API_VERSION = r"(?:0|[1-9][0-9]*)(?:,(?:0|[1-9][0-9]*))*"
_NAMESPACE_LINE = 'namespace a = "http://relaxng.org/ns/compatibility/annotations/1.0"'
_DERIVATION_NOTE = (
    "",
    "# Modified for RELAX NG schema validation:",
    "# - each attribute wildcard excludes the element's named attributes and Attr's",
    "#   id/class names, satisfying RELAX NG's attribute-overlap restriction while",
    "#   continuing to allow other attributes on Attr-bearing elements.",
    "# The byte-exact upstream grammar is published separately as pandoc-xml.rnc.",
)
_SHARED_WILDCARD = "  attribute * { text }*"
_DERIVED_SHARED_WILDCARD = "  attribute * - (id | class) { text }*"
# Elements whose attlist declares attributes beyond Attr's id and class. Their
# wildcard excludes those names too, which RELAX NG's attribute-overlap rule
# requires and the upstream grammar omits.
_ELEMENT_ATTRIBUTES = {
    "Header": ("level",),
    "TableBody": ("row-head-columns",),
    "Cell": ("alignment", "row-span", "col-span"),
    "Image": ("title", "src"),
    "Link": ("title", "href"),
}


def _only_line(lines: Sequence[str], text: str, what: str) -> int:
    """Return the index of the one line equal to *text*.

    :raises PandocAstError: The line is missing or not unique.
    """
    found = [number for number, line in enumerate(lines, 1) if line == text]
    if len(found) != 1:
        where = f"line {found[0]}" if found else "no line"
        raise PandocAstError(
            f"Pandoc XML AST grammar {where}: expected the {what} {text!r} "
            f"exactly once, found {len(found)}."
        )
    return found[0] - 1


def _attlist_attr(lines: Sequence[str], header: int, element: str) -> int:
    """Return the index of the ``attr`` line that closes an element's attlist.

    :raises PandocAstError: The attlist has no closing ``attr`` line.
    """
    for index in range(header + 1, len(lines)):
        if not lines[index].startswith("  "):
            break
        if lines[index] == "  attr":
            return index
    raise PandocAstError(
        f"Pandoc XML AST grammar line {header + 1}: attlist_{element} does not end in 'attr'."
    )


def _element_attr_definitions() -> list[str]:
    definitions: list[str] = []
    for element, attributes in _ELEMENT_ATTRIBUTES.items():
        excluded = " | ".join(("id", "class", *attributes))
        definitions += [
            f"attr_{element} =",
            "  attribute id { xsd:ID }?,",
            "  attribute class { text }?,",
            f"  attribute * - ({excluded}) {{ text }}*",
        ]
    return definitions


def derive_validation_grammar(upstream: bytes) -> bytes:
    """Derive the validation grammar from the byte-exact upstream grammar.

    The upstream Pandoc XML grammar does not compile under RELAX NG's
    attribute-overlap restriction: its ``attribute *`` wildcard also matches
    the attributes each element declares. The derivation excludes those names
    from the wildcard, changes nothing else, and works entirely in memory: the
    catalog never distributes the derived bytes.

    :param upstream: Byte-exact ``pandoc-xml.rnc`` of the pinned revision.
    :returns: The derived compact-syntax RELAX NG grammar bytes.
    :raises TypeError: *upstream* is not bytes.
    :raises PandocAstError: The text is not UTF-8 or does not match the
        grammar revision this derivation was written against; the message
        names the first line that differs.
    """
    if not isinstance(upstream, bytes):
        raise TypeError("Pandoc XML AST upstream grammar must be bytes.")
    try:
        lines = upstream.decode("utf-8").split("\n")
    except UnicodeDecodeError as error:
        raise PandocAstError(f"Pandoc XML AST grammar is not UTF-8 text: {error}") from error
    # Edits run bottom-up so every reported line number is an upstream number.
    for element in _ELEMENT_ATTRIBUTES:
        header = _only_line(lines, f"attlist_{element} &=", f"attlist_{element} header")
        lines[_attlist_attr(lines, header, element)] = f"  attr_{element}"
    wildcard = _only_line(lines, _SHARED_WILDCARD, "shared attribute wildcard")
    lines[wildcard : wildcard + 1] = [_DERIVED_SHARED_WILDCARD, *_element_attr_definitions()]
    namespace = _only_line(lines, _NAMESPACE_LINE, "namespace declaration")
    if namespace == 0 or lines[namespace - 1] != "":
        raise PandocAstError(
            f"Pandoc XML AST grammar line {namespace}: expected an empty line before "
            "the namespace declaration."
        )
    lines[namespace - 1 : namespace - 1] = list(_DERIVATION_NOTE)
    return "\n".join(lines).encode("utf-8")


class PandocAstError(ValueError):
    """A Pandoc JSON or XML AST payload fails representation or version validation."""


def validate_ast_version(ast: NativeJsonValue, expected: str | None = None) -> str:
    """Validate a Pandoc JSON AST envelope and return its dotted API version.

    The value must be a JSON object with a non-empty non-negative integer
    ``pandoc-api-version`` array, a ``meta`` object, and a ``blocks`` array.
    When *expected* is given, the dotted API version must match it exactly.

    :param ast: Native JSON AST value to validate.
    :param expected: Optional dotted API version required by the target format.
    :returns: The dotted API version derived from the envelope array.
    :raises PandocAstError: The envelope is malformed or the version mismatches.
    """
    if not isinstance(ast, dict):
        raise PandocAstError("Pandoc AST must be a JSON object.")
    parts = ast.get("pandoc-api-version")
    if (
        not isinstance(parts, list)
        or not parts
        or any(type(part) is not int or part < 0 for part in parts)
    ):
        raise PandocAstError("Pandoc AST requires a non-empty integer 'pandoc-api-version' array.")
    if not isinstance(ast.get("meta"), dict) or not isinstance(ast.get("blocks"), list):
        raise PandocAstError("Pandoc AST requires a 'meta' object and a 'blocks' array.")
    version = ".".join(map(str, parts))
    if expected is not None and version != expected:
        raise PandocAstError(f"Pandoc AST API version {version} does not match {expected}.")
    return version


def _xml_location_text(
    source: object,
    path: Iterable[PathStep],
    *,
    attribute: str | None = None,
    byte_start: int | None = None,
) -> str:
    label = "".join(f"/{step.name}[{step.index}]" for step in path)
    if attribute is not None:
        label = f"{label}/@{attribute}"
    where = f"{source}{label}"
    return f"{where} (byte {byte_start})" if byte_start is not None else where


def _xml_location(tree: XdmDocument, location: IssueLocation) -> str:
    index = tree.source_index
    span = index.span(location.path)
    return _xml_location_text(
        index.source,
        location.path,
        attribute=location.attribute,
        byte_start=None if span is None else span.start,
    )


def _lexical_xml_location(location: IssueLocation | None, *, attribute: str | None = None) -> str:
    if location is None:
        return _xml_location_text("", (), attribute=attribute, byte_start=None)
    byte_start = location.span.start if location.span is not None else None
    source = location.source if location.source is not None else ""
    return _xml_location_text(source, location.path, attribute=attribute, byte_start=byte_start)


def _xml_root_name(name: str, where: str) -> None:
    if name != "Pandoc":
        raise PandocAstError(f"{where}: XML AST requires an unnamespaced Pandoc root.")


def _xml_root(tree: XdmDocument) -> tuple[Any, IssueLocation]:
    roots = tuple(node for node in tree.children if node.kind is NodeKind.ELEMENT)
    if len(roots) != 1 or any(
        node.kind is NodeKind.TEXT and node.string_value.strip(" \t\r\n") for node in tree.children
    ):
        raise PandocAstError(
            f"{tree.source_index.source}: Pandoc XML AST requires one XML root and no outside text."
        )
    (root,) = roots
    location = root.source_location()
    assert location is not None
    _xml_root_name(root.name, _xml_location(tree, location))
    return root, location


def _xml_api_version(
    api_version: str | None, *, where: str, expected: str | None = None
) -> tuple[str, str]:
    if api_version is None:
        raise PandocAstError(f"{where}: Pandoc XML AST is missing its required api-version.")
    version = api_version.replace(",", ".")
    if not re.fullmatch(_XML_API_VERSION, api_version):
        raise PandocAstError(f"{where}: Pandoc XML AST has an invalid api-version.")
    if expected is not None and version != expected:
        raise PandocAstError(
            f"{where}: Pandoc AST API version {version} does not match {expected}."
        )
    return api_version, version


class PandocMixin:
    """Published ``api_version`` operation on bound ``Pandoc`` XML AST roots.

    Layout-neutral (``__slots__ = ()``); reads only the lexical ``api-version``
    attribute and never invokes a Pandoc executable or reparses the grammar.
    """

    __slots__ = ()

    @operation
    def api_version(self, expected: str | None = None) -> str:
        """Return this ``Pandoc`` root's dotted ``api-version`` value.

        Uses the exact version lexical parsing and error rules of
        :meth:`PandocXmlValidator.validate` over the bound element's lexical
        ``api-version`` attribute. The comma-separated attribute value itself
        is never modified, and no Pandoc executable is required.

        :param expected: Optional dotted API version required by the caller.
        :returns: The dotted API version (``"1,23"`` becomes ``"1.23"``).
        :raises PandocAstError: The root, attribute or version is missing,
            malformed or differs from *expected*.
        :example: api_version()
        """
        location = self.source_location
        name = "Pandoc" if location is None or not location.path else location.path[-1].name
        _xml_root_name(name, _lexical_xml_location(location))
        raw = self.attribute_lexical("api-version")
        _raw, version = _xml_api_version(
            raw,
            where=_lexical_xml_location(location, attribute="api-version"),
            expected=expected,
        )
        return version


@dataclass(frozen=True, slots=True)
class PandocXmlValidator:
    """A compiled Pandoc XML AST grammar with serialized validation.

    The compiled grammar is shared through locked reads, while every call
    validates a caller-supplied XDM document and returns the raw comma-separated
    and dotted API versions.
    """

    grammar: RelaxNGSchema
    schema_id: str | None = None
    _lock: LockType = field(default_factory=Lock, compare=False, repr=False)

    @classmethod
    def from_bytes(
        cls,
        grammar: bytes,
        *,
        schema_id: str | None = None,
        extensions: Extensions | None = None,
        extension_policy: ExtensionPolicy | str | None = None,
    ) -> PandocXmlValidator:
        """Compile compact-syntax RELAX NG grammar bytes into a validator.

        :param grammar: Compact-syntax RELAX NG grammar bytes.
        :param schema_id: Optional catalog resource identity for diagnostics of
            a catalog-provisioned grammar. Caller-supplied grammars leave
            this unset and never claim a catalog identity.
        :param extensions: Optional extension builder whose collections bind
            operations onto the compiled grammar's elements.
        :param extension_policy: Optional policy applied to *extensions*.
        :returns: A validator that owns the compiled grammar.
        :raises TypeError: *grammar* is not bytes.
        :raises PandocAstError: The grammar cannot compile or is invalid.
        """
        if not isinstance(grammar, bytes):
            raise TypeError("Pandoc XML AST grammar must be bytes.")
        prefix = f"{schema_id}: " if schema_id is not None else ""
        try:
            compiled = compile_relaxng(
                BytesIO(grammar),
                syntax="compact",
                extensions=extensions,
                extension_policy=extension_policy,
            )
            compiled.require_valid()
        except (PyXSDError, OSError) as error:
            raise PandocAstError(
                f"{prefix}could not load Pandoc XML AST schema: {error}"
            ) from error
        return cls(compiled, schema_id)

    @classmethod
    def from_upstream(
        cls,
        upstream: bytes,
        *,
        schema_id: str | None = None,
        extensions: Extensions | None = None,
        extension_policy: ExtensionPolicy | str | None = None,
    ) -> PandocXmlValidator:
        """Derive the validation grammar from *upstream* bytes and compile it.

        :param upstream: Byte-exact ``pandoc-xml.rnc`` of the pinned revision;
            see :func:`derive_validation_grammar`.
        :param schema_id: Optional catalog resource identity of *upstream* for
            diagnostics of a catalog-provisioned grammar.
        :param extensions: Optional extension builder, as for :meth:`from_bytes`.
        :param extension_policy: Optional policy applied to *extensions*.
        :returns: A validator that owns the compiled derived grammar.
        :raises TypeError: *upstream* is not bytes.
        :raises PandocAstError: The text is not the pinned upstream grammar,
            or the derived grammar cannot compile or is invalid.
        """
        return cls.from_bytes(
            derive_validation_grammar(upstream),
            schema_id=schema_id,
            extensions=extensions,
            extension_policy=extension_policy,
        )

    def validate(self, tree: XdmDocument, expected: str | None = None) -> tuple[str, str]:
        """Validate one XML AST document against the compiled grammar.

        The document must contain one unnamespaced ``Pandoc`` root and no
        outside text. Validation failures name the source, element path, and
        byte offset; an invalid or mismatched ``api-version`` attribute reports
        the attribute location.

        :param tree: Parsed XML AST document to validate.
        :param expected: Optional dotted API version required by the format.
        :returns: The raw comma-separated attribute value and dotted version.
        :raises PandocAstError: The root, grammar, schema, or API version fails.
        """
        root, location = _xml_root(tree)
        try:
            element = element_from_xdm(root)
            with self._lock:
                validated = self.grammar.parse(element, typed=False)
        except (PyXSDError, RecursionError) as error:
            raise PandocAstError(
                f"{_xml_location(tree, location)}: could not validate Pandoc XML AST: {error}"
            ) from error
        if not validated.is_valid:
            issue = validated.report.issues[0]
            where = _xml_location(tree, issue.location or location)
            schema_label = self.schema_id or "caller-supplied Pandoc XML AST grammar"
            raise PandocAstError(
                f"{where}: Pandoc XML AST violates schema {schema_label}: {issue.format()}"
            )
        attribute_location = replace(location, attribute="api-version")
        return _xml_api_version(
            element.attrib.get("api-version"),
            where=_xml_location(tree, attribute_location),
            expected=expected,
        )
