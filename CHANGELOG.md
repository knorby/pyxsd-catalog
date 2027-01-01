# Changelog

## Unreleased

- Derive the Pandoc XML validation grammar in memory from the byte-exact
  upstream Pandoc 3.8 grammar (`resource/pandoc-xml-rnc@3.8`) and remove the
  never-published `pandoc-xml-validation-rnc` archive and `schema/pandoc-xml@1`.
  The `pandoc` extension collection now targets `format/pandoc-xml-ast@1`.
- Prefer the validated Pandoc XML AST for the Pandoc Markdown formula and
  retain `format/pandoc-json-ast@1` as a distinct model with direct and
  XML↔JSON conversion routes.
- Add CommonMark/GFM XML, an offline-compilable RELAX NG grammar, and a
  Markdown parser exposed by the family-local `markdown-it` provider and extra.
  The extra supplies `markdown-it-py` and `linkify-it-py`.

## 0.1.0

- Package the pyxsd-catalog records, resources, embedded assets, and providers
  in an independent wheel and source distribution under the `pyxsd-catalog`
  namespace and entry point. The base distribution requires `pyxsd>=1.6,<2`; the
  backend-only extras are `html5lib`, `numpy`, `reportlab`, `scipy`,
  `tinycss2`, and `weasyprint`.
- Organize every vocabulary family under `src/pyxsd_catalog/<family>/` with
  its own `manifests/**/*.toml` records, assets, operations, thin adapters,
  tests, and examples: BPMN, CityGML, MusicXML, OpenDRIVE, UBL, XRechnung,
  Pandoc, SVG, XHTML, and HTML. Core supplies the built-in XSLT provider.
  One zero-argument
  `pyxsd_catalog.catalog:source` factory exposes the bounded recursive package
  source; adding a family needs no entry-point, factory, provider, or registry
  edit.
- Declare version-1 manifests with a required logical `manifest_id`. Installed
  provenance and locks record `installed:<distribution>:<entry_point>:<manifest_id>`
  so a path-only move keeps the identity and bytes; discovery reads only
  `manifests/**/*.toml` in POSIX codepoint order with bounded depth and count,
  never assets or other TOML, and works through zip importers.
- Declare schemas directly on `[schemas.*]` with `closure`, `binding`,
  `acquisition`, `resolver` (`oasis-xml-catalog`), and `extensions` fields.
  Consumers use the public `Catalog.schema_source(...)` interface: inspection
  without I/O, explicit `fetch()` of the declared closure, offline `compile()`
  that is grammar-only by default, `extensions="declared"` under a host grant,
  and `extension_policy="off"` without a supplier import. The family schema
  wrappers and private archive-policy workarounds are deleted.
- Replace authored implementation chains with atomic transform edges and
  goal/constraint formulas. Transforms own modes, requirements, named
  resources, and guarantees; `Pipeline.routes` returns every direct and
  indirect candidate through the neutral format graph (no privileged hub),
  provenance records discovered transform IDs and per-step transports, and
  execution rechecks requirements without fallback. Version-1 locks pin the
  formula and ordered discovered transforms; bundles carry only the selected
  closure.
- Move requirement setup records to core's display-only setup models
  (`catalog info`/`catalog check`): platform channels and manual links for
  system tools such as Pandoc and resvg, and separate distribution, extra,
  launch-interpreter, and runner guidance for Python backends. Nothing is
  installed, fetched, or executed as a side effect of inspection, planning,
  preflight, or execution; a missing tool blocks only its dependent routes.
- Ship package-embedded pinned assets (the XRechnung presentation and print
  stylesheets and the default XHTML package stylesheet) as package-relative
  `ResourceRecord.path` resources verified by SHA-256 and byte size on every
  read, and keep externally managed components (the W3C SVG Tiny 1.2 archive,
  the OASIS and KoSIT validation archives, the Pandoc grammar component, and
  the catalog-owned OASIS catalog mappings) as separately pinned verified
  resources with their own notices.
- Publish family operations and extension collections through the
  `pyxsd.bindings` entry points (`pandoc`, `svg`, `svg2`, `ubl`) with static generated
  inventories, and family-local provider entry points (`html5lib`, `pandoc`,
  `resvg`, `svg-xhtml`, `xhtml-resources`, `weasyprint`, `xrechnung-reportlab`).
  Host grants and `ExtensionPolicy` authorize and select code; manifests and
  metadata never grant permission.
- Add the SVG Tiny 1.2 family: the dated W3C Recommendation archive record,
  `schema/svg-tiny-1.2@1` and `format/svg@1`, local geometry operations
  (equivalent paths, measured length and points, tight bounds, fill containment,
  and area for closed primitives) and additive rules
  (`negative-dimensions`, `circular-use`) over the public expanded-name and
  ID-index helpers, the static publication boundary, and the independent
  `formula/svg-png@1` (confined resvg CLI `>=0.51.0,<0.52`) and `formula/svg-pdf@1`
  (discovered XHTML package plus WeasyPrint `>=70,<71`) goals. Rendered
  outputs carry no library branding, generator comments, or metadata.
- Add the explicit lexical SVG 2 geometry collection on `format/svg@1`,
  including elliptical arcs, without the Tiny grammar or its additive rules.
- Add Python operations for curve subdivision, distance queries, affine and
  viewport mapping, fill geometry, static author styles, and local resource
  references and instances. Ordered SVG batches optionally use NumPy for
  segment sampling and SciPy for distance inversion.
- Establish vocabulary-oriented guidance for three first-class deliverables
  (schema and resource collections, vocabulary-specific Python operations and
  extensions, and declarative goals with atomic transform edges), four
  contribution levels, family ownership, thin adapters, canonical versus
  presentation boundaries, private local authoring with exact-ID overrides,
  selected dependency scope, explicit acquisition, and licensing evidence for
  Python versus components.
- Ship the versioned `examples/svg` family (`sources.toml`, original
  `drawing.svg`, `SOURCES.md`, family source download, offline geometry and
  validation tour, offline PNG/PDF render script, and an executable README)
  in the source distribution, with installed candidate proofs through Python
  `Pipeline`, `pyxsd pipeline routes`/`run --route`, MCP stdio
  `pyxsd_pipeline_routes`/`pyxsd_pipeline_run`/`pyxsd_read_artifact`, version-1
  locks, real visible pixel checks, clean-worker and dependency-free metadata
  gates, and a documentation scanner that executes every README block.
