# XRechnung sources, embedded assets, and rights evidence

The XRechnung family ships one catalog-authored presentation asset
inside the `pyxsd-catalog` distribution and pins its validation content as
externally managed archives. Nothing here is fetched implicitly.

## Embedded presentation asset

The stylesheet lives in `src/pyxsd_catalog/xrechnung/assets/`, ships in the
wheel and sdist, and is declared by `ResourceRecord.path` in
`src/pyxsd_catalog/xrechnung/manifests/transforms/ubl-invoice-xhtml.toml`. Its bytes are read
lazily through `importlib.resources` under the `pyxsd_catalog` package anchor
and verified against their SHA-256 and byte size on every read.

| Resource ID | Path | Bytes | SHA-256 | Media type |
| --- | --- | ---: | --- | --- |
| `catalog:pyxsd-catalog/resource/ubl-invoice-xhtml-xsl@1` | `xrechnung/assets/invoice-xhtml.xsl` | 14,569 | `99b76515e4aebf96764681ba914696fb5f4a436ef1b5feb61b74da8167b88dd4` | `application/xslt+xml` |

- `invoice-xhtml.xsl` is the UBL Invoice to XHTML presentation stylesheet used
  by the atomic `catalog:pyxsd-catalog/transform/ubl-invoice-xhtml@1` edge. It
  copies amounts, quantities, and percentages with `value-of`, so exact
  lexical values reach the page unchanged, and embeds the invoice print rules
  in `<style>`. The shared `catalog:pyxsd-catalog/transform/xhtml-resources@1`
  edge packages the resulting XHTML with the default stylesheet.

## Provenance, license, and revision boundary

The XSLT and its print rules are catalog-owned Apache-2.0 source (see the
repository [LICENSE](../../../LICENSE)). They were first published as the external
`components/xrechnung/` component revision in repository commit
`98afd6ee12ccef42e876458d0ec609eacf8bcae5`, pinned by immutable raw URL and
digest. The combined stylesheet is embedded at component revision 1, so
XSLT compilation needs no network access or cache extraction.

The resource revision is independent of the `pyxsd-catalog` Python package
release. Once released, changing these bytes requires a new reviewed resource
revision and a lock/provenance update. The UBL and XRechnung schemas and
validation artifacts remain under their upstream licenses.

The version-1 `invoice-xhtml.xsl` recognizes only the `true` lexical form of
`cbc:ChargeIndicator`; XML Schema boolean `1` is not distinguished there. The
Python invoice projection accepts both `true` and `1`. Updating the stylesheet
bytes is deferred to a new component revision.

## Pinned validation archives (not bundled)

`src/pyxsd_catalog/xrechnung/manifests/schema.toml` declares the EN 16931
and KoSIT XRechnung Schematron archives as
externally managed, HTTPS-pinned resources with archive digest, byte size,
member name, member digest, license, and role:

- `catalog:pyxsd-catalog/resource/en16931-ubl-validation@validation-1.3.16`:
  <https://github.com/ConnectingEurope/eInvoicing-EN16931/releases/download/validation-1.3.16/en16931-ubl-1.3.16.zip>
  (2,650,024 bytes; member `schematron/EN16931-UBL-validation.sch`)
- `catalog:pyxsd-catalog/resource/xrechnung-ubl-validation@2.6.0`:
  <https://projekte.kosit.org/api/v4/projects/356/packages/maven/de/xeinkauf/xrechnung-3.0.2-schematron/2.6.0/xrechnung-3.0.2-schematron-2.6.0.zip>
  (66,380 bytes; member `schematron/ubl/XRechnung-UBL-validation.sch`)

Both are Apache-2.0 under their upstream notices and are not included in the
Python wheel or source distribution. They are acquired explicitly through
`SchemaSource.fetch()` under their declared acquisition origins into the user's
verified store; later runs are offline. The KoSIT test-suite example invoice
is pinned separately in `manifests/resources/kosit-xrechnung-sample.toml`.
