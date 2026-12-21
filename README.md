# pyxsd-catalog

`pyxsd-catalog` provides three first-class deliverables for
[pyxsd](https://github.com/knorby/pyxsd):

1. **Schema and resource collections** with versioned identities, verified
   acquisition, and direct schema consumption through supported public
   `pyxsd.Schema` interfaces.
2. **Vocabulary-specific Python operations and extensions** owned by each
   family, reusable by ordinary applications and future binding extensions.
3. **Declarative transformation formulas** with independently selectable
   implementations, including TOML-plus-stylesheet formulas with no Python
   module or wrapper.

The official [TOML manifests](src/pyxsd_catalog/manifests/) include UBL schemas,
an XRechnung validation profile, PDF conversion formulas for XHTML and
XRechnung invoices, verified MusicXML 4.0, BPMN 2.0, CityGML 2.0/GML 3.1.1, and
OpenDRIVE 1.4/1.5/1.7 resources with OASIS mappings, and optional HTML recovery
and Pandoc provider records. The MusicXML, BPMN, CityGML, OpenDRIVE, and
XRechnung example families select pinned records through their `sources.toml`
files. The base distribution has no dependencies of its own; optional tools
belong to extras or external executables and are never installed automatically.

## Product model

Family ownership gives each vocabulary family its manifests, canonical
references, reusable Python operations, concrete tests, and component sources
beside its records. Reusable behavior is written as ordinary Python operations
over the authoritative `pyxsd` document or schema view and ordinary arguments,
using only supported public core interfaces and independent of adapter contexts
and renderer mappings. Providers, adapters, and runners stay thin translation,
transport, and invocation layers for discovery and execution; they delegate to
family operations or declarative transforms and do not own vocabulary
semantics. See [Architecture](docs/architecture.md) and
[AGENTS](AGENTS.md) for the full contract.

- **Schemas and resources:** consumers select a family revision, provision its
  pinned components, and use ordinary supported `pyxsd.Schema` objects directly;
  schema consumption does not require a pipeline.
- **Vocabulary operations:** canonical document interpretation preserves
  structure, order, repetition, and exact lexical values over the authoritative
  bound document. Presentation, report layout, and summary projections remain
  separately named so their choices do not leak into other vocabulary consumers.
- **Declarative formulas:** TOML with a stylesheet or existing-provider resource
  needs no Python module or wrapper. Cross-vocabulary composition, nested
  implementations, typed intermediates, validation gates, explicit
  implementation selection, provider independence, private exact-ID overrides,
  and private local `path=` resources remain first-class.
- **Future extensions:** keep operations delegation-ready. Actual binding-mixin
  and extension-collection mechanics depend on the future core extension
  framework; this catalog does not invent or claim a binding framework.

Cached family schema compilers return shared process-cached `pyxsd.Schema`
instances. A `Schema` must not be parsed concurrently or reentrantly;
applications that parse from multiple threads or tasks request `fresh=True`
or compile separate instances for each concurrent parser.

## Install the candidate

Use Python 3.11–3.15 and a candidate pyxsd wheel built with the catalog,
pipeline, and provider interfaces used here. The public pyxsd 1.5.0 wheel
predates those interfaces. Set `PYXSD_WHEEL` to the candidate wheel file and
run these commands in an isolated environment from this repository:

```sh
uv build
uv pip install "$PYXSD_WHEEL" dist/pyxsd_catalog-0.1.0-py3-none-any.whl
```

The base wheel registers records without importing optional renderers.
Choose `html5lib` for HTML recovery, `reportlab` for direct invoice PDF,
`weasyprint` for XHTML PDF, or `xrechnung` for both invoice renderers.
Pandoc is an external executable. See [Contributing](CONTRIBUTING.md) for
candidate tests and [Architecture](docs/architecture.md) for the API and
provisioning boundaries.

## Provision components and work offline

Official components (stylesheets, grammars, schemas, and other external
payloads) are independently managed downloadable artifacts or offline-bundleable
data packs outside the Python distributions. They carry their own revision,
digest, rights, and notices; private local components remain supported, and
`src/pyxsd_catalog` is reserved for Python and TOML. Licensing evidence for
components stays separate from the Python package metadata and notices; see
[NOTICE](NOTICE).

Discovery, inspection, `pyxsd pipeline routes`, and offline preflight are
side-effect-free and never fetch. Both acquisition modes populate the same
verified store:

- **Ahead-of-time:** fetch pinned resources with `pyxsd catalog fetch` or import
  a verified offline bundle with `pyxsd catalog import`. Later runs work
  offline.
- **On-demand:** an execution or schema operation explicitly authorized for
  on-demand acquisition fetches the missing selected resources once and leaves
  them verified for later offline runs. Acquisition is never implicit, and
  `OFFLINE` execution never fetches.

The catalog-owned component URLs under `raw.githubusercontent.com` and the
external Pandoc validation archive URL are publication gates. Until those
pinned locations are published, provision their verified bytes from a local
component checkout or an offline bundle as shown in the examples below; the
test and pre-publication commands never claim those URLs are live.

Selected dependency scope follows the selected resource closure across runtime
preflight, selected locks, acquisition, and bundles. Selecting one
implementation provisions only its resources and requirements and never
provisions another implementation's resources or requirements. Python extras,
runners, executables, native libraries, and extensions are required only by
the operation, implementation, or mode that uses them.

## Inspect the collection

With both wheels installed, list the official formulas:

```sh
pyxsd catalog list --kind formula
```

Pass a listed formula ID to `pyxsd catalog info` to read its declared setup. Use `pyxsd catalog check` to see which
modes are ready where the formula will run. The check reports missing
prerequisites and setup instructions for the operator.

Both XRechnung invoice-to-PDF implementations use the profile's
`invoice-valid` gate before their first transform. It requires the UBL XSD,
EN 16931, and XRechnung checks to pass. If the invoice fails a required
check, rendering is blocked and the native validation reports remain
available.

## Publish an XHTML article

Compose a package from strict XHTML and a stylesheet, then use the installed
catalog's `xhtml-pdf@2` transform with the `weasyprint` extra. Member paths
belong to the package; the logical URL resolves relative references without
reading a checkout or fetching anything from `pyxsd.invalid`.

```python
from base64 import b64decode
from pathlib import Path

from pyxsd.catalog import Catalog
from pyxsd.formats.xhtml import compose_xhtml, inspect_xhtml_package
from pyxsd.pipeline import (
    DocumentProvenance,
    FormatRef,
    Pipeline,
    PipelineDocument,
    PipelineResource,
    SourceRef,
)

ns = "catalog:pyxsd.official"
source = SourceRef("clouds")
xhtml = PipelineResource.from_bytes(
    "article.xhtml",
    b'<html xmlns="http://www.w3.org/1999/xhtml">'
    b"<head><title>Clouds</title></head>"
    b"<body><h1>A field guide to clouds</h1></body></html>",
    media_type="application/xhtml+xml",
    origin=source,
)
stylesheet = PipelineResource.from_bytes(
    "styles/site.css",
    b"@page { size: 8cm 8cm; margin: 1cm; } h1 { color: #004488; }",
    media_type="text/css",
    origin=source,
)
document = PipelineDocument(
    (xhtml.to_xdm(),),
    FormatRef("application/xhtml+xml", representation="xdm-document"),
    provenance=DocumentProvenance(source),
)
package_format = FormatRef(
    "application/vnd.pyxsd.xhtml-package",
    catalog_id=f"{ns}/format/xhtml-package@2",
    representation="resource-package",
)
package = compose_xhtml(
    document,
    document_uri="articles/clouds/index.xhtml",
    stylesheet=stylesheet,
    output_format=package_format,
)
inspection = inspect_xhtml_package(package)
assert inspection.base_uri == "https://pyxsd.invalid/articles/clouds/index.xhtml"
assert inspection.primary_bytes == inspection.resources.get(inspection.member_path).read_bytes()

pipeline = Pipeline(catalog=Catalog.discover())
result = pipeline.run_transforms(package, [f"{ns}/transform/xhtml-pdf@2"], source=package.format)
Path("article.pdf").write_bytes(b64decode(result.final_document.xdm[0].lexical))
```

To verify the article and both XHTML invoice revisions against candidate
wheels, run this from the catalog repository root. The check installs both
wheels with the `xrechnung` extra in a fresh environment, runs the example,
and fetches the pinned invoice fixtures before running the invoice routes
offline. WeasyPrint's native libraries must be available.

```sh
uv build
PYXSD_CATALOG_WHEEL="$PWD/dist/pyxsd_catalog-0.1.0-py3-none-any.whl" \
  uv run --with "$PYXSD_WHEEL" pytest tests/test_core_wheel_xhtml.py -q
```

## Run the XRechnung invoice formula

With the `xrechnung` extra installed and a provisioned verified cache, list and
run either PDF implementation with the installed CLI. Each selection has one
complete resource closure: the three pinned validation archives are common to
both, the direct ReportLab selection additionally needs the OASIS catalog, and
the XHTML/WeasyPrint selections also need the XSL stylesheet and CSS.

The pinned UBL 2.3 archive is 69,739,001 bytes, larger than both the default
source-byte budget and the default 16 MiB response budget;
`--max-source-bytes 70000000` and `--max-response-bytes 70000000` raise those
budgets for the verified content. The EN 16931 GitHub release redirects to
`https://release-assets.githubusercontent.com`, which must be authorized with
`--allow-origin`; OASIS, KoSIT, and `raw.githubusercontent.com` component URLs
are direct. Fetch the complete ReportLab selection closure into a fresh cache
with:

```sh
pyxsd catalog fetch \
  catalog:pyxsd.official/resource/ubl-invoice-2.3-xsd@2021-06-15 \
  catalog:pyxsd.official/resource/en16931-ubl-validation@validation-1.3.16 \
  catalog:pyxsd.official/resource/xrechnung-ubl-validation@2.6.0 \
  catalog:pyxsd.official/resource/ubl-oasis-catalog@1 \
  --cache-root .cache --allow-network --max-source-bytes 70000000 \
  --max-response-bytes 70000000 \
  --allow-origin https://release-assets.githubusercontent.com
```

The complete XHTML/WeasyPrint selection closure also includes the stylesheet
and CSS:

```sh
pyxsd catalog fetch \
  catalog:pyxsd.official/resource/ubl-invoice-2.3-xsd@2021-06-15 \
  catalog:pyxsd.official/resource/en16931-ubl-validation@validation-1.3.16 \
  catalog:pyxsd.official/resource/xrechnung-ubl-validation@2.6.0 \
  catalog:pyxsd.official/resource/ubl-oasis-catalog@1 \
  catalog:pyxsd.official/resource/ubl-invoice-xhtml-xsl@1 \
  catalog:pyxsd.official/resource/xrechnung-invoice-css@1 \
  --cache-root .cache --allow-network --max-source-bytes 70000000 \
  --max-response-bytes 70000000 \
  --allow-origin https://release-assets.githubusercontent.com
```

The catalog-owned component URLs pin the component publication commit. Until
that commit is published, provision the selected verified component bytes from
a checkout's `components/` directory with the public verified-store API, or
import an offline bundle built for the selection. For the ReportLab selection
provision `ubl-oasis-catalog@1`:

```python
from pathlib import Path

from pyxsd.catalog import Catalog, ResourceCache, ResourceLimits, VerifiedResourceStore
from pyxsd.resource_policy import ResourceData

catalog = Catalog.discover()
store = VerifiedResourceStore(ResourceCache(".cache"), ResourceLimits(source_bytes=70000000))
record = catalog.get("catalog:pyxsd.official/resource/ubl-oasis-catalog@1")
assert record.url is not None
store.put(
    record,
    ResourceData(record.url, Path("components/ubl/catalog.xml").read_bytes()),
    provenance=record.provenance,
)
```

For either XHTML/WeasyPrint selection provision the OASIS catalog, XSL
stylesheet, and CSS:

```python
from pathlib import Path

from pyxsd.catalog import Catalog, ResourceCache, ResourceLimits, VerifiedResourceStore
from pyxsd.resource_policy import ResourceData

catalog = Catalog.discover()
store = VerifiedResourceStore(ResourceCache(".cache"), ResourceLimits(source_bytes=70000000))
for resource_id, relative in (
    ("catalog:pyxsd.official/resource/ubl-oasis-catalog@1", "components/ubl/catalog.xml"),
    (
        "catalog:pyxsd.official/resource/ubl-invoice-xhtml-xsl@1",
        "components/xrechnung/invoice-xhtml.xsl",
    ),
    (
        "catalog:pyxsd.official/resource/xrechnung-invoice-css@1",
        "components/xrechnung/invoice.css",
    ),
):
    record = catalog.get(resource_id)
    assert record.url is not None
    store.put(
        record,
        ResourceData(record.url, Path(relative).read_bytes()),
        provenance=record.provenance,
    )
```

List and run the direct ReportLab route offline with a concrete transform:

```sh
pyxsd pipeline routes invoice.xml \
  --to catalog:pyxsd.official/format/pdf@1 \
  --format catalog:pyxsd.official/format/ubl-invoice@1 \
  --profile catalog:pyxsd.official/profile/xrechnung-invoice@1 \
  --formula catalog:pyxsd.official/formula/xrechnung-invoice-pdf@1 \
  --implementation catalog:pyxsd.official/implementation/xrechnung-reportlab@1 \
  --cache-root .cache --offline --max-source-bytes 70000000 \
  --allow-origin https://release-assets.githubusercontent.com

pyxsd pipeline run invoice.xml \
  --to catalog:pyxsd.official/format/pdf@1 \
  --format catalog:pyxsd.official/format/ubl-invoice@1 \
  --profile catalog:pyxsd.official/profile/xrechnung-invoice@1 \
  --transform catalog:pyxsd.official/transform/xrechnung-reportlab-pdf@1 \
  --cache-root .cache --offline --max-source-bytes 70000000 \
  --allow-origin https://release-assets.githubusercontent.com \
  --output invoice=invoice.pdf
```

List and run the concrete chained XHTML/WeasyPrint route offline from the
XHTML/WeasyPrint cache:

```sh
pyxsd pipeline routes invoice.xml \
  --to catalog:pyxsd.official/format/pdf@1 \
  --format catalog:pyxsd.official/format/ubl-invoice@1 \
  --profile catalog:pyxsd.official/profile/xrechnung-invoice@1 \
  --formula catalog:pyxsd.official/formula/xrechnung-invoice-pdf@1 \
  --implementation catalog:pyxsd.official/implementation/xrechnung-xhtml-weasyprint@1 \
  --cache-root .cache --offline --max-source-bytes 70000000 \
  --allow-origin https://release-assets.githubusercontent.com

pyxsd pipeline run invoice.xml \
  --to catalog:pyxsd.official/format/pdf@1 \
  --format catalog:pyxsd.official/format/ubl-invoice@1 \
  --profile catalog:pyxsd.official/profile/xrechnung-invoice@1 \
  --transform catalog:pyxsd.official/transform/ubl-invoice-xhtml@1 \
  --transform catalog:pyxsd.official/transform/xhtml-resources@1 \
  --transform catalog:pyxsd.official/transform/xhtml-pdf@1 \
  --cache-root .cache --offline --max-source-bytes 70000000 \
  --allow-origin https://release-assets.githubusercontent.com \
  --output invoice=invoice-xhtml.pdf
```

Pass a route ID returned by `pipeline routes` to `pipeline run --route` instead
of repeated `--transform` options when preferred. Offline commands keep the
source budget and origin authorization because cached views reauthorize their
recorded origins.

## HTML recovery

`html5lib.toml` declares format
`catalog:pyxsd.official/format/html@1` (`xdm-document`, media type
`text/html`, extensions `html` and `htm`), provider
`catalog:pyxsd.official/provider/html5lib@adapter-1` (distribution
`pyxsd-catalog`, entry point `html5lib`, capability `parse.html5.xdm`), and
requirement `catalog:pyxsd.official/requirement/html5lib-python@1` (Python
extra `html5lib` on `pyxsd-catalog`, setup remediation naming
`pyxsd-catalog[html5lib]`). Its provider entry point is
`pyxsd_catalog.adapters.html5lib:provider` and its public adapter classes are
`HtmlImportAdapter` and `Html5libProvider`. `HTML_FORMAT` describes the output;
`HtmlImportReport` and `HtmlImportIssue` carry recovery evidence.
`HtmlImportAdapter` (`import.html5.xdm`) imports HTML
text into XHTML-namespaced XDM with parser-version, encoding, and located
recovery evidence. The optional extra installs `html5lib>=1.1`; importing the
catalog package, the adapter module, or either class never imports html5lib
or renderers. Missing or broken html5lib yields an unavailable probe with
remediation naming `pyxsd-catalog[html5lib]` and a `CapabilityUnavailable`
error on import. During recovery, no script is executed. The adapter does
not fetch subresources or validate DTDs. HTML elements use the XHTML namespace; SVG and MathML
elements and XLink attributes retain their own namespaces.

```python
from pyxsd.pipeline import AdapterContext, DocumentProvenance, Occurrence, SourceRef
from pyxsd.xdm import XdmAtomic
from pyxsd_catalog.adapters.html5lib import HtmlImportAdapter

origin = DocumentProvenance(SourceRef("page.html"))
occurrence = Occurrence(
    XdmAtomic.string("<!DOCTYPE html><p>Recovered <b>HTML"),
    "select",
    origin,
    0,
    None,
    None,
)
html_outcome = HtmlImportAdapter().import_occurrence(occurrence, AdapterContext("import"))
assert html_outcome.document.format.media_type == "text/html"
assert html_outcome.document.tree.root_element.name == "{http://www.w3.org/1999/xhtml}html"
assert html_outcome.native.issues
```

```sh
pyxsd catalog show catalog:pyxsd.official/provider/html5lib@adapter-1
pyxsd catalog show catalog:pyxsd.official/requirement/html5lib-python@1
```

## Sandboxed Pandoc conversions

`pandoc.toml` declares format
`catalog:pyxsd.official/format/pandoc-ast@1` (representation `xdm-map`,
media type `application/vnd.pandoc.ast+json`), provider
`catalog:pyxsd.official/provider/pandoc@adapter-1` (distribution
`pyxsd-catalog`, entry point `pandoc`, capability `transform.pandoc`), and
requirement `catalog:pyxsd.official/requirement/pandoc@1` (non-Python
executable `pandoc`, version `>=3`). The provider entry point is
`pyxsd_catalog.adapters.pandoc:provider`; `PandocProvider`, `PandocLimits`,
`PandocImportAdapter`, and `PandocExportAdapter` implement the capability.
`PANDOC_AST_FORMAT` and `PANDOC_XML_AST_FORMAT` describe the JSON and XML
intermediates respectively.
The provider probes explicit absolute `paths["pandoc"]` or `pandoc` on `PATH`
with bounded `--version`, `--list-input-formats`, and `--list-output-formats`
commands, requires Pandoc 3 or later, and supports only explicit `cli`
transport. Import produces a strict JSON Pandoc AST map; export requires a
validated AST and an explicit output format.

| Representation | Output |
| --- | --- |
| `xdm-sequence` or unspecified | One `xs:string` atomic decoded from UTF-8 |
| `binary` | One `xs:base64Binary` atomic |
| `xdm-document` | One parsed `XdmDocument`; XML fragments are rejected |

`application/xhtml+xml` document targets require an `html` root in the XHTML namespace.
Conversions use
only `--sandbox`, `--from=...`, `--to=...`, `-o -`, and optional
`--standalone`, with allowlisted `from`, `to`, `standalone`, `extensions`, and
`limits` settings and bounded `PandocLimits` bytes and time. Filters, Lua,
templates, defaults, includes, `extract-media`, resource paths, URLs, extra arguments, and PDF
or `chunkedhtml` outputs are rejected before a process starts. This manifest
ships no formula or transform of its own, and the catalog never installs
tools or Python extras. The schema-backed Pandoc XML AST formula
`catalog:pyxsd.official/formula/xhtml-docx@2` chains
`catalog:pyxsd.official/transform/xhtml-to-pandoc-ast@2` and
`catalog:pyxsd.official/transform/pandoc-ast-to-docx@2`. The latter writes
`catalog:pyxsd.official/format/docx@1` (`binary`, extension `docx`).
The two steps use the validation grammar from the separately distributed
component archive `catalog:pyxsd.official/resource/pandoc-xml-validation-rnc@2`
(`application/zip`, member `pandoc-xml-validation.rnc`), a derivative of
`catalog:pyxsd.official/resource/pandoc-xml-rnc@3.8`
(`application/relax-ng-compact-syntax`). Both grammar records are licensed
`GPL-2.0-or-later`; their component archives carry upstream attribution,
modification notice, and license text, and are fetched separately instead of
being packaged.
The private project below nests the formula's implementation.

| `PandocLimits` field | Default |
| --- | --- |
| `max_stdin_bytes` | 16 MiB (16,777,216 bytes) |
| `max_stdout_bytes` | 64 MiB (67,108,864 bytes) |
| `max_stderr_bytes` | 1 MiB (1,048,576 bytes) |
| `max_time_seconds` | 30.0 seconds |

To inspect the provider without running a conversion:

```python
from pyxsd.catalog import Catalog
from pyxsd.providers import ProviderRegistry

registry = ProviderRegistry(catalog=Catalog.discover())
probe = registry.probe("catalog:pyxsd.official/provider/pandoc@adapter-1")
if probe.available:
    assert probe.capabilities == {"transform.pandoc"}
    assert probe.observed_version
else:
    assert probe.remediation is not None
    assert "Pandoc 3" in probe.remediation.summary
```

```sh
pyxsd catalog show catalog:pyxsd.official/provider/pandoc@adapter-1
pyxsd catalog show catalog:pyxsd.official/requirement/pandoc@1
```

## Extend the catalog with a private project

An application author keeps the installed official catalog, adds one local
manifest and its stylesheets, and reuses the official XHTML-to-DOCX
implementation. A TOML-plus-stylesheet formula needs no Python module or
wrapper, provider code, fork, or hosted component; its stylesheets are
manifest-anchored `path=` resources. The synthetic project in
[`tests/fixtures/private-ingredient`](tests/fixtures/private-ingredient/catalog.toml)
is the worked example. It declares a private format, two XSLT transforms to
the official `catalog:pyxsd.official/format/xhtml@1`, one formula, and two
implementations. Its standard implementation nests the installed Pandoc
implementation by its full catalog ID:

```toml
catalog_version = 2
namespace = "example.ingredients"
manifest_revision = "1"

[transforms.ingredient-xhtml]
revision = "1"
input = "format/ingredient@1"
output = "catalog:pyxsd.official/format/xhtml@1"
provider = "catalog:pyxsd.official/provider/xslt@builtin-1"
capability = "transform.xslt"
settings = { stylesheet = "resource/ingredient-xhtml-xsl@1" }

[formulas.ingredient-docx]
revision = "1"
input = "format/ingredient@1"
output = "catalog:pyxsd.official/format/docx@1"

[implementations.ingredient-docx-standard]
revision = "1"
formula = "formula/ingredient-docx@1"
steps = ["transform/ingredient-xhtml@1", "catalog:pyxsd.official/implementation/xhtml-docx-pandoc@2"]
modes = [{ transport = "in-process" }]
```

The manifest copies no Pandoc record. The nested
`catalog:pyxsd.official/implementation/xhtml-docx-pandoc@2` brings its two
transforms, the Pandoc XML AST intermediate, its `cli` transport, and
`catalog:pyxsd.official/requirement/pandoc-xml@1`. That intermediate is
`catalog:pyxsd.official/format/pandoc-ast@2`, an XDM document with media type
`application/vnd.pandoc.ast+xml` that each transform validates against the
pinned `.rnc` grammar entry
`catalog:pyxsd.official/resource/pandoc-xml-validation-rnc@2`. The parent
declares a transport only for its own XSLT step and may not restate a
transport or requirement of what it nests. The second implementation,
`ingredient-docx-editorial@1`, differs only in its stylesheet. Both satisfy
the same formula contract, so each is an explicit choice: an available
implementation is never selected for a caller that did not name it.

### Local records plus installed records

A local source supplies the private records. Installed distributions supply
the official ones only when discovery is requested. Each choice applies to
that one call and is stored nowhere.

```python
from pyxsd.catalog import Catalog, FileCatalogSource, resolve_formula

project = FileCatalogSource("tests/fixtures/private-ingredient")
catalog = Catalog.discover(sources=[project], installed=True)
resolved = resolve_formula(catalog, "catalog:example.ingredients/formula/ingredient-docx@1")
assert [str(item.id) for item in resolved.implementations] == [
    "catalog:example.ingredients/implementation/ingredient-docx-editorial@1",
    "catalog:example.ingredients/implementation/ingredient-docx-standard@1",
]
```

Pass `formula` and `implementation` to `Pipeline.routes` to plan one chain
and run the route it returns. The built-in XSLT provider ships inside pyxsd
rather than as an entry point, so it is bound explicitly.

Provision the pinned Pandoc validation grammar into `.cache`. Once the external
component archive is published, this command fetches it through the authorized
GitHub release redirect:

```sh
pyxsd catalog fetch catalog:pyxsd.official/resource/pandoc-xml-validation-rnc@2 \
  --cache-root .cache --allow-network \
  --allow-origin https://release-assets.githubusercontent.com
```

That archive URL is deliberately unpublished until maintainer publication
review; the test suite never treats it as live. In a pre-publication checkout,
provision the verified grammar once from a locally received
`pandoc-xml-validation-rnc-2.zip` with the public store API. This separate step
is only for the unpublished archive; the cached offline example below needs
only `.cache` and no local ZIP:

```python
from pathlib import Path

from pyxsd.catalog import Catalog, ResourceCache, VerifiedResourceStore
from pyxsd.resource_policy import ResourceData

official = Catalog.discover()
store = VerifiedResourceStore(ResourceCache(".cache"))
grammar = official.get("catalog:pyxsd.official/resource/pandoc-xml-validation-rnc@2")
assert grammar.url is not None
store.put(
    grammar,
    ResourceData(
        grammar.url,
        Path("pandoc-xml-validation-rnc-2.zip").read_bytes(),
    ),
    provenance=grammar.provenance,
)
```

With the grammar in the verified cache, the common offline example reads only
`.cache` and authorizes the cached redirect origin:

```python
from base64 import b64decode
from hashlib import sha256
from pathlib import Path

from pyxsd.catalog import (
    CatalogResourcePolicy,
    FetchMode,
    ResourceCache,
    VerifiedResourceStore,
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

providers = ProviderRegistry(catalog=catalog)
providers.register(catalog.get("catalog:pyxsd.official/provider/xslt@builtin-1"), XsltProvider)
store = VerifiedResourceStore(ResourceCache(".cache"))
pipeline = Pipeline(
    catalog=catalog,
    providers=providers,
    resource_policy=CatalogResourcePolicy(
        catalog,
        RemoteResourcePolicy(allowed_origins=("https://release-assets.githubusercontent.com",)),
        store=store,
        fetch_mode=FetchMode.OFFLINE,
    ),
)
data = Path("tests/fixtures/private-ingredient/ingredient.xml").read_bytes()
source = FormatRef(
    "application/xml",
    catalog_id="catalog:example.ingredients/format/ingredient@1",
    representation="xdm-document",
)
target = FormatRef(
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    catalog_id="catalog:pyxsd.official/format/docx@1",
    representation="binary",
)
document = PipelineDocument(
    (XdmDocument.parse(data),),
    source,
    provenance=DocumentProvenance(SourceRef("ingredient.xml", sha256=sha256(data).hexdigest())),
)
(candidate,) = pipeline.routes(
    document,
    target,
    source=source,
    formula="catalog:example.ingredients/formula/ingredient-docx@1",
    implementation="catalog:example.ingredients/implementation/ingredient-docx-standard@1",
).available
result = pipeline.run_route(candidate, document)
Path("ingredient.docx").write_bytes(b64decode(result.final_document.xdm[0].lexical))
```

The CLI lists the same chain under the same two IDs offline from that cache,
authorizing the cached redirect origin as well:

```sh
pyxsd pipeline routes tests/fixtures/private-ingredient/ingredient.xml \
  --to catalog:pyxsd.official/format/docx@1 \
  --format catalog:example.ingredients/format/ingredient@1 \
  --formula catalog:example.ingredients/formula/ingredient-docx@1 \
  --implementation catalog:example.ingredients/implementation/ingredient-docx-standard@1 \
  --catalog tests/fixtures/private-ingredient --installed-catalogs \
  --cache-root .cache --offline \
  --allow-origin https://release-assets.githubusercontent.com
```

Pass one returned ID to `pyxsd pipeline run` with the same options and
`--route ID --output ingredient=ingredient.docx`. Without
`--installed-catalogs` the official records stay out of the catalog and the
private formula does not resolve. Without Pandoc 3.8 or later the route is
listed as blocked with the setup declared by `requirement/pandoc-xml@1`,
`pyxsd catalog check` shows which modes are ready, and nothing is installed or
substituted.

MCP takes the same `formula` and `implementation` IDs on
`pyxsd_pipeline_routes` and `pyxsd_pipeline_run`, with the manifest and its
stylesheets uploaded as workspace files in `catalog_manifests`. Workspace
manifests supply the private records and installed discovery supplies the
official ones. A clean worker lists the route as blocked with the declared
setup and loads no provider; only the enabled `trusted-local` backend runs
the nested Pandoc steps.

### Verify with Pandoc and candidate wheels

The [real Pandoc proof](tests/test_pandoc_integration.py) runs both private
implementations, validates the XML intermediate against the pinned RELAX NG
validation grammar, then checks the DOCX text. It records the Pandoc release,
AST API version, and schema ID and digest. The test checks that Pandoc uses
the XML reader and writer and that no installer runs.

The [wheel proof](tests/test_core_wheel_private_extension.py) installs the
core and catalog candidates into a fresh environment outside the checkout.
It runs the Python example, the CLI, and trusted-local MCP against the same
records, verifies their DOCX output, and checks that a second project without
the local source cannot resolve the private formula.

From the repository root, with Pandoc 3.8 or later on `PATH`:

```sh
PYXSD_REQUIRE_PANDOC=1 uv run --with "$PYXSD_WHEEL" pytest tests/test_pandoc_integration.py -q
uv build
PYXSD_CATALOG_WHEEL="$PWD/dist/pyxsd_catalog-0.1.0-py3-none-any.whl" \
  uv run --with "$PYXSD_WHEEL" pytest tests/test_core_wheel_private_extension.py -q
```

### Replace one record for one project

An exact override replaces the whole definition of one full versioned ID for
one explicit source. The caller authorizes that ID for that call, the source
must define it, and an installed source can never override.

```python
from pyxsd.catalog import Catalog, FileCatalogSource

transform = "catalog:example.ingredients/transform/ingredient-xhtml@1"
baseline = FileCatalogSource("tests/fixtures/private-ingredient")
project = FileCatalogSource("tests/fixtures/private-ingredient-override", overrides=(transform,))
catalog = Catalog.discover(sources=[baseline, project], installed=True)
assert catalog.get(transform).provenance.source_id == (
    "tests/fixtures/private-ingredient-override/catalog.toml"
)
```

`catalog.overrides` names the winning manifest of each overridden ID. The
replacement keeps the ports, provider, and capability of the step, so every
implementation that nests it resolves again against the project's stylesheet.
A different meaning needs a new formula: the chain check rejects a step that
no longer connects.

On the CLI and in MCP the explicit manifests form one source, so the baseline
there has to come from an installed distribution, such as an internal
`ingredient-catalog` release. A second definition of one ID in another
explicit manifest is a conflict, not an override. With that baseline
installed, one invocation opts in, and the next invocation without the option
sees the baseline again:

```sh
pyxsd catalog show catalog:example.ingredients/transform/ingredient-xhtml@1 \
  --catalog tests/fixtures/private-ingredient-override/catalog.toml \
  --installed-catalogs \
  --catalog-override catalog:example.ingredients/transform/ingredient-xhtml@1
```

MCP takes the same ID in `catalog_overrides` beside `catalog_manifests`.
Without the option or the field, the two definitions are reported as
competing. Another project that uses the same installed distributions is
untouched, and an override of one revision never extends to the next.

### Locks follow the selection

A lock records the formula, an optional implementation, and the selection's
records, steps, formula-declared resources, and contributing manifests.
It never records a provider release, an executable, or an environment.
Pass the same catalog options to every lock command:

```sh
pyxsd catalog lock create ingredient.lock.json \
  catalog:example.ingredients/formula/ingredient-docx@1 \
  --implementation catalog:example.ingredients/implementation/ingredient-docx-standard@1 \
  --catalog tests/fixtures/private-ingredient --installed-catalogs

pyxsd catalog lock verify ingredient.lock.json \
  --catalog tests/fixtures/private-ingredient --installed-catalogs
```

Python uses `CatalogLock.create(catalog, formula, implementation=...)`,
`lock.verify(catalog)`, and `lock.update(catalog, resources=views)` with the
current resource views from `Catalog.fetch`. MCP uses `pyxsd_catalog_lock`
with action `create`, `verify`, or `update`, passing `formula`,
`implementation`, `lock_json`, and the resource `refs` an update needs. All
three record the same lock for the same selection and manifest identities.
Lock verification checks the resource records in that selection. Resources
named only by transform settings, including stylesheets in nested
implementations, belong to the selected resource closure just as
formula-declared resources do; runtime preflight, selected locks, acquisition,
and bundles resolve that same selected resource closure.

Verification never rewrites the lock:

- A new distribution version of a contributing manifest is informational.
  `verify` reports the `distribution_version` change and `update` records it.
- Changed bytes or `manifest_revision` of a contributing manifest, a changed
  record (including a formula-declared resource record), reordered steps, a
  removed override, or a removed implementation makes the lock stale
  (`lock-stale`; exit 3 on the CLI). Review the change, then run
  `pyxsd catalog lock update LOCK REF...` or the matching Python and MCP
  calls. An update keeps the locked formula and
  implementation: it never selects another implementation, and a lock whose
  implementation is gone cannot be updated.
- A manifest that contributes nothing to the selection is not recorded and
  changes nothing.

Lock the selected implementation to stay independent of later alternatives. A
lock without an implementation spans every implementation, so adding one is a
reported change. Adding an alternative in a new manifest leaves a locked
implementation untouched; editing a manifest the lock recorded changes that
manifest's recorded digest, as any edit does.

## Entry points

pyxsd discovers the installed manifests through this entry point:

- group: `pyxsd.catalog`
- name: `official`
- value: `pyxsd_catalog.manifests`

The value names the package that holds the manifests; every immediate `*.toml`
resource in that package is one manifest.

The `pyxsd.providers` group registers adapter factories separately. pyxsd
loads the relevant factory when it probes that provider. See the
[package metadata](pyproject.toml) for available extras and the formula's
setup report for the requirements of the selected implementation.

## Configure provider launch environment

MCP forwards provider settings only when the operator grants each environment
variable to a canonical installed provider record with the repeatable
`--provider-env PROVIDER_ID=NAME` server option. `NAME` is read from the
server's launch environment and delivered only to that provider in trusted
pipeline execution; clean workers and other providers do not receive it. Repeat
the option for the same `PROVIDER_ID` to grant that provider several variables;
each variable may be granted only once per provider.

The catalog providers use these settings:

- `catalog:pyxsd.official/provider/weasyprint@adapter-1`:
  `PYXSD_RUNNER_PYTHON` for a prepared Python runner, or
  `PYXSD_WEASYPRINT_CLI` for a confinement-ready CLI wrapper, optionally with
  `PYXSD_WEASYPRINT_SANDBOX_PROFILE`.
- `catalog:pyxsd.official/provider/xrechnung-reportlab@adapter-1`:
  `PYXSD_RUNNER_PYTHON` for a prepared Python runner.

For example, to use one prepared Python environment for both providers:

```bash
PYXSD_RUNNER_PYTHON=/path/to/prepared/python \
pyxsd-mcp --execution-backend trusted-local \
  --provider-env catalog:pyxsd.official/provider/weasyprint@adapter-1=PYXSD_RUNNER_PYTHON \
  --provider-env catalog:pyxsd.official/provider/xrechnung-reportlab@adapter-1=PYXSD_RUNNER_PYTHON
```

The WeasyPrint CLI transport can receive several settings at once:

```bash
PYXSD_WEASYPRINT_CLI=/path/to/weasyprint-wrapper \
PYXSD_WEASYPRINT_SANDBOX_PROFILE=/path/to/profile.sb \
pyxsd-mcp --execution-backend trusted-local \
  --provider-env catalog:pyxsd.official/provider/weasyprint@adapter-1=PYXSD_WEASYPRINT_CLI \
  --provider-env catalog:pyxsd.official/provider/weasyprint@adapter-1=PYXSD_WEASYPRINT_SANDBOX_PROFILE
```

In-process rendering uses the catalog extras installed alongside the candidate
core with its `mcp` extra and needs no provider environment grant. The WeasyPrint CLI transport also
requires the configured executable to be available through `PYXSD_WEASYPRINT_CLI`
or the executor `PATH`; grant `PYXSD_WEASYPRINT_CLI` or `PATH` to that provider.

## Release assets

Release assets are built from one installed catalog snapshot. The same-tag
wheel is a Python and TOML-only package that does not embed `release.json`.
The standalone strict version-1 `release.json` release asset maps each formula
to exactly one default selected bundle, the first resolved implementation with
declared content. `pyxsd catalog import <selected bundle>` is the supported
install path today; package-based `pyxsd catalog install` discovery is blocked
because the wheel embeds no release index. Both package-based release discovery
and the actual release-host redirect gate are blocked. Each selected
implementation with declared content has its own deterministic bundle and
matching selected lock; the ReportLab invoice bundle excludes XSL, CSS, and
WeasyPrint-only content, and XHTML/WeasyPrint bundles include those nested
implementation resources. The rich
`release-index.json` uses schema version 2, is keyed by selected implementation
ID, includes `implementation`, and lists every default and alternative
selection for explicit manual installation, along with the tested core range
`>=1.6.0,<1.7`, manifest/provider compatibility, exact record and resource
identities, asset names, SHA-256 digests, and NOTICE digests; the standalone
`release.json` projection remains strict version 1.
Component notices and upstream license files travel with their offline bundles,
not the wheel. Released pyxsd `1.5.0` is excluded because it predates the
required interfaces. See [Releasing](docs/releasing.md) for deterministic
build, verification, offline import, manual tag/publish commands, the external
Pandoc component publication gate, and the blocked package-based discovery and
release-host redirect gates.

## Compatibility contract

`catalog_version`, `namespace`, and `manifest_revision` in each manifest are
the compatibility contract. References can pin individual record revisions
using `catalog:<namespace>/<kind>/<name>@<revision>`. The distribution
version is informational provenance.

See the [catalog reference](https://pyxsd.knorby.com/catalog.html) for the
catalog model, source loading, verified resources, locks, and bundles.

Catalog-owned code and published components are Apache-2.0. See
[NOTICE](NOTICE) for component provenance and upstream terms; the external
Pandoc grammar component archive carries its upstream attribution,
modification notice, and license text.
