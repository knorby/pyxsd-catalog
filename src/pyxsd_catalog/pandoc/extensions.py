"""Pandoc XML AST ``Extensions`` registrations for root API version access."""

from __future__ import annotations

from pyxsd import Extensions
from pyxsd_catalog.pandoc.ast import PandocMixin

COLLECTION_NAME = "pyxsd.official:pandoc"
COLLECTION_REVISION = "1"
COLLECTION_KEY = f"{COLLECTION_NAME}@{COLLECTION_REVISION}"
PANDOC_ROOT = "Pandoc"

__all__ = ["pandoc_extensions"]


def pandoc_extensions() -> Extensions:
    """Return a fresh :class:`~pyxsd.Extensions` builder for Pandoc XML AST.

    Every call returns a new builder carrying collection provenance
    ``pyxsd.official:pandoc@1`` that registers
    :class:`~pyxsd_catalog.pandoc.ast.PandocMixin` by unnamespaced ``Pandoc``
    element name on the RELAX NG binding. It declares no validation rules and
    performs no I/O, grammar compilation or executable probing. The caller
    owns binding, compilation and policy.

    :returns: A new ``Extensions`` instance safe to customize for one selection.
    """
    extensions = Extensions(
        collection=COLLECTION_NAME,
        revision=COLLECTION_REVISION,
    )
    extensions.for_element(PANDOC_ROOT, mixin=PandocMixin)
    return extensions
