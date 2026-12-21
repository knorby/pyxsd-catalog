"""XHTML package composition catalog adapter.

Provider discovery and transform translation live in
:mod:`pyxsd_catalog.adapters.xhtml.adapter`; renderer-independent composition
helpers live in :mod:`pyxsd_catalog.adapters.xhtml.composition`. This package
preserves the legacy ``pyxsd_catalog.adapters.xhtml`` import path and exports.
"""

from __future__ import annotations

from .adapter import (
    XhtmlPackageTransform,
    XhtmlResourcesProvider,
    XhtmlResourcesTransform,
    provider,
)
from .composition import (
    _LEGACY_PACKAGE_FORMAT as _LEGACY_PACKAGE_FORMAT,
)
from .composition import (
    _PACKAGE_FORMAT as _PACKAGE_FORMAT,
)

__all__ = [
    "XhtmlPackageTransform",
    "XhtmlResourcesProvider",
    "XhtmlResourcesTransform",
    "provider",
]
