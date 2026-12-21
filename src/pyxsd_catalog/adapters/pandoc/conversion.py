"""Translate catalog Pandoc settings into one bounded conversion request.

This module owns allowlisted setting validation, limit budgets, and error
mapping shared by the Pandoc provider and its import/export adapters.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, fields, replace
from typing import TYPE_CHECKING, cast

from pyxsd.pipeline.errors import AdapterExecutionError, CapabilityUnavailable, Remediation
from pyxsd_catalog.pandoc.conversion import (
    PandocConversionError,
    PandocLimits,
    PandocUnavailableError,
    _extension_tokens,
    _format_token,
    _standalone_token,
    _writer_token,
    convert,
)

if TYPE_CHECKING:
    from pyxsd.catalog import TransformRecord

_ADAPTER_ID = "pyxsd-catalog-pandoc"
_CAPABILITY = "transform.pandoc"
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
        capabilities=(_CAPABILITY,),
        adapter_id=_ADAPTER_ID,
        remediation=Remediation(
            f"Install {installation} and put it on PATH or configure paths['pandoc'].",
            adapter_id=_ADAPTER_ID,
            capabilities=(_CAPABILITY,),
            configuration_keys=("pandoc",),
            documentation_links=(_INSTALL,),
        ),
    )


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
