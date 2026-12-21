# Catalog architecture

`pyxsd-catalog` has three first-class deliverables: **schema and resource
collections** with versioned identities and verified acquisition,
**vocabulary-specific Python operations and extensions**, and **declarative
transformation formulas** with independently selectable implementations. None
is a wrapper around another. The durable contribution rules are in
[AGENTS.md](../AGENTS.md); this page describes how the pieces fit.

The base wheel publishes the `official` entry point in `pyxsd.catalog`. It names
`pyxsd_catalog.manifests`, whose top-level TOML files declare the records in
`catalog:pyxsd.official`. Resource records pin external components by identity,
origin, and digest; private local manifests may declare manifest-anchored
`path=` resources. Official component bytes live outside the Python
distributions and are provisioned into the verified store under the caller's
resource policy.

## Core and catalog responsibilities

pyxsd owns generic schema engines, XDM, serialization, catalog loading,
verification, caching, policy, planning, and execution. The catalog provides
official records, family-owned vocabulary knowledge, provider factories, and
component sources. Factories are registered separately in `pyxsd.providers`:
`html5lib`, `pandoc`, `xhtml-resources`, `weasyprint`, and
`xrechnung-reportlab`. Discovery does not import factories or install tools.
Selection, probing, and execution use the caller's provider and resource
policies; missing prerequisites produce setup instructions.

**Family ownership** means each vocabulary family owns its manifests, canonical
references, reusable Python operations, concrete tests, and component sources
beside its records. Reusable behavior is implemented as **ordinary Python
operations** over the authoritative `pyxsd` document or schema view and
ordinary arguments. Functions must not depend on adapter contexts, pipeline
values, or renderer mappings so applications, providers, runners, and future
binding mixins can share the same implementation. Family operations use only
**supported public core interfaces**; private imports, family-local resolver
workarounds, and catalog-local execution or binding frameworks are out of
scope.

**Thin providers, adapters, and runners** own discovery, pipeline translation,
transport, and invocation. They delegate to family operations or declarative
transforms rather than holding vocabulary semantics. Renderer layout,
serialization, and summary projections remain separately named presentation
concerns: **canonical document interpretation** preserves structure, order,
repetition, and exact lexical values, and its projection choices never leak
into other vocabulary consumers. UBL's bound `pyxsd.Document` stays
authoritative; do not introduce a parallel document model.

Applications normally consume `pyxsd.catalog.Catalog`,
`pyxsd.providers.ProviderRegistry`, `pyxsd.pipeline.Pipeline`, and ordinary
`pyxsd.Schema` objects. Direct schema consumption uses the supported
`pyxsd.Schema` interfaces after verified provisioning; it does not require a
pipeline or renderer. Family compile helpers return process-cached `pyxsd.Schema`
instances shared across calls. A `Schema` must not be parsed concurrently or
reentrantly; callers that parse concurrently request `fresh=True` or compile
separate instances for each parser. Use `pyxsd.formats.xhtml` for XHTML composition and
inspection. `pyxsd_catalog.adapters.html5lib.HtmlImportAdapter` and
`Html5libProvider` also support direct HTML import. The [pyxsd API
reference](https://pyxsd.knorby.com/api.html) describes the core modules; the
catalog uses their public exports, including `pyxsd.xdm`,
`pyxsd.schemaless`, `pyxsd.relaxng`, `pyxsd.xslt`, `pyxsd.source_spans`,
`pyxsd.resource_policy`, and `pyxsd.providers.local`.

## Declarative formulas and vocabulary extensions

A formula contributor can declare a resource, formats, transform, formula,
implementation, requirements, and guarantees using only TOML and an
existing-provider resource. A **TOML-plus-stylesheet** formula with **no Python
module or wrapper** is a complete first-class contribution. Cross-vocabulary
composition, nested implementations, typed intermediates, validation gates,
explicit implementation selection, provider independence, and **exact-ID
override** behavior remain available. **Private local** authors can declare
manifest-anchored `path=` resources or exact overrides without hosting a
component, publishing a provider or package, or forking the catalog.

Actual binding-mixin and extension-collection mechanics depend on the **future
core extension framework**; do not invent a catalog binding or extension
framework or present those mechanics as existing. Keep vocabulary operations
delegation-ready and extension requirements selective: an implementation or
schema operation that needs an extension declares it, while another
implementation for the same vocabulary does not inherit it.

## Components, acquisition, and selected dependency scope

Official components are independently managed, versioned, verified artifacts
outside `src/pyxsd_catalog` and outside the Python distributions. They are
downloadable HTTPS payloads or **offline-bundleable** data packs carrying their
own revision, digest, rights, and notices; private local components remain
supported. `src/pyxsd_catalog` contains Python and TOML only. The catalog-owned
component URLs and the external Pandoc validation archive URL are publication
gates; until they are published, local component sources or offline bundles
supply their verified bytes.

Both acquisition modes populate the same **verified store**:

- **Ahead-of-time:** fetch pinned components with an explicit
  `pyxsd catalog fetch` or import an offline bundle with `pyxsd catalog import`;
  later execution, validation, and schema compilation work offline.
- **On-demand:** an operation that is **explicitly authorized** for on-demand
  acquisition fetches missing selected resources once for that call. Acquisition
  is **never implicit**: discovery, inspection, `Pipeline.routes()`, and offline
  preflight are side-effect-free and make no transport requests, and `OFFLINE`
  execution never fetches. Pre-provisioned and on-demand components then behave
  identically offline.

**Selected dependency scope** follows one **selected resource closure** across
runtime preflight, selected locks, explicit acquisition, and bundles. Selecting
one implementation provisions only its resources and requirements and never
provisions another implementation's resources or requirements. Python extras,
runners, executables, native libraries, and extensions belong only to the
operation, implementation, or mode that uses them. The base distribution stays
dependency-free and providers stay lazy; probes report missing capabilities and
remediation without installing anything.

## Compatibility, representations, and licensing

A catalog ID pins the namespace, record kind, name, and revision. Keep that
record's meaning stable. `catalog_version` identifies the manifest grammar;
`manifest_revision` and the manifest digest provide contributor provenance.
The distribution version identifies the release, separately from each record.

Use schema-backed XML for new representations when the upstream format has a
grammar. In particular, the XHTML-to-DOCX route uses Pandoc's XML reader and
writer and validates the intermediate against a pinned RELAX NG grammar. The
existing version-1 JSON AST contract remains available. The XRechnung invoice
formula gates PDF rendering on UBL, EN 16931, and XRechnung validation. Both
PDF routes produce the user's document without library branding.

Licensing is **licensing evidence**, not an assumption. Audit inherited code
before declaring the package's license expression, and keep that Python
distribution metadata and its notices separate from independently distributed
component licenses and notices. Carry applicable component notices with
components and offline packs; external resources retain their upstream terms.
See [NOTICE](../NOTICE), each resource record, [Releasing](releasing.md), and
the executable examples linked from [README](../README.md).
