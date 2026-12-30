# Releasing pyxsd-catalog

A catalog release is assembled from one installed catalog snapshot. The same
snapshot produces the Python, TOML, and embedded-asset wheel and source
distribution, one deterministic selected-route content bundle for every
structurally eligible route whose closure declares content, and checksums.
Build, verify, tag, and publish are separate operations; nothing in this
repository tags, uploads, or publishes automatically.

## Compatibility

The tested line is `pyxsd>=1.6,<2`, the release that carries the public
catalog, schema-source, pipeline, provider, and MCP interfaces this catalog
requires. Released PyPI pyxsd `1.5.0` predates those interfaces and is
deliberately excluded.

Candidate verification uses the explicit, digest-verified `1.6.0` core wheel.
The candidate `uv.lock` records core's version and dependencies without a
published wheel or sdist. Full `uv sync --locked` cannot install it, and
publishing core does not change the checked-in lock. After core publication,
refresh and commit the lock before tagging or publishing the catalog. Check it
using the release environment prepared below:

```console
$ uv lock --refresh-package pyxsd --upgrade-package pyxsd
$ uv sync --locked --dry-run
$ "$SCRATCH/release-env/bin/python" -I scripts/build_release_assets.py check-lock
```

## What a release contains

A release has one verified directory and separately built material. The two
never share a directory, because the verifier checks an exact file list.

The **release asset directory** is what `scripts/build_release_assets.py
build` writes and `verify` checks. It contains exactly these files and nothing
else:

```text
pyxsd_catalog-<version>-py3-none-any.whl
pyxsd_catalog-<formula>-<revision>-<route>-<version>.tar.zst
release-manifest.json
release.json
SHA256SUMS
```

- `pyxsd_catalog-<version>-py3-none-any.whl`: Python modules, the family
  `manifests/**/*.toml` records, and the package-embedded assets declared by
  `ResourceRecord.path`, plus the owning families' `SOURCES.md` and the
  package `LICENSE` and `NOTICE`. External component archives travel with the
  selected bundles that need them.
- One `pyxsd_catalog-<formula>-<revision>-<route>-<version>.tar.zst` bundle
  per structurally eligible route whose closure declares content, built with
  verified cache bytes only: exact record and resource identities, the complete
  upstream archives of the selected closure, a canonical `bundle.json` index,
  a deterministic `NOTICE`, and any upstream license members. The SVG PNG and
  PDF selections carry the dated W3C SVG Tiny 1.2 archive; the XRechnung
  selections carry the UBL, EN 16931, and KoSIT validation archives; the
  Pandoc selections carry the validation grammar component with its GPL notice
  and license text. The SVG bundles' `NOTICE` carries the W3C archive's
  recorded license evidence (W3C document use rules, the
  `style/W3C-WD.css` copyright-software notice, and the CC BY-SA 3.0
  self-declaration in `examples/metadata-license.svg`) alongside the complete
  archive; publishing or redistributing that bundle requires separate
  clearance and all recorded notices.
- `release-manifest.json`, the version-3 rich index. `catalog_records` lists
  records owned by the catalog distribution and `assets.bundles` holds exactly
  one bundle per structurally eligible route whose closure declares content.
  A route core reports as ineligible is never bundled, and neither is an
  eligible route whose closure declares no content: such a route has no bundle
  and no index entry, although the selection was made only after core has
  returned every candidate. Each bundle separates its catalog-owned `records`
  from `core_providers`, whose only supported entry is
  `catalog:pyxsd/provider/xslt@1`. Verification checks those lists against the
  version-1 `bundle.json` record list. The wheel entry pins declared package
  assets and family notices. `release.json` is the strict version-1 projection
  consumed by `pyxsd catalog install` that maps each formula to its default
  route.
- `SHA256SUMS`, covering exactly the wheel, every bundle, and both indexes.

`verify` requires that exact membership: a source distribution, a lock file,
or any other file inside the directory is rejected as unexpected.
`.github/workflows/release.yml` builds the directory twice, compares the two
with `diff -r`, verifies the result, and imports every bundle offline in a
fresh environment.

The **separately built material** stays outside the release asset directory and
is checksummed where it is staged:

- The source distribution, built with `uv build --sdist`. It carries the test
  suite (except the CI-contract tests), the example families under `examples/`,
  and the architecture, contribution, and release documentation, and is never
  placed in the release asset directory.
- Version-1 locks, the optional operator records of a selection created with
  `pyxsd catalog lock create` (see the manual selection checks below). The
  builder never writes them.

