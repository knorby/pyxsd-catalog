"""Family-local adapters for the shared XHTML representation.

This package is intentionally import-free: importing it must not load the
renderer, the confined CLI transport, or any optional dependency. The
``xhtml-resources`` and ``weasyprint`` providers are loaded only through
``pyxsd.providers`` entry-point discovery, from
:mod:`pyxsd_catalog.xhtml.adapters.resources` and
:mod:`pyxsd_catalog.xhtml.adapters.weasyprint`.
"""
