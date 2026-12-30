# Pandoc XML grammar sources

[`manifests/xml.toml`](manifests/xml.toml) pins the byte-exact
[Pandoc 3.8 XML grammar](https://raw.githubusercontent.com/jgm/pandoc/3.8/tools/pandoc-xml.rnc)
and the separately distributed `pandoc-xml-validation-rnc-2.zip`, including
its `pandoc-xml-validation.rnc` member.

Both resources carry `GPL-2.0-or-later` terms. The validation derivative
excludes declared attribute names from each attribute wildcard. Its archive
carries the upstream attribution, the modification notice, and the license text
in `NOTICE` and `COPYING`. The Python distribution ships the resource records
with their URLs, digests, and licensing evidence; it does not ship either grammar.
