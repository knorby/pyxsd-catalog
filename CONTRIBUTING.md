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

Build both distributions and run the installed-wheel and real-tool checks:

```sh
uv build
export PYXSD_CATALOG_WHEEL="$PWD/dist/pyxsd_catalog-0.1.0-py3-none-any.whl"
PYXSD_REQUIRE_PANDOC=1 uv run --locked --all-extras --with "$PYXSD_WHEEL[mcp,bundles]" pytest tests -q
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

For design constraints and public import paths, see
[Architecture](docs/architecture.md). For bundled and upstream terms, see
[NOTICE](NOTICE).
