"""Expose the family Markdown parser through the catalog transform contract."""

from __future__ import annotations

from dataclasses import dataclass, field
from io import BytesIO
from threading import Lock
from typing import TYPE_CHECKING, ClassVar

import pyxsd.relaxng as relaxng
from pyxsd import XSD_NS, PyXSDError
from pyxsd.pipeline.documents import PipelineDocument
from pyxsd.pipeline.errors import AdapterExecutionError, CapabilityUnavailable, Remediation
from pyxsd.pipeline.values import DocumentProvenance, FormatRef
from pyxsd.providers import ProviderProbe
from pyxsd.xdm import NodeKind, XdmAtomic, XdmNode
from pyxsd_catalog.commonmark.ast import (
    PRESET,
    CommonMarkConversionError,
    CommonMarkUnavailableError,
    parse_commonmark,
    parser_backend,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from pyxsd.catalog import ResolvedResource, TransformRecord
    from pyxsd.pipeline.adapters import AdapterContext, TransformInput
    from pyxsd.pipeline.providers import ProviderExecutionContext
    from pyxsd.providers import ProviderContext
    from pyxsd.resource_policy import ResourcePolicy

_ADAPTER_ID = "markdown-it"
_CAPABILITY = "parse.commonmark.xdm"
_SUMMARY = (
    "Install the markdown-it extra to parse CommonMark with markdown-it-py and linkify-it-py."
)
_MARKDOWN_FORMAT = FormatRef(
    "text/markdown",
    catalog_id="catalog:pyxsd-catalog/format/markdown@1",
    representation="xdm-sequence",
)
COMMONMARK_FORMAT = FormatRef(
    "application/vnd.pyxsd.commonmark+xml",
    catalog_id="catalog:pyxsd-catalog/format/commonmark@1",
    representation="xdm-document",
)
_STRING_TYPES = frozenset({f"{{{XSD_NS}}}string", f"{{{XSD_NS}}}untypedAtomic"})


def _error(message: str, *, reason: str = "shape") -> AdapterExecutionError:
    return AdapterExecutionError(message, adapter_id=_ADAPTER_ID, reason=reason)


def _remediation() -> Remediation:
    return Remediation(
        f"{_SUMMARY} Install pyxsd-catalog[markdown-it].",
        adapter_id=_ADAPTER_ID,
        capabilities=(_CAPABILITY,),
    )


def _markdown_text(document: PipelineDocument) -> str:
    if document.format != _MARKDOWN_FORMAT or len(document.xdm) != 1:
        raise _error("CommonMark parsing requires one Markdown item.")
    (item,) = document.xdm
    if isinstance(item, XdmAtomic) and item.type_name in _STRING_TYPES:
        return item.string_value
    if isinstance(item, XdmNode) and item.kind is NodeKind.TEXT:
        return item.string_value
    raise _error("CommonMark parsing requires a Markdown string atomic or text node.")


@dataclass(frozen=True, slots=True)
class CommonMarkTransform:
    """Parse one Markdown item and validate its exact serialized CommonMark AST."""

    schema: relaxng.RelaxNGSchema
    resource: ResolvedResource
    _validation_lock: Lock = field(default_factory=Lock, init=False, repr=False, compare=False)
    adapter_id: ClassVar[str] = _ADAPTER_ID
    config_digest: ClassVar[None] = None

    def transform(self, input: TransformInput, context: AdapterContext) -> PipelineDocument:
        parent = input.document.provenance
        text = _markdown_text(input.document)
        try:
            result = parse_commonmark(text, source_name=parent.source.source_id)
        except CommonMarkUnavailableError as error:
            raise CapabilityUnavailable(
                "capability-unavailable",
                _SUMMARY,
                adapter_id=_ADAPTER_ID,
                capabilities=(_CAPABILITY,),
                remediation=_remediation(),
            ) from error
        except CommonMarkConversionError as error:
            raise _error(str(error), reason="conversion") from error
        try:
            with self._validation_lock:
                valid = self.schema.parse(BytesIO(result.xml)).is_valid
        except PyXSDError as error:
            raise _error(
                f"CommonMark AST validation failed: {error}", reason="conversion"
            ) from error
        if not valid:
            raise _error("CommonMark AST failed grammar validation.", reason="conversion")
        provenance = DocumentProvenance(
            parent.source,
            (parent,),
            action_id=context.action_id,
            details={
                "markdown-it-py": result.markdown_it_version,
                "linkify-it-py": result.linkify_it_version,
                "preset": result.preset,
                "schema": str(self.resource.record_id),
                "schema-sha256": self.resource.digest,
            },
        )
        return PipelineDocument((result.document,), COMMONMARK_FORMAT, provenance=provenance)


class MarkdownItProvider:
    """Prepare the in-process Markdown transform using its verified grammar."""

    def probe(self, context: ProviderContext) -> ProviderProbe:
        try:
            _, markdown_it_version, linkify_it_version = parser_backend()
        except CommonMarkUnavailableError as error:
            return ProviderProbe(
                context.provider_id,
                False,
                frozenset(),
                None,
                None,
                {"error": str(error)},
                _remediation(),
            )
        return ProviderProbe(
            context.provider_id,
            True,
            frozenset({_CAPABILITY}),
            "markdown-it-py",
            markdown_it_version,
            {"linkify-it-py": linkify_it_version},
            None,
        )

    def supports_transport(
        self, transport: str, policy: ResourcePolicy | None = None, context: object = None
    ) -> bool:
        return transport == "in-process"

    def transform(
        self,
        record: TransformRecord,
        *,
        resources: Mapping[str, ResolvedResource],
        context: ProviderExecutionContext,
    ) -> CommonMarkTransform:
        if context.transport not in (None, "in-process"):
            message = "CommonMark parsing runs in-process only."
            raise CapabilityUnavailable("capability-unavailable", message, adapter_id=_ADAPTER_ID)
        if context.output_format not in (None, COMMONMARK_FORMAT):
            raise _error("CommonMark parsing requires a CommonMark XDM document target.")
        if record.settings != {"preset": PRESET}:
            raise _error(f"CommonMark parsing requires exactly the {PRESET!r} preset setting.")
        if set(resources) != {"schema"}:
            raise _error("CommonMark parsing requires exactly one schema resource.")
        resource = resources["schema"]
        try:
            schema = relaxng.compile(BytesIO(resource.read_bytes()), syntax="compact")
        except (OSError, PyXSDError, ValueError) as error:
            raise _error(
                f"Could not compile CommonMark grammar: {error}", reason="conversion"
            ) from error
        return CommonMarkTransform(schema, resource)


provider = MarkdownItProvider
