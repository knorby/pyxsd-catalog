# SVG example sources

`drawing.svg` is an original, catalog-owned synthetic geometry drawing
covered by the repository's [Apache-2.0 license](../../LICENSE). It is
self-contained: it has no external images, fonts, stylesheets, scripts, or
links. It is not derived from a W3C test example.

The example's [`sources.toml`](sources.toml) pins the SVG schema used to check
the drawing. `download_sources.py` checks those pins against the installed
catalog and explicitly fetches the schema closure into the verified store.
See the [SVG family source notice](../../src/pyxsd_catalog/svg/SOURCES.md) for
the archive's provenance and redistribution terms.
