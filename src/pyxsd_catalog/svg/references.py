"""Same-document expansion analysis for SVG Tiny ``use`` elements."""

from __future__ import annotations

from typing import Any

import pyxsd.xlink as xlink
from pyxsd.xlink import (
    XLINK_HREF,
    ReferenceAnalysis,
    UnresolvedReference,
    classify_reference,
    local_fragment,
)
from pyxsd.xlink import (
    XLINK_NS as XLINK_NAMESPACE,
)
from pyxsd.xlink import (
    ReferenceCycle as UseCycle,
)

SVG_NAMESPACE = "http://www.w3.org/2000/svg"
_USE_TAG = f"{{{SVG_NAMESPACE}}}use"

__all__ = [
    "SVG_NAMESPACE",
    "XLINK_HREF",
    "XLINK_NAMESPACE",
    "ReferenceAnalysis",
    "UnresolvedReference",
    "UseCycle",
    "analyze_use_references",
    "classify_reference",
    "local_fragment",
]


def analyze_use_references(document: Any) -> ReferenceAnalysis:
    """Inspect SVG Tiny ``use`` expansion via ``xlink:href`` and plain ``id``."""
    if getattr(document, "root", None) is None:
        return ReferenceAnalysis((), ())
    return xlink.analyze_expansions(
        document, element_names=(_USE_TAG,), href_attributes=(XLINK_HREF,), ids=("id",)
    )
