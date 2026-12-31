# Pandoc XML grammar sources

[`manifests/xml.toml`](manifests/xml.toml) pins the byte-exact
[Pandoc 3.8 XML grammar](https://raw.githubusercontent.com/jgm/pandoc/3.8/tools/pandoc-xml.rnc)
under `GPL-2.0-or-later` terms.

`pyxsd_catalog.pandoc.ast.derive_validation_grammar` derives the validation
grammar from those bytes in memory: each attribute wildcard excludes the
element's declared attribute names. No derived grammar is distributed. The
Python distribution ships the resource record with its URL, digest, and
licensing evidence; it does not ship the grammar.