Bundles carry content only, never code, installers, or runtime environments.
Component notices and license files travel with the bundles that carry them;
the Python wheel carries its Apache `LICENSE`, `NOTICE`, and family source notes.

## Build the release asset directory

Use a clean Python 3.11–3.15 environment outside both checkouts. Install the
candidate core wheel with its `bundles` extra and the built base catalog wheel;
do not use an editable catalog checkout. The base catalog wheel and the source
distribution are built from the repository before any release metadata is
generated.

```console
$ uv build --wheel --out-dir "$SCRATCH/catalog-dist"
$ uv build --sdist --out-dir "$SCRATCH/catalog-dist"
$ uv venv --python 3.13 "$SCRATCH/release-env"
$ uv pip install --python "$SCRATCH/release-env/bin/python" \
    "$SCRATCH/core-dist"/pyxsd-*.whl[bundles] \
    "$SCRATCH/catalog-dist"/pyxsd_catalog-*.whl
```

The standalone release asset builder (`scripts/build_release_assets.py` with
`pyxsd_catalog.release`) works from that installed snapshot. It enumerates
every formula route discovered through core `FormulaPreflight.describe`, builds
one deterministic selected-route bundle for each structurally eligible route
whose closure declares content, rebuilds the wheel from the checkout, and
writes the rich `release-manifest.json`, the strict version-1 `release.json`,
and `SHA256SUMS` into an output directory that must be absent or empty. A route
core reports as structurally ineligible is never bundled; a malformed record,
an exhausted search budget, or a lock failure aborts the build instead of
narrowing the selection. It rejects an editable catalog checkout and a source
snapshot that differs from the installed wheel. Missing verified cache bytes
are fetched only when `--allow-network` is explicitly passed; without it the
build stays offline and fails on anything missing. Build twice, compare, and
verify, exactly as the release workflow does:

```console
$ "$SCRATCH/release-env/bin/python" -I scripts/build_release_assets.py build \
    --out-dir "$SCRATCH/release-assets" --cache-root "$SCRATCH/cache" --allow-network
$ "$SCRATCH/release-env/bin/python" -I scripts/build_release_assets.py build \
    --out-dir "$SCRATCH/release-assets-repeat" --cache-root "$SCRATCH/cache" --allow-network
$ diff -r "$SCRATCH/release-assets" "$SCRATCH/release-assets-repeat"
$ "$SCRATCH/release-env/bin/python" -I scripts/build_release_assets.py verify \
    --directory "$SCRATCH/release-assets"
```

Two builds of one snapshot must compare equal. `verify` checks the exact
directory membership, digests and sizes, wheel contents and legal files, the
strict projection byte-for-byte, and the declared core compatibility. Changing
an asset's path, bytes, or embedded/external origin is a resource revision and
a lock/provenance change, never a path edit that leaves dependent transforms
unchanged.

## Check a selection by hand

The manual commands below exercise the same core interfaces the builder
uses—version-1 locks, bundle building, offline import, and lock
verification—on a staging directory of their own. That directory is not the
release asset directory: `verify` rejects the locks and formula-named bundles
it produces, and only the builder writes the publishable directory.

The commands run from a directory that already holds the pinned W3C SVG
archive in `.cache` (for example after
`python -I examples/svg/download_sources.py --cache-root .cache`) and show the
two SVG selections; the XRechnung and Pandoc selections follow the same shape
with their own transform lists and `--allow-origin` grants for their pinned
origins:

```sh
mkdir -p staging import-cache
pyxsd catalog lock create staging/svg-png.lock.json catalog:pyxsd-catalog/formula/svg-png@1 --transform catalog:pyxsd-catalog/transform/svg-png-resvg@1 --installed-catalogs --offline --cache-root .cache
pyxsd catalog bundle build catalog:pyxsd-catalog/formula/svg-png@1 --transform catalog:pyxsd-catalog/transform/svg-png-resvg@1 --installed-catalogs --offline --cache-root .cache --output staging/pyxsd_catalog-svg-png-1.tar.zst
pyxsd catalog lock create staging/svg-pdf.lock.json catalog:pyxsd-catalog/formula/svg-pdf@1 --transform catalog:pyxsd-catalog/transform/svg-xhtml-package@1 --transform catalog:pyxsd-catalog/transform/xhtml-pdf@1 --installed-catalogs --offline --cache-root .cache
pyxsd catalog bundle build catalog:pyxsd-catalog/formula/svg-pdf@1 --transform catalog:pyxsd-catalog/transform/svg-xhtml-package@1 --transform catalog:pyxsd-catalog/transform/xhtml-pdf@1 --installed-catalogs --offline --cache-root .cache --output staging/pyxsd_catalog-svg-pdf-1.tar.zst
```

