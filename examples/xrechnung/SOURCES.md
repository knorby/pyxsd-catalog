# XRechnung example source

The KoSIT XRechnung test-suite example invoice is pinned by
[`validation.toml`](../../src/pyxsd_catalog/xrechnung/manifests/validation.toml)
as `catalog:pyxsd-catalog/resource/kosit-xrechnung-sample@v2026-08-31`:

- Archive: <https://github.com/itplr-kosit/xrechnung-testsuite/archive/refs/tags/v2026-08-31.zip>
  (5,610,899 bytes).
- Member: `xrechnung-testsuite-2026-08-31/src/test/business-cases/standard/01.01a-INVOICE_ubl.xml`.
- License: Apache-2.0 under the upstream notice.

The sample is explicitly fetched with `Catalog.fetch()`; the archive is not
in the Python distribution. The [XRechnung family source notice](../../src/pyxsd_catalog/xrechnung/SOURCES.md)
covers the validation archives and the packaged stylesheet.
