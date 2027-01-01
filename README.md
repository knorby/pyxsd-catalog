# pyxsd-catalog

`pyxsd-catalog` contributes XML vocabulary records to
[pyxsd](https://github.com/knorby/pyxsd) through three first-class deliverables:

1. **Schema and resource collections** with versioned identities, verified
   acquisition, and direct schema consumption through public `pyxsd` schema
   interfaces.
2. **Vocabulary-specific Python operations and extensions** owned by each
   family and reusable by ordinary applications.
3. **Declarative goals and atomic transform edges** that core `pyxsd`
   composes into discovered routes, including TOML-plus-stylesheet
   contributions with no Python module or wrapper.

A new XML language needs only its family directory and declarative records to
become discoverable, explicitly provisionable, and compilable. The installed
distribution keeps one `pyxsd-catalog` entry point; adding a family edits no
entry point, Python registry, provider, or existing family. An external
distribution extends the same seam through the public `pyxsd.catalog` entry-point
group and composes with these records by canonical ID. The base distribution
requires `pyxsd>=1.6,<2`; optional tools belong to backend extras or external
executables and are never installed automatically.

## Contribution levels

| Level | What a family contributes | What core provides |
| --- | --- | --- |
| 0. Schema and resource | A manifest with pinned resources and a declarative schema, optionally formats | Discovery, verified acquisition, offline compilation, native parsing, process caching |
| 1. Validation and formulas | Profiles, requirements, goal formulas, atomic transform edges over existing providers, in TOML | Route discovery, preflight, setup projection, locks, bundles |
| 2. Vocabulary operations | Ordinary Python operations and extension builders over the authoritative document | Public extension, binding, and operation contracts |
| 3. Custom providers | Thin adapters only where no existing provider can express the job | Provider contracts, probes, transports, confinement |

A lower level never requires a higher-level contribution.

## Product model

Each family owns its manifests, canonical references, reusable Python
operations, concrete tests, and component sources under
`src/pyxsd_catalog/<family>/`: `bpmn`, `citygml`, `musicxml`, `opendrive`,
`ubl`, `xrechnung`, `pandoc`, `svg`, `xhtml`, and `html`. Shared representations
such as `xhtml` own reusable records for that representation; bare output formats
live in `manifests/formats.toml`. Core supplies the XSLT provider. There is no
cross-family formula or provider bucket. Reusable behavior is ordinary Python
over the authoritative `pyxsd` document or schema view, written against public
core interfaces and independent of adapter contexts and renderer mappings.
Providers, adapters, and runners stay thin translation, transport, and
invocation layers. See [Architecture](docs/architecture.md) and
[AGENTS](AGENTS.md) for the full contract,
[Contributing](CONTRIBUTING.md#what-you-can-contribute) for the copyable
contribution walkthroughs, and the generated [route matrix](docs/routes.md)
for every format node, transform edge, formula, and discovered route.

The installed records include UBL 2.3 invoice schemas and invoice operations,
an XRechnung validation profile and PDF publication, verified MusicXML 4.0,
BPMN 2.0, CityGML 2.0/GML 3.1.1, and OpenDRIVE 1.4/1.5/1.7 resources with OASIS
mappings, optional HTML recovery, native CommonMark/GFM and Pandoc
reader/writer edges, the dated W3C SVG Tiny 1.2 grammar, local geometry
operations for Tiny and lexical SVG 2, and independent SVG PNG
(`resvg`) and PDF (XHTML package plus WeasyPrint) publication goals. The
runnable [SVG example family](examples/svg/README.md) exercises schema-only
use, operations, discovered routes, locks, and the Python, CLI, and MCP
surfaces end to end.

The [family application guide](docs/examples.md) covers rendering and local
servers for BPMN, CityGML, MusicXML, OpenDRIVE, and XRechnung.

`SchemaSource.compile` caches successful compilations per process. A `Schema`
must not be parsed concurrently or reentrantly; applications that parse from
multiple threads or tasks request `fresh=True` or compile separate instances
for each concurrent parser.

## Install the candidate

Use Python 3.11–3.15 and a candidate pyxsd wheel built with the catalog,
pipeline, and provider interfaces used here; the public pyxsd 1.5.0 wheel
predates those interfaces. Set `PYXSD_WHEEL` to the candidate wheel file and
run these commands in an isolated environment from this repository:

```console
$ uv build
$ uv pip install "$PYXSD_WHEEL" dist/pyxsd_catalog-0.1.0-py3-none-any.whl
```

The base wheel registers records without importing optional backends. The
extras name installable Python backends only: `html5lib` for HTML recovery,
`markdown-it` for CommonMark/GFM parsing with `markdown-it-py` and `linkify-it-py`,
`reportlab` for direct invoice PDF, `weasyprint` for XHTML package PDF,
`tinycss2` for SVG Color 4 paint interpretation, `numpy` for batched SVG
segment sampling, and `scipy` for batched SVG distance inversion.
Pandoc and resvg are external executables that you provision yourself; see
[Contributing](CONTRIBUTING.md) for candidate tests and
[Architecture](docs/architecture.md) for the API and provisioning boundaries.

## Parse Markdown

`formula/commonmark@1` parses the shared `format/markdown@1` input into
`format/commonmark@1`, an XML syntax tree with ordered inline content,
source-line ranges, tables, strikethrough, and autolinks. Install
`pyxsd-catalog[markdown-it]` for the transform or call `parse_commonmark`
from `pyxsd_catalog.commonmark` in Python. The packaged
`schema/commonmark-gfm@1` compiles offline through `Catalog.schema_source(...)`
and validates existing CommonMark XML without either parser package.

For Pandoc workflows, `formula/pandoc-xml-ast@1` targets the preferred
schema-validated `format/pandoc-xml-ast@1`. The distinct
`format/pandoc-json-ast@1` remains directly available and can also be converted
to and from the XML AST.

## Inspect the collection

With both wheels installed, list the goals and read the declared setup of one
of them without probing the environment:

```sh
pyxsd catalog list --kind formula --installed-catalogs
pyxsd catalog info catalog:pyxsd-catalog/formula/svg-pdf@1 --installed-catalogs
```

`catalog info` works with every provider absent: it projects the requirement
records and their display-only setup notes, names the discovered route and its
steps, and never fetches, installs, probes, or converts. `catalog check`
reports available, missing, incompatible, and unverified requirements in the
actual execution environment and exits `1` when something the goal needs is
missing, with the same setup guidance:

```sh
pyxsd catalog check catalog:pyxsd-catalog/formula/xhtml-docx@1 --installed-catalogs --transport cli --json
```

Every setup command in that output (for example `brew install pandoc` for the
Pandoc XML reader/writer requirement) is presentation data for an operator or
agent. Nothing in `pyxsd` or this catalog evaluates it: no package manager,
installer, or provider installation runs as a side effect of `info`, `check`,
`routes`, preflight, or `run`, and a missing tool blocks only the routes that
need it.

## Consume a declarative schema

Schema closure, binding, acquisition, resolver, and extension defaults live
directly on `[schemas.*]`. Callers use one public interface,
`Catalog.schema_source(...)`, for inspection, explicit fetch, offline compile,
and cache control; there is no family schema wrapper. The block below runs
from the repository root after `python -I examples/svg/download_sources.py
--cache-root .cache` has provisioned the pinned W3C archive:

```python
from pyxsd.catalog import Catalog, ExtensionGrant

catalog = Catalog.discover()
source = catalog.schema_source("catalog:pyxsd-catalog/schema/svg-tiny-1.2@1", cache_root=".cache")
assert str(source.record.id) == "catalog:pyxsd-catalog/schema/svg-tiny-1.2@1"
assert source.schema.language == "rng" and source.schema.extensions == "declared"
assert [str(record.id) for record in source.closure] == [
    "catalog:pyxsd-catalog/resource/svg-tiny-1.2@2008-12-22"
]
assert source.acquisition.origins == ("https://www.w3.org",) and source.resolver is None
views = source.fetch()  # explicit acquisition; verified bytes are reused offline
schema = source.compile()  # offline and grammar-only by default, cached per process
document = schema.parse("examples/svg/drawing.svg")
assert document.validation.base_valid and document.validation.status == "disabled"
base = Catalog.discover()
grant = ExtensionGrant(
    base, "pyxsd-catalog:svg@1", entry_point_value="pyxsd_catalog.svg.extensions:svg_extensions"
)
granted = Catalog.discover(extension_grants=(grant,))
family = granted.schema_source(
    "catalog:pyxsd-catalog/schema/svg-tiny-1.2@1", cache_root=".cache"
).compile(extensions="declared", fresh=True)
shapes = family.parse("examples/svg/drawing.svg")
assert (
    shapes.view_at(
        "/{http://www.w3.org/2000/svg}svg[1]/{http://www.w3.org/2000/svg}circle[1]"
    ).node.area()
    > 0
)
```

Inspecting `record`, `schema`, `closure`, `binding`, `acquisition`, and
`resolver` performs no I/O and imports no supplier. `fetch(refresh=False)`
acquires the declared closure in order through the verified store, verifying
every digest and size; declared origins narrow the pinned locations and are
never a grant for arbitrary URLs. `compile(allow_network=False, fresh=False,
extensions=None, extension_policy=None)` is grammar-only by default;
`extensions="declared"` opts into the catalog's declared selection under an
explicit host grant, and `extension_policy="off"` forces grammar-only
compilation without importing a supplier. Compilation never downloads
implicitly, and a changed resolver, binding, cache root, or extension identity
selects a different cached compilation. The same declarative source drives
`pyxsd validate`, `pyxsd operations`, and the MCP validation and operation
tools.

## Discover routes and run one

A transform record describes one atomic format edge: its input and output
formats, provider and capability, required bindings, named resources,
guarantees, preserved properties, and per-transport requirements. A formula
describes a goal and route-wide constraints (ports, profile, bindings,
resources, guarantees, preserves); it names no chain. `guarantees` lists facts
that at least one edge must establish; `preserves` names properties that every
edge in the route must carry through unchanged, and planning, preflight, and
locking report the exact edge that misses one. `Pipeline.routes(...,
formula=...)` resolves the formula and runs the same bounded graph search as
ordinary format discovery, returning every direct and indirect candidate that
satisfies the request, each with its discovered transform IDs, intermediate
formats, gates, and per-step transports. Ranking orders candidates; it never
removes one, and no format is a privileged hub. Interactive surfaces keep a
result cap of 32 and report what they omit; `FormulaPreflight.describe` and
release selection enumerate with no result-count cap. A candidate whose
declared structure cannot satisfy the formula in any environment is
structurally ineligible; it stays listed with its structural remediation and
is never selected. An eligible candidate is `available` or `blocked` by local
readiness alone, so a missing renderer blocks its own route without hiding it.
Preflight inspection is declaration-only: `describe` reads no resource and
probes nothing, while `check` verifies resources and probes only the declared
modes.
The caller selects a route by its returned ID, and the run rechecks
requirements and resources immediately before execution without fallback:

```sh
mkdir -p out
ROUTE=$(pyxsd pipeline routes examples/svg/drawing.svg --format catalog:pyxsd-catalog/format/svg@1 --to catalog:pyxsd-catalog/format/pdf@1 --formula catalog:pyxsd-catalog/formula/svg-pdf@1 --installed-catalogs --cache-root .cache --offline --allow-origin https://www.w3.org --extension-validation off --operations off --json | python -I -c "import json,sys; print(json.load(sys.stdin)['available'][0]['id'])")
pyxsd pipeline run examples/svg/drawing.svg --format catalog:pyxsd-catalog/format/svg@1 --to catalog:pyxsd-catalog/format/pdf@1 --formula catalog:pyxsd-catalog/formula/svg-pdf@1 --installed-catalogs --cache-root .cache --offline --allow-origin https://www.w3.org --extension-validation off --operations off --route "$ROUTE" --output pdf=out/drawing.pdf --json
```

The PDF goal is satisfied by the discovered two-edge chain
`transform/svg-xhtml-package@1` (SVG to the shared `format/xhtml-package@1`
node) and `transform/xhtml-pdf@1`; the PNG goal by the single confined resvg
edge. A missing renderer blocks only its own goal, the other stays available,
and a failed gate writes no output. The [SVG example](examples/svg/README.md)
covers locks, batch operations, real pixel checks, and the MCP surface.

An installed shared node serves any family. XHTML documents compose into a
package and render to PDF through the same two atomic edges without any SVG
record. The XRechnung invoice producer emits self-contained XHTML with its
print rules embedded in a `<style>` member, so the invoice reaches PDF through
the same generic XHTML package and PDF edges and no invoice-specific record
remains; unrelated XHTML never acquires invoice styling. The shared package
edge keeps a document's linked or inline presentation and adds the default
package stylesheet, so a vocabulary whose pages need a presentation the
generic composer cannot express declares one atomic edge to the shared
`format/xhtml-package@1` node:

```python
from base64 import b64decode
from pathlib import Path

from pyxsd.catalog import (
    Catalog,
    CatalogResourcePolicy,
    FetchMode,
    ResourceCache,
    VerifiedResourceStore,
)
from pyxsd.pipeline import DocumentProvenance, FormatRef, Pipeline, PipelineDocument, SourceRef
from pyxsd.providers import ProviderRegistry
from pyxsd.remote import RemoteResourcePolicy
from pyxsd.xdm import XdmDocument

NS = "catalog:pyxsd-catalog"
catalog = Catalog.discover()
policy = CatalogResourcePolicy(
    catalog,
    RemoteResourcePolicy(),
    store=VerifiedResourceStore(ResourceCache(".cache")),
    fetch_mode=FetchMode.OFFLINE,
)
pipeline = Pipeline(
    catalog=catalog, providers=ProviderRegistry(catalog=catalog), resource_policy=policy
)
xhtml = FormatRef(
    "application/xhtml+xml", catalog_id=f"{NS}/format/xhtml@1", representation="xdm-document"
)
article = (
    b'<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Clouds</title></head>'
    b"<body><h1>A field guide to clouds</h1></body></html>"
)
document = PipelineDocument(
    (XdmDocument.parse(article),), xhtml, provenance=DocumentProvenance(SourceRef("article.xhtml"))
)
pdf = FormatRef("application/pdf", catalog_id=f"{NS}/format/pdf@1", representation="binary")
listed = pipeline.routes(document, pdf, source=xhtml)
chains = {tuple(str(step.transform_id) for step in route.steps) for route in listed.available}
assert chains == {(f"{NS}/transform/xhtml-resources@1", f"{NS}/transform/xhtml-pdf@1")}
(candidate,) = listed.available
result = pipeline.run_route(candidate, document)
data = b64decode(result.final_document.xdm[0].lexical)
assert (
    data.startswith(b"%PDF") and b"pyxsd" not in data.lower() and b"weasyprint" not in data.lower()
)
Path("out").mkdir(exist_ok=True)
Path("out/article.pdf").write_bytes(data)
```

## Declare records in native TOML

A manifest declares `catalog_version = 1`, a clean package-relative
`manifest_id`, its record namespace, and `manifest_revision`. Installed
discovery reads only `manifests/**/*.toml` below the package anchor, in POSIX
codepoint order, with bounded depth and count; assets and other TOML outside
`manifests/` are never catalog manifests. The physical path is location
evidence, while the logical `manifest_id` is the installed identity
(`installed:<distribution>:<entry_point>:<manifest_id>`) recorded in locks and
provenance, so a later path-only move keeps both the identity and the bytes.
The following schema-only family is an entire contribution; it needs no Python
module, entry-point edit, provider record, or registry:

```toml
catalog_version = 1
manifest_id = "example/schema"
namespace = "acme"
manifest_revision = "1"

[resources.example-1-0-xsd]
revision = "2026-12-24"
url = "https://schemas.example.org/example/1.0/example.xsd"
sha256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
byte_size = 12345
media_type = "application/xml"
license = "Example upstream license and notice reference"
role = "Example 1.0 entry schema"

[schemas.example-1-0]
revision = "1"
language = "xsd"
resource = "resource/example-1-0-xsd@2026-12-24"
namespaces = ["urn:example:1.0"]
suggested_for = ["format/example@1"]
closure = ["resource/example-1-0-xsd@2026-12-24"]
binding = { preset = "namespaced" }
acquisition = { origins = ["https://schemas.example.org"], max_response_bytes = 1048576 }

[formats.example]
revision = "1"
representation = "xdm-document"
media_type = "application/xml"
root_namespaces = ["urn:example:1.0"]
root_local_names = ["example"]
suggested_schemas = ["schema/example-1-0@1"]
```

`closure` is the ordered complete resource closure (the entry resource exactly
once), `binding` selects a preset or per-field policy, `acquisition` names the
approved HTTPS origins and response-byte limit for explicit fetch, `resolver`
may name a pinned `oasis-xml-catalog` resource, and `extensions` may reference
the declared default extension selection. Unknown fields, duplicate closure
entries, unresolved references, and language/binding mismatches fail at load
with an exact manifest pointer. Variants are separate schema records.

Small stable assets may ship inside the family: an XSLT stylesheet or CSS file
under `assets/` is declared as a `ResourceRecord` with a package-root-relative
`path`, SHA-256, byte size, media type, license, and role, is read lazily
through `importlib.resources` (including zip importers), is verified on every
read, and is referenced by canonical resource ID. Larger or separately
licensed grammars stay externally managed pinned resources that are fetched
explicitly or imported from an offline bundle; see [NOTICE](NOTICE) and each
family `SOURCES.md`. Content resources are declared by the records that use
them: a transform names its stylesheet or validation grammar under
`resources`, a schema names its members in `closure`, and a formula may name a
content input directly. No requirement record stands in for a resource.
`FormulaPreflight.describe` reports the selected closure as
`SetupReport.resources` and each route's exact `resource_ids` without reading a
byte; `check` verifies each resource once through the offline store and names
the fetch command for one that is missing.

## Extend the catalog with a private project

An application author keeps the installed catalog, adds one local manifest and
a stylesheet, and composes with installed records by canonical ID. The
manifest-anchored `path=` resource needs no hosted component, Python package,
provider code, fork, or release. The project declares a private format, one
atomic edge to the installed `format/xhtml@1` node through the built-in XSLT
provider record, and a goal formula:

```toml
catalog_version = 1
manifest_id = "example.ingredients/catalog"
namespace = "example.ingredients"
manifest_revision = "1"

[formats.ingredient]
revision = "1"
representation = "xdm-document"
media_type = "application/xml"
root_namespaces = ["urn:example:ingredients"]
root_local_names = ["ingredient"]

[resources.ingredient-xhtml-xsl]
revision = "1"
path = "ingredient-xhtml.xsl"
sha256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
media_type = "application/xslt+xml"
license = "Apache-2.0"

[transforms.ingredient-xhtml]
revision = "1"
description = "Present one ingredient record as XHTML through the built-in XSLT provider."
input = "format/ingredient@1"
output = "catalog:pyxsd-catalog/format/xhtml@1"
provider = "catalog:pyxsd/provider/xslt@1"
capability = "transform.xslt"
resources = { stylesheet = "resource/ingredient-xhtml-xsl@1" }

[formulas.ingredient-xhtml]
revision = "1"
description = "Present one ingredient record as a self-contained XHTML page."
input = "format/ingredient@1"
output = "catalog:pyxsd-catalog/format/xhtml@1"
```

```xml
<?xml version="1.0" encoding="UTF-8"?>
<xsl:stylesheet version="1.0" xmlns:xsl="http://www.w3.org/1999/XSL/Transform"
  xmlns:e="urn:example:ingredients" xmlns="http://www.w3.org/1999/xhtml"
  exclude-result-prefixes="e">
  <xsl:template match="/e:ingredient">
    <html><head><title><xsl:value-of select="e:name"/></title>
    <style>h1 { color: #146758; }</style></head>
    <body><h1><xsl:value-of select="e:name"/></h1>
    <p><xsl:value-of select="e:quantity"/> <xsl:value-of select="e:unit"/></p></body></html>
  </xsl:template>
</xsl:stylesheet>
```

Save the manifest as `private/catalog.toml`, the stylesheet as
`private/ingredient-xhtml.xsl` (its `sha256` is the digest of the saved
bytes), and this record as `private/ingredient.xml`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<ingredient xmlns="urn:example:ingredients"><name>Flour</name><quantity>500</quantity><unit>g</unit></ingredient>
```

The private formula copies no installed record: its edge references the
installed XHTML node and the built-in XSLT provider by full canonical ID, and
`resolve_formula` checks the ports without an installed provider. Listing and
execution are offline; the manifest-anchored stylesheet is verified against its
digest on read. Asking for PDF without a formula discovers every chain the new
edge unlocks through installed nodes. The shared package edge retains the
ingredient page's inline style alongside the default package stylesheet:

```python
import base64
from pathlib import Path

from pyxsd.catalog import (
    Catalog,
    CatalogResourcePolicy,
    FetchMode,
    FileCatalogSource,
    ResourceCache,
    VerifiedResourceStore,
    resolve_formula,
)
from pyxsd.pipeline import (
    DocumentProvenance,
    FormatRef,
    Pipeline,
    PipelineDocument,
    SourceRef,
    XsltProvider,
)
from pyxsd.providers import ProviderRegistry
from pyxsd.remote import RemoteResourcePolicy
from pyxsd.xdm import XdmDocument

NS = "catalog:pyxsd-catalog"
FORMULA = "catalog:example.ingredients/formula/ingredient-xhtml@1"
catalog = Catalog.discover(sources=[FileCatalogSource("private")])
assert catalog.overrides == {} and str(catalog.get(FORMULA).id) == FORMULA
assert str(resolve_formula(catalog, FORMULA).formula.id) == FORMULA

source = FormatRef(
    "application/xml",
    catalog_id="catalog:example.ingredients/format/ingredient@1",
    representation="xdm-document",
)
xhtml = FormatRef(
    "application/xhtml+xml", catalog_id=f"{NS}/format/xhtml@1", representation="xdm-document"
)
pdf = FormatRef("application/pdf", catalog_id=f"{NS}/format/pdf@1", representation="binary")
providers = ProviderRegistry(catalog=catalog)
providers.register(
    catalog.get("catalog:pyxsd/provider/xslt@1"), XsltProvider
)  # core's built-in provider is bound explicitly
store = VerifiedResourceStore(ResourceCache(".cache"))
policy = CatalogResourcePolicy(
    catalog, RemoteResourcePolicy(), store=store, fetch_mode=FetchMode.OFFLINE
)
pipeline = Pipeline(catalog=catalog, providers=providers, resource_policy=policy)
data = Path("private/ingredient.xml").read_bytes()
document = PipelineDocument(
    (XdmDocument.parse(data),), source, provenance=DocumentProvenance(SourceRef("ingredient.xml"))
)

(listed,) = pipeline.routes(document, xhtml, source=source, formula=FORMULA).available
page = pipeline.run_route(listed, document).final_document
assert page.format == xhtml and "Flour" in page.tree.root_element.string_value
assert "#146758" in page.tree.root_element.string_value

chains = sorted(
    [str(step.transform_id) for step in route.steps]
    for route in pipeline.routes(document, pdf, source=source).available
)
assert chains == [
    [
        "catalog:example.ingredients/transform/ingredient-xhtml@1",
        f"{NS}/transform/xhtml-resources@1",
        f"{NS}/transform/xhtml-pdf@1",
    ],
]
result = pipeline.run_route(pipeline.routes(document, pdf, source=source).available[0], document)
(packaged,) = [
    action.document
    for action in result.actions.values()
    if action.document is not None
    and str(action.document.format.catalog_id) == f"{NS}/format/xhtml-package@1"
]
assert b"#146758" in packaged.resources.get("document.xhtml").read_bytes()
rendered = base64.b64decode(result.final_document.xdm[0].lexical)
assert rendered.startswith(b"%PDF") and b"pyxsd" not in rendered.lower()
Path("out").mkdir(exist_ok=True)
Path("out/ingredient.pdf").write_bytes(rendered)
```

### Local records plus installed records

`Catalog.discover(sources=[...])` appends the installed entry points after the
explicit sources; `discover(sources=[...], installed=False)` reads only the
explicit ones. Each choice applies to that one call and is stored nowhere. Two
sources that define one canonical ID fail with both source identities:
enumeration order, alphabetical order, dependency order, and installation
order never choose a winner, and an installed entry point can never override a
bundled record.

### Replace one record for one project

An exact override replaces the whole definition of one full versioned ID for
one explicit local source. The caller authorizes that ID for that call, the
source must define it, and dependent contracts are rechecked. Installation or
entry-point registration alone never activates a replacement:

```python
from pathlib import Path

from pyxsd.catalog import Catalog, FileCatalogSource

NS = "catalog:pyxsd-catalog"
GOAL = f"{NS}/formula/svg-png@1"
override = Path("private/override")
override.mkdir(exist_ok=True)
(override / "catalog.toml").write_text(
    'catalog_version = 1\nmanifest_id = "example.ingredients/override"\nnamespace = "pyxsd-catalog"\n'
    'manifest_revision = "1"\n\n[formulas."svg-png"]\nrevision = "1"\n'
    'description = "Project-local wording of the PNG goal; ports, profile, and constraints are unchanged."\n'
    'input = "format/svg@1"\noutput = "format/png@1"\nprofile = "profile/svg-tiny-1.2@1"\n'
    'required_bindings = ["svg"]\nguarantees = ["valid-svg"]\n',
    encoding="utf-8",
)
baseline = FileCatalogSource("private")
project = FileCatalogSource(override, overrides=(GOAL,))
catalog = Catalog.discover(sources=[baseline, project])
assert catalog.overrides == {GOAL: str(override / "catalog.toml")}
assert catalog.get(GOAL).description.startswith("Project-local")
other = Catalog.discover(sources=[baseline])
assert other.overrides == {} and other.get(GOAL).description != catalog.get(GOAL).description
```

Exactly one explicit local winner is allowed per ID; competing replacements
and override chains fail closed. The replacement is confined to that
`Catalog` instance, is recorded in lock provenance, and never inherits the
replaced record's supplier grant. A different meaning needs a new record: a
replacement that breaks a dependent contract (for example a transform whose
ports no longer connect, or a schema whose language contradicts its binding)
is a definition error, not a silent reroute. The CLI passes
`--catalog-override FULL_ID` together with `--catalog PATH`, the explicit
source that defines the replacement: `--catalog-override` requires `--catalog`
(a usage error without it), and `--installed-catalogs` only adds the installed
records beside that explicit source. MCP takes the replacement manifest through
`catalog_manifests` with `catalog_overrides`. A second definition of one ID in
another explicit manifest is a conflict, not an override.

### Locks follow the selection

A version-1 lock records the selected formula or profile, the ordered
discovered transforms of the selected route, the selection's records and
resource pins, and each contributing manifest's logical `manifest_id`,
revision, and SHA-256. It never records a provider release, an executable, or
an environment, and there is no implementation field. Pass the same catalog
options to every lock command:

```sh
pyxsd catalog lock create out/svg-pdf.lock.json catalog:pyxsd-catalog/formula/svg-pdf@1 --transform catalog:pyxsd-catalog/transform/svg-xhtml-package@1 --transform catalog:pyxsd-catalog/transform/xhtml-pdf@1 --installed-catalogs --offline --cache-root .cache
pyxsd catalog lock verify out/svg-pdf.lock.json --installed-catalogs --offline --cache-root .cache
```

Python uses `CatalogLock.create(catalog, formula, transforms=[...])`,
`lock.verify(catalog)`, and `lock.update(catalog, resources=views)` with the
current resource views from `Catalog.fetch`; MCP uses `pyxsd_catalog_lock` with
action `create`, `verify`, or `update`, passing `formula`, `transform_ids`,
`lock_json`, and the resource `refs` an update needs. Verification never
rewrites the lock: a changed manifest digest or logical identity, a changed or
removed transform, or a removed override makes it stale and fails closed
(`lock-stale`; exit 3 on the CLI) instead of selecting another route. A
distribution version change is informational, and a manifest that contributes
nothing to the selection changes nothing.

## Entry points

pyxsd discovers the installed manifests, provider factories, and extension
builders through these entry points:

| Group | Name | Value |
| --- | --- | --- |
| `pyxsd.catalog` | `pyxsd-catalog` | `pyxsd_catalog.catalog:source` |
| `pyxsd.providers` | `html5lib` | `pyxsd_catalog.html.adapters.html5lib:provider` |
| `pyxsd.providers` | `markdown-it` | `pyxsd_catalog.commonmark.adapters:provider` |
| `pyxsd.providers` | `pandoc` | `pyxsd_catalog.pandoc.adapters:provider` |
| `pyxsd.providers` | `resvg` | `pyxsd_catalog.svg.adapters.resvg:provider` |
| `pyxsd.providers` | `svg-xhtml` | `pyxsd_catalog.svg.adapters.xhtml:provider` |
| `pyxsd.providers` | `xhtml-resources` | `pyxsd_catalog.xhtml.adapters.resources:provider` |
| `pyxsd.providers` | `weasyprint` | `pyxsd_catalog.xhtml.adapters.weasyprint:provider` |
| `pyxsd.providers` | `xrechnung-reportlab` | `pyxsd_catalog.xrechnung.adapters.reportlab:provider` |
| `pyxsd.bindings` | `pandoc` | `pyxsd_catalog.pandoc.extensions:pandoc_extensions` |
| `pyxsd.bindings` | `svg` | `pyxsd_catalog.svg.extensions:svg_extensions` |
| `pyxsd.bindings` | `svg2` | `pyxsd_catalog.svg.extensions:svg2_extensions` |
| `pyxsd.bindings` | `ubl` | `pyxsd_catalog.ubl.extensions:ubl_extensions` |

The `pyxsd.catalog` factory takes no arguments and returns the recursive
package source for `pyxsd_catalog`; it contains no family list and imports no
family. Provider factories are loaded only when pyxsd probes that provider, and
extension builders only after host authorization. An external distribution
registers its own name in the `pyxsd.catalog` group, either a module whose
immediate `*.toml` children are manifests or a zero-argument factory returning
the same bounded recursive package source. Importing entry-point metadata never
imports a factory. See the [package metadata](pyproject.toml) for the exact
extras and entry-point sets.

## Configure provider launch environment

MCP forwards provider settings only when the operator grants each environment
variable to a canonical installed provider record with the repeatable
`--provider-env PROVIDER_ID=NAME` server option. `NAME` is read from the
server's launch environment and delivered only to that provider in trusted
pipeline execution; clean workers and other providers do not receive it. Each
variable may be granted only once per provider. The catalog providers read:

| Provider record | Settings |
| --- | --- |
| `catalog:pyxsd-catalog/provider/resvg@1` | `PYXSD_RESVG_CLI` for the explicit resvg `0.51.0` executable path, and `PATH` so Linux `bwrap` confinement can be resolved |
| `catalog:pyxsd-catalog/provider/weasyprint@1` | `PYXSD_WEASYPRINT_CLI` for a confinement-ready CLI wrapper, `PYXSD_WEASYPRINT_SANDBOX_PROFILE` for its profile, or `PYXSD_RUNNER_PYTHON` for a prepared runner interpreter |
| `catalog:pyxsd-catalog/provider/xrechnung-reportlab@1` | `PYXSD_RUNNER_PYTHON` for a prepared runner interpreter |

For example, `pyxsd-mcp --execution-backend trusted-local --provider-env
catalog:pyxsd-catalog/provider/resvg@1=PYXSD_RESVG_CLI --provider-env
catalog:pyxsd-catalog/provider/resvg@1=PATH` forwards those two variables to
the resvg provider only. In-process rendering uses the backend extras
installed alongside pyxsd and needs no provider environment grant. Workspace
manifests cannot add or change a grant.

## Release assets

Release assets are assembled from one installed catalog snapshot: the
Python, TOML, and embedded-asset wheel, one deterministic selected-route
content bundle for every structurally eligible route whose closure declares
content, and checksums. Release selection enumerates every candidate core
discovers, keeps only the eligible ones, and lets a malformed record or an
exhausted search budget abort rather than narrow the selection. Component
notices and upstream license files travel with their offline bundles, not with
the wheel. See [Releasing](docs/releasing.md) for the build, verification,
offline import, and manual publication steps, and
`python scripts/generate_route_matrix.py --check` to verify the committed
[route matrix](docs/routes.md) still matches the installed records.

## Compatibility contract

`pyxsd-catalog` 0.1.0 is unreleased. Manifests use `catalog_version = 1` with
a required `manifest_id`; locks use `lock_version = 1`; both readers reject
every other version, and there is no legacy reader. References pin individual
record revisions with `catalog:<namespace>/<kind>/<name>@<revision>`; the
distribution version is informational provenance.

See the [catalog reference](https://pyxsd.knorby.com/catalog.html) and the
[pipeline reference](https://pyxsd.knorby.com/pipelines.html) for the record
model, source loading, verified resources, schema sources, locks, bundles,
routes, and setup reports.

Catalog-owned code and published components are Apache-2.0. The distribution
carries [NOTICE](NOTICE); family and component `SOURCES.md` files record
provenance and upstream terms beside the records and assets they cover.
