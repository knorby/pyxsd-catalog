# Releasing pyxsd-catalog

A catalog release is assembled from one installed catalog snapshot. The same
snapshot produces the Python and TOML-only wheel, one selected-implementation
bundle for every formula implementation with declared content, a SHA-256
manifest, a rich catalog-owned release index, and the standalone strict
version-1 `release.json` projection. `pyxsd catalog import <selected bundle>`
is the supported install path today; package-based `pyxsd catalog install`
discovery is blocked because the wheel embeds no release index. Build, verify,
tag, and publish are separate operations; nothing in this repository tags,
uploads, or publishes automatically.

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

The rich `release-index.json` uses schema version 2. The index also records the
supported manifest grammar versions (`1` and `2`) and the declared provider
protocol (`1`), along with the exact catalog record and resource identities, the
wheel and bundle names, digests, sizes, NOTICE digests, and upstream license
files. Its standalone strict `release.json` projection remains version 1 for
pyxsd's existing core reader. `release.py` owns and validates this rich metadata
without requiring any new pyxsd API.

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

`--allow-network` fetches missing pinned upstream resources for the selected
resource closures through the explicit resource policy; omit it to build from
an already verified cache. The build emits:

- `pyxsd_catalog-<version>-py3-none-any.whl`, a Python and TOML-only package
  with its package `LICENSE` and `NOTICE` under `.dist-info/licenses/`. The
  wheel does not embed `release.json`, has no package `licenses/` directory,
  and carries no component payloads or third-party component terms;
- one deterministic selected-implementation bundle for every formula
  implementation with declared content. The deterministic name includes the
  formula name and revision and the implementation name and revision:
  `pyxsd_catalog-<formula>-<revision>-<implementation>-<implementation-revision>-<version>.tar.zst`.
  Initially this emits the XHTML-to-DOCX Pandoc selection and the
  XRechnung invoice selections `xrechnung-reportlab@1`,
  `xrechnung-xhtml-weasyprint@1`, and `xrechnung-xhtml-weasyprint@2`. The
  ReportLab bundle excludes the XSL stylesheet, CSS, and WeasyPrint-only
  content; each XHTML/WeasyPrint bundle includes them together with its nested
  implementation resources. Every selected bundle matches its selected
  `CatalogLock` closure;
- `release-index.json`, the rich schema-version-2 catalog release metadata
  whose `assets.bundles` entries are keyed by selected implementation ID and
  include the `implementation` field. It lists every selected implementation;
- `release.json`, the standalone strict version-1 projection for release
  records. It maps each formula to exactly one default selected bundle: the
  first resolved implementation with declared content. Alternative selected
  bundles appear only in `release-index.json` for explicit manual installation.
  Package-based `catalog install` discovery is blocked, and core release
  discovery is not redesigned; and
- `SHA256SUMS`, covering the wheel, every selected bundle, and both index
  files.

Bundle contents carry only formula content: exact record/resource identities,
NOTICE text, and any upstream license files extracted from verified archives.
Component notices and license files travel with the offline bundles that carry
them; for example, the Pandoc bundle retains the GPL `COPYING` file and
modification notice, while the Python wheel retains only its Apache `LICENSE`
and `NOTICE` legal files under `.dist-info/licenses/`.

The SVG Tiny 1.2 record closure pins the dated W3C Recommendation archive
(`REC-SVGTiny12-20081222.zip`). The whole archive has been reviewed and its
terms are recorded in `NOTICE`: W3C document use rules with liability and
trademark notices on the dated Overview document, a W3C copyright-software
notice in the bundled stylesheet, W3C copyright comments in two test-example
SVG files, and one example file (`examples/metadata-license.svg`) that
declares CC BY-SA 3.0 for itself. The archive is fetched from `www.w3.org`
through the verified store when a selected closure needs it and is never
redistributed in the wheel, sdist, or offline packs; pack redistribution of
that archive remains prohibited without separate clearance and would have to
carry the recorded notices, including the attribution and share-alike terms
for the CC BY-SA example file.

Build into a second empty directory to confirm deterministic asset names and
digests, then compare the directories with `diff -r`.

