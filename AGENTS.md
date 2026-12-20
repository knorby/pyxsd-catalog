# Working on pyxsd-catalog

## Product identity

`pyxsd-catalog` has three first-class deliverables:

1. **Schema and resource collections** with versioned identities, verified
   acquisition, and direct schema consumption through supported `pyxsd.Schema`
   interfaces.
2. **Vocabulary-specific Python operations and extensions** that make document
   knowledge reusable by ordinary applications and future binding extensions.
3. **Declarative transformation formulas** with independently selectable
   implementations, including TOML-plus-stylesheet formulas with no Python
   module or wrapper.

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
  Ask for a narrow core export when a public interface is missing; do not import
  private core implementation, add family-local resolver workarounds, or build a
  catalog-local execution or binding framework.
- A new family may contribute schemas and resources alone, declarative formulas
  alone, Python operations alone, or any combination. Contributing one must not
  require an unrelated adapter, provider, runner, or registry edit.

## Declarative formulas and private authoring

- A TOML manifest plus a stylesheet or other existing-provider resource is a
  complete formula contribution: **no Python module or wrapper** is required.
  Preserve cross-vocabulary composition, nested implementations, typed
  intermediates, validation gates, explicit implementation selection, provider
  independence, private exact-ID overrides, and private local `path=`
  resources.
- **Private local formula authoring** works without a hosted component, Python
  package, provider, fork, or release. A private manifest may reference
  manifest-anchored `path=` resources or an exact-ID override.
- Keep functions delegation-ready. Actual binding-mixin and
  extension-collection mechanics depend on the **future core extension
  framework**; do not invent a catalog binding or extension framework or claim
  it already exists. Extension requirements stay selective: an implementation
  or schema operation that needs an extension declares it, and another
  implementation for the same vocabulary does not inherit it.

## Components, acquisition, and dependency scope

- Official components (stylesheets, grammars, schemas, and other external
  payloads) are **independently managed** and live outside
  `src/pyxsd_catalog` and outside Python distributions. They are **downloadable**
  verified artifacts or **offline-bundleable** packs, with their own revision,
  digest, rights, and notices; private local components remain supported. Keep
  official component payloads out of wheel and sdist contents.
- Support both acquisition modes into the same verified store:
  - **Ahead-of-time:** an explicit verified fetch or offline bundle import
    provisions pinned components, and later runs work offline.
  - **On-demand:** an operation that is explicitly authorized for on-demand
    acquisition may fetch the missing selected resources once for that call.
    Acquisition is **never implicit**: discovery, inspection, `Pipeline.routes()`,
    and offline preflight are side-effect-free and make no transport requests,
    and `OFFLINE` execution never fetches.
- **Selected dependency scope:** runtime, selected locks, acquisition, and
  bundles use the same **selected resource closure**. Selecting one
  implementation provisions only its resources and requirements; never
  provision another implementation's resources or requirements. Python extras,
  executables, native libraries, and extensions belong only to the operation,
  implementation, or mode that uses them. Keep the base distribution
  dependency-free and providers lazy; probes report unavailable capabilities
  and remediation, and never install packages, acquire executables, or
  provision prerequisites.

## Records, licensing, and tests

- Preserve manifest, provider, and resource IDs. Publish a new record revision
  for changed semantics or bytes. Preserve pins, provenance, and upstream
  notices. Prefer schema-backed XML for new document representations when the
  upstream format provides a grammar. Validate at the boundary.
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
  changed lines, and keep tests portable to Python 3.11–3.15.
- Keep developer-local data, paths, and environments out of the project and
  release artifacts. Use `git rm` only for intended tracked-file removal.
  Commit, push, or publish only with the applicable authorization.
