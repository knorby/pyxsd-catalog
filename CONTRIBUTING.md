# Contributing

Use Python 3.11–3.15. The catalog wheel requires `pyxsd>=1.6,<2` and has no
default backend extras. Until core 1.6.0 is published, use a paired candidate
wheel for catalog tests. The candidate lock records the compatible core
version and its dependencies without a publication artifact. `uv lock --check`
works, but full `uv sync --locked` (including `--dry-run`) cannot use this lock.
The developer-tool commands below install only the development group.

After core 1.6.0 is published, run
`uv lock --refresh-package pyxsd --upgrade-package pyxsd`, verify
`uv sync --locked --dry-run`, and commit the refreshed lock before releasing
the catalog. Publication alone does not refresh the lock. See
[Releasing](docs/releasing.md#compatibility) for the release guard.

```console
$ uv lock --check
$ uv run --locked --only-group dev ruff check .
$ uv run --locked --only-group dev ruff format --check .
$ uv run --locked --only-group dev pre-commit validate-config
$ uv run --locked --only-group dev pre-commit run --all-files
$ go run github.com/rhysd/actionlint/cmd/actionlint@v1.7.12
```

Pre-commit needs Gitleaks on `PATH` and Go to build TruffleHog.
Install the local hooks with `uv run --locked --only-group dev pre-commit install`.
The CI run omits only the local protected-branch commit guard.

### Locked CI inputs and candidate wheels

The harness exports the locked development group and extras from `uv.lock`
and supplies them as `UV_CONSTRAINT` to its `uv pip` installs and test
`uvx` subprocesses. This pins test tooling (including the locked `mcp` client
used by the MCP workflow tests and launched `uvx` servers) and optional
library versions without installing optional extras into the base gates. The
released-core download uses a pinned pip version. CI installs Pandoc 3.14 from
a SHA-256-verified release archive for its OS/architecture and requires that
exact version with XML input and output.

For GitHub Actions, dispatch **Catalog CI** and **Catalog real-tool integration**
with `core_wheel_url` and `core_wheel_sha256`. The URL must be an accessible
HTTPS download whose path ends in the wheel filename; do not put credentials
in it. For pull requests and branch pushes before the first compatible
release, set both `PYXSD_WHEEL_URL` and `PYXSD_WHEEL_SHA256` repository
variables. The digest is checked before any candidate installation. The
workflows only check out this repository.

For a local candidate, set `PYXSD_WHEEL` to the absolute path of a separately
built core wheel and `PYXSD_WHEEL_SHA256` to its expected SHA-256. A hosted
candidate can instead use `PYXSD_WHEEL_URL` with the same digest variable.

From the catalog checkout, run with each supported Python version:

```console
$ python -I scripts/test_installed_wheel.py core-only
$ uv build
$ export PYXSD_CATALOG_WHEEL="$PWD/dist/pyxsd_catalog-0.1.0-py3-none-any.whl"
$ python -I scripts/test_installed_wheel.py lazy-base
$ python -I scripts/test_installed_wheel.py clean-worker
$ PYXSD_REQUIRE_PANDOC=1 python -I scripts/test_installed_wheel.py suite \
      --coverage-json coverage.json
$ python -I scripts/test_installed_wheel.py patch --base "$BASE_REV" \
      --coverage-json coverage.json
```

The harness installs artifacts into fresh environments outside the checkouts.
`core-only` checks installed core in the absence of the catalog and renderers.
`lazy-base` verifies the wheel and sdist contents, installed discovery and
preflight with no optional providers, and dependency-free SVG metadata
discovery (`methods_for`, `FormulaPreflight.describe`, no supplier or geometry
import, no subprocess or network, no cache writes and no optional packages).
`clean-worker` installs MCP without renderer extras and proves both the base
external routes blocked and the clean-worker SVG cases (base metadata and
offline blockers, and disabled-backend MCP calls/runs returning structured
`execution_unavailable` and `route-blocked` blockers without trusted retry or
artifacts; the clean-worker SVG tests build their own clean venvs from the
explicit wheels so they also pass when run from a renderer-equipped test
interpreter). These gates exclude `pandoc`, `weasyprint` and `resvg` executables
from `PATH`.

`suite` installs the catalog backend extras declared in
[`pyproject.toml`](pyproject.toml). See the
[installed-wheel harness](scripts/test_installed_wheel.py) for the core extras,
test-only dependencies, and test selections it uses. Before running tests it
requires exact Pandoc `3.14` with XML input/output formats
(`PYXSD_REQUIRE_PANDOC=1`), `resvg`
`0.51.0` with a platform-pinned binary SHA-256 (`PYXSD_RESVG_CLI`), a working OS
confinement facility (`require_confinement`: `/usr/bin/sandbox-exec` on macOS or
a namespace-capable `bwrap` on Linux), and after installing the venv it verifies
a WeasyPrint `70.x` CLI (`require_weasyprint` on `PATH` — the suite prepends the
venv `bin` directory — or an explicit `PYXSD_WEASYPRINT_CLI` operator override,
which is never injected implicitly because ambient overrides change provider
probe semantics; `DYLD_FALLBACK_LIBRARY_PATH` defaults to Homebrew library
paths on macOS when unset). Explicit `PYXSD_RESVG_CLI` and
`PYXSD_WEASYPRINT_CLI` environment paths win over `PATH` lookups, and those
directories should also be on `PATH` for provider child environments.

It reports catalog-owned coverage (`catalog-only`) separately from
cross-distribution CLI, runner, and MCP tests (`cross-distribution`).
The documentation scanner (`tests/docs/test_documentation.py`) executes every
`sh` and `python` block of the top-level README, `docs/releasing.md` (its `sh`
blocks), and—through the SVG example tests—every block of
`examples/svg/README.md` with real resvg PNG and WeasyPrint PDF pixel checks;
all three run inside the `catalog-only` gate with the real tools. Non-renderer
blocks run under an outer OS network-denial wrapper (macOS `sandbox-exec` or
Linux `bubblewrap`), while renderer-invoking blocks (`render.py`,
`pyxsd pipeline run`, and MCP `pyxsd_pipeline_run`) rely on the renderer
provider's own network-denying confinement profile because macOS refuses
nested `sandbox-exec`; every block except the documented explicit acquisition
steps therefore denies network access, and the structural assertions still
require offline flags and the seeded cache root. The scanner also asserts that
no other documentation file carries a `sh` or `python` block; operator command
procedures are prompt-prefixed `console` fences that no test executes. `patch` measures changed production
`pyxsd_catalog` lines from the suite coverage data. The executable
`examples/svg/*.py` scripts are measured separately: `coverage run --branch
--include='examples/svg/*' -m pytest tests/svg/test_example_scripts.py -q`
followed by `coverage report --include='examples/svg/*' -m` reports 100%
statement and branch coverage, and `tests/svg/test_example_coverage.py` runs
that measurement as a gate inside the suite. The resvg PNG and WeasyPrint PDF
real-renderer proofs run on both `ubuntu-latest` (`bubblewrap`) and `macos-15`
(`sandbox-exec`) because none are in `DARWIN_SANDBOX_NODES`. Every selected
gate fails on a missing prerequisite or a skipped test (`pytest_gate` inspects
JUnit XML).

Run the full suite with Pandoc 3.14 (XML reader and writer), native
WeasyPrint libraries, `resvg` 0.51.0, and network access to the pinned
W3C SVG archive and invoice archives. Set `PYXSD_PANDOC_UPSTREAM_RNC` to the
absolute path of a local copy of the pinned upstream Pandoc XML grammar
(`pandoc-xml.rnc`, 8,586 bytes, SHA-256
`294e5160e2f2eed05f5bbab53b872ccb8509137522df1fc43b6c4c333af697ae`), which `pyxsd_catalog.pandoc` derives its validation
grammar from in memory; the override is passed through to the installed suite
environment. Never substitute other bytes or skip the Pandoc proofs.
macOS exercises confined CLI cases through `sandbox-exec`; Linux runs the
same suite through bubblewrap. On Linux, install
`libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz0b bubblewrap` and pass
`--exclude-darwin-sandbox` to deselect only the explicit macOS
`sandbox-exec` node IDs. On macOS with Homebrew, use
`brew install pango` and export `DYLD_FALLBACK_LIBRARY_PATH="$(brew --prefix)/lib"`
in the same step that launches Python. Missing tools or skipped selected
tests fail the harness. None of the installation commands run inside the
library or its providers.

Set `BASE_REV` to the pull request base commit or the local comparison
commit. The patch gate uses branch coverage of the production
`pyxsd_catalog` package only; changed lines in `examples/svg/*.py` are covered
by the separate `tests/svg/test_example_coverage.py` gate. Every changed
executable statement and every branch with a changed endpoint must be covered.
Keep third-party resource bytes and notices intact; update pins when adding a
new revision.

### Cross-distribution integration

For these focused checks, set `TEST_ENV` to an absolute path outside both
checkouts. Use its Python for the following commands, with `PYXSD_WHEEL`,
`PYXSD_CATALOG_WHEEL`, and `PYXSD_REQUIRE_PANDOC=1` set. Build the catalog wheel
from this checkout so its extras match the declarations in `pyproject.toml`.

```console
$ uv export --locked --all-extras --no-emit-project --no-emit-package pyxsd --no-hashes \
      --output-file "$TEST_ENV.constraints"
$ export UV_CONSTRAINT="$TEST_ENV.constraints"
$ uv venv --python 3.13 "$TEST_ENV"
$ CATALOG_EXTRAS=$("$TEST_ENV/bin/python" -c \
      'import tomllib; from pathlib import Path; project = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8")); print(",".join(project["project"]["optional-dependencies"]))')
$ uv pip install --python "$TEST_ENV/bin/python" "$PYXSD_WHEEL[mcp,bundles]" \
      "$PYXSD_CATALOG_WHEEL[$CATALOG_EXTRAS]" pytest pypdf pypdfium2 mcp
$ export PATH="$TEST_ENV/bin:$PATH"
```

**Installed wheels, real Pandoc, and MCP.** From the catalog checkout:

```console
$ python -m pytest -q -rs tests/integration tests/pandoc/test_integration.py
$ python -m pytest -q -rs tests/pandoc/test_adapter.py::test_real_pandoc_round_trip
$ # Documentation scanner and SVG example family (rebuild/reinstall the catalog
$ # wheel into TEST_ENV before running after source changes):
$ python -m pytest -q -rs tests/docs tests/svg/test_examples.py
```

These focused modules never skip when selected through the harness: provide
`PYXSD_WHEEL`, `PYXSD_WHEEL_SHA256`, `PYXSD_CATALOG_WHEEL`, `PYXSD_RESVG_CLI`
(0.51.0 on `PATH` too), WeasyPrint native libraries, and `PYXSD_PANDOC_UPSTREAM_RNC`.
Point `TMPDIR` at an existing directory outside both checkouts (the harness
refuses a `TMPDIR` inside a checkout).

**Family applications** live in this checkout; see the
[application guide](docs/examples.md) for each command and source notice.
The installed-wheel harness provisions test dependencies for the applications.
The standard installed suite covers the offline cases. The
`example_resources` tests use explicit downloads: follow each application's
source instructions before selecting them. Point `TMPDIR` at the same existing
scratch directory when fetching and testing. The CityGML and MusicXML
catalog-owned OASIS mappings are packaged and verified locally.

```console
$ python -m pytest -q -rs -m example_resources
```

After all family resources are available, set `PYXSD_RUN_EXAMPLE_RESOURCES=1`
to include them in `scripts/test_installed_wheel.py --mode suite`; this
additional gate requires every selected test to run.

## What you can contribute

A vocabulary family can contribute schemas and resources alone, declarative
formulas alone, Python operations alone, or any combination. Every deliverable
is first-class; contributing one must not require an unrelated adapter,
provider, runner, or registry edit. Every manifest declares `catalog_version = 1`
with a required clean logical `manifest_id` (the installed identity that locks
and provenance record), the `pyxsd-catalog` namespace, and `manifest_revision`;
newly authored records start at revision `1`, a content change to a shipped
manifest advances its `manifest_revision`, and requirement records carry
display-only setup notes.

The walkthroughs below name the exact destination files, manifest keys, and
validation commands for each kind of contribution. They run from the catalog
checkout with the rebuilt wheels installed in `TEST_ENV` and
`PATH="$TEST_ENV/bin:$PATH"` exported
([cross-distribution integration](#cross-distribution-integration)); rebuild and
reinstall the catalog wheel after any change under `src/` before validating.

### Scope an independent contribution

The family supplying conversion semantics owns an edge; when no specialized
owner exists, use the input family. Put independently selectable providers,
transforms, formulas, and profiles in separate role-named manifests. Keep
schema resources with their schema, private resources with their consumer,
and independently reused resources in their own manifest. Reference an
existing format or resource by ID instead of declaring it again.

For a bounded assignment, specify:

```text
Owner and task: family, contribution kind, exact record IDs
Read only: input/output identities, representations, provider and goal
Writable: exact manifest, asset, operation and test paths
Behavior: fixtures, expected output, preservation and rejection cases
Dependencies: allowed resources, modes, requirements and network policy
Proof: focused command, candidate identity and prohibited effects
Stop: unsupported capability, colliding ID, shared edit or unresolved rights
Return: changed paths, test evidence, graph delta and requested shared edits
```

An ordinary Python operation lives in a family module with behavioral tests; it
does not require a provider or binding collection. Shared metadata, generated
inventories, notices, and new provider capabilities are coordinated separately.

### Generated documentation

Two documents are generated from the installed records and committed; never
edit them by hand, and never teach either generator a family name.

`docs/routes.md` is the route matrix: every format node, transform edge,
provider, runtime requirement, profile, formula, and every route core
discovers for each formula, direct and indirect, with no result-count cap.
It is declaration-only (`FormulaPreflight.describe`): generation imports no
provider or supplier, runs no probe, and reads no resource, so a route that
is blocked in one environment still appears with its declared needs and its
structural eligibility. Regenerate it after any change to a format,
transform, provider, requirement, resource, profile, or formula record;
`--check` compares without writing and exits `1` on drift:

```console
$ python scripts/generate_route_matrix.py
$ python scripts/generate_route_matrix.py --check
```

The `inventory` table of each `pyxsd.bindings.v1` collection is regenerated
from its installed supplier between the `# BEGIN GENERATED EXTENSION
INVENTORY` and `# END GENERATED EXTENSION INVENTORY` markers
([another binding collection](#add-another-binding-collection)).

Both generators and both generated documents ship in the source distribution
(`pyproject.toml` `[tool.hatch.build.targets.sdist] include`) and never in the
wheel, so `--check` runs from an unpacked sdist.

### Validate a contribution

Every walkthrough ends with the same generic gates. They compare
independently collected views (source TOML, wheel and sdist members, installed
discovery) and need no family-specific edit:

```console
$ "$TEST_ENV/bin/python" -m pytest -q tests/packaging/test_wheel_contents.py tests/docs
$ python scripts/generate_route_matrix.py --check
$ python -I scripts/test_installed_wheel.py lazy-base
```

`tests/docs/test_documentation.py` also executes every `sh` and `python` block
of the top-level README and `docs/releasing.md` and, through
`tests/svg/test_examples.py`, every block of `examples/svg/README.md`. Keep
operator procedures in prompt-prefixed `console` fences like the ones here.

### Add a bare format

A bare format is a record: a node that other families' edges name as a port.
Create its data-only family manifest:

- `src/pyxsd_catalog/<name>/manifests/format.toml`: one `[formats.<name>]` table with
  `revision = "1"`, a `description`, a `representation` (`xdm-document`,
  `xdm-map`, `xdm-sequence`, `resource-package`, or `binary`), a `media_type`,
  and optionally `extensions`, `root_namespaces`, `root_local_names`,
  `package_members`, and `suggested_schemas`.
- `tests/<name>/test_format.py`: one focused format behavior test, only
  when the declaration needs a specific regression.

```toml
catalog_version = 1
manifest_id = "widget/format"
namespace = "pyxsd-catalog"
manifest_revision = "1"

[formats.widget]
revision = "1"
description = "Widget interchange document."
representation = "xdm-document"
media_type = "application/vnd.example.widget+xml"
extensions = ["wdgt"]
root_namespaces = ["urn:example:widget"]
root_local_names = ["widget"]
```

Create no Python package or `__init__.py`, edit no entry-point, and touch no
provider, adapter, release-policy, or generator file; register nothing.
Installed discovery reads family manifests recursively and `docs/routes.md`
lists the node. Regenerate the route matrix after adding the manifest.
Tests read the current revision from the source declaration. No unrelated test
edits are required; add a focused regression only if the format needs one.

```console
$ "$TEST_ENV/bin/python" -m pytest -q tests/packaging/test_wheel_contents.py
$ python scripts/generate_route_matrix.py
$ python scripts/generate_route_matrix.py --check
```

When the declaration needs its own regression, create the focused format test
and run it as well:

```console
$ "$TEST_ENV/bin/python" -m pytest -q tests/widget/test_format.py  # once created
```

### Add a schema-only family

A new XML language needs only its family directory and one declarative schema
record. Consumers use `Catalog.schema_source(...)` and ordinary `pyxsd.Schema`
objects; nothing is written in Python.

- `src/pyxsd_catalog/foo/manifests/schema.toml` with `catalog_version = 1`,
  `manifest_id = "foo/schema"`, `namespace = "pyxsd-catalog"`, and
  `manifest_revision`. Pin every external grammar as a `[resources.<name>]`
  record (`revision`, `url`, `sha256`, `media_type`, `license`, `role`; for an
  archive member add `archive_entry`). Declare the schema on `[schemas.<name>]`:
  `revision`, `language`, `resource` (the entry resource exactly once),
  `namespaces`, `suggested_for`, and the recipe that lives directly on the
  record — `closure =` (the ordered complete resource closure),
  `binding = { preset = "namespaced" }` (or per-field policy overrides),
  `acquisition = { origins = [...], max_response_bytes = ... }` (the HTTPS
  origins an explicit fetch may use), and optionally `resolver =` (a pinned
  `oasis-xml-catalog` resource) and `extensions =` (the declared default
  extension selection). Optionally declare `[formats.<name>]` with
  `suggested_schemas` so the format names the schema.
- `src/pyxsd_catalog/foo/SOURCES.md` when the resources need attribution:
  provenance, license evidence, modification notes, and redistribution terms
  belong beside the records they cover, never in the root `NOTICE`.
- `tests/foo/test_schema_source.py` for concrete schema behavior (closure
  identities, offline compilation of the pinned grammar, explicit fetch).

Change no central family list, no factory, no schema wrapper, no provider, no
adapter, no runner, and no `pyproject.toml`: the `pyxsd-catalog` entry point is
a zero-argument recursive source factory, so `foo/manifests/schema.toml` is
discovered, packaged, and checked generically.

```console
$ "$TEST_ENV/bin/python" -m pytest -q tests/foo/test_schema_source.py
$ "$TEST_ENV/bin/python" -m pytest -q tests/packaging/test_wheel_contents.py
```

### Add a TOML-plus-stylesheet transform

A manifest plus a stylesheet that runs through an existing provider is a
complete formula contribution with no Python module or wrapper. The built-in
XSLT provider is core-owned and referenced by its full canonical ID
`catalog:pyxsd/provider/xslt@1`; the catalog ships no copy of it.

- `src/pyxsd_catalog/foo/assets/<name>.xsl`: the stylesheet bytes.
- `src/pyxsd_catalog/foo/manifests/format.toml` declares the input format
  unless an installed family record already defines it.
- `src/pyxsd_catalog/foo/manifests/transforms/foo-xhtml.toml` declares one
  atomic edge and its stylesheet. Declare the asset as a
  package-embedded `[resources.<name>]` record with `revision`, `description`,
  `path = ` (package-root-relative), `sha256 = `, `byte_size = `,
  `media_type = `, `license = `, and `role = `; the bytes are read lazily and
  verified on every read. Declare one atomic edge in `[transforms.<name>]`:
  `revision`, `description`, `input`, `output`,
  `provider = "catalog:pyxsd/provider/xslt@1"`,
  `capability = "transform.xslt"`, `resources = { stylesheet = "resource/<name>@1" }`,
  `guarantees = [...]` (facts this edge establishes), and
  `preserves = [...]` (properties it carries through unchanged).
- `src/pyxsd_catalog/foo/manifests/formulas/foo-xhtml.toml` declares the goal
  in `[formulas.<name>]`: `revision`, `description`, `input`, `output`, and
  optionally `profile`, `required_bindings`, `resources`, `guarantees = `,
  `preserves = `, and `requirements`. A formula requires a property only when
  every candidate edge declares it in `preserves`. Add `profile = "profile/<name>@1"`
  only when the family declares that profile and its `source_format` matches
  the formula input; the snippet below omits it so the contribution stands on
  its own.
- `src/pyxsd_catalog/foo/SOURCES.md` with the asset's license evidence.
- `tests/foo/test_publication_routes.py` for the route contract: the formula's
  candidates are structurally eligible, the edge composes with every compatible
  installed node, and the rendered output carries no library marker.

Compute `sha256` and `byte_size` from the saved asset bytes (`shasum -a 256` and
`wc -c`); the snippet below uses placeholders for them. With the installed
catalog and core, these manifests and the asset load, `format/foo@1` and
`catalog:pyxsd-catalog/formula/foo-xhtml@1` resolve, and the formula describes
one structurally eligible route.

```toml
catalog_version = 1
manifest_id = "foo/format"
namespace = "pyxsd-catalog"
manifest_revision = "1"

[formats.foo]
revision = "1"
description = "Foo interchange document."
representation = "xdm-document"
media_type = "application/vnd.example.foo+xml"
root_namespaces = ["urn:example:foo"]
root_local_names = ["foo"]
```

```toml
catalog_version = 1
manifest_id = "foo/transforms/foo-xhtml"
namespace = "pyxsd-catalog"
manifest_revision = "1"

[resources.foo-xhtml-xsl]
revision = "1"
description = "Catalog-authored Foo to XHTML presentation stylesheet."
path = "foo/assets/foo-xhtml.xsl"
sha256 = "<digest of the saved bytes>"
byte_size = 1234
media_type = "application/xslt+xml"
license = "Apache-2.0"
role = "XHTML presentation stylesheet"

[transforms.foo-xhtml]
revision = "1"
description = "Present a Foo document as a self-contained XHTML page."
input = "format/foo@1"
output = "catalog:pyxsd-catalog/format/xhtml@1"
provider = "catalog:pyxsd/provider/xslt@1"
capability = "transform.xslt"
resources = { stylesheet = "resource/foo-xhtml-xsl@1" }
guarantees = ["valid-foo"]
preserves = ["lexical-values"]
```

```toml
catalog_version = 1
manifest_id = "foo/formulas/foo-xhtml"
namespace = "pyxsd-catalog"
manifest_revision = "1"

[formulas.foo-xhtml]
revision = "1"
description = "Present a validated Foo document as XHTML."
input = "format/foo@1"
output = "catalog:pyxsd-catalog/format/xhtml@1"
preserves = ["lexical-values"]
```

Emit a self-contained page (inline `<style>`, no unsatisfied local links) and
let the generic XHTML package edge compose it; declare an own package edge only
for a presentation the shared composer cannot express. Write no Python wrapper,
register no provider entry point, edit no generator table, maintain no release
suffix list, and touch no other family.

```console
$ "$TEST_ENV/bin/python" -m pytest -q tests/foo/test_publication_routes.py
$ "$TEST_ENV/bin/python" -m pytest -q tests/packaging/test_wheel_contents.py
$ python scripts/generate_route_matrix.py
$ python scripts/generate_route_matrix.py --check
```

### Add another binding collection

Vocabulary operations are ordinary Python over the authoritative document or
schema view, published through core's `pyxsd.Extensions`, `@operation`, and
`@validation_rule`. The entry point is the one necessary publication edit; the
inventory generator and the central tests need no family-specific change.

- `src/pyxsd_catalog/foo/extensions.py` with a zero-argument builder
  `foo_extensions() -> Extensions` whose `Extensions(collection=..., revision=...)`
  identity matches the manifest declaration.
- `src/pyxsd_catalog/foo/manifests/operations.toml` with `catalog_version = 1`,
  `manifest_id = "foo/operations"`, `namespace = "pyxsd-catalog"`, and
  `manifest_revision`, declaring one
  `[[extensions."pyxsd.bindings.v1".collections]]` array entry with `name = `,
  `revision = `, `target = ` (the schema or format it extends), `binding = `
  (`xsd`, `rng`, `xml`, `json`, `toml`, or `yaml`), `supplier = "pyxsd-catalog"`,
  `implementation_revision = `, and `entry_point = "foo"`, followed by an empty
  inventory between the markers `# BEGIN GENERATED EXTENSION INVENTORY` and
  `# END GENERATED EXTENSION INVENTORY`. Optionally add
  `[[extensions."pyxsd.bindings.v1".defaults]]` and `...selections` entries.
- `pyproject.toml` `[project.entry-points."pyxsd.bindings"]`:
  `foo = "pyxsd_catalog.foo.extensions:foo_extensions"`.
- `tests/foo/test_extensions.py` for the published operations and rules.

```toml
catalog_version = 1
manifest_id = "foo/operations"
namespace = "pyxsd-catalog"
manifest_revision = "1"

[[extensions."pyxsd.bindings.v1".collections]]
name = "foo"
revision = "1"
target = "schema/foo@1"
binding = "xsd"
supplier = "pyxsd-catalog"
implementation_revision = "1"
entry_point = "foo"

# BEGIN GENERATED EXTENSION INVENTORY
# END GENERATED EXTENSION INVENTORY
```

Generate the inventory from the installed supplier, then check it. Only these
two commands load the supplier; ordinary `Catalog.discover()` and route matrix
generation never load a supplier, and `lazy-base` proves it for the installed
wheel.

```console
$ python scripts/generate_extension_inventory.py src/pyxsd_catalog/foo/manifests/operations.toml
$ python scripts/generate_extension_inventory.py --check src/pyxsd_catalog/foo/manifests/operations.toml
$ "$TEST_ENV/bin/python" -m pytest -q tests/foo/test_extensions.py
$ python scripts/generate_route_matrix.py
$ python scripts/generate_route_matrix.py --check
```

### Add a reusable provider

Write a thin provider only where no existing provider can express the job. The
adapter owns discovery, pipeline translation, transport, and invocation; it
calls family operations and never owns vocabulary semantics.

- `src/pyxsd_catalog/foo/manifests/providers/<name>.toml` with `catalog_version = 1`,
  `manifest_id = "foo/providers/<name>"`, `namespace = "pyxsd-catalog"`, and
  `manifest_revision`. Declare `[providers.<name>]` with `revision`,
  `description`, `kind = "python"`, `distribution = "pyxsd-catalog"`,
  `entry_point = "<name>"`, and `capabilities = ["<capability>"]`. Declare each
  runtime prerequisite in `[requirements.<name>]` with `revision`,
  `description`, `layer` (`data` for a `bundle`, `python`, or `non-python`),
  `kind` (`bundle` composing another formula's content, `extra`,
  `distribution`, `runner`, `executable`, `native-library`, or `service`),
  `requires = { ... }`, and `setup = { summary = "...", channels = { ... } }`;
  the setup text is display-only guidance and nothing evaluates it. Content
  resources are never requirements: a transform names them in `resources =`.
  Declare each edge in its own `manifests/transforms/<name>.toml` with
  `provider = "provider/<name>@1"`, the capability, and `modes = [` one entry
  per transport with its `requirements` `]`.
- `src/pyxsd_catalog/foo/adapters/__init__.py`: an import-free package whose
  docstring says so, so importing it loads no adapter, renderer, or optional
  dependency.
- `src/pyxsd_catalog/foo/adapters/<name>.py`: the adapter class with `probe`,
  `supports_transport`, and `transform`, importing optional backends lazily,
  exposed as the module attribute `provider = <Name>Provider`.
- `pyproject.toml` `[project.entry-points."pyxsd.providers"]`:
  `<name> = "pyxsd_catalog.foo.adapters.<name>:provider"`. The factory is
  loaded only when pyxsd probes that provider.
- `tests/foo/test_<name>_adapter.py` for probe, transport, invocation, and the
  blocked-route remediation, plus setup documentation in the requirement
  `setup` summary.

```toml
[providers."<name>"]
revision = "1"
description = "Renderer for validated Foo documents."
kind = "python"
distribution = "pyxsd-catalog"
entry_point = "<name>"
capabilities = ["render.foo.png"]

[requirements."<name>-python"]
revision = "1"
description = "Python backend the in-process transport imports lazily."
layer = "python"
kind = "extra"
requires = { distribution = "pyxsd-catalog", extra = "<name>" }
setup = { summary = "Add the <name> extra to the environment that runs pyxsd.", extra = "<name>" }
```

```toml
[transforms.foo-png]
revision = "1"
description = "Render a validated Foo document to PNG."
input = "format/foo@1"
output = "format/png@1"
provider = "provider/<name>@1"
capability = "render.foo.png"
modes = [{ transport = "in-process", requirements = ["requirement/<name>-python@1"] }]
```

`<name>` is the backend the provider wraps: extras name installable Python
backends, never a vocabulary, an output format, or a system executable.

Core, release selection, and generic packaging tests need no family-specific
edit: `lazy-base` proves installed discovery stays import-free, and
`docs/routes.md` lists the provider, its requirements, and every route that
uses it.

```console
$ "$TEST_ENV/bin/python" -m pytest -q tests/foo/test_<name>_adapter.py
$ "$TEST_ENV/bin/python" -I scripts/test_installed_wheel.py lazy-base
$ python scripts/generate_route_matrix.py
$ python scripts/generate_route_matrix.py --check
```

### Replace one record only for one application

A private application-local replacement needs no package, provider
registration, hosted component, fork, or release. The application writes a
local TOML manifest that defines the replacement record under the original
namespace, anchors any asset it needs beside the manifest with a relative
`path = `, and loads that one source as an exact-ID override. The manifest
below replaces the PNG goal's description while keeping its ports, profile,
and constraints:

```toml
catalog_version = 1
manifest_id = "example.ingredients/override"
namespace = "pyxsd-catalog"
manifest_revision = "1"

[formulas."svg-png"]
revision = "1"
description = "Project-local wording of the PNG goal; ports, profile, and constraints are unchanged."
input = "format/svg@1"
output = "format/png@1"
profile = "profile/svg-tiny-1.2@1"
required_bindings = ["svg"]
guarantees = ["valid-svg"]
```

The application then authorizes exactly that ID for that one source:

- `GOAL = "catalog:pyxsd-catalog/formula/svg-png@1"`: the exact canonical ID
  being replaced, spelled in full.
- `project = FileCatalogSource(Path("private/override"), overrides=(GOAL,))`: the
  local source that defines the replacement, authorized for that ID only.
- `catalog = Catalog.discover(sources=[project])`: installed sources are
  appended after the explicit ones and
  `catalog.overrides == {GOAL: "private/override/catalog.toml"}`.

The replacement affects only that `Catalog` instance. Installed sources
receive no override grant: an installed manifest that lists an override, or
two explicit sources that override one ID, fail with `CatalogConflict`, and a
second definition of the same ID in another explicit manifest is a conflict,
not an override. Other applications are unchanged because nothing is
registered or installed. Supplier trust stays bound to the replacement's own
provenance: the replacement never inherits the replaced record's supplier
grant, and a replacement that breaks a dependent contract is a definition
error rather than a silent reroute. The CLI passes `--catalog-override FULL_ID`
together with `--catalog PATH`, naming the explicit source that defines the
replacement: `--catalog-override` requires `--catalog` (a usage error without
it), and `--installed-catalogs` only adds the installed records beside that
explicit source. MCP takes the replacement manifest through `catalog_manifests`
with `catalog_overrides`. A second definition of the same ID in another
explicit manifest is a conflict, not an override. The override is recorded in
lock provenance; `docs/routes.md` documents the installed records and is
unaffected.

```console
$ "$TEST_ENV/bin/python" -m pytest -q tests/integration/test_toml_formula.py
```

Components are pinned `ResourceRecord`s whichever origin they use. Small
catalog-owned assets may ship under the family `assets/` directory with
package-relative paths; larger or separately licensed material stays an
externally managed downloadable artifact or offline-bundleable pack outside
the Python distribution. Keep component notices and licensing evidence
separate from the Python distribution, preserve inherited code attribution,
and retain upstream pins and notices. Do not put external component payloads
in `src/pyxsd_catalog`. Probe and execution paths never install tools or
packages; an explicit verified fetch or bundle import populates the verified
store that later offline runs read.

For design constraints and public import paths, see
[Architecture](docs/architecture.md). For bundled and upstream terms, see
[NOTICE](NOTICE).
