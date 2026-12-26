# XRechnung sources, embedded assets, and rights evidence

The XRechnung family ships two small catalog-authored presentation assets
inside the `pyxsd-catalog` distribution and pins its validation content as
externally managed archives. Nothing here is fetched implicitly.

## Embedded presentation assets

Both assets live in `src/pyxsd_catalog/xrechnung/assets/`, ship in the wheel
and sdist, and are declared as package-relative `ResourceRecord.path`
resources in `src/pyxsd_catalog/xrechnung/manifests/publication.toml`. They are
read lazily through `importlib.resources` under the `pyxsd_catalog` package
anchor and verified against their SHA-256 and byte size on every read.

| Resource ID | Path | Bytes | SHA-256 | Media type |
| --- | --- | ---: | --- | --- |
| `catalog:pyxsd-catalog/resource/ubl-invoice-xhtml-xsl@1` | `xrechnung/assets/invoice-xhtml.xsl` | 11,563 | `c5546bea0c4135cf210d8aac7507666bbe57acfa6487364d0f7e145dca2efb6b` | `application/xslt+xml` |
| `catalog:pyxsd-catalog/resource/xrechnung-invoice-css@1` | `xrechnung/assets/invoice.css` | 3,074 | `2de569a6f3e2bc5ccf30a1a570a4a83b3ffe6b4f2cfbd99a9f0f7913a2afade7` | `text/css` |

- `invoice-xhtml.xsl` is the UBL Invoice to XHTML presentation stylesheet used
  by the atomic `catalog:pyxsd-catalog/transform/ubl-invoice-xhtml@1` edge. It
  copies amounts, quantities, and percentages with `value-of`, so exact
  lexical values reach the page unchanged, and links
  `styles/invoice.css`.
- `invoice.css` is the XRechnung invoice print stylesheet with no external
  references (`@import` and `url(` are absent). The family's own
  `catalog:pyxsd-catalog/transform/xrechnung-invoice-xhtml-package@1` edge
  references it by canonical resource ID; the shared
  `catalog:pyxsd-catalog/transform/xhtml-resources@1` edge names only the
  catalog's default stylesheet.

## Provenance, license, and revision boundary

Both files are catalog-owned Apache-2.0 source (see the repository `LICENSE`
and `NOTICE`). They were first published as the external
`components/xrechnung/` component revision in repository commit
`98afd6ee12ccef42e876458d0ec609eacf8bcae5`, pinned by immutable raw URL and
digest. They are now embedded at component revision 1 so ordinary schema and
XSLT compilation needs no network access and no cache extraction.

Their revision and publication are independent of the `pyxsd-catalog` Python
package release: changing these bytes requires a new reviewed resource
revision (and therefore a new lock/provenance change), never an in-place edit
of revision 1. Licensing of the UBL and XRechnung schemas and validation
artifacts they accompany is separate and remains with their upstream owners.

The version-1 `invoice-xhtml.xsl` recognizes only the `true` lexical form of
`cbc:ChargeIndicator`; XML Schema boolean `1` is not distinguished there. The
Python invoice projection accepts both `true` and `1`. Updating the stylesheet
bytes is deferred to a new component revision.

## Pinned validation archives (not bundled)

`src/pyxsd_catalog/xrechnung/manifests/validation.toml` declares the EN 16931
and KoSIT XRechnung Schematron archives and the KoSIT test-suite sample as
externally managed, HTTPS-pinned resources with archive digest, byte size,
member name, member digest, license, and role:

- `catalog:pyxsd-catalog/resource/en16931-ubl-validation@validation-1.3.16`:
  <https://github.com/ConnectingEurope/eInvoicing-EN16931/releases/download/validation-1.3.16/en16931-ubl-1.3.16.zip>
  (2,650,024 bytes; member `schematron/EN16931-UBL-validation.sch`)
- `catalog:pyxsd-catalog/resource/xrechnung-ubl-validation@2.6.0`:
  <https://projekte.kosit.org/api/v4/projects/356/packages/maven/de/xeinkauf/xrechnung-3.0.2-schematron/2.6.0/xrechnung-3.0.2-schematron-2.6.0.zip>
  (66,380 bytes; member `schematron/ubl/XRechnung-UBL-validation.sch`)
- `catalog:pyxsd-catalog/resource/kosit-xrechnung-sample@v2026-08-31`:
  <https://github.com/itplr-kosit/xrechnung-testsuite/archive/refs/tags/v2026-08-31.zip>
  (5,610,899 bytes; member
  `xrechnung-testsuite-2026-08-31/src/test/business-cases/standard/01.01a-INVOICE_ubl.xml`)

All three are Apache-2.0 under their upstream notices and are not included in
the Python wheel or source distribution. They are acquired explicitly through
`SchemaSource.fetch()` (validation rules, under their declared acquisition
origins) or `Catalog.fetch()` (the sample invoice) into the user's verified
store; later runs are offline.
