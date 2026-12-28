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

`suite` enables the catalog `html5lib`, `reportlab`, and `weasyprint` extras
and core `mcp` and `bundles` extras, plus test-only `pypdfium2` raster
verification (never a package extra). Before running tests it requires exact
Pandoc `3.14` with XML input/output formats (`PYXSD_REQUIRE_PANDOC=1`), `resvg`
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

It reports catalog-owned coverage (`catalog-only`) and cross-distribution
CLI, runner and MCP tests (`cross-distribution`) separately. `CROSS_FILES`
holds the installed-wheel, clean-worker, split SVG
workflow proofs (`tests/integration/svg/test_installed_workflow.py`), the real
launched `uvx --with weasyprint` MCP proof, and the real Pandoc route and
integration proofs; `CROSS_NODES` is the real Pandoc round trip.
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
W3C SVG archive and invoice archives. While the external Pandoc validation
component archive URL is deliberately unpublished, set
`PYXSD_PANDOC_COMPONENT_ARCHIVE` to the absolute path of the locally received,
digest-verified `pandoc-xml-validation-rnc-2.zip` (10,590 bytes, SHA-256
`10b95866d62c5844eec903221460ca5d9ff1cca67901812029bb6e12587154f9`); the
override is passed through to the installed suite environment. Do not unset
that override and claim the unpublished URL works, and never substitute fake
bytes or skip the Pandoc proofs.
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
`PYXSD_CATALOG_WHEEL`, and `PYXSD_REQUIRE_PANDOC=1` set:

```console
$ uv export --locked --all-extras --no-emit-project --no-emit-package pyxsd --no-hashes \
      --output-file "$TEST_ENV.constraints"
$ export UV_CONSTRAINT="$TEST_ENV.constraints"
$ uv venv --python 3.13 "$TEST_ENV"
$ uv pip install --python "$TEST_ENV/bin/python" "$PYXSD_WHEEL[mcp,bundles]" \
      "$PYXSD_CATALOG_WHEEL[html5lib,reportlab,weasyprint]" pytest pypdf pypdfium2 mcp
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
(0.51.0 on `PATH` too), WeasyPrint native libraries and `PYXSD_PANDOC_COMPONENT_ARCHIVE`
(if pre-publication). Point `TMPDIR` at an existing directory outside both
checkouts (the harness refuses a `TMPDIR` inside a checkout).

**Example families that live in core** (from the core checkout, using the same
installed wheels, plus `fastapi`, `httpx`, and `matplotlib`). The BPMN,
CityGML, MusicXML, OpenDRIVE, and XRechnung examples select `pyxsd-catalog`
records through their `sources.toml` pins. Point `TMPDIR` at an existing
scratch directory before fetching and testing. The CityGML and MusicXML
catalog-owned OASIS mappings are publication-gated until their component
publication commit is live; seed their verified bytes offline from a local
`pyxsd-catalog` checkout with `PYXSD_CATALOG_COMPONENT_ROOT` (or pass
`--component-root PATH` to those two `download_sources.py` commands).

```console
$ export PYXSD_CATALOG_COMPONENT_ROOT=/path/to/pyxsd-catalog
$ for family in bpmn citygml musicxml opendrive xrechnung; do
$   python -m "examples.$family.download_sources" || exit
$ done
$ python -m pytest -q -rs tests/test_{bpmn,citygml,musicxml,opendrive,xrechnung}_examples.py \
      tests/test_example_sources.py tests/test_xrechnung_server.py
```

## What you can contribute

A vocabulary family can contribute schemas and resources alone, declarative
formulas alone, Python operations alone, or any combination. Every deliverable
is first-class; contributing one must not require an unrelated adapter,
provider, runner, or registry edit. Every manifest declares `catalog_version = 1`
with a required clean logical `manifest_id` (the installed identity that locks
and provenance record), the `pyxsd-catalog` namespace, and `manifest_revision`;
newly authored records start at revision `1`, and requirement records carry
display-only setup notes.

- **Schemas and resources:** add `manifests/schema.toml` under the family
  directory with pinned resources and a declarative schema (closure, binding,
  acquisition, resolver, and extension defaults on `[schemas.*]`). No Python
  module, entry-point edit, or registry change is needed; consumers use
  `Catalog.schema_source(...)` and ordinary `pyxsd.Schema` objects.
- **Python operations:** write ordinary Python operations over the
  authoritative `pyxsd` document or schema view and ordinary arguments,
  independent of adapter contexts and renderer mappings. Keep canonical
  document interpretation separate from presentation and projections, and
  preserve structure, order, repetition, and exact lexical values. Expose
  selected methods and additive checks through core's `pyxsd.Extensions`,
  `@operation`, and `@validation_rule`, and keep extension requirements
  selective.
- **Declarative formulas:** declare atomic format edges and goal/constraint
  formulas in TOML, with existing-provider resources such as stylesheets. No
  Python module or wrapper is required, and chains are discovered rather than
  authored. Preserve validation gates, explicit selection, and exact-ID
  overrides.
- **Private local authoring:** a private contributor can use local manifests
  and manifest-anchored `path=` resources or exact-ID overrides without a
  hosted resource, package, provider, fork, or release.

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
