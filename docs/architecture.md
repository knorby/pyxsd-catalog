# Catalog architecture

The base wheel publishes the `official` entry point in `pyxsd.catalog`.
It names `pyxsd_catalog.manifests`, whose top-level TOML files declare the
records in `catalog:pyxsd.official`. Some records point to packaged content;
others pin external resources by identity, origin, and digest. External
archives are fetched separately under the caller's resource policy.

## Core and catalog responsibilities

pyxsd loads records, evaluates setup, verifies and caches resources, and
plans and executes pipelines. The catalog provides official records and
provider factories. Factories are registered separately in `pyxsd.providers`:
`html5lib`, `pandoc`, `xhtml-resources`, `weasyprint`, and
`xrechnung-reportlab`. Discovery does not import factories or install tools.
Selection, probing, and execution use the caller's provider and resource
policies; missing prerequisites produce setup instructions.

Applications normally consume `pyxsd.catalog.Catalog`,
`pyxsd.providers.ProviderRegistry`, and `pyxsd.pipeline.Pipeline`. Use
`pyxsd.formats.xhtml` for XHTML composition and inspection.
`pyxsd_catalog.adapters.html5lib.HtmlImportAdapter` and `Html5libProvider`
also support direct HTML import. The other entry-point targets are loaded
by pyxsd. Private helpers and the local runner protocol are implementation
details. The [pyxsd API reference](https://pyxsd.knorby.com/api.html)
describes the core modules; the catalog uses their public exports, including
`pyxsd.xdm`, `pyxsd.schemaless`, `pyxsd.relaxng`, `pyxsd.xslt`,
`pyxsd.source_spans`, `pyxsd.resource_policy`, and `pyxsd.providers.local`.

## Compatibility and representations

A catalog ID pins the namespace, record kind, name, and revision. Keep that
record's meaning stable. `catalog_version` identifies the manifest grammar;
`manifest_revision` and the manifest digest provide contributor provenance.
The distribution version identifies the release, separately from each record.

Use schema-backed XML for new representations when the upstream format has
a grammar. In particular, the XHTML-to-DOCX route uses Pandoc's XML reader
and writer and validates the intermediate against a pinned RELAX NG
grammar. The existing version-1 JSON AST contract remains available.
The XRechnung invoice formula gates PDF rendering on UBL, EN 16931, and
XRechnung validation. Both PDF routes produce the user's document without
library branding.

The source and binary distributions include the notices and licenses for
bundled material. External resources retain their upstream terms; see
[NOTICE](../NOTICE) and each resource record.
