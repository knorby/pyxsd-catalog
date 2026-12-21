"""HTML5-to-XDM catalog adapter package.

The provider, occurrence validation, provenance, and error mapping live in
:mod:`pyxsd_catalog.adapters.html5lib.adapter`. This package preserves the
legacy ``pyxsd_catalog.adapters.html5lib`` import path and exports.
"""

from __future__ import annotations

from .adapter import (
    HTML_FORMAT,
    Html5libProvider,
    HtmlImportAdapter,
    HtmlImportIssue,
    HtmlImportReport,
    provider,
)
from .adapter import _html5lib_version as _html5lib_version
from .adapter import _import_html5lib as _import_html5lib

__all__ = [
    "HTML_FORMAT",
    "Html5libProvider",
    "HtmlImportAdapter",
    "HtmlImportIssue",
    "HtmlImportReport",
    "provider",
]
