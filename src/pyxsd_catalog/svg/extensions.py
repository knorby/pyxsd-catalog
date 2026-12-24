"""SVG Tiny 1.2 ``Extensions`` registrations for geometry and additive rules."""

from __future__ import annotations

from pyxsd import Extensions
from pyxsd_catalog.svg.geometry import (
    CircleMixin,
    EllipseMixin,
    RectangleMixin,
)
from pyxsd_catalog.svg.references import SVG_NAMESPACE
from pyxsd_catalog.svg.validation import circular_use

COLLECTION_NAME = "pyxsd.official:svg"
COLLECTION_REVISION = "1"
COLLECTION_KEY = f"{COLLECTION_NAME}@{COLLECTION_REVISION}"

__all__ = ["svg_extensions"]


def svg_extensions() -> Extensions:
    """Return a fresh :class:`~pyxsd.Extensions` builder for SVG Tiny 1.2.

    Every call returns a new builder carrying collection provenance
    ``pyxsd.official:svg@1``. It registers ``RectangleMixin``, ``CircleMixin``
    and ``EllipseMixin`` by expanded element name with ``fallback="view"`` so
    stable RELAX NG routes bind direct methods and generic occurrences without a
    unique route offer occurrence-view methods. It also registers the lexical
    ``negative-dimensions`` mixin rule on ``rect`` and the document-level
    ``circular-use`` rule. The caller owns binding, compilation and policy; this
    function performs no I/O, grammar compilation or renderer import.

    :returns: A new ``Extensions`` instance safe to customize for one selection.
    """
    extensions = Extensions(
        collection=COLLECTION_NAME,
        revision=COLLECTION_REVISION,
    )
    extensions.for_element(f"{{{SVG_NAMESPACE}}}rect", fallback="view", mixin=RectangleMixin)
    extensions.for_element(f"{{{SVG_NAMESPACE}}}circle", fallback="view", mixin=CircleMixin)
    extensions.for_element(f"{{{SVG_NAMESPACE}}}ellipse", fallback="view", mixin=EllipseMixin)
    extensions.for_document(circular_use)
    return extensions
