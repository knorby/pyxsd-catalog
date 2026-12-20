"""Convert documents through Pandoc's JSON or schema-validated XML AST.

Subprocess conversion and AST validation live in
:mod:`pyxsd_catalog.pandoc.conversion` and :mod:`pyxsd_catalog.pandoc.ast`.
This adapter retains provider discovery, transform record translation,
occurrence and document conversion, resource pinning, provenance, and
pipeline error mapping.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Mapping
from dataclasses import dataclass, fields, replace
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, cast

from pyxsd import Base64Binary, PyXSDError, XmlParserPolicy
from pyxsd.pipeline.documents import PipelineDocument
from pyxsd.pipeline.errors import AdapterExecutionError, CapabilityUnavailable, Remediation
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
from pyxsd_catalog.pandoc.ast import (
    _XML_SCHEMA_DIGEST,
    _XML_SCHEMA_ID,
    PandocAstError,
    PandocXmlValidator,
    validate_ast_version,
)
from pyxsd_catalog.pandoc.conversion import (
    PandocConversionError,
    PandocLimits,
    PandocUnavailableError,
    _extension_tokens,
    _format_token,
    _observe,
    _standalone_token,
    _writer_token,
    convert,
)

if TYPE_CHECKING:
    from pyxsd.catalog import ResolvedResource, TransformRecord
    from pyxsd.pipeline.adapters import AdapterContext, TransformAdapter, TransformInput
    from pyxsd.pipeline.providers import ProviderExecutionContext
    from pyxsd.providers import ProviderContext
    from pyxsd.resource_policy import ResourcePolicy
    from pyxsd.xdm import XdmSequence

__all__ = [
    "PANDOC_AST_FORMAT",
    "PANDOC_XML_AST_FORMAT",
    "PandocExportAdapter",
    "PandocImportAdapter",
    "PandocLimits",
    "PandocProvider",
    "provider",
]

PANDOC_AST_FORMAT = FormatRef("application/vnd.pandoc.ast+json", representation="xdm-map")
PANDOC_XML_AST_FORMAT = FormatRef(
    "application/vnd.pandoc.ast+xml",
    catalog_id="catalog:pyxsd.official/format/pandoc-ast@2",
    representation="xdm-document",
)
_DOCX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_CAPABILITIES = frozenset({"transform.pandoc"})
_ADAPTER_ID = "pyxsd-catalog-pandoc"
_SETTING_KEYS = frozenset({"from", "to", "standalone", "extensions", "limits"})
_INSTALL = "https://pandoc.org/installing.html"


_LIMIT_NAMES = frozenset(field.name for field in fields(PandocLimits))


def _error(message: str) -> AdapterExecutionError:
    return AdapterExecutionError(message, adapter_id=_ADAPTER_ID, reason="conversion")


def _unavailable(message: str, *, xml_ast: bool = False) -> CapabilityUnavailable:
    installation = (
        "Pandoc 3.8 or later with the xml reader and writer" if xml_ast else "Pandoc 3 or later"
    )
    return CapabilityUnavailable(
        "capability-unavailable",
        message,
        capabilities=("transform.pandoc",),
        adapter_id=_ADAPTER_ID,
        remediation=Remediation(
            f"Install {installation} and put it on PATH or configure paths['pandoc'].",
            adapter_id=_ADAPTER_ID,
            capabilities=("transform.pandoc",),
            configuration_keys=("pandoc",),
            documentation_links=(_INSTALL,),
        ),
    )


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


@dataclass(frozen=True, slots=True)
class _Conversion:
    reader: str
    writer: str
    extensions: tuple[str, ...]
    standalone: bool
    limits: PandocLimits
    xml_ast: bool

    @classmethod
    def from_record(cls, record: TransformRecord, budgets: Mapping[str, int]) -> _Conversion:
        settings = record.settings
        endpoints = (settings.get("from"), settings.get("to"))
        xml_ast = "xml" in endpoints
        unknown = settings.keys() - (_SETTING_KEYS | {"schema"} if xml_ast else _SETTING_KEYS)
        if unknown:
            raise _error(f"Unsupported Pandoc settings: {', '.join(sorted(unknown))}.")
        try:
            reader = _format_token(endpoints[0])
            writer = _writer_token(endpoints[1])
            standalone = _standalone_token(settings.get("standalone", False))
            extensions = _extension_tokens(settings.get("extensions", ()))
        except (TypeError, ValueError) as error:
            raise _error(str(error)) from error
        if xml_ast and "json" in endpoints:
            raise _error("A Pandoc transform cannot combine 'xml' and 'json' AST endpoints.")
        if xml_ast and reader == writer:
            raise _error("A Pandoc XML AST transform requires exactly one 'xml' endpoint.")
        raw_limits = settings.get("limits", {})
        if not isinstance(raw_limits, Mapping) or raw_limits.keys() - _LIMIT_NAMES:
            raise _error("Pandoc 'limits' must contain only PandocLimits fields.")
        try:
            # Catalog settings hold frozen native data. PandocLimits validates the types.
            limits = PandocLimits(**cast("dict[str, int]", dict(raw_limits)))
            caps = {
                name: min(value, getattr(limits, name))
                for name, value in budgets.items()
                if name in _LIMIT_NAMES
            }
            limits = replace(limits, **caps)
        except (TypeError, ValueError) as error:
            raise _error(f"Invalid Pandoc limits: {error}") from error
        return cls(reader, writer, extensions, standalone, limits, xml_ast)

    def run(self, executable: str, stdin: bytes, *, source: str = "") -> tuple[bytes, str]:
        try:
            result = convert(
                stdin,
                reader=self.reader,
                writer=self.writer,
                executable=executable,
                extensions=self.extensions,
                standalone=self.standalone,
                limits=self.limits,
            )
        except PandocUnavailableError as error:
            try:
                raise _error(str(error)) from (error.__cause__ or error)
            except AdapterExecutionError as failure:
                raise _unavailable(source + str(error), xml_ast=self.xml_ast) from failure
        except PandocConversionError as error:
            raise _error(str(error)) from (error.__cause__ or error)
        return result.content, result.pandoc_version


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


def _xml_result(
    document: PipelineDocument,
    xdm: XdmSequence,
    context: AdapterContext,
    target: FormatRef,
    api_version: str,
    executable_version: str,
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
                "schema": _XML_SCHEMA_ID,
                "schema-sha256": _XML_SCHEMA_DIGEST,
            },
        ),
    )


@dataclass(frozen=True, slots=True)
class PandocImportAdapter:
    """Derive an XDM map or validated XML document through the sandboxed CLI."""

    _executable: str
    _conversion: _Conversion
    _target: FormatRef
    _xml: PandocXmlValidator | None = None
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
            name = "<Pandoc output>"
            try:
                index = SourceIndex(name, stdout, policy=XmlParserPolicy.protected())
                tree = XdmDocument.parse(stdout, source_index=index)
            except (PyXSDError, LookupError, ValueError) as error:
                raise _error(f"{name}: Pandoc AST output is not usable XML: {error}") from error
            try:
                api_version, version = self._xml.validate(tree, self._target.version)
            except PandocAstError as error:
                raise _error(str(error)) from (error.__cause__ or error)
            return _xml_result(
                input.document,
                (tree,),
                context,
                replace(self._target, version=version),
                api_version,
                observed,
            )
        stdout, _ = self._conversion.run(self._executable, stdin)
        try:
            ast = from_json(
                stdout, limits=JsonLimits(max_bytes=self._conversion.limits.max_stdout_bytes)
            )
        except (JsonParseError, JsonLimitError) as error:
            raise _error(f"Pandoc AST output is not strict JSON: {error}") from error
        try:
            version = validate_ast_version(ast.value_at(""), self._target.version)
        except PandocAstError as error:
            raise _error(str(error)) from (error.__cause__ or error)
        return input.document.replace_xdm(
            ast.to_xdm(), action_id=context.action_id, format=replace(self._target, version=version)
        )


@dataclass(frozen=True, slots=True)
class PandocExportAdapter:
    """Export a JSON AST map or a validated XML AST through the sandboxed CLI."""

    _executable: str
    _conversion: _Conversion
    _target: FormatRef
    _xml: PandocXmlValidator | None = None
    adapter_id: ClassVar[str] = _ADAPTER_ID
    config_digest: ClassVar[None] = None

    def transform(self, input: TransformInput, context: AdapterContext) -> PipelineDocument:
        """Export an AST to the caller's target representation.

        An ``xdm-document`` target requires well-formed XML without entity
        declarations or external DTD references. XHTML requires an ``html``
        root in the XHTML namespace. The XML AST route validates its input
        against the pinned RELAX NG grammar before writing binary DOCX.

        :raises AdapterExecutionError: The input is not an encodable AST, the
            CLI fails, or the output does not meet the target's requirements.
        :raises CapabilityUnavailable: The CLI no longer offers the reader or writer.
        """
        document = input.document
        if self._xml is not None:
            return self._export_xml(document, context, self._xml)
        if document.format.media_type != PANDOC_AST_FORMAT.media_type:
            raise _error("Pandoc export requires a Pandoc AST input format.")
        try:
            ast = xdm_to_native(document.xdm)
            validate_ast_version(ast, document.format.version)
            stdin = encode_json(ast).encode("utf-8")
        except PandocAstError as error:
            raise _error(str(error)) from (error.__cause__ or error)
        except (ValueError, JsonParseError) as error:
            raise _error(f"Pandoc AST input is not encodable as JSON: {error}") from error
        stdout, _ = self._conversion.run(self._executable, stdin)
        xdm = self._output_xdm(stdout)
        return document.replace_xdm(xdm, action_id=context.action_id, format=self._target)

    def _export_xml(
        self,
        document: PipelineDocument,
        context: AdapterContext,
        xml: PandocXmlValidator,
    ) -> PipelineDocument:
        source = f"{document.provenance.source.source_id}: "
        if document.format.media_type != PANDOC_XML_AST_FORMAT.media_type:
            raise _error(source + "Pandoc export requires a Pandoc XML AST input format.")
        if len(document.xdm) != 1 or not isinstance(document.xdm[0], XdmDocument):
            raise _error(source + "Pandoc XML AST requires one XDM document.")
        tree = document.xdm[0]
        try:
            api_version, _ = xml.validate(tree, document.format.version)
        except PandocAstError as error:
            raise _error(str(error)) from (error.__cause__ or error)
        try:
            stdin = _source_bytes(document.xdm)
        except (UnicodeError, XsltSerializationError) as error:
            raise _error(source + "Pandoc could not encode the XML AST.") from error
        stdout, observed = self._conversion.run(self._executable, stdin, source=source)
        return _xml_result(
            document, self._output_xdm(stdout), context, self._target, api_version, observed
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
        in the ``schema`` resource slot.

        :raises CapabilityUnavailable: Transport is not explicitly ``cli``
            or the configured executable cannot be found.
        :raises AdapterExecutionError: Settings, budgets, or output format
            do not describe a supported AST import or export.
        """
        if context.transport != "cli":
            raise _unavailable("Pandoc requires the explicit 'cli' transport.")
        conversion = _Conversion.from_record(record, context.budgets)
        target = context.output_format
        if target is not None and target.media_type.split(";", 1)[0].strip() == "application/pdf":
            raise _error("Pandoc PDF output is not available in the sandboxed CLI.")
        if conversion.xml_ast:
            return self._xml_transform(record, resources, context, conversion, target)
        if conversion.writer == "json" and conversion.reader != "json":
            target = PANDOC_AST_FORMAT if target is None else target
            if (
                target.media_type != PANDOC_AST_FORMAT.media_type
                or target.representation != PANDOC_AST_FORMAT.representation
            ):
                raise _error("Pandoc import requires a Pandoc AST XDM map target.")
            executable = _executable(context.paths, context.environment)
            return PandocImportAdapter(executable, conversion, target)
        if conversion.reader != "json" or conversion.writer == "json":
            raise _error("A Pandoc transform requires exactly one 'json' endpoint.")
        if (
            target is None
            or target.media_type in {PANDOC_AST_FORMAT.media_type, PANDOC_XML_AST_FORMAT.media_type}
            or target.representation not in {None, "binary", "xdm-sequence", "xdm-document"}
        ):
            raise _error("Pandoc export requires an explicit text, XHTML, or binary target.")
        executable = _executable(context.paths, context.environment)
        return PandocExportAdapter(executable, conversion, target)

    def _xml_transform(
        self,
        record: TransformRecord,
        resources: Mapping[str, ResolvedResource],
        context: ProviderExecutionContext,
        conversion: _Conversion,
        target: FormatRef | None,
    ) -> TransformAdapter:
        importing = conversion.writer == "xml"
        if importing:
            target = PANDOC_XML_AST_FORMAT if target is None else target
            if (
                target.media_type != PANDOC_XML_AST_FORMAT.media_type
                or target.representation != PANDOC_XML_AST_FORMAT.representation
            ):
                raise _error("Pandoc XML import requires a Pandoc AST XDM document target.")
        elif (
            target is None
            or target.representation != "binary"
            or target.media_type != _DOCX_MEDIA_TYPE
            or conversion.writer != "docx"
        ):
            raise _error("Pandoc XML export requires an explicit binary DOCX target.")
        resource = resources.get("schema")
        if (
            record.settings.get("schema")
            not in (_XML_SCHEMA_ID, "resource/pandoc-xml-validation-rnc@1")
            or resource is None
            or str(resource.record_id) != _XML_SCHEMA_ID
            or resource.digest != _XML_SCHEMA_DIGEST
        ):
            raise _error(f"Pandoc XML AST requires the verified schema {_XML_SCHEMA_ID}.")
        try:
            grammar = resource.read_bytes()
        except (PyXSDError, OSError) as error:
            raise _error(
                f"{_XML_SCHEMA_ID}: could not load Pandoc XML AST schema: {error}"
            ) from error
        try:
            xml = PandocXmlValidator.from_bytes(grammar)
        except PandocAstError as error:
            raise _error(str(error)) from (error.__cause__ or error)
        executable = _executable(context.paths, context.environment)
        if importing:
            return PandocImportAdapter(executable, conversion, target, xml)
        return PandocExportAdapter(executable, conversion, target, xml)


provider = PandocProvider
