# Working on pyxsd-catalog

## Catalog grammar

The only grammars are `catalog_version = 1` manifests with a required clean
logical `manifest_id` and `lock_version = 1` locks. Every other version, the
retired implementation records and selectors, family schema wrappers, and flat
manifest-ID aliases are rejected rather than read. Records are not aliased
when they move: a record keeps its canonical ID, a content change advances its
`manifest_revision`, and no old manifest ID receives an alias.

## Product identity

`pyxsd-catalog` has three first-class deliverables:

1. **Schema and resource collections** with versioned identities, verified
   acquisition, and direct schema consumption through supported `pyxsd.Schema`
   interfaces.
2. **Vocabulary-specific Python operations and extensions** that make document
   knowledge reusable by ordinary applications and future binding extensions.
3. **Declarative formulas and atomic transform edges** that core `pyxsd`
   composes into discoverable routes, including TOML-plus-stylesheet
   contributions with no Python module or wrapper.

None is a wrapper around another. Keep all three equally supported in records,
code, tests, documentation, and releases. Do not force Python around
declarative records or demote formulas to convenience integrations.

## Ownership and boundaries

- **Family ownership:** each vocabulary family owns its manifests, canonical
  references, reusable Python operations, concrete tests, and component
  sources. Family knowledge belongs beside the family records, not in provider
  adapters, renderers, or examples.
- Reusable behavior is **ordinary Python operations** over the authoritative
  `pyxsd` document or schema view and ordinary arguments. They must not depend
  on adapter contexts, pipeline values, or renderer mappings, so applications,
  providers, runners, and future binding mixins can call the same implementation
  without duplicate vocabulary logic.
- **Thin providers, adapters, and runners** own discovery, pipeline
  translation, transport, and invocation. They call shared family operations or
  declarative transforms; they do not own vocabulary semantics.
- Keep **canonical document interpretation** separate from presentation, report
  layout, serialization, and summary projections. Name and document a
  projection's choices explicitly so they never leak into canonical operations
  or other vocabulary consumers. Canonical operations preserve structure,
  order, repetition, and exact lexical values. UBL's bound `pyxsd.Document`
  remains authoritative; do not create a parallel document model.
- Use only **supported public core interfaces** for runtime and typing imports.
  Core `pyxsd` owns the catalog record/base models, route planner, provider and
  requirement contracts, setup/preflight/remediation models, and generic
  surfaces. Ask for a narrow core export when a public interface is missing; do
  not import private core implementation, add family-local resolver workarounds,
  or build a catalog-local execution, binding, routing, or preflight framework.
- A new family may contribute schemas and resources alone, declarative formulas
  alone, Python operations alone, or any combination. Contributing one must not
  require an unrelated adapter, provider, runner, or registry edit.
- **Manifest-only onboarding:** a new XML language needs only
  `<family>/manifests/schema.toml` with a clean logical `manifest_id` and its
  declarative schema record. The single `pyxsd-catalog` entry point is a
  zero-argument recursive source factory that reads only
  `manifests/**/*.toml`; it lists no families and imports none, so adding a
  family edits no entry point, factory, or existing family.

## Declarative formulas and private authoring

- Schema closure, binding, acquisition, resolver, and extension defaults live
  directly on `[schemas.*]`; do not introduce a separate schema-source record
  kind or family `schemas.py` wrappers. Callers use core's public
  `Catalog.schema_source(...)`: inspection without I/O, explicit `fetch()` of
  the declared closure, and offline `compile()` that is grammar-only by
  default (`extensions="declared"` only under an explicit host grant).
- A TOML manifest plus a stylesheet or other existing-provider resource is a
  complete formula contribution: **no Python module or wrapper** is required.
  Preserve cross-vocabulary composition, typed intermediates, validation gates,
  explicit route selection, provider independence, private exact-ID overrides,
  and private local `path=` resources.
- Declare **atomic format edges and goal/constraint formulas, not full
  end-to-end transform chains**. Core's graph discovers chains through shared
  formats. There is no privileged hub: the preferred Pandoc XML AST, the
  Pandoc JSON AST alternative, XHTML, and other formats are ordinary nodes.
  A new `Foo → Pandoc XML AST` or `Foo → XHTML` edge must automatically fan out to
  every compatible reachable target. Direct and indirect routes to one target
  are separate API candidates; ranking never hides either.
- **Private local formula authoring** works without a hosted component, Python
  package, provider, fork, or release. A private manifest may reference
  manifest-anchored `path=` resources or an exact-ID override.
- Keep functions delegation-ready. Use core's public extension and binding
  interfaces, including `pyxsd.bindings`, `Extensions`, `ExtensionPolicy`, and
  extension resolution; do not invent a catalog-local binding or extension
  framework. Extension requirements stay selective: a transform, route, or
  schema operation that needs an extension declares it, and another transform
  or route for the same vocabulary does not inherit it.

## Components, acquisition, and dependency scope

- Declare every schema, stylesheet, grammar, image, font, template, and other
  content asset as a pinned `ResourceRecord`. **Package-embedded assets** live
  in a family `assets/` directory, use package-relative `path=` identities with
  SHA-256/size/media/license metadata, and are read lazily through core's
  `PackageLocator`/`importlib.resources` support—never ad hoc `__file__` paths.
  Include them deliberately in wheel/sdist tests. **Externally managed
  components** remain downloadable verified artifacts or offline-bundleable
  packs outside Python distributions, with their own revision, digest, rights,
  and notices. Choose and document the origin per asset; private local
  components remain supported.
