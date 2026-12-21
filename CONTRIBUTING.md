# Contributing

Use Python 3.11–3.15. The catalog wheel has no base dependencies; the test
harness installs core explicitly. Ordinary CI downloads a released core
wheel matching `pyxsd>=1.6,<2`. This is the planned compatibility line:
PyPI's `1.5.0` lacks required APIs. Until the first compatible release,
use a paired candidate wheel.

```sh
uv lock --check
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked pre-commit validate-config
uv run --locked pre-commit run --all-files
go run github.com/rhysd/actionlint/cmd/actionlint@v1.7.12
```

Pre-commit needs Gitleaks on `PATH` and Go to build TruffleHog.
Install the local hooks with `uv run --locked pre-commit install`.
The CI run omits only the local protected-branch commit guard.

### Locked CI inputs and candidate wheels

The harness exports the locked development group and extras from `uv.lock`
and supplies them as `UV_CONSTRAINT` to its `uv pip` installs and test
`uvx` subprocesses. This pins test tooling and optional library versions
without installing optional extras into the base gates. The released-core
download uses a pinned pip version. CI installs Pandoc 3.14 from a
SHA-256-verified release archive for its OS/architecture and requires that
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

```sh
python -I scripts/test_installed_wheel.py core-only
uv build
export PYXSD_CATALOG_WHEEL="$PWD/dist/pyxsd_catalog-0.1.0-py3-none-any.whl"
python -I scripts/test_installed_wheel.py lazy-base
python -I scripts/test_installed_wheel.py clean-worker
PYXSD_REQUIRE_PANDOC=1 python -I scripts/test_installed_wheel.py suite \
  --coverage-json coverage.json
python -I scripts/test_installed_wheel.py patch --base "$BASE_REV" \
  --coverage-json coverage.json
```

The harness installs artifacts into fresh environments outside the checkouts.
`core-only` checks installed core in the absence of the catalog and renderers.
`lazy-base` verifies the wheel and sdist contents, and installed discovery and
preflight with no optional providers. `clean-worker` installs MCP without
renderer extras and proves both blocked routes. These gates exclude
provider executables from `PATH`. `suite` enables the catalog HTML and
PDF extras and core `mcp` and `bundles` extras. It reports catalog-owned
coverage and cross-distribution CLI, runner and MCP tests separately,
including the clean MCP worker cases that must refuse external routes.

Run the full suite with Pandoc 3.14 (XML reader and writer), native
WeasyPrint libraries, and network access to the pinned invoice archives.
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
`pyxsd_catalog` package only. Every changed executable statement and every
branch with a changed endpoint must be covered. Keep third-party resource
bytes and notices intact; update pins when adding a new revision.

### Cross-distribution integration

For these focused checks, set `TEST_ENV` to an absolute path outside both
checkouts. Use its Python for the following commands, with `PYXSD_WHEEL`,
`PYXSD_CATALOG_WHEEL`, and `PYXSD_REQUIRE_PANDOC=1` set:

```sh
uv export --locked --all-extras --no-emit-project --no-hashes \
  --output-file "$TEST_ENV.constraints"
export UV_CONSTRAINT="$TEST_ENV.constraints"
uv venv --python 3.13 "$TEST_ENV"
uv pip install --python "$TEST_ENV/bin/python" "$PYXSD_WHEEL[mcp,bundles]" \
  "$PYXSD_CATALOG_WHEEL[html5lib,xrechnung]" pytest pypdf
export PATH="$TEST_ENV/bin:$PATH"
```

**Installed wheels, real Pandoc, and MCP.** From the catalog checkout:

```sh
python -m pytest -q -rs tests/integration tests/test_core_wheel_*.py \
  tests/test_pandoc_integration.py
python -m pytest -q -rs tests/test_pandoc_adapter.py::test_real_pandoc_round_trip
```

From the core checkout, run these official-only MCP cases while their test
files remain in core:

```sh
python -m pytest -q -rs \
  tests/mcp/test_pipeline_tools.py::test_mcp_discovers_installed_catalog_without_uploaded_manifests \
  tests/mcp/test_pipeline_tools.py::test_mcp_rejects_duplicate_catalog_id_across_sources \
  tests/mcp/test_pipeline_uvx_catalog.py::test_worker_executor_environment_is_only_operator_provider_slices
```

**Official example families** (from the core checkout, using the same
installed wheels, plus `fastapi`, `httpx`, and `matplotlib`). The examples
live in core. This command includes their official pin, cached asset, and
rendering checks alongside family-local tests in the same files.
Point `TMPDIR` at an existing scratch directory before fetching and testing.

```sh
for family in bpmn citygml musicxml opendrive xrechnung; do
  python -m "examples.$family.download_sources" || exit
done
python -m pytest -q -rs tests/test_{bpmn,citygml,musicxml,opendrive,xrechnung}_examples.py \
  tests/test_example_sources.py tests/test_xrechnung_server.py \
  tests/catalog/test_xrechnung_example_sources.py
```

## What you can contribute

A vocabulary family can contribute schemas and resources alone, declarative
formulas alone, Python operations alone, or any combination. Every deliverable
is first-class; contributing one must not require an unrelated adapter,
provider, runner, or registry edit.

- **Schemas and resources:** add versioned records and verified references.
  Schema consumers use supported public core interfaces and ordinary supported
  `pyxsd.Schema` objects directly; do not add family-local resolver workarounds.
- **Python operations:** write ordinary Python operations over the authoritative
  `pyxsd` document or schema view and ordinary arguments, independent of adapter
  contexts and renderer mappings. Keep canonical document interpretation
  separate from presentation and projections, and preserve structure, order,
  repetition, and exact lexical values. Keep extension requirements selective;
  actual binding-mixin mechanics depend on the future core extension framework.
- **Declarative formulas:** TOML-plus-stylesheet or existing-provider
  declarations with no Python module or wrapper are complete formula
  contributions. Preserve nested implementations, validation gates, explicit
  selection, and exact-ID overrides.
- **Private local authoring:** a private contributor can use local manifests and
  manifest-anchored `path=` resources or exact-ID overrides without a hosted
  resource, package, provider, fork, or release.

Official components are independently managed downloadable artifacts or
offline-bundleable packs outside Python distributions. Keep component notices
and licensing evidence separate from the Python distribution, preserve inherited
code attribution, and retain upstream pins and notices. Do not put component
payloads in `src/pyxsd_catalog`. Probe and execution paths never install tools
or packages; an explicitly authorized on-demand operation or ahead-of-time
verified fetch/bundle import populates the same verified store.

For design constraints and public import paths, see
[Architecture](docs/architecture.md). For bundled and upstream terms, see
[NOTICE](NOTICE).