## Verify offline

`verify` checks the release directory, every checksum and size, the rich
`release-index.json` and its standalone strict `release.json` projection
against each other, the wheel's Python/TOML-only package contents and legal
files, and the declared core range. The wheel does not embed `release.json`.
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
environment, then import the default and alternative selected bundles with
explicit byte budgets:

```sh
"$SCRATCH/release-env/bin/python" -I -m pyxsd catalog import \
  "$SCRATCH/release-assets"/pyxsd_catalog-xhtml-docx-2-xhtml-docx-pandoc-2-0.1.0.tar.zst \
  --cache-root "$SCRATCH/import-cache" \
  --max-source-bytes 268435456 --max-member-bytes 268435456
"$SCRATCH/release-env/bin/python" -I -m pyxsd catalog import \
  "$SCRATCH/release-assets"/pyxsd_catalog-xrechnung-invoice-pdf-1-xrechnung-reportlab-1-0.1.0.tar.zst \
  --cache-root "$SCRATCH/import-cache" \
  --max-source-bytes 268435456 --max-member-bytes 268435456
"$SCRATCH/release-env/bin/python" -I -m pyxsd catalog import \
  "$SCRATCH/release-assets"/pyxsd_catalog-xrechnung-invoice-pdf-1-xrechnung-xhtml-weasyprint-2-0.1.0.tar.zst \
  --cache-root "$SCRATCH/import-cache" \
  --max-source-bytes 268435456 --max-member-bytes 268435456
```

The strict `release.json` asset names only the default bundle for each formula.
`pyxsd catalog import <selected bundle>` is the supported install path today.
To install an alternative selected implementation offline, import its
deterministic bundle named in `release-index.json` manually; the rich index is
the catalog of every selection. Package-based release discovery remains
blocked rather than being worked around with an embedded JSON payload.

Run the installed-wheel suite and patch coverage as described in
[CONTRIBUTING.md](../CONTRIBUTING.md) before treating a candidate as ready.

## External component publication gate

The Pandoc validation grammar archive URL recorded in the manifest is
deliberately unpublished until maintainer review authorizes creating the
external repository and release asset. The catalog-owned component URLs under
`raw.githubusercontent.com` also pin the component publication commit and are
not live until that commit is published. Tests exercise verified offline
acquisition through the local archive hook named by
`PYXSD_PANDOC_COMPONENT_ARCHIVE`, the checkout component sources, or fake
transports; they never claim either unpublished location is available. The Python wheel and source distribution remain
Apache-2.0 only, while the Pandoc offline bundle carries the component's GPL
notice and license text. Actual HTTPS availability of that component archive
is a post-review publication gate, like the release-host redirect gate below.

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
# wheel, selected bundles, release.json, release-index.json, and SHA256SUMS
# manually. The standalone release.json is a release asset, not embedded in
# the wheel. Publish distributions to the package index only after reviewing
# those files.
```

## Actual release-host redirect gate

Both package-based release discovery and the actual release-host redirect gate
are blocked for this wheel. Core reads only a package-embedded release index;
this Python/TOML-only wheel intentionally has none, so `pyxsd catalog install`
stops with "has no release index to install from" before any download.
`pyxsd catalog import <selected bundle>` is the supported install path today.

Before claiming that `pyxsd catalog install --allow-network` works against the
proposed GitHub release URL, a maintainer-authorized dry run must create the
draft release/upload and run `catalog install --allow-network` against the
exact `<origin>/<tag>/<asset>` URL from `release-index.json` using a
core/package combination that provides a supported package-embedded index.
Record the redirect chain and final origin. GitHub release downloads redirect
to another host; pyxsd's same-origin final-URL policy must accept the resulting
origin or the installation must fail closed. If the redirect violates the
policy, stop, choose compatible hosting, or review a separate core policy
change rather than weakening the check or claiming one-command installation.

This gate is not authorized by asset dry-run validation. The current rehearsal
does not create a draft release or upload assets; it remains pending explicit
maintainer authorization and must be reported as pending until it passes.
