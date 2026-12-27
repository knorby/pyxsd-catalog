"""Family-local adapters for the HTML representation.

This package is intentionally import-free: importing it must not load the
parser, a renderer, or any optional dependency. The ``html5lib`` provider is
loaded only through ``pyxsd.providers`` entry-point discovery, from
:mod:`pyxsd_catalog.html.adapters.html5lib`.
"""
