"""Import recovered HTML text into an XHTML-namespaced XDM document.

html5lib is an optional dependency of the ``pyxsd-catalog[html5lib]`` extra
and is imported lazily, only when the provider is probed or an HTML occurrence
is imported; importing this module never imports html5lib or a renderer. The
parser, report evidence, and sanitization live in
:mod:`pyxsd_catalog.html.recovery`; this adapter retains occurrence item
validation, pipeline error mapping, provenance, and provider probing. No script
is executed, no subresource is fetched, and an HTML doctype never triggers DTD
validation.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from pyxsd import XSD_NS
from pyxsd.pipeline.adapters import AdapterContext, ImportOutcome
from pyxsd.pipeline.documents import Occurrence, PipelineDocument
from pyxsd.pipeline.errors import (
    AdapterExecutionError,
    CapabilityUnavailable,
    Remediation,
)
from pyxsd.pipeline.values import DocumentProvenance, FormatRef
from pyxsd.providers import ProviderProbe
from pyxsd.xdm import NodeKind, XdmAtomic, XdmNode
from pyxsd_catalog.html.recovery import (
    _REMEDIATION_SUMMARY,
    HtmlImportIssue,
    HtmlImportReport,
    HtmlRecoveryUnavailable,
    _html5lib_version,
    _HtmlConversionError,
    _import_html5lib,
    recover_html,
)

if TYPE_CHECKING:
    from pyxsd.providers import ProviderContext

__all__ = [
    "HTML_FORMAT",
    "Html5libProvider",
    "HtmlImportAdapter",
    "HtmlImportIssue",
    "HtmlImportReport",
    "provider",
]

_CAPABILITY = "parse.html5.xdm"
_ADAPTER_ID = "import.html5.xdm"
_STRING_ATOMIC_TYPES = frozenset((f"{{{XSD_NS}}}string", f"{{{XSD_NS}}}untypedAtomic"))

#: The runtime format of an imported HTML document.
HTML_FORMAT = FormatRef("text/html", representation="xdm-document")


def _remediation() -> Remediation:
    return Remediation(
        _REMEDIATION_SUMMARY,
        adapter_id=_ADAPTER_ID,
        capabilities=(_CAPABILITY,),
    )


def _html_text(item: object, context: AdapterContext, adapter_id: str) -> str:
    if isinstance(item, XdmAtomic) and item.type_name in _STRING_ATOMIC_TYPES:
        return item.string_value
    if isinstance(item, XdmNode) and item.kind is NodeKind.TEXT:
        return item.string_value
    raise AdapterExecutionError(
        f"action {context.action_id!r} requires an HTML string atomic or text node",
        adapter_id=adapter_id,
        reason="shape",
    )


@dataclass(frozen=True, slots=True)
class HtmlImportAdapter:
    """Import HTML text as an XHTML-namespaced XDM document with html5lib.

    The selected occurrence item must be a text node or a genuine
    ``xs:string``/``xs:untypedAtomic`` string atomic. The primary document
    format is
    ``FormatRef("text/html", representation="xdm-document")`` and the native
    value is an :class:`HtmlImportReport` containing parser errors and
    encoding evidence. Recovery is delegated to
    :func:`pyxsd_catalog.html.recovery.recover_html`, which uses html5lib's
    HTML5 parser with the ElementTree builder and XHTML namespacing and then
    converts the recovered tree through the existing XDM XML parser. No script
    is executed, no resource is fetched, and no DTD is validated.

    :raises TypeError: If the occurrence or context has the wrong type.
    :raises ~pyxsd.pipeline.errors.CapabilityUnavailable: If html5lib is not
        importable; the remediation names the ``pyxsd-catalog[html5lib]`` extra.
    :raises ~pyxsd.pipeline.errors.AdapterExecutionError: If the selected item
        is neither an HTML string atomic nor a text node.
    """

    adapter_id: str = _ADAPTER_ID
    config_digest: str | None = None

    def import_occurrence(self, occurrence: Occurrence, context: AdapterContext) -> ImportOutcome:
        """Import one HTML occurrence and return its document and native report."""
        if type(occurrence) is not Occurrence:
            raise TypeError("occurrence must be an Occurrence")
        if type(context) is not AdapterContext:
            raise TypeError("context must be an AdapterContext")
        text = _html_text(occurrence.item, context, self.adapter_id)
        try:
            xdm, report = recover_html(text, source_name=occurrence.origin.source.source_id)
        except HtmlRecoveryUnavailable as exc:
            raise CapabilityUnavailable(
                "capability-unavailable",
                _REMEDIATION_SUMMARY,
                adapter_id=_ADAPTER_ID,
                capabilities=(_CAPABILITY,),
                remediation=_remediation(),
            ) from exc.__cause__
        except _HtmlConversionError as exc:
            cause = exc.__cause__
            raise AdapterExecutionError(
                f"HTML import could not convert the recovered tree to XDM: {cause}",
                adapter_id=self.adapter_id,
                reason="conversion",
            ) from cause
        provenance = DocumentProvenance(
            occurrence.origin.source,
            (occurrence.origin,),
            action_id=context.action_id,
            details={
                "parser_version": report.parser_version,
                "encoding": report.encoding or "",
            },
        )
        document = PipelineDocument((xdm,), HTML_FORMAT, provenance=provenance)
        return ImportOutcome(document, native=report)


class Html5libProvider:
    """Probe whether html5lib is importable for HTML5-to-XDM import.

    The capability ``parse.html5.xdm`` is advertised only when html5lib can be
    imported. Available probes report html5lib's observed name and
    distribution version; unavailable probes carry remediation naming the
    ``pyxsd-catalog[html5lib]`` extra.
    """

    def probe(self, context: ProviderContext) -> ProviderProbe:
        """Report html5lib import capability without parsing a document."""
        try:
            module = _import_html5lib()
        except (ImportError, OSError) as exc:
            return ProviderProbe(
                context.provider_id,
                False,
                frozenset(),
                None,
                None,
                {"error": f"{type(exc).__name__}: {exc}"},
                _remediation(),
            )
        return ProviderProbe(
            context.provider_id,
            True,
            frozenset({_CAPABILITY}),
            "html5lib",
            _html5lib_version(module),
            {},
            None,
        )


provider = Html5libProvider