Import every bundle into a fresh verified cache without network access and
verify each lock against the installed records:

```sh
pyxsd catalog import staging/pyxsd_catalog-svg-png-1.tar.zst --installed-catalogs --cache-root import-cache --max-source-bytes 268435456 --max-member-bytes 268435456
pyxsd catalog import staging/pyxsd_catalog-svg-pdf-1.tar.zst --installed-catalogs --cache-root import-cache --max-source-bytes 268435456 --max-member-bytes 268435456
pyxsd catalog lock verify staging/svg-pdf.lock.json --installed-catalogs --offline --cache-root import-cache --max-source-bytes 268435456 --max-member-bytes 268435456
```

Checksum the source distribution and any staged locks beside that material;
the release asset directory already carries its own `SHA256SUMS`:

```console
$ (cd "$SCRATCH/catalog-dist" && shasum -a 256 ./*.tar.gz > SDIST.SHA256SUMS)
```

## Verify offline

`pyxsd catalog lock verify` checks each lock against the installed records,
and `pyxsd catalog import` verifies a bundle's whole input against the trusted
catalog records and an optional `CatalogLock` before publishing any object, so
a bad bundle publishes nothing and a repeat import reports what was already
present. The import commands above run with no network access.

Both operations are offline: `catalog import` is the supported installation
path for a released selection, and `pyxsd catalog install` resolves only a
package-embedded release index, which this Python, TOML, and asset wheel
intentionally does not embed. Run the installed-wheel suite and patch coverage
as described in [CONTRIBUTING.md](../CONTRIBUTING.md) before treating a
candidate as ready; that suite includes the cross-distribution SVG example and
client workflow gates inside the `suite` harness mode on both supported
confinement platforms (`ubuntu-latest` bubblewrap and `macos-15` `sandbox-exec`)
with `PYXSD_REQUIRE_PANDOC=1` and pinned `resvg` `0.51.0`. No release, upload,
or tag is part of candidate verification.

## External component publication gates

The Pandoc validation grammar archive URL recorded in `pandoc/manifests/xml.toml`
is deliberately unpublished until maintainer review authorizes creating the
external repository and release asset. The catalog-owned OASIS catalog component
URLs under `raw.githubusercontent.com` pin the component publication commit and
are not live until that commit is published. Tests exercise verified offline
acquisition through the local archive hook named by
`PYXSD_PANDOC_COMPONENT_ARCHIVE`, the checkout component sources, or fake
transports; they never claim an unpublished location is available. The Python
wheel and source distribution remain Apache-2.0 only, while the Pandoc bundle
carries the component's GPL notice and license text. Actual HTTPS availability
of those components is a post-review publication gate.

Before claiming that `pyxsd catalog install --allow-network` works against a
proposed GitHub release URL, a maintainer-authorized dry run must create the
draft release and upload and run the installation against the exact
`<origin>/<tag>/<asset>` URL using a core and package combination that provides
a supported package-embedded index. GitHub release downloads redirect to
another host; pyxsd's same-origin final-URL policy must accept the resulting
origin or the installation must fail closed. If the redirect violates the
policy, stop, choose compatible hosting, or review a separate core policy
change rather than weakening the check or claiming one-command installation.

## Manual release workflow

`.github/workflows/release.yml` is `workflow_dispatch` only, has read-only
permissions, requires an explicit candidate core wheel URL and SHA-256, and
defaults `dry_run` to `true`. With `dry_run: false`, the workflow first requires
a refreshed, installable core lock. It builds the release asset directory twice,
compares the two with `diff -r`, verifies the result, and imports the bundles
offline in a fresh environment. It never creates a tag, draft release, GitHub
release, asset upload, or package upload. No publication step exists in the
workflow; a dry-run dispatch is only validation.

Tagging and publishing are separate manual steps, performed only after
separate explicit maintainer authorization:

```console
$ git tag -s v<version> -m "pyxsd-catalog <version>"
$ # Create a draft GitHub release for the exact tag and upload the verified
$ # release asset directory unchanged, then the separately built and
$ # checksummed source distribution. Publish distributions to the package
$ # index only after reviewing those files.
```
