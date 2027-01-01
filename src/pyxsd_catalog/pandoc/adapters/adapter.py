"""Convert documents through Pandoc's JSON or schema-validated XML AST.

Subprocess conversion and AST validation live in
:mod:`pyxsd_catalog.pandoc.conversion` and :mod:`pyxsd_catalog.pandoc.ast`.
This adapter retains provider discovery, transform record translation,
occurrence and document conversion, resource pinning, provenance, and
pipeline error mapping, including explicit conversion between the distinct
JSON and XML AST formats.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

from pyxsd import Base64Binary, PyXSDError, XmlParserPolicy
from pyxsd.pipeline.documents import PipelineDocument
from pyxsd.pipeline.errors import CapabilityUnavailable
from pyxsd.pipeline.values import DocumentProvenance, FormatRef
from pyxsd.providers import ProviderProbe
from pyxsd.schemaless import (
    JsonLimitError,
    JsonLimits,
    JsonParseError,
    encode_json,
    from_json,
    xdm_to_native,
)
from pyxsd.source_spans import SourceIndex
from pyxsd.xdm import NodeKind, XdmAtomic, XdmDocument, XdmNode, as_xdm
from pyxsd.xslt import SerializationParameters, XsltSerializationError, encode_xdm
from pyxsd_catalog.pandoc.adapters.conversion import (
    _ADAPTER_ID,
    _CAPABILITY,
    _Conversion,
    _error,
    _unavailable,
)
from pyxsd_catalog.pandoc.ast import PandocAstError, PandocXmlValidator, validate_ast_version
from pyxsd_catalog.pandoc.conversion import (
    PandocLimits,
    PandocUnavailableError,
    _observe,
)

if TYPE_CHECKING:
    from pyxsd.catalog import ResolvedResource, TransformRecord
    from pyxsd.pipeline.adapters import AdapterContext, TransformAdapter, TransformInput
    from pyxsd.pipeline.providers import ProviderExecutionContext
    from pyxsd.providers import ProviderContext
    from pyxsd.resource_policy import ResourcePolicy
    from pyxsd.xdm import XdmSequence

__all__ = [
    "PANDOC_JSON_AST_FORMAT",
    "PANDOC_XML_AST_FORMAT",
    "PandocExportAdapter",
    "PandocImportAdapter",
    "PandocJsonToXmlAdapter",
    "PandocLimits",
    "PandocProvider",
    "PandocXmlToJsonAdapter",
    "provider",
]

PANDOC_JSON_AST_FORMAT = FormatRef(
    "application/vnd.pandoc.ast+json",
    catalog_id="catalog:pyxsd-catalog/format/pandoc-json-ast@1",
    representation="xdm-map",
)
PANDOC_XML_AST_FORMAT = FormatRef(
    "application/vnd.pandoc.ast+xml",
    catalog_id="catalog:pyxsd-catalog/format/pandoc-xml-ast@1",
    representation="xdm-document",
)
_CAPABILITIES = frozenset({_CAPABILITY})


def _executable(paths: Mapping[str, str], environment: Mapping[str, str]) -> str:
    if os.name != "posix":
        raise _unavailable("The bounded Pandoc CLI transport requires POSIX.")
    configured = paths.get("pandoc")
    if configured is None:
        found = shutil.which("pandoc", path=environment.get("PATH"))
    else:
        if not Path(configured).is_absolute():
            raise _unavailable("Configure paths['pandoc'] as an absolute executable path.")
        found = shutil.which(configured)
    if found is None:
        raise _unavailable("Install Pandoc 3 or later; no Pandoc executable was found.")
    return os.path.abspath(found)


def _source_bytes(xdm: XdmSequence) -> bytes:
    if len(xdm) == 1:
        (item,) = xdm
        if isinstance(item, XdmAtomic):
            if isinstance(item.value, Base64Binary):
                return item.value.to_bytes()
            if isinstance(item.value, str):
                return item.value.encode("utf-8")
        if isinstance(item, XdmNode):
            if item.kind is NodeKind.TEXT:
                return item.string_value.encode("utf-8")
            if item.kind in {NodeKind.ELEMENT, NodeKind.DOCUMENT}:
                parameters = SerializationParameters(method="xml", omit_xml_declaration=True)
                return encode_xdm(xdm, parameters)
    raise _error("Pandoc import requires one text, binary, or XML document item.")


def _parse_xml_output(
    stdout: bytes, xml: PandocXmlValidator, expected: str | None
) -> tuple[XdmDocument, str, str]:
    name = "<Pandoc output>"
    try:
        index = SourceIndex(name, stdout, policy=XmlParserPolicy.protected())
        tree = XdmDocument.parse(stdout, source_index=index)
    except (PyXSDError, LookupError, ValueError) as error:
        raise _error(f"{name}: Pandoc AST output is not usable XML: {error}") from error
    try:
        api_version, version = xml.validate(tree, expected)
    except PandocAstError as error:
        raise _error(str(error)) from (error.__cause__ or error)
    return tree, api_version, version


def _parse_json_output(stdout: bytes, limits: PandocLimits, expected: str | None):
    try:
        ast = from_json(stdout, limits=JsonLimits(max_bytes=limits.max_stdout_bytes))
    except (JsonParseError, JsonLimitError) as error:
        raise _error(f"Pandoc JSON AST output is not strict JSON: {error}") from error
    try:
        version = validate_ast_version(ast.value_at(""), expected)
    except PandocAstError as error:
        raise _error(str(error)) from (error.__cause__ or error)
    return ast, version


@dataclass(frozen=True, slots=True)
class _XmlGrammar:
    validator: PandocXmlValidator
    digest: str


def _xml_result(
    document: PipelineDocument,
    xdm: XdmSequence,
    context: AdapterContext,
    target: FormatRef,
    api_version: str,
    executable_version: str,
    schema_id: str | None,
    schema_sha256: str | None,
) -> PipelineDocument:
    return PipelineDocument(
        xdm,
        target,
        resources=document.resources,
        provenance=DocumentProvenance(
            document.provenance.source,
            parents=(document.provenance,),
            action_id=context.action_id,
            details={
                "pandoc-version": executable_version,
                "pandoc-api-version": api_version,
                "schema": schema_id,
                "schema-sha256": schema_sha256,
            },
        ),
    )


@dataclass(frozen=True, slots=True)
class PandocImportAdapter:
    """Derive an XDM map or validated XML document through the sandboxed CLI."""

    _executable: str
    _conversion: _Conversion
    _target: FormatRef
    _xml: _XmlGrammar | None = None
    adapter_id: ClassVar[str] = _ADAPTER_ID
    config_digest: ClassVar[None] = None

    def transform(self, input: TransformInput, context: AdapterContext) -> PipelineDocument:
        """Import a source payload and record the observed AST API version.

        The XML route writes a standalone document and validates it against
        the pinned RELAX NG grammar before returning it.

        :raises AdapterExecutionError: The payload, CLI output, or AST is unusable.
        :raises CapabilityUnavailable: The CLI no longer offers the reader or writer.
        """
        try:
            stdin = _source_bytes(input.document.xdm)
        except (UnicodeError, XsltSerializationError) as error:
            raise _error("Pandoc could not encode the source document.") from error
        if self._xml is not None:
            source = f"{input.document.provenance.source.source_id}: "
            stdout, observed = self._conversion.run(self._executable, stdin, source=source)
            tree, api_version, version = _parse_xml_output(
                stdout, self._xml.validator, self._target.version
            )
            return _xml_result(
                input.document,
                (tree,),
                context,
                replace(self._target, version=version),
                api_version,
                observed,
                self._xml.validator.schema_id,
                self._xml.digest,
            )
        stdout, _ = self._conversion.run(self._executable, stdin)
        ast, version = _parse_json_output(stdout, self._conversion.limits, self._target.version)
        return input.document.replace_xdm(
            ast.to_xdm(), action_id=context.action_id, format=replace(self._target, version=version)
        )


@dataclass(frozen=True, slots=True)
class PandocExportAdapter:
    """Export a JSON AST map or a validated XML AST through the sandboxed CLI."""

    _executable: str
    _conversion: _Conversion
    _target: FormatRef
    _xml: _XmlGrammar | None = None
    adapter_id: ClassVar[str] = _ADAPTER_ID
    config_digest: ClassVar[None] = None

    def transform(self, input: TransformInput, context: AdapterContext) -> PipelineDocument:
        """Export an AST to the caller's target representation.

        An ``xdm-document`` target requires well-formed XML without entity
        declarations or external DTD references. XHTML requires an ``html``
        root in the XHTML namespace. The XML AST route validates its input
        against the pinned RELAX NG grammar before writing the requested
        binary, text, or document target.

        :raises AdapterExecutionError: The input is not an encodable AST, the
            CLI fails, or the output does not meet the target's requirements.
        :raises CapabilityUnavailable: The CLI no longer offers the reader or writer.
        """
        document = input.document
        if self._xml is not None:
            return self._export_xml(document, context, self._xml)
        if document.format.media_type != PANDOC_JSON_AST_FORMAT.media_type:
            raise _error("Pandoc export requires a Pandoc JSON AST input format.")
        try:
            ast = xdm_to_native(document.xdm)
            validate_ast_version(ast, document.format.version)
            stdin = encode_json(ast).encode("utf-8")
        except PandocAstError as error:
            raise _error(str(error)) from (error.__cause__ or error)
        except (ValueError, JsonParseError) as error:
            raise _error(f"Pandoc JSON AST input is not encodable as JSON: {error}") from error
        stdout, _ = self._conversion.run(self._executable, stdin)
        xdm = self._output_xdm(stdout)
        return document.replace_xdm(xdm, action_id=context.action_id, format=self._target)

    def _export_xml(
        self,
        document: PipelineDocument,
        context: AdapterContext,
        xml: _XmlGrammar,
    ) -> PipelineDocument:
        source = f"{document.provenance.source.source_id}: "
        if document.format.media_type != PANDOC_XML_AST_FORMAT.media_type:
            raise _error(source + "Pandoc export requires a Pandoc XML AST input format.")
        if len(document.xdm) != 1 or not isinstance(document.xdm[0], XdmDocument):
            raise _error(source + "Pandoc XML AST requires one XDM document.")
        tree = document.xdm[0]
        try:
            api_version, _ = xml.validator.validate(tree, document.format.version)
        except PandocAstError as error:
            raise _error(str(error)) from (error.__cause__ or error)
        try:
            stdin = _source_bytes(document.xdm)
        except (UnicodeError, XsltSerializationError) as error:
            raise _error(source + "Pandoc could not encode the XML AST.") from error
        stdout, observed = self._conversion.run(self._executable, stdin, source=source)
        return _xml_result(
            document,
            self._output_xdm(stdout),
            context,
            self._target,
            api_version,
            observed,
            xml.validator.schema_id,
            xml.digest,
        )

    def _output_xdm(self, stdout: bytes) -> XdmSequence:
        if self._target.representation == "xdm-document":
            try:
                index = SourceIndex("<Pandoc output>", stdout, policy=XmlParserPolicy.protected())
                tree = XdmDocument.parse(stdout, source_index=index)
            except (PyXSDError, LookupError, ValueError) as error:
                raise _error(f"Pandoc document output is not usable XML: {error}") from error
            media_type = self._target.media_type.split(";", 1)[0].strip()
            if (
                media_type == "application/xhtml+xml"
                and tree.root_element.name != "{http://www.w3.org/1999/xhtml}html"
            ):
                raise _error("Pandoc XHTML document output requires an XHTML html root.")
            return (tree,)
        try:
            payload = stdout if self._target.representation == "binary" else stdout.decode("utf-8")
        except UnicodeError as error:
            raise _error("Pandoc text output is not UTF-8.") from error
        return as_xdm(payload)


@dataclass(frozen=True, slots=True)
class PandocJsonToXmlAdapter:
    """Convert a Pandoc JSON AST map into the validated XML AST format."""

    _executable: str
    _conversion: _Conversion
    _target: FormatRef
    _xml: _XmlGrammar
    adapter_id: ClassVar[str] = _ADAPTER_ID
    config_digest: ClassVar[None] = None

    def transform(self, input: TransformInput, context: AdapterContext) -> PipelineDocument:
        """Validate the JSON AST, run Pandoc, and validate the XML AST output.

        :raises AdapterExecutionError: The input is not an encodable JSON AST,
            the CLI fails, or the XML output fails schema validation.
        """
        document = input.document
        source = f"{document.provenance.source.source_id}: "
        if document.format.media_type != PANDOC_JSON_AST_FORMAT.media_type:
            raise _error(source + "Pandoc XML import requires a Pandoc JSON AST input format.")
        try:
            ast = xdm_to_native(document.xdm)
            validate_ast_version(ast, document.format.version)
            stdin = encode_json(ast).encode("utf-8")
        except PandocAstError as error:
            raise _error(source + str(error)) from (error.__cause__ or error)
        except (ValueError, JsonParseError) as error:
            raise _error(
                f"{source}Pandoc JSON AST input is not encodable as JSON: {error}"
            ) from error
        stdout, observed = self._conversion.run(self._executable, stdin, source=source)
        tree, api_version, version = _parse_xml_output(
            stdout, self._xml.validator, self._target.version
        )
        return _xml_result(
            document,
            (tree,),
            context,
            replace(self._target, version=version),
            api_version,
            observed,
            self._xml.validator.schema_id,
            self._xml.digest,
        )


@dataclass(frozen=True, slots=True)
class PandocXmlToJsonAdapter:
    """Convert the validated Pandoc XML AST into a strict JSON AST map."""

    _executable: str
    _conversion: _Conversion
    _target: FormatRef
    _xml: _XmlGrammar
    adapter_id: ClassVar[str] = _ADAPTER_ID
    config_digest: ClassVar[None] = None

    def transform(self, input: TransformInput, context: AdapterContext) -> PipelineDocument:
        """Validate the XML AST, run Pandoc, and return a validated JSON AST map.

        :raises AdapterExecutionError: The input is not a valid XML AST, the
            CLI fails, or the JSON output is malformed or version-mismatched.
        """
        document = input.document
        source = f"{document.provenance.source.source_id}: "
        if document.format.media_type != PANDOC_XML_AST_FORMAT.media_type:
            raise _error(source + "Pandoc export requires a Pandoc XML AST input format.")
        if len(document.xdm) != 1 or not isinstance(document.xdm[0], XdmDocument):
            raise _error(source + "Pandoc XML AST requires one XDM document.")
        tree = document.xdm[0]
        try:
            api_version, _ = self._xml.validator.validate(tree, document.format.version)
        except PandocAstError as error:
            raise _error(str(error)) from (error.__cause__ or error)
        try:
            stdin = _source_bytes(document.xdm)
        except (UnicodeError, XsltSerializationError) as error:
            raise _error(source + "Pandoc could not encode the XML AST.") from error
        stdout, observed = self._conversion.run(self._executable, stdin, source=source)
        ast, version = _parse_json_output(stdout, self._conversion.limits, self._target.version)
        return _xml_result(
            document,
            ast.to_xdm(),
            context,
            replace(self._target, version=version),
            api_version,
            observed,
            self._xml.validator.schema_id,
            self._xml.digest,
        )


class PandocProvider:
    """Discover Pandoc 3+ and offer its sandboxed CLI on POSIX systems.

    Binary paths and PATH overrides come from provider configuration. The
    subprocess inherits no environment variables or document resource paths.
    """

    def probe(self, context: ProviderContext) -> ProviderProbe:
        """Observe the executable version and supported reader and writer tokens."""
        try:
            executable = _executable(context.paths, context.environment)
            observed = _observe(executable, context.probe_timeout)
        except (CapabilityUnavailable, PandocUnavailableError) as error:
            return ProviderProbe(
                context.provider_id,
                False,
                frozenset(),
                None,
                None,
                {"error": str(error)},
                _unavailable(str(error)).remediation,
            )
        return ProviderProbe(
            context.provider_id,
            True,
            _CAPABILITIES,
            "pandoc",
            observed.version,
            {
                "input_formats": "\n".join(observed.inputs),
                "output_formats": "\n".join(observed.outputs),
            },
            None,
        )

    def supports_transport(
        self, transport: str, policy: ResourcePolicy | None, context: ProviderContext | None = None
    ) -> bool:
        """Return whether an explicit CLI mode has an executable, without starting it."""
        if transport != "cli":
            return False
        try:
            _executable(context.paths, context.environment) if context else _executable({}, {})
        except CapabilityUnavailable:
            return False
        return True

    def transform(
        self,
        record: TransformRecord,
        *,
        resources: Mapping[str, ResolvedResource],
        context: ProviderExecutionContext,
    ) -> TransformAdapter:
        """Prepare an import or export using only the record's allowlisted settings.

        XML AST transforms require the verified Pandoc validation grammar
        in the ``schema`` resource slot. The grammar is never a setting: a
        ``schema`` key in ``settings`` is rejected like any other unsupported
        setting, and the adapter reads no resource slot other than ``schema``.

        :raises CapabilityUnavailable: Transport is not explicitly ``cli``
            or the configured executable cannot be found.
        :raises AdapterExecutionError: Settings, budgets, or output format
            do not describe a supported AST import or export, or an XML AST
            transform lacks the verified grammar resource.
        """
        if context.transport != "cli":
            raise _unavailable("Pandoc requires the explicit 'cli' transport.")
        conversion = _Conversion.from_record(record, context.budgets)
        target = context.output_format
        if target is not None and target.media_type.split(";", 1)[0].strip() == "application/pdf":
            raise _error("Pandoc PDF output is not available in the sandboxed CLI.")
        if conversion.xml_ast:
            return self._xml_transform(resources, context, conversion, target)
        if conversion.writer == "json" and conversion.reader != "json":
            target = PANDOC_JSON_AST_FORMAT if target is None else target
            if (
                target.media_type != PANDOC_JSON_AST_FORMAT.media_type
                or target.representation != PANDOC_JSON_AST_FORMAT.representation
            ):
                raise _error("Pandoc import requires a Pandoc JSON AST XDM map target.")
            executable = _executable(context.paths, context.environment)
            return PandocImportAdapter(executable, conversion, target)
        if conversion.reader != "json" or conversion.writer == "json":
            raise _error("A Pandoc transform requires exactly one 'json' endpoint.")
        if (
            target is None
            or target.media_type
            in {PANDOC_JSON_AST_FORMAT.media_type, PANDOC_XML_AST_FORMAT.media_type}
            or target.representation not in {None, "binary", "xdm-sequence", "xdm-document"}
        ):
            raise _error("Pandoc export requires an explicit text, XHTML, or binary target.")
        executable = _executable(context.paths, context.environment)
        return PandocExportAdapter(executable, conversion, target)

    def _xml_transform(
        self,
        resources: Mapping[str, ResolvedResource],
        context: ProviderExecutionContext,
        conversion: _Conversion,
        target: FormatRef | None,
    ) -> TransformAdapter:
        json_to_xml = conversion.reader == "json" and conversion.writer == "xml"
        xml_to_json = conversion.reader == "xml" and conversion.writer == "json"
        importing = conversion.writer == "xml"
        if importing:
            target = PANDOC_XML_AST_FORMAT if target is None else target
            if (
                target.media_type != PANDOC_XML_AST_FORMAT.media_type
                or target.representation != PANDOC_XML_AST_FORMAT.representation
            ):
                raise _error("Pandoc XML import requires a Pandoc AST XDM document target.")
        elif xml_to_json:
            target = PANDOC_JSON_AST_FORMAT if target is None else target
            if (
                target.media_type != PANDOC_JSON_AST_FORMAT.media_type
                or target.representation != PANDOC_JSON_AST_FORMAT.representation
            ):
                raise _error("Pandoc XML export requires a Pandoc JSON AST map target.")
        elif (
            target is None
            or target.media_type
            in {PANDOC_JSON_AST_FORMAT.media_type, PANDOC_XML_AST_FORMAT.media_type}
            or target.representation not in {None, "binary", "xdm-sequence", "xdm-document"}
        ):
            raise _error("Pandoc XML export requires an explicit binary, text, or document target.")
        # The grammar comes only from the resolved ``schema`` resource. The
        # derivation validates the upstream revision structurally, and the
        # resource's own identity and digest stay in document provenance.
        resource = resources.get("schema")
        if resource is None:
            raise _error("Pandoc XML AST requires a verified upstream grammar resource.")
        schema_id = str(resource.record_id) if resource.record_id is not None else None
        try:
            upstream = resource.read_bytes()
        except (PyXSDError, OSError) as error:
            label = schema_id or "resolved Pandoc XML AST grammar"
            raise _error(f"{label}: could not load Pandoc XML AST schema: {error}") from error
        try:
            xml = _XmlGrammar(
                PandocXmlValidator.from_upstream(upstream, schema_id=schema_id), resource.digest
            )
        except PandocAstError as error:
            prefix = f"{schema_id}: " if schema_id and schema_id not in str(error) else ""
            raise _error(prefix + str(error)) from (error.__cause__ or error)
        executable = _executable(context.paths, context.environment)
        if json_to_xml:
            return PandocJsonToXmlAdapter(executable, conversion, target, xml)
        if xml_to_json:
            return PandocXmlToJsonAdapter(executable, conversion, target, xml)
        if importing:
            return PandocImportAdapter(executable, conversion, target, xml)
        return PandocExportAdapter(executable, conversion, target, xml)


provider = PandocProvider