- Acquisition is explicit and populates the same verified store:
  - **Ahead-of-time:** an explicit verified fetch (`Catalog.fetch`,
    `SchemaSource.fetch`, `pyxsd catalog fetch`) or offline bundle import
    provisions pinned components, and later runs work offline.
  - **Explicit on-demand:** `SchemaSource.compile(allow_network=True)` fetches
    the declared closure first and then compiles offline, and an operator may
    deliberately fetch missing selected resources through the CLI or MCP
    `pyxsd_catalog_fetch`. Acquisition is **never implicit**: discovery,
    inspection, `Pipeline.routes()`, offline preflight, and route execution are
    side-effect-free and make no transport requests; a route whose verified
    bytes are missing is listed as blocked with the fetch remediation and never
    fetches during execution.
- **Selected dependency scope:** runtime, selected locks, acquisition, and
  bundles use the same **selected resource closure**. Selecting one transform
  or route provisions only its resources and requirements; never provision
  another transform's or route's resources or requirements. Python extras,
  executables, native libraries, and extensions belong only to the operation,
  transform, route, or mode that uses them. Keep the base distribution
  backend-free and providers lazy; probes report unavailable capabilities
  and remediation, and never install packages, acquire executables, or
  provision prerequisites.
- **Extras name backends, not formats or vocabularies.** Keep backend-only
  extras such as `html5lib`, `reportlab`, and `weasyprint`; do not add aggregate
  extras such as an invoice bundle or fake Python extras for system tools such
  as Pandoc and resvg. Provider entry points target family-local adapter
  modules under `pyxsd_catalog.<family>.adapters`, never a flat adapters
  package.
- **Installation and configuration are explicit operator actions.** Setup
  records supply structured, display-only notes for operators and agents through
  core's setup/preflight models and `catalog info`/`catalog check`: platform
  channels and manual links for system tools such as Pandoc, and separate
  distribution/extra/launch/runner guidance for Python tools. These commands
  are never executed by the catalog or core. `pyxsd` is not a package manager;
  content-resource installation does not install Python, native, executable,
  service, or credential prerequisites. Missing setup blocks only dependent
  routes and leaves the guidance inspectable.

## Contributing and generated documentation

- Documentation tests verify executable examples, valid declarations, and generated
  output freshness; do not test prose substrings, sentences, or ASCII trees.
  Link to authoritative declarations and generated inventories instead of
  duplicating lists of formats, transforms, entry points, extras, or files.
- Bound independent work using the [contribution assignment contract](CONTRIBUTING.md#scope-an-independent-contribution).
- The copyable contribution procedures — a bare format, a schema-only family,
  a TOML-plus-stylesheet transform, a fourth binding collection, a reusable
  provider, and an application-local exact-ID replacement — live in
  [CONTRIBUTING.md](CONTRIBUTING.md#what-you-can-contribute) with their exact
  destination files, manifest keys, validation commands, and scope boundaries.
  Keep them accurate to the current code and CLI; never invent a flag, a
  family, or a registry to fill a gap.
- `docs/routes.md` is generated from the installed records by
  `python scripts/generate_route_matrix.py` and verified with `--check`. It is
  declaration-only, complete (no result-count cap), names no family, and shows
  structural eligibility separately from the local readiness that only
  `catalog check` reports. Regenerate and commit it after any change to a
  format, transform, provider, requirement, resource, profile, or formula
  record; never edit it by hand and never add a `pyxsd` CLI command for it.
- `python scripts/generate_extension_inventory.py [--check]` regenerates each
  `pyxsd.bindings.v1` collection inventory from its declared supplier. Only
  these explicit commands load a supplier; discovery and route matrix
  generation never do.

## Records, licensing, and tests

- Once released, preserve manifest, provider, and resource IDs. Publish a new
  record revision for changed semantics or bytes. Preserve pins, provenance, and upstream
  notices. Version-1 locks record the selected formula or profile, the ordered
  discovered transforms, each contributing manifest's logical `manifest_id`
  and digest, and the selected resource closure; they never record a provider
  release, an executable, or an environment. Prefer schema-backed XML for new
  document representations when the upstream format provides a grammar.
  Validate at the boundary.
- **Licensing evidence is required, not assumed.** Keep the Python
  distribution's license expression and notices separate from independently
  distributed component licenses and notices. Audit inherited code and notices
  before declaring package licensing; carry applicable component notices with
  components and offline data packs.
- Rendered artifacts must carry no library branding, including generator
  comments and metadata. Keep pinned third-party files byte-for-byte.
- Use the explicit candidate wheel and real-tool gates in
  [CONTRIBUTING.md](CONTRIBUTING.md). Keep synthetic tests and installed-wheel
  proofs useful independently. Require 100% statement and branch coverage on
  changed lines, and keep tests portable to Python 3.11–3.15. Tests must assert
  behavior, not merely execute a line. If a line is unreachable, delete it
  instead of contriving a test to touch it.
- Keep developer-local data, paths, and environments out of the project and
  release artifacts. Use `git rm` only for intended tracked-file removal.
  Commit, push, or publish only with the applicable authorization.
