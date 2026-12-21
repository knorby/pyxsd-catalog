"""Pandoc catalog adapter package.

Provider discovery, transform translation, and adapter error mapping live in
:mod:`pyxsd_catalog.adapters.pandoc.adapter`; record conversion settings live
in :mod:`pyxsd_catalog.adapters.pandoc.conversion`. This package preserves the
legacy ``pyxsd_catalog.adapters.pandoc`` import path and exports.
"""

from __future__ import annotations

from pyxsd_catalog.pandoc.ast import (
    PandocAstError as PandocAstError,
)
from pyxsd_catalog.pandoc.ast import (
    PandocXmlValidator as PandocXmlValidator,
)
from pyxsd_catalog.pandoc.ast import (
    validate_ast_version as validate_ast_version,
)
from pyxsd_catalog.pandoc.conversion import (
    PandocConversionError as PandocConversionError,
)
from pyxsd_catalog.pandoc.conversion import (
    PandocLimits,
)
from pyxsd_catalog.pandoc.conversion import (
    PandocUnavailableError as PandocUnavailableError,
)
from pyxsd_catalog.pandoc.conversion import (
    convert as convert,
)

from .adapter import (
    PANDOC_AST_FORMAT,
    PANDOC_XML_AST_FORMAT,
    PandocExportAdapter,
    PandocImportAdapter,
    PandocProvider,
    provider,
)

__all__ = [
    "PANDOC_AST_FORMAT",
    "PANDOC_XML_AST_FORMAT",
    "PandocExportAdapter",
    "PandocImportAdapter",
    "PandocLimits",
    "PandocProvider",
    "provider",
]
