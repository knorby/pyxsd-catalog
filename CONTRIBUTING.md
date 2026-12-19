# Contributing

Use Python 3.11–3.15 and set `PYXSD_WHEEL` to a compatible candidate core
wheel. Supply it as a wheel file; the catalog itself has no core dependency
entry or checkout path override.

```sh
uv lock --check
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked pre-commit install
uv run --locked pre-commit run --all-files
```

Build the catalog wheel and install both candidates into a fresh environment
with the real-tool extras:

```sh
uv build
export PYXSD_CATALOG_WHEEL="$PWD/dist/pyxsd_catalog-0.1.0-py3-none-any.whl"
uv venv --python 3.13 "$TEST_ENV"
uv pip install --python "$TEST_ENV/bin/python" "$PYXSD_WHEEL[mcp,bundles]" \
  "$PYXSD_CATALOG_WHEEL[html5lib,xrechnung]" pytest pypdf
PYXSD_REQUIRE_PANDOC=1 VIRTUAL_ENV="$TEST_ENV" uv run --no-project --active pytest tests -q -rs
```

The full suite installs the catalog's optional HTML and PDF dependencies in
the test environment. It requires Pandoc 3.8 or later with the XML reader and
writer, native WeasyPrint libraries, and network access to the pinned invoice
archives. The core `bundles` extra supplies the codec for the release-bundle
test on Python versions without it in the standard library. The wheel tests
use fresh isolated environments. The host-specific
local-transport tests have their own gates; a run that skips those tests is
not evidence for those transports.

For a focused packaging run, use `tests/test_catalog_package.py` with the
same candidate core. Run branch coverage on the affected tests and check
100% statement and branch coverage on changed lines. Keep third-party
resource bytes and notices intact; update pins when adding a new revision.

### Cross-distribution integration

Use the environment above, with `PYXSD_WHEEL`, `PYXSD_CATALOG_WHEEL`, and
`PYXSD_REQUIRE_PANDOC=1` set. Set `TEST_ENV` to an absolute path for the fresh
environment, and use its Python for the following commands.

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

For design constraints and public import paths, see
[Architecture](docs/architecture.md). For bundled and upstream terms, see
[NOTICE](NOTICE).
