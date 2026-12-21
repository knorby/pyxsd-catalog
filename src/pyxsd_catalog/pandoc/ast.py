"""Validate Pandoc JSON AST versions and schema-backed XML AST documents.

This module owns representation and version validation for both Pandoc AST
routes. XML AST validation compiles the caller-supplied RELAX NG grammar,
serializes grammar parsing with a lock, and reports source-indexed locations.
Vendor resource acquisition and provenance stay in
:mod:`pyxsd_catalog.adapters.pandoc`.
"""

from __future__ import annotations

import re
from _thread import LockType
from dataclasses import dataclass, field, replace
from io import BytesIO
from threading import Lock
from typing import TYPE_CHECKING

from pyxsd import PyXSDError
from pyxsd.relaxng import compile as compile_relaxng
from pyxsd.xdm import NodeKind, XdmDocument, element_from_xdm

if TYPE_CHECKING:
    from pyxsd.locations import IssueLocation
    from pyxsd.relaxng import RelaxNGSchema
    from pyxsd.schemaless import NativeJsonValue

__all__ = [
    "PandocAstError",
    "PandocXmlValidator",
    "validate_ast_version",
]

_XML_SCHEMA_ID = "catalog:pyxsd.official/resource/pandoc-xml-validation-rnc@2"
_XML_SCHEMA_DIGEST = "c235e604439803494bcac5c0a5c236ab87496fe28d49fe21d8670174369cc08b"
_XML_API_VERSION = r"(?:0|[1-9][0-9]*)(?:,(?:0|[1-9][0-9]*))*"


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


def _xml_location(tree: XdmDocument, location: IssueLocation) -> str:
    index = tree.source_index
    path = "".join(f"/{step.name}[{step.index}]" for step in location.path)
    if location.attribute is not None:
        path += f"/@{location.attribute}"
    span = index.span(location.path)
    return f"{index.source}{path}" if span is None else f"{index.source}{path} (byte {span.start})"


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
    def from_bytes(cls, grammar: bytes, *, schema_id: str | None = None) -> PandocXmlValidator:
        """Compile compact-syntax RELAX NG grammar bytes into a validator.

        :param grammar: Compact-syntax RELAX NG grammar bytes.
        :param schema_id: Optional catalog resource identity for diagnostics of
            an officially provisioned grammar. Caller-supplied grammars leave
            this unset and never claim a catalog identity.
        :returns: A validator that owns the compiled grammar.
        :raises TypeError: *grammar* is not bytes.
        :raises PandocAstError: The grammar cannot compile or is invalid.
        """
        if not isinstance(grammar, bytes):
            raise TypeError("Pandoc XML AST grammar must be bytes.")
        prefix = f"{schema_id}: " if schema_id is not None else ""
        try:
            compiled = compile_relaxng(BytesIO(grammar), syntax="compact")
            compiled.require_valid()
        except (PyXSDError, OSError) as error:
            raise PandocAstError(
                f"{prefix}could not load Pandoc XML AST schema: {error}"
            ) from error
        return cls(compiled, schema_id)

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
        roots = tuple(node for node in tree.children if node.kind is NodeKind.ELEMENT)
        if len(roots) != 1 or any(
            node.kind is NodeKind.TEXT and node.string_value.strip(" \t\r\n")
            for node in tree.children
        ):
            raise PandocAstError(
                f"{tree.source_index.source}: Pandoc XML AST requires one XML root and no outside text."
            )
        (root,) = roots
        location = root.source_location()
        assert location is not None
        if root.name != "Pandoc":
            raise PandocAstError(
                f"{_xml_location(tree, location)}: XML AST requires an unnamespaced Pandoc root."
            )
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
        location = replace(location, attribute="api-version")
        api_version = element.attrib.get("api-version")
        if api_version is None:
            raise PandocAstError(
                f"{_xml_location(tree, location)}: Pandoc XML AST is missing its required api-version."
            )
        version = api_version.replace(",", ".")
        if not re.fullmatch(_XML_API_VERSION, api_version):
            raise PandocAstError(
                f"{_xml_location(tree, location)}: Pandoc XML AST has an invalid api-version."
            )
        if expected is not None and version != expected:
            raise PandocAstError(
                f"{_xml_location(tree, location)}: Pandoc AST API version {version} does not match {expected}."
            )
        return api_version, version
