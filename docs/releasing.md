# Releasing pyxsd-catalog

A catalog release is assembled from one installed catalog snapshot. The same
snapshot produces the Python, TOML, and embedded-asset wheel and source
distribution, one deterministic selected-route content bundle for every locked
selection that declares content, and checksums. Build, verify, tag, and publish
are separate operations; nothing in this repository tags, uploads, or publishes
automatically.

## Compatibility

The tested line is `pyxsd>=1.6,<2`, the release that carries the public
catalog, schema-source, pipeline, provider, and MCP interfaces this catalog
requires. Released PyPI pyxsd `1.5.0` predates those interfaces and is
deliberately excluded.

A candidate core wheel built from the current pyxsd head still carries
`1.5.0` metadata until core release preparation bumps `__version__` and
regenerates its stamped goldens (see pyxsd's own release instructions).
Runtime rehearsal on that candidate wheel validates the catalog behavior, but
publishing requires a core release whose installed metadata is inside the
declared range; do not weaken the range or fake the version to make a dry run
pass.

## What a release contains

- `pyxsd_catalog-<version>-py3-none-any.whl` and the source distribution:
  Python modules, the family `manifests/**/*.toml` records, and the
  package-embedded assets declared by `ResourceRecord.path` (the XRechnung
  presentation and print stylesheets and the default XHTML package stylesheet).
  The wheel and sdist carry the package `LICENSE` and `NOTICE` legal files and
  no component payloads or third-party component terms. The sdist additionally
  carries the test suite (except the CI-contract tests), the `examples/svg`
  family, and the architecture, contribution, and release documentation.
- One deterministic content bundle per locked selection with declared content,
  built with `pyxsd catalog bundle build` from verified cache bytes only: exact
  record and resource identities, the complete upstream archives of the
  selected closure, a canonical `bundle.json` index, a deterministic `NOTICE`,
  and any upstream license members. The SVG PNG and PDF selections carry the
  dated W3C SVG Tiny 1.2 archive; the XRechnung selections carry the UBL, EN
  16931, and KoSIT validation archives; the Pandoc selections carry the
  validation grammar component with its GPL notice and license text. The SVG
  bundles' `NOTICE` carries the W3C archive's recorded license evidence (W3C
  document use rules, the `style/W3C-WD.css` copyright-software notice, and the
  CC BY-SA 3.0 self-declaration in `examples/metadata-license.svg`) alongside
  the complete archive; publishing or redistributing that bundle requires
  separate clearance and all recorded notices. The
  matching `CatalogLock` of each selection records the same closure.
- `SHA256SUMS` covering the wheel, sdist, every bundle, and the locks.

Bundles carry content only, never code, installers, or runtime environments.
Component notices and license files travel with the bundles that carry them;
the Python wheel retains only its Apache `LICENSE` and `NOTICE` legal files.

## Build the assets

Use a clean Python 3.11–3.15 environment outside both checkouts. Install the
candidate core wheel with its `bundles` extra and the built base catalog wheel;
do not use an editable catalog checkout. The base catalog wheel is built from
the repository before any release metadata is generated.

```console
$ uv build --wheel --out-dir "$SCRATCH/catalog-dist"
$ uv build --sdist --out-dir "$SCRATCH/catalog-dist"
$ uv venv --python 3.13 "$SCRATCH/release-env"
$ uv pip install --python "$SCRATCH/release-env/bin/python" \
    "$SCRATCH/core-dist"/pyxsd-*.whl[bundles] \
    "$SCRATCH/catalog-dist"/pyxsd_catalog-*.whl
```

Provision the verified cache explicitly, then build each selected bundle and
its matching lock offline from that cache. The commands below run from a
directory that already holds the pinned W3C SVG archive in `.cache` (for
example after `python -I examples/svg/download_sources.py --cache-root .cache`)
and show the two SVG selections; the XRechnung and Pandoc selections follow
the same shape with their own transform lists and `--allow-origin` grants for
their pinned origins:

```sh
mkdir -p release import-cache
pyxsd catalog lock create release/svg-png.lock.json catalog:pyxsd-catalog/formula/svg-png@1 --transform catalog:pyxsd-catalog/transform/svg-png-resvg@1 --installed-catalogs --offline --cache-root .cache
pyxsd catalog bundle build catalog:pyxsd-catalog/formula/svg-png@1 --transform catalog:pyxsd-catalog/transform/svg-png-resvg@1 --installed-catalogs --offline --cache-root .cache --output release/pyxsd_catalog-svg-png-1.tar.zst
pyxsd catalog lock create release/svg-pdf.lock.json catalog:pyxsd-catalog/formula/svg-pdf@1 --transform catalog:pyxsd-catalog/transform/svg-xhtml-package@1 --transform catalog:pyxsd-catalog/transform/xhtml-pdf@1 --installed-catalogs --offline --cache-root .cache
pyxsd catalog bundle build catalog:pyxsd-catalog/formula/svg-pdf@1 --transform catalog:pyxsd-catalog/transform/svg-xhtml-package@1 --transform catalog:pyxsd-catalog/transform/xhtml-pdf@1 --installed-catalogs --offline --cache-root .cache --output release/pyxsd_catalog-svg-pdf-1.tar.zst
```

Import every bundle into a fresh verified cache without network access and
verify each lock against the installed records:

```sh
pyxsd catalog import release/pyxsd_catalog-svg-png-1.tar.zst --installed-catalogs --cache-root import-cache --max-source-bytes 268435456 --max-member-bytes 268435456
pyxsd catalog import release/pyxsd_catalog-svg-pdf-1.tar.zst --installed-catalogs --cache-root import-cache --max-source-bytes 268435456 --max-member-bytes 268435456
pyxsd catalog lock verify release/svg-pdf.lock.json --installed-catalogs --offline --cache-root import-cache --max-source-bytes 268435456 --max-member-bytes 268435456
```

Finally record the checksums of the wheel, sdist, bundles, and locks beside
the artifacts:

```console
$ (cd release && shasum -a 256 "$SCRATCH/catalog-dist"/*.whl "$SCRATCH/catalog-dist"/*.tar.gz *.tar.zst *.lock.json > SHA256SUMS)
```

Build into a second empty directory to confirm deterministic bundle names and
digests, then compare the directories with `diff -r`. Changing an asset's
path, bytes, or embedded/external origin is a resource revision and a
lock/provenance change, never a path edit that leaves dependent transforms
unchanged.

### Release asset builder

The standalone release metadata builder (`scripts/build_release_assets.py`
with `pyxsd_catalog.release`) works from an installed catalog snapshot. It
enumerates every declared formula route discovered through core
`FormulaPreflight.describe`, builds one deterministic selected-route bundle
for each route whose closure declares content, and writes the base wheel,
the rich `release-manifest.json`, the strict version-1 `release.json`
projection consumed by `pyxsd catalog install`, and `SHA256SUMS` beside the
bundles. `build` rejects an editable catalog checkout, a source snapshot that
differs from the installed wheel, and missing verified cache bytes unless
`--allow-network` is explicitly passed; `verify` checks the directory,
digests, wheel contents and legal files, and declared core compatibility.
The rich manifest lists every discovered route so explicit locks and bundle
imports can select any of them; `release.json` maps each formula to its
default sorted route. The source distribution is built and checksummed
separately with the commands above.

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
defaults `dry_run` to `true`. It builds twice, compares the digests, verifies
the result, and imports the bundles offline in a fresh environment. It never
creates a tag, draft release, GitHub release, asset upload, or package upload.
No publication step exists in the workflow; a dry-run dispatch is only
validation.

Tagging and publishing are separate manual steps, performed only after
separate explicit maintainer authorization:

```console
$ git tag -s v<version> -m "pyxsd-catalog <version>"
$ # Create a draft GitHub release for the exact tag and upload the verified
$ # wheel, sdist, selected bundles, locks, and SHA256SUMS manually. Publish
$ # distributions to the package index only after reviewing those files.
```
