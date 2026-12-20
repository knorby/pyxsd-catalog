# Releasing pyxsd-catalog

A catalog release is assembled from one installed catalog snapshot. The same
snapshot produces the wheel, the required formula bundles, a SHA-256 manifest,
a rich catalog-owned release index, and the strict version-1 `release.json`
that pyxsd's generic `catalog install` reads. Build, verify, tag, and publish
are separate operations; nothing in this repository tags, uploads, or publishes
automatically.

## Compatibility

The release index declares the range `>=1.6.0,<1.7`. That is the tested line
containing the public pyxsd interfaces this catalog requires. Released PyPI
pyxsd `1.5.0` predates those interfaces and is deliberately excluded.

A candidate core wheel built from the current pyxsd head still carries
`1.5.0` metadata until core release preparation bumps `__version__`, refreshes
the lockfile, and regenerates the version-stamped stub goldens (see pyxsd's
own release instructions). Runtime rehearsal on that candidate wheel validates
the catalog behavior, but metadata validation intentionally rejects its
`1.5.0` version against the declared range. Publishing requires a core release
whose installed metadata is inside the declared range; do not weaken the range
or fake the version to make a dry run pass.

The index also records the supported manifest grammar versions (`1` and `2`)
and the declared provider protocol (`1`), along with the exact catalog record
and resource identities, the wheel and bundle names, digests, sizes, NOTICE
digests, and upstream license files. `release.py` owns and validates this rich
metadata without requiring any new pyxsd API.

## Build the assets

Use a clean Python 3.11–3.15 environment outside both checkouts. Install the
candidate core wheel with its `bundles` extra and the built base catalog wheel;
do not use an editable catalog checkout or configure an adjacent checkout.
The base catalog wheel is built from the repository before release metadata is
generated. The builder requires the installed catalog to match the source
snapshot byte for byte.

```sh
# In a scratch directory outside both checkouts:
uv build --wheel --out-dir "$SCRATCH/core-dist" /path/to/pyxsd
uv build --wheel --out-dir "$SCRATCH/catalog-base" /path/to/pyxsd-catalog
uv venv --python 3.13 "$SCRATCH/release-env"
uv pip install --python "$SCRATCH/release-env/bin/python" \
  "$SCRATCH/core-dist"/pyxsd-*.whl[bundles] \
  "$SCRATCH/catalog-base"/pyxsd_catalog-*.whl

# From the pyxsd-catalog checkout, using the installed environments:
"$SCRATCH/release-env/bin/python" -I scripts/build_release_assets.py build \
  --out-dir "$SCRATCH/release-assets" \
  --cache-root "$SCRATCH/catalog-cache" \
  --allow-network
```

`--allow-network` fetches missing pinned upstream resources for formula
bundles through the explicit resource policy; omit it to build from an already
verified cache. The build emits:

- `pyxsd_catalog-<version>-py3-none-any.whl`, with the strict `release.json`
  embedded at `pyxsd_catalog/manifests/release.json`;
- one deterministic `pyxsd_catalog-<formula>-<revision>-<version>.tar.zst`
  bundle for every shipped formula with declared content (initially the
  XHTML-to-DOCX Pandoc formula and the XRechnung invoice formula, whose closure
  includes both old and new XHTML implementations);
- `release-index.json`, the rich schema-versioned catalog release metadata;
- `release.json`, the strict version-1 projection consumed by pyxsd; and
- `SHA256SUMS`, covering the wheel, bundles, and both index files.

Bundle contents carry only formula content: exact record/resource identities,
NOTICE text, and any upstream license files extracted from verified archives.
The wheel retains the package `NOTICE`, `LICENSE`, and `licenses/` files.

Build into a second empty directory to confirm deterministic asset names and
digests, then compare the directories with `diff -r`.

## Verify offline

`verify` checks the release directory, every checksum and size, the wheel's
embedded strict `release.json` and legal files, and the declared core range.
It records the installed core version's compatibility; a `1.5.0` candidate
fails this metadata check as described above until core release preparation
produces a compatible version.

```sh
"$SCRATCH/release-env/bin/python" -I scripts/build_release_assets.py verify \
  --directory "$SCRATCH/release-assets" \
  --core-version 1.6.0
```

Verify every bundle imports offline into a fresh verified cache without
network access. Install the built release wheel and candidate core in a clean
environment, then import each bundle with explicit byte budgets:

```sh
"$SCRATCH/release-env/bin/python" -I -m pyxsd catalog import \
  "$SCRATCH/release-assets"/pyxsd_catalog-xhtml-docx-1-0.1.0.tar.zst \
  --cache-root "$SCRATCH/import-cache" \
  --max-source-bytes 268435456 --max-member-bytes 268435456
"$SCRATCH/release-env/bin/python" -I -m pyxsd catalog import \
  "$SCRATCH/release-assets"/pyxsd_catalog-xrechnung-invoice-pdf-1-0.1.0.tar.zst \
  --cache-root "$SCRATCH/import-cache" \
  --max-source-bytes 268435456 --max-member-bytes 268435456
```

Run the installed-wheel suite and patch coverage as described in
[CONTRIBUTING.md](../CONTRIBUTING.md) before treating a candidate as ready.

## Manual release workflow

`.github/workflows/release.yml` is `workflow_dispatch` only, has read-only
permissions, requires an explicit candidate core wheel URL and SHA-256, and
defaults `dry_run` to `true`. It builds twice, compares the digests, verifies
the result, and imports the bundles offline in a fresh environment. It never
creates a tag, draft release, GitHub release, asset upload, or package upload.
No publication step exists in the workflow; a dry-run dispatch is only
validation.

Tagging and publishing are separate manual steps, performed only after
separate explicit maintainer authorization:

```sh
# Build and verify the exact assets first; keep the digests in the record.
git tag -s v<version> -m "pyxsd-catalog <version>"
# Create a draft GitHub release for the exact tag and upload the verified
# wheel, bundles, release.json, release-index.json, and SHA256SUMS manually.
# Publish distributions to the package index only after reviewing those files.
```

## Actual release-host redirect gate

Before claiming that `pyxsd catalog install --allow-network` works against the
proposed GitHub release URL, a maintainer-authorized dry run must create the
draft release/upload and run `catalog install --allow-network` against the
exact `<origin>/<tag>/<asset>` URL from `release-index.json`. Record the
redirect chain and final origin. GitHub release downloads redirect to another
host; pyxsd's same-origin final-URL policy must accept the resulting origin or
the installation must fail closed. If the redirect violates the policy, stop,
choose compatible hosting, or review a separate core policy change rather than
weakening the check or claiming one-command installation.

This gate is not authorized by asset dry-run validation. The current rehearsal
does not create a draft release or upload assets; it remains pending explicit
maintainer authorization and must be reported as pending until it passes.
