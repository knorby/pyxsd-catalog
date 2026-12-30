"""Family-local adapters for SVG validation and publication.

This package is intentionally import-free: importing it must not load a
renderer, a converter, or any optional dependency. The ``resvg`` and
``svg-xhtml`` providers are loaded only through ``pyxsd.providers``
entry-point discovery, from :mod:`pyxsd_catalog.svg.adapters.resvg` and
:mod:`pyxsd_catalog.svg.adapters.xhtml`.
"""
