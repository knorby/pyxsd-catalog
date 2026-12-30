"""Generic installed catalog source for pyxsd-catalog manifests."""

from __future__ import annotations

from pyxsd.catalog import PackageCatalogSource

__all__ = ["source"]


def source() -> PackageCatalogSource:
    """Return the recursive package source rooted at :mod:`pyxsd_catalog`.

    The source discovers every regular ``*.toml`` resource below
    ``manifests`` directories in the installed package. It contains no family
    list and imports no family modules, so adding a family manifest requires
    no entry-point or factory change.
    """
    return PackageCatalogSource("pyxsd_catalog", recursive=True)
