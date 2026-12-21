# XRechnung presentation components

`invoice-xhtml.xsl` is the UBL Invoice to XHTML presentation stylesheet, and
`invoice.css` is the XRechnung invoice print stylesheet with no external
references. The manifests in `src/pyxsd_catalog/manifests/ubl.toml` and
`src/pyxsd_catalog/manifests/xrechnung.toml` pin them by immutable URLs and
SHA-256 digests; the XHTML transforms own their settings.

Both components are catalog-owned Apache-2.0 source (see the repository
`LICENSE` and `NOTICE`). Their revisions and publication are independent of
the `pyxsd-catalog` Python package release: changes to these bytes require a
new component publication and reviewed catalog resource revisions. They are
not packaged in the Python wheel or source distribution. Licensing of the UBL
and XRechnung schemas and validation artifacts they accompany is separate.

The version-1 `invoice-xhtml.xsl` recognizes only the `true` lexical form of
`cbc:ChargeIndicator`; XML Schema boolean `1` is not distinguished there. The
Python invoice projection accepts both `true` and `1`. Updating the stylesheet
bytes is deferred to a new component revision because this revision's bytes,
digest, canonical URL, and publication are pinned; do not edit the component in
place.
