# Catalog architecture

`pyxsd-catalog` has three first-class deliverables: **schema and resource
collections** with versioned identities and verified acquisition,
**vocabulary-specific Python operations and extensions**, and **declarative
goals and atomic transform edges** that core `pyxsd` composes into discovered
routes. None is a wrapper around another. The durable contribution rules are in
[AGENTS.md](../AGENTS.md) and the copyable contribution procedures are in
[CONTRIBUTING.md](../CONTRIBUTING.md#what-you-can-contribute); this page
describes how the pieces fit together.

## One entry point, family-owned manifests

The base wheel publishes one `pyxsd.catalog` entry point, `pyxsd-catalog`,
whose value `pyxsd_catalog.catalog:source` is a zero-argument factory. It
returns the bounded recursive package source for `pyxsd_catalog`; it contains
no family list and imports no family module. Core enumerates only
`manifests/**/*.toml` below the package anchor, in POSIX codepoint order, with
a maximum depth of 8 and at most 1,024 manifests, through
`importlib.resources` so zip importers behave like filesystem installs. Assets
and other TOML outside `manifests/` are never catalog manifests. Adding
`foo/manifests/schema.toml` therefore requires no `pyproject.toml` or factory
edit.

Each manifest declares `catalog_version = 1`, a required clean `manifest_id`
(such as `svg/schema` or `ubl/operations`), its record namespace
`pyxsd-catalog`, and `manifest_revision`. The physical path is location
evidence only; the logical `manifest_id` forms the installed source identity
`installed:pyxsd-catalog:pyxsd-catalog:<manifest_id>` that locks and provenance
record, so a path-only move keeps both the identity and the bytes while a
content change still advances `manifest_revision` and the manifest digest.
Duplicate logical IDs fail deterministically regardless of their physical
paths.

This layout shows shared modules and examples of family organization under
`src/pyxsd_catalog/`. New family modules and manifests follow the same
structure without requiring an update to this diagram:

```text
pyxsd_catalog/                          catalog.py, release.py
manifests/                              formats.toml
bpmn/ citygml/ musicxml/ opendrive/      manifests/schema.toml
ubl/                                    manifests/{schema,operations}.toml, invoice.py, projections.py, extensions.py
xrechnung/                              manifests/{validation,publication}.toml, assets/, adapters/, runners/, presentation.py
pandoc/                                 manifests/{conversion,xml,operations}.toml, ast.py, conversion.py, extensions.py, adapters/
commonmark/                             manifests/{schema,provider}.toml, ast.py, assets/, adapters/
svg/                                    manifests/{schema,operations,publication}.toml, geometry.py, references.py, validation.py, publication.py, extensions.py, adapters/
xhtml/                                  manifests/{format,publication}.toml, assets/, adapters/, runners/
html/                                   manifests/{format,provider}.toml, recovery.py, adapters/
runners/                                _protocol.py
```

`manifests/formats.toml` holds the bare output format nodes that every
family's edges may name as a port; a family that only declares a format adds a
table there, not a package. `svg/adapters/` owns the SVG binding and renderer
integration (`binding.py`, `resvg.py`, `xhtml.py`) while `svg/publication.py`
keeps ordinary publication operations free of pipeline
inputs; `xhtml/adapters/` owns the XHTML package composition wrapper
(`composition.py`), the resource and WeasyPrint providers, and their
transports; `runners/` holds only the shared runner protocol.
SVG geometry reads lexical attributes from bound XML and produces immutable
paths shared by ordinary Python callers and both binding collections. Tiny 1.2
uses its RELAX NG schema; SVG 2 uses explicitly selected lexical XML bindings.
SVG's Python interfaces also expose static author-style snapshots and local
reference and instance inspection. The optional `numpy` and `scipy` extras
accelerate explicit ordered geometry batches; scalar operations import neither.
Core supplies `catalog:pyxsd/provider/xslt@1` from its own installed source;
no family ships a provider record for it. Shared XHTML records live under
`xhtml`. Bundled examples live under `examples/<family>/` and ship in the
source distribution only; externally managed component payloads stay outside
the Python distribution.

## Core and catalog responsibilities

pyxsd owns generic schema engines, XDM, serialization, manifest and lock
models, recursive discovery, verified acquisition, schema compilation, policy,
planning, preflight, and execution. The catalog contributes family records,
family-owned vocabulary knowledge, thin provider factories, and component
sources. Factories are registered separately in `pyxsd.providers`
(`html5lib`, `pandoc`, `resvg`, `svg-xhtml`, `xhtml-resources`, `weasyprint`,
`xrechnung-reportlab`) and extension builders in `pyxsd.bindings` (`pandoc`,
`svg`, `svg2`, `ubl`); discovery and metadata inspection import neither. Selection,
probing, and execution use the caller's provider and resource policies; missing
prerequisites produce setup instructions.

The built-in XSLT provider is core-owned: core distributes
`catalog:pyxsd/provider/xslt@1` from its own installed source, and the CLI and
trusted MCP worker bind the built-in processor to it only when the record's
ID, `pyxsd` distribution, entry point, and installed provenance all match. No
family ships or copies that record; a transform that needs XSLT references the
canonical ID and needs no provider registration of its own.

**Family ownership** means each vocabulary family owns its manifests, canonical
references, reusable Python operations, concrete tests, and component sources
beside its records. Reusable behavior is **ordinary Python** over the
authoritative `pyxsd` document or schema view and ordinary arguments, never
dependent on adapter contexts, pipeline values, or renderer mappings.
**Thin providers, adapters, and runners** own discovery, pipeline translation,
transport, and invocation and delegate to family operations or declarative
transforms. **Canonical document interpretation** preserves structure, order,
repetition, and exact lexical values; presentation, report layout, and summary
projections remain separately named so their choices never leak into other
consumers. UBL's bound `pyxsd.Document` stays authoritative.

Applications consume `pyxsd.catalog.Catalog`, `pyxsd.providers.ProviderRegistry`,
`pyxsd.pipeline.Pipeline`, and ordinary `pyxsd.Schema` objects. The [pyxsd API
reference](https://pyxsd.knorby.com/api.html) describes the core modules.

## Contribution levels and declarative schemas

A contribution may stop at any level: schema and resource records alone;
profiles, requirements, goal formulas, and atomic transform edges in TOML;
ordinary Python operations and extension builders; or a custom thin provider
where no existing provider can express the job. A lower level never requires a
higher-level one, and a TOML manifest plus a stylesheet is a complete formula
contribution with no Python module or wrapper.

Schema closure, binding, acquisition, resolver, and extension defaults live
directly on `[schemas.*]`; there is no separate schema-source record kind and
no family schema wrapper. Callers use `Catalog.schema_source(ref, ...)` to
inspect the declarative record without I/O, `fetch()` the declared closure
explicitly through the verified store, and `compile()` it offline. Compilation
is grammar-only by default; `extensions="declared"` opts into the catalog's
declared selection under an existing host grant, and `extension_policy="off"`
forces grammar-only compilation without importing a supplier. Variants are
separate schema records. Successful compilations are cached per process under
an identity that includes the catalog, manifest, cache root, binding, resolver,
and extension selection; a `Schema` must not be parsed concurrently or
reentrantly, so concurrent parsers request `fresh=True` or separate instances.

Binding and extension mechanics are core's `pyxsd.Extensions` builder,
`@operation` and `@validation_rule` decorators, and `pyxsd.bindings`
activation; the catalog invents no framework on top of them. Family
collections (`pandoc`, `svg`, `ubl`) are declared with a static generated
inventory in `pyxsd.bindings.v1` that is verified against the installed factory
before activation. Host `ExtensionGrant` objects (or the `--trust-extension`
launch flag) authorize a collection and entry-point identity, while
`ExtensionPolicy` independently selects operations (`off`/`auto`/`selected`) and
extension validation (`off`/`report`/`enforce`). Stable RELAX NG routes bind
direct node methods; generic routes or explicit occurrence selectors use
`XmlView` receivers. Extension requirements stay selective: the transform,
route, or schema operation that needs an extension declares it.

## Atomic edges and discovered routes

A transform record describes one reusable format edge: input and output
formats, provider and capability, required bindings, named resources such as
stylesheets and validation grammars, the facts it guarantees, the properties it
preserves, and per-transport requirements. A formula describes a semantic goal
and route-wide constraints (input/output, profile, required bindings,
resources, guarantees, preserves, shared requirements); it names no
implementation and no steps. There is no implementation record and no authored
end-to-end chain anywhere in the catalog.

**Guarantees are existential and preserves are universal.** Each fact in a
formula's `guarantees` must be established by at least one transform in the
route; each property in its `preserves` must be declared by every transform in
the route. Planning, preflight, and locking share that one evaluation and name
the exact transform that misses a property, so a normalizing edge on a
preservation-constrained route is reported the same way everywhere.

Content resources are declared by the records that use them: a transform names
its stylesheet or grammar in `resources`, a schema names its members in
`closure`, and a formula may name a content input directly. No requirement
record stands in for a resource. Preflight projects that closure first:
`FormulaPreflight.describe` reports the relevant union as `SetupReport.resources`
and each route's exact closure as `SetupRoute.resource_ids` without reading a
byte, and `check` verifies each resource once through the offline store and
reports fetch guidance for one that is missing.

**Structural eligibility is not local readiness.** A candidate is structurally
ineligible when its declared structure cannot satisfy the formula in every
environment (a missing guarantee or preservation property, an unconnected
port, an unaccepted loss); it is reported `ineligible`, stays visible with its
structural remediation, and is never converted into an exception. An `eligible`
candidate is `declared` by `describe` and only `available` or `blocked` by a
local `check`, so a missing renderer blocks its route without hiding it or
changing its eligibility.

`Pipeline.routes(..., formula=...)` resolves the formula's ports and
constraints and then runs the same bounded simple-path planner as ordinary
format discovery. Every format is an ordinary, unprivileged node: Pandoc's XML
AST, XHTML, and the XHTML package are useful interchange points, never
designated hubs, and no code branch or record ordering prefers a route because
it passes through one. Route enumeration returns every direct and indirect
candidate that satisfies the request; ranking affects presentation order only.
Interactive surfaces keep the default result cap of 32 and report what they
omit; `FormulaPreflight.describe` enumerates with no result-count cap, so
release selection sees every candidate, keeps only the eligible ones, and lets
a malformed record, an exhausted search budget, or a lock failure abort rather
than narrow the selection. Each candidate exposes its discovered transform IDs,
intermediate formats, gates, per-step transports, requirements, fidelity, loss,
and cost. Blocked candidates stay listed with structured remediation.

The generated [route matrix](routes.md) lists every format node, transform
edge, provider, runtime requirement, profile, and formula with every
discovered route; `python scripts/generate_route_matrix.py --check` keeps it
current.

The catalog illustrates these rules without special-casing them. The Pandoc
family declares one reader edge per source format and one writer edge per
target format around the XML AST node, so adding one reader makes its source
reachable through every compatible writer without N-by-M workflow records; each
XML AST edge names the pinned validation grammar as its one `schema` resource.
The preferred Pandoc model is `format/pandoc-xml-ast@1`. The distinct
`format/pandoc-json-ast@1` has direct reader/writer edges and conversions in
both directions; the Markdown XML formula exposes its direct and indirect
routes separately.

The CommonMark family reads the same `format/markdown@1` input. Its parser
projects `gfm-like` tokens into an element-only XML AST, preserving order and
source-line ranges and keeping raw HTML as character data. The family-local
`markdown-it` provider validates the exact serialization against the embedded RELAX NG
grammar. `schema/commonmark-gfm@1` is independently available through the
catalog schema API without the parser extra.

The SVG PDF goal is satisfied by the discovered chain SVG to the shared
`format/xhtml-package@1` node and the shared `transform/xhtml-pdf@1` edge. The
XRechnung producer emits a self-contained XHTML page with its print rules
embedded in a `<style>` member, so the same two generic XHTML edges
(`xhtml-resources` composing the package, then `xhtml-pdf`) serve it and every
other XHTML document without any invoice-specific record; a family whose pages
need a presentation the generic composer cannot express declares its own
atomic edge to the shared package node through the same provider. A private
manifest that adds one edge to an installed node immediately composes with
every compatible installed edge.

Execution rechecks the selected route's identity and requirements immediately
before running and never installs a prerequisite, falls back to another
provider, or starts a service implicitly. A failed gate or broken asset affects
only the selected route and writes no output.

## External catalog modules and local replacements

The `pyxsd.catalog` entry-point group is the public module seam. A separate
distribution registers its own name there, either a module whose immediate
`*.toml` children are manifests or a zero-argument factory returning the same
bounded recursive package source, and `Catalog.discover()` finds it without
importing any provider or vocabulary operation. Its records use its own
namespace and reference `pyxsd-catalog` records by canonical ID, so
composition needs no copying or patching of bundled manifests. Two different
records with one canonical ID fail closed regardless of enumeration or
installation order; the `pyxsd-catalog` namespace is owned by this
distribution.

Version 0.1 keeps the existing explicit local replacement mechanism and adds
no installed-override grant model: an application loads an alternative
manifest as a `FileCatalogSource(path, overrides=(FULL_ID, ...))` and names the
exact ID it may replace. Exactly one explicit local winner is allowed per ID;
competing replacements and override chains fail closed. The replacement is
checked against dependent formats and constraints, recorded in lock
provenance, confined to that `Catalog` instance, and never inherits the
replaced record's supplier grant. Installation or entry-point registration
alone never activates a replacement.

## Components, acquisition, and selected dependency scope

Every schema, grammar, stylesheet, image, font, and template is a pinned
`ResourceRecord`. **Package-embedded assets** (the XRechnung presentation
stylesheet with its print rules, the default XHTML package stylesheet) live in
a family `assets/` directory, are declared with a package-root-relative `path`,
SHA-256, byte size, media type, license, and role, are read lazily through
`importlib.resources`, and are verified on every read. They ship deliberately in
the wheel and source distribution and never require network access.
**Externally managed components** (the dated W3C SVG archive, the OASIS and
KoSIT validation archives, the upstream Pandoc XML grammar, and the catalog-owned
OASIS catalog mappings under `components/`) remain verified external artifacts
with their own revision, digest, rights, and notices; private local components
remain supported. The choice is documented per asset and does not change the
resource ID that dependent records reference. External schemas and grammars are
pinned to the exact upstream bytes; if one needs a correction before
compilation, the catalog verifies and retains the upstream resource and derives
the working grammar in memory, rejecting a changed upstream shape with a clear
diagnostic. Attribution stays beside the component content. External components are never in
the wheel, source distribution, or repository, while an explicitly built
selected-route content bundle assembled from verified cache bytes carries the
complete upstream archives of its closure together with a deterministic
`NOTICE` recording each resource's license evidence; for the dated W3C SVG
archive that notice names the W3C document use rules, the copyright-software
notice in `style/W3C-WD.css`, and the CC BY-SA 3.0 self-declaration in
`examples/metadata-license.svg`, and redistributing such a bundle requires
separate clearance and the full recorded attribution.

Discovery, inspection, `Pipeline.routes()`, and offline preflight are
side-effect-free: they fetch nothing, import no supplier, and execute no
provider. Acquisition is explicit: `SchemaSource.fetch()`, `Catalog.fetch()`,
`pyxsd catalog fetch`, or an offline bundle import provisions the verified
store, and later execution, validation, and compilation work offline. A route
whose selected resources are missing is listed as blocked with the fetch
command in its remediation; running it never fetches.

**Selected dependency scope** follows one selected resource closure across
runtime preflight, selected locks, explicit acquisition, and bundles. Selecting
one route provisions only its resources and requirements. Python extras,
runners, executables, native libraries, and extensions belong only to the
transform or mode that uses them. The base distribution requires `pyxsd>=1.6,<2`
and providers stay lazy; probes report missing capabilities and remediation
without installing anything.

## Setup, preflight, and the Python, CLI, and MCP surfaces

Core owns the requirement and provider models, setup presentation, probes,
preflight, and remediation (`RequirementRecord`, `SetupInstruction`,
`SetupCandidate`, `SetupMode`, `SetupProvider`, `SetupResource`, `SetupRoute`,
`SetupReport`, `FormulaPreflight`). The catalog and external modules contribute
requirement records with display-only setup notes and thin provider adapters;
they build no parallel installer, preflight framework, or platform selector.
Requirement kinds are runtime prerequisites only (`bundle`, `extra`,
`distribution`, `runner`, `executable`, `native-library`, `service`); content
resources reach a report through the resource closure, never through a
requirement record.

System-tool requirements declare a summary, platform channels (Homebrew, apt,
dnf, winget where applicable), and manual links. Python requirements use a
different layer: distribution and PEP 440 compatibility, import and native
probes, catalog extras, the launch interpreter, and explicitly prepared
runners. A command in a `SetupInstruction` is presentation data for an
operator or agent; no code path evaluates it. `catalog info` presents declared
requirements without the tool installed, `catalog check` reports requirement
states in the actual execution environment (running only the declared bounded
probe), `catalog install` and bundle import provision content resources only,
and a selected route run rechecks requirements before execution. This behavior
is uniform across local Python, the CLI, MCP, clean workers, trusted execution,
and external modules: the agent-visible response uses the same core setup
models as the CLI and Python API. A clean worker lists external routes as
blocked with their setup and executes no provider; only the operator-enabled
`trusted-local` backend runs them, under the same route ID.

## Compatibility, representations, and licensing

A catalog ID pins the namespace, record kind, name, and revision; keep that
record's meaning stable and publish a new revision for changed semantics or
bytes. `catalog_version` identifies the manifest grammar and
`manifest_revision` plus the manifest digest provide contributor provenance.
The distribution version identifies the release separately. The catalog uses
`catalog_version = 1` and `lock_version = 1` only; older development grammars,
implementation records, and flat manifest aliases are rejected rather than
read.

Use schema-backed XML for new representations when the upstream format has a
grammar. Pandoc conversions use Pandoc's XML reader and writer and validate the
intermediate against a pinned RELAX NG grammar; the existing version-1 JSON AST
contract remains available as a distinct format with an explicit conversion
edge. Rendered outputs carry no library branding, generator comments, or
generator metadata.

Licensing is **licensing evidence**, not an assumption. Audit inherited code
before declaring the package's license expression, and keep the Python
distribution metadata and its notices separate from independently distributed
component licenses and notices. Carry applicable component notices with
components and offline packs; external resources retain their upstream terms.
See the distribution [NOTICE](../NOTICE), family and component `SOURCES.md`
files, resource records, [Releasing](releasing.md), and
the executable examples linked from [README](../README.md).
