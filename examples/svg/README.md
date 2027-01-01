# SVG Tiny 1.2 geometry, validation, and publication

This family opens one self-contained SVG Tiny 1.2 drawing through the
installed `pyxsd-catalog` records, validates it, inspects geometry and additive
checks, edits and revalidates, and publishes the same validated drawing to PNG
and PDF through discovered routes. Everything except the two explicit
acquisition steps runs **offline** against a verified local store: the
`download_sources.py` command below, and the MCP block's explicit
`pyxsd_catalog_fetch(allow_network=True)` call (which fetches into the server
session's own verified catalog cache). None of these steps registers global
classes, downloads implicitly, installs a renderer, or puts a renderer brand or
generator comment in an output file.

The versioned inputs live beside this file: [`drawing.svg`](drawing.svg)
(nested groups, repeated rectangles, a circle and an ellipse) and
[`sources.toml`](sources.toml) (canonical resource pins). The
[SVG family source notice](../../src/pyxsd_catalog/svg/SOURCES.md) covers W3C
provenance and redistribution terms.

## Records and ownership

The SVG family in `pyxsd_catalog.svg` owns the declarative grammar record, the
geometry functions and mixins, reference analysis, and additive rules. Its thin
adapters only translate and transport for publication. Its `Extensions` builder
is registered under the `pyxsd.bindings` entry-point group as `svg`
(`pyxsd_catalog.svg.extensions:svg_extensions`) and indexed as collection
`pyxsd-catalog:svg@1`.

| Role | Full catalog identity |
| --- | --- |
| Format | `catalog:pyxsd-catalog/format/svg@1` (`image/svg+xml`, `xdm-document`) |
| Verified archive | `catalog:pyxsd-catalog/resource/svg-tiny-1.2@2008-12-22` |
| Schema | `catalog:pyxsd-catalog/schema/svg-tiny-1.2@1` (RELAX NG from the dated W3C archive; `extensions = "declared"`) |
| Shared validation profile | `catalog:pyxsd-catalog/profile/svg-tiny-1.2@1` (gate `svg-valid` on `svg-rng`, binding `svg`) |
| PNG goal | `catalog:pyxsd-catalog/formula/svg-png@1` (one atomic edge, `transform/svg-png-resvg@1`, provider `provider/resvg@1`, capability `render.svg.png`, requirement `requirement/resvg-cli@1`: `resvg` `>=0.51.0,<0.52`) |
| PNG format | `catalog:pyxsd-catalog/format/png@1` (`image/png`, `binary`) |
| PDF goal | `catalog:pyxsd-catalog/formula/svg-pdf@1` (discovered chain: `transform/svg-xhtml-package@1` into `catalog:pyxsd-catalog/format/xhtml-package@1`, then the shared `transform/xhtml-pdf@1`; no chain is authored) |
| PDF output | `catalog:pyxsd-catalog/format/pdf@1` (`application/pdf`), WeasyPrint `>=70,<71` extra or CLI/runner requirements |

The Tiny collection exposes `as_path`, `total_length`, `point_at_length`,
`local_bounds`, `contains_point`, and `path_data` on `path`, `line`, `polyline`,
`polygon`, `rect`, `circle`, and `ellipse`. The last three also expose `area`.
Tiny has additive
checks `negative-dimensions` (lexical) and `circular-use` (local `use` cycles).
The latter uses `pyxsd.xlink` to follow `xlink:href` on SVG Tiny `use` elements
against unqualified `id` attributes. The SVG rule assigns severity and guidance
to the resulting cycle and reference evidence.

For SVG 2 geometry, select `pyxsd-catalog:svg2@1` on `format/svg@1`, or use
the `svg2_extensions()` builder directly. This interprets lexical XML without
the Tiny grammar or its rules. For example:

```python
from pyxsd.schemaless import parse_xml
from pyxsd_catalog.svg import svg2_extensions

doc = parse_xml(
    b'<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0 H10 M100 0 H110"/></svg>',
    extensions=svg2_extensions(),
)
path = doc.root.children[0]
assert path.total_length() == 20
assert path.point_at_length(11) == (101, 0)
```

Normalized `path_data()` uses SVG 2 syntax, even when derived from a Tiny
shape. It leaves the original attributes untouched. Local bounds exclude
stroke, transforms, clipping, and layout; empty shapes have no bounds.
Neither check changes the base RELAX NG report (`doc.report`), and neither is a
full SVG conformance claim. Geometry reads local user units before stroke,
paint, clipping, transforms, or animation.

### Limits and tested versions

- Static publication subset: positive unitless or `px` root `width`/`height`
  up to `16384`, `viewBox` extent at most `16384`, at most `20,000` elements,
  `50,000` expanded local `use` nodes, `16 MiB` serialized SVG, and only the
  allowlisted self-contained SVG elements and attributes (scripts, event
  handlers, external images/links, CSS `style` attributes, external or
  unresolved references, and non-local paint servers are rejected, never
  stripped). Local `use` cycles are refused at the static boundary even in
  `report` or `off` policy.
- PNG: `resvg` CLI `>=0.51.0,<0.52` (CI tests `0.51.0`, verified by SHA-256).
  `resvg` runs confined (`sandbox-exec` on macOS, `bubblewrap`/`bwrap` on
  Linux), `--skip-system-fonts`, bounded output bytes and time (`30 s` default),
  pixel budget `16,777,216` (`16 MP`), max dimension `16384`, max aspect ratio
  `1000`, input/output byte caps (`16 MiB` / `64 MiB` defaults). Its executable
  is never installed at runtime and it is never a fallback for PDF.
- PDF: WeasyPrint `>=70,<71` (tested with `70.0` and native Pango/HarfBuzz
  libraries), composing `format/xhtml-package@1` with a page-local `print.css`
  sized to the drawing viewport so the figure fits one page at exact aspect
  ratio. WeasyPrint error logs on failed SVG loads/draws are promoted to
  conversion failures so a blank PDF is not reported as success.
- Setup: install the candidate `pyxsd` wheel (`[mcp,bundles]` for MCP and
  bundle tests) and the `pyxsd-catalog` wheel with `[weasyprint]` for PDF, and
  provision `resvg` `>=0.51.0,<0.52` on `PATH` or via absolute `PYXSD_RESVG_CLI`
  (explicit path wins over `PATH`). `PYXSD_WEASYPRINT_CLI` similarly selects a
  WeasyPrint CLI. PDF raster checks in tests use `pypdfium2` (test/dev only,
  never in wheel extras) and `pypdf` (page/metadata checks only).

## Setup and verified offline reuse

All commands below run from a directory containing a copy of `examples/svg/`
(such as this repository's root, or a scratch copy in a test), with `python` and
`pyxsd` from an isolated environment that has the candidate wheels installed
non-editable.

1. Discover metadata before downloading anything. This block works on an
   empty `.cache`, loads no geometry factory, and probes no renderer:

```sh
pyxsd catalog show catalog:pyxsd-catalog/schema/svg-tiny-1.2@1 --installed-catalogs --json
pyxsd operations describe --target catalog:pyxsd-catalog/schema/svg-tiny-1.2@1 --installed-catalogs --json
```

2. Explicitly acquire the pinned W3C archive once through the public schema
   source (`download_sources.py` checks `sources.toml` against the installed
   catalog record, then calls `Catalog.schema_source(...).fetch()`). Only
   `https://www.w3.org/TR/2008/REC-SVGTiny12-20081222/REC-SVGTiny12-20081222.zip`
   is fetched into `.cache`. The W3C archive is not bundled in the Python wheel,
   source distribution, or repository; an explicitly built selected-route
   content bundle carries the complete archive with its license/NOTICE evidence
   (see the [SVG family source notice](../../src/pyxsd_catalog/svg/SOURCES.md)):

```sh
python -I examples/svg/download_sources.py --cache-root .cache
```

3. Schema-only use in Python: inspect the declarative record without I/O, reuse
   the verified bytes, and compile offline. `compile()` is grammar-only by
   default; `extensions="declared"` opts into the family collection and needs
   an explicit host grant:

```python
import tomllib
from pathlib import Path

from pyxsd.catalog import Catalog, ExtensionGrant

pins = tomllib.loads(Path("examples/svg/sources.toml").read_text(encoding="utf-8"))["svg-schema"]
catalog = Catalog.discover()
source = catalog.schema_source(pins["schema"], cache_root=".cache")
assert [str(record.id) for record in source.closure] == [pins["resource"]]
views = source.fetch()  # explicit; reuses verified bytes without network access
assert views[0].source_digest == pins["sha256"]
schema = source.compile()  # offline, grammar-only, process-cached
document = schema.parse(Path("examples/svg/drawing.svg"))
assert document.validation.base_valid and document.validation.status == "disabled"
base = Catalog.discover()
grant = ExtensionGrant(
    base, "pyxsd-catalog:svg@1", entry_point_value="pyxsd_catalog.svg.extensions:svg_extensions"
)
granted = Catalog.discover(extension_grants=(grant,))
family = granted.schema_source(pins["schema"], cache_root=".cache").compile(
    extensions="declared", fresh=True
)
plate = (
    family.parse(Path("examples/svg/drawing.svg"))
    .view_at(
        "/{http://www.w3.org/2000/svg}svg[1]/{http://www.w3.org/2000/svg}g[1]/{http://www.w3.org/2000/svg}rect[1]"
    )
    .node
)
assert plate.area() == 1280.0 and not hasattr(document.root.children[2], "area")
```

4. Reuse `.cache` offline for geometry-only work with the catalog collection
   opted out (`--extension-validation off --operations off` selects
   `extension_policy="off"`): no mixin and no rule runner are bound, `area()`
   methods are absent, and the pure `svg.rectangle_*`/`circle_*`/`ellipse_*`
   functions still compute bounds, area, and closed containment:

```sh
python -I examples/svg/inspect_shapes.py --cache-root .cache --extension-validation off --operations off
```

5. Trusted report mode (the family default policy: operations `auto`, rule
   checks `report`). `--trust-svg` is the explicit host grant; the grammar
   verdict is unchanged by extra findings, and geometry uses the stable direct
   RELAX NG routes where available:

```sh
python -I examples/svg/inspect_shapes.py --cache-root .cache --extension-validation report --trust-svg
```

6. Enforced checks (`--extension-validation enforce`): error-severity rule
   findings fail `effective_valid`. On the clean acyclic `drawing.svg` the
   document passes both grammar and rules; the `cycle` section of the JSON
   shows the grammar-valid `use` cycle separately, and `--write-cycle` also
   writes that cycle drawing for the CLI steps below:

```sh
python -I examples/svg/inspect_shapes.py --cache-root .cache --extension-validation enforce --trust-svg --write-cycle out/cycle.svg
```

7. Validate the cycle through the installed catalog schema in `report`,
   `enforce`, and standards-only `off` policies. Host trust is explicit via
   `--trust-extension COLLECTION=ENTRY_POINT`; `--operations off
   --extension-validation off` needs no grant and imports no supplier:

```sh
pyxsd validate out/cycle.svg --target catalog:pyxsd-catalog/schema/svg-tiny-1.2@1 --installed-catalogs --offline --cache-root .cache --extension-validation report --operations auto --trust-extension pyxsd-catalog:svg@1=pyxsd_catalog.svg.extensions:svg_extensions --json
```

```sh
pyxsd validate out/cycle.svg --target catalog:pyxsd-catalog/schema/svg-tiny-1.2@1 --installed-catalogs --offline --cache-root .cache --extension-validation enforce --operations auto --trust-extension pyxsd-catalog:svg@1=pyxsd_catalog.svg.extensions:svg_extensions --json
```

```sh
pyxsd validate out/cycle.svg --target catalog:pyxsd-catalog/schema/svg-tiny-1.2@1 --installed-catalogs --offline --cache-root .cache --extension-validation off --operations off --json
```

   Add `--strict` to exit `1` when `effective_valid` is `false` (without
   `--strict`, the command exits `0` after reporting the structured verdict).
   `report` findings live outside user XML (`phase: "extension"`) with an exact
   `location` (on `xlink:href`), `related_locations`, `details.chain`
   (`["#a", "#b", "#a"]`), `details.link` (SVG Tiny 1.2 section 5.6), and
   `details.guidance` ("Change one reference so it no longer points back to
   its containing group.").

8. Create and verify version-1 locks offline. A lock pins the formula and the
   ordered discovered transforms of the selected route, each contributing
   manifest's logical `manifest_id` and digest, and the selected resource
   closure. The PNG lock names `resvg-cli` and never WeasyPrint; the PDF lock
   never names `resvg-cli` or the PNG format:

```sh
mkdir -p out
pyxsd catalog lock create out/svg-png.lock.json catalog:pyxsd-catalog/formula/svg-png@1 --transform catalog:pyxsd-catalog/transform/svg-png-resvg@1 --installed-catalogs --offline --cache-root .cache
pyxsd catalog lock create out/svg-pdf.lock.json catalog:pyxsd-catalog/formula/svg-pdf@1 --transform catalog:pyxsd-catalog/transform/svg-xhtml-package@1 --transform catalog:pyxsd-catalog/transform/xhtml-pdf@1 --installed-catalogs --offline --cache-root .cache
pyxsd catalog lock verify out/svg-png.lock.json --installed-catalogs --offline --cache-root .cache
pyxsd catalog lock verify out/svg-pdf.lock.json --installed-catalogs --offline --cache-root .cache
```

   Locks record selection identity, never permission: `CatalogLock.create`
   with an `ExtensionPolicy` records the policy scope, and verification
   requires the same `extension_policy` and host grant.

## Discovered routes and explicit selection

Compile the shared validation profile offline from `.cache` (no renderer is
needed for profile compilation or profile-only validation):

```sh
pyxsd pipeline compile examples/svg/drawing.svg --profile catalog:pyxsd-catalog/profile/svg-tiny-1.2@1 --installed-catalogs --cache-root .cache --offline --allow-origin https://www.w3.org --extension-validation off --operations off --json
```

List the routes for PNG, then run one selected route by its returned ID to an
explicit output path. The formula names only the goal; `routes` lists every
satisfying candidate with its `steps` (discovered transform IDs), `gates`,
`step_transports`, and any blocked remediation, and never executes a
transform:

```sh
PNG_ROUTE=$(pyxsd pipeline routes examples/svg/drawing.svg --format catalog:pyxsd-catalog/format/svg@1 --to catalog:pyxsd-catalog/format/png@1 --formula catalog:pyxsd-catalog/formula/svg-png@1 --installed-catalogs --cache-root .cache --offline --allow-origin https://www.w3.org --extension-validation off --operations off --json | python -I -c "import json,sys; print(json.load(sys.stdin)['available'][0]['id'])")
pyxsd pipeline run examples/svg/drawing.svg --format catalog:pyxsd-catalog/format/svg@1 --to catalog:pyxsd-catalog/format/png@1 --formula catalog:pyxsd-catalog/formula/svg-png@1 --installed-catalogs --cache-root .cache --offline --allow-origin https://www.w3.org --extension-validation off --operations off --route "$PNG_ROUTE" --output png=out/cli-drawing.png --json
```

Run the independent PDF goal offline to PDF without touching `resvg` or
requesting PNG. Its only candidate is the discovered two-edge chain through
the shared XHTML package node:

```sh
PDF_ROUTE=$(pyxsd pipeline routes examples/svg/drawing.svg --format catalog:pyxsd-catalog/format/svg@1 --to catalog:pyxsd-catalog/format/pdf@1 --formula catalog:pyxsd-catalog/formula/svg-pdf@1 --installed-catalogs --cache-root .cache --offline --allow-origin https://www.w3.org --extension-validation off --operations off --json | python -I -c "import json,sys; print(json.load(sys.stdin)['available'][0]['id'])")
pyxsd pipeline run examples/svg/drawing.svg --format catalog:pyxsd-catalog/format/svg@1 --to catalog:pyxsd-catalog/format/pdf@1 --formula catalog:pyxsd-catalog/formula/svg-pdf@1 --installed-catalogs --cache-root .cache --offline --allow-origin https://www.w3.org --extension-validation off --operations off --route "$PDF_ROUTE" --output pdf=out/cli-drawing.pdf --json
```

On a failed gate `pyxsd pipeline run` exits `1` with `outputs: []` and writes
no destination file. Missing `resvg` blocks only the PNG route with the
`requirement/resvg-cli@1` setup summary; missing WeasyPrint blocks only the PDF
route. Neither failure falls back to another renderer or a different output
format, and no setup command is ever executed.

## Direct calls and batch geometry through the CLI

Call the published batch `contains_point` on the two repeated rectangles inside
the nested `inner` group with `x=10, y=50` (ordered results `[true, false]` and
one-based sibling indices `[1, 2]` in `location.path`):

```sh
pyxsd operations call examples/svg/drawing.svg --target catalog:pyxsd-catalog/schema/svg-tiny-1.2@1 --installed-catalogs --offline --cache-root .cache --select "/{http://www.w3.org/2000/svg}svg/{http://www.w3.org/2000/svg}g/{http://www.w3.org/2000/svg}g/{http://www.w3.org/2000/svg}rect" --many --operation pyxsd-catalog:svg@1#operation:direct:contains_point --arg x=10 --arg y=50 --trust-extension pyxsd-catalog:svg@1=pyxsd_catalog.svg.extensions:svg_extensions --json
```

In Python, `render.py` performs the same offline `Pipeline.routes` +
`Pipeline.run_route` flow and writes the output only on `Validity.VALID` through
the public `BinaryFileSink` (PNG `image/png` or PDF `application/pdf`). Its
summary names the discovered `transform_ids` and per-step transports:

```sh
python -I examples/svg/render.py --job png --input examples/svg/drawing.svg --cache-root .cache --output out/render-drawing.png
```

```sh
python -I examples/svg/render.py --job pdf --input examples/svg/drawing.svg --cache-root .cache --output out/render-drawing.pdf
```

## MCP routes, execution, and retained artifact reads

MCP is a consumer of the same catalog and pipeline, never a second job runner:
the client calls `pyxsd_pipeline_routes` and then `pyxsd_pipeline_run` with the
returned `route_id`, and reads the retained binary artifact back with
`pyxsd_read_artifact`. Renderer routes appear under `blocked` in a clean
worker's read-only route list with their setup remediation; they run through the
operator-enabled `trusted-local` backend under the same `route_id`. With
`--execution-backend disabled` the server refuses external runs with a
structured `route-blocked` fault and retains no artifact; it never falls back
to or retries through a trusted executor.

Host grants are launch-only `--trust-extension` flags (never tool arguments).
Renderer environment variables reach a provider only when the operator grants
them with `--provider-env PROVIDER_ID=ENV_NAME`:

```python
import asyncio
import base64
import hashlib
import json
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

NS = "catalog:pyxsd-catalog"
RESVG_PROVIDER = f"{NS}/provider/resvg@1"
WEASY_PROVIDER = f"{NS}/provider/weasyprint@1"
JOBS = {
    "png": (f"{NS}/format/png@1", f"{NS}/formula/svg-png@1"),
    "pdf": (f"{NS}/format/pdf@1", f"{NS}/formula/svg-pdf@1"),
}


async def main():
    server_env = {
        key: value
        for key, value in os.environ.items()
        if key not in {"PYTHONPATH", "PYTHONHOME", "UV_CONSTRAINT"}
    }
    args = [
        "-I",
        "-m",
        "pyxsd.mcp",
        "--no-persist",
        "--execution-backend",
        "trusted-local",
        "--provider-env",
        f"{RESVG_PROVIDER}=PYXSD_RESVG_CLI",
        "--provider-env",
        f"{RESVG_PROVIDER}=PATH",
        "--provider-env",
        f"{WEASY_PROVIDER}=PATH",
    ]
    params = StdioServerParameters(command=sys.executable, args=args, env=server_env)
    async with stdio_client(params) as (read, write), ClientSession(read, write) as client:
        await client.initialize()
        created = (
            await client.call_tool("pyxsd_manage_workspace", {"action": "create"})
        ).structured_content
        workspace = created["data"]["id"]
        drawing = Path("examples/svg/drawing.svg").read_text(encoding="utf-8")
        await client.call_tool(
            "pyxsd_put_files",
            {"workspace_id": workspace, "files": [{"path": "drawing.svg", "text": drawing}]},
        )
        # Explicit acquisition is the only step that may use the network.
        fetched = await client.call_tool(
            "pyxsd_catalog_fetch",
            {
                "workspace_id": workspace,
                "refs": [f"{NS}/resource/svg-tiny-1.2@2008-12-22"],
                "allow_network": True,
            },
        )
        assert fetched.is_error is False, fetched.structured_content
        summary = {}
        for job, (target, formula) in JOBS.items():
            request = {
                "workspace_id": workspace,
                "document": {"path": "drawing.svg"},
                "source_format": f"{NS}/format/svg@1",
                "target_format": target,
                "formula": formula,
                "extension_validation": "off",
                "operations": "off",
            }
            listed = (await client.call_tool("pyxsd_pipeline_routes", request)).structured_content
            routes = listed["data"]["routes"]
            candidates = [
                c for c in routes["available"] + routes["blocked"] if c["formula_id"] == formula
            ]
            (route,) = candidates
            assert [step["transform_id"] for step in route["steps"]]
            ran = await client.call_tool(
                "pyxsd_pipeline_run",
                {**request, "route_id": route["id"], "outputs": [f"drawing.{job}"]},
            )
            assert ran.is_error is False, ran.structured_content
            artifact = ran.structured_content["artifacts"][0]
            read_back = (
                await client.call_tool("pyxsd_read_artifact", {"artifact_id": artifact["id"]})
            ).structured_content
            payload = base64.b64decode(read_back["data"]["data"])
            assert hashlib.sha256(payload).hexdigest() == artifact["digest"]
            out_path = Path("out") / f"mcp-drawing.{job}"
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(payload)
            provenance = ran.structured_content["data"]["result"]["provenance"]
            summary[job] = {
                "artifact_id": artifact["id"],
                "media_type": artifact["media_type"],
                "route_id": provenance["route_id"],
                "transform_ids": provenance["transform_ids"],
                "step_transports": provenance["step_transports"],
                "sha256": artifact["digest"],
                "path": str(out_path),
            }
        print(json.dumps(summary, sort_keys=True))


asyncio.run(main())
```

To inspect advertised operations before any grammar fetch or provider
execution, call `pyxsd_describe_operations` with `target` set to
`catalog:pyxsd-catalog/schema/svg-tiny-1.2@1` (metadata-only, no `document`).
To call published operations on selected occurrences, pass `operation_id`,
`document`, `select` (Clark path; omit index segments to match many and pass
`many: true`), and structured `arguments` to `pyxsd_call_operation` on a server
launched with `--execution-backend trusted-local` and `--trust-extension`.

### Additive validation findings and MCP explanation

`pyxsd_validate_document` with `target` and `extension_validation` returns
`valid`, `base_valid`, `rules_valid`, `effective_valid`, and an `extension`
summary (`status`, `counts`, `issues` page, `report` artifact reference when
nonempty). Rule findings are retained in `extension.report` even when `report`
mode keeps `effective_valid: true` and the base `report` is `null`. After
`pyxsd_manage_workspace` `action: "release"`, `pyxsd_explain_issue` with `code`,
`report`, and the global `issue_index` (`extension.offset` plus page position)
returns the retained finding, its `guidance`, spec `link`, `locations`, and a
`query` location address without reloading suppliers or re-running rules; pass
that `location` to `pyxsd_query_document` with a workspace `schema_ref` to find
the exact original attribute occurrence on a fresh copy.

## Direct versus view access, edit, revalidate, and private choices

For lexical SVG 2, call `inspect_styles(document)` once, then use
`snapshot.at(view).value("fill")` for the winning specified value or
`snapshot.at(view).paint("fill")` to interpret its Color 4 paint and fallback.
`styled_path(view, snapshot)` reads resolved basic-shape lengths;
`as_path(view)` reads geometry directly from XML attributes. Both return new
geometry values, and neither edits the document.

The static author cascade covers presentation attributes, inline declarations,
and embedded rules with type, universal, ID, and class selectors in compounds,
descendant selectors, and child selectors. It tracks importance, source order,
specificity, and inheritance. Affected queries report unresolved input for
unsupported selectors, conditional CSS, dynamic values, and CSS geometry
overrides. It does not fetch stylesheets or compute browser layout.

Use `resources(document)` to inspect local definitions and gradient stop
inheritance, and `instance_paths(document, use_view)` to measure a local
`use` occurrence in the root user coordinate system. Repeated instances stay
separate; external, ambiguous, and cyclic links cannot produce instance
geometry. `rewrite_fragment("url(#old) red", "old", "new")` returns
`"url(#new) red"` for editing an isolated attribute value.

For ordered geometry batches, use `map_points`, `sample`, and
`points_at_lengths`. The default is Python. Select `sample(..., backend="numpy")`
for large parameter sequences or `points_at_lengths(..., backend="scipy")`
for repeated distance queries on a `measure(path)` snapshot. Install the
corresponding `pyxsd-catalog[numpy]` or `pyxsd-catalog[scipy]` extra for the
explicit backend. Input order, duplicates, contour joins, and the scalar
distance tolerance are preserved.

On the real pinned SVG Tiny 1.2 grammar, `rect`, `circle`, and `ellipse` bind to
stable route classes, so the bound element (or `doc.view_at(path).node`) carries
direct methods while the `XmlView` wrapper itself intentionally does not proxy
them (`view.node` returns the direct node). `inspect_shapes.py` also builds an
ambiguous synthetic RELAX NG grammar in memory to show the declared
`fallback="view"` behavior: the generic `RelaxNGElement` has no `.area` method,
its `XmlView` receiver answers `.area()`, `methods_at`/`describe_operations`
reports `receiver: "view"`, the catalog direct operation ID returns an attributed
`operation-unavailable` item on that generic occurrence, and the view operation
ID calls it. The same script also exercises `parse_xml` schemaless XML and a
small test-only XSD (never a second public SVG grammar): `for_type` shares
methods with sibling elements sharing `RectType`, while a `for_occurrence`
view binds only the selected occurrence.

`inspect_shapes.py` demonstrates edit plus revalidation: mutating
`set_attribute("width", "50")` marks interpretations and held views stale
(accessing a held stale view raises rather than silently reading a replaced or
edited tree), `revalidate()` parses a fresh independent revision under the same
compiled selection, and the earlier default document stays unchanged. A private
`@operation` override on an `Extensions` builder passed to the generic
`source.compile(extensions=private, fresh=True)` doubles `area()` only for that
private compilation; subsequent declared compiles still return `1280.0` for the
`plate` rectangle. No private class is globally registered.
