# UBL catalog component

`catalog.xml` is the OASIS XML catalog mapping the standard UBL 2.3 Invoice
schema URL to the verified
`catalog:pyxsd-catalog/resource/ubl-invoice-2.3-xsd@2021-06-15` archive
resource. The UBL 2.3 invoice closure in
`src/pyxsd_catalog/ubl/manifests/schema.toml` resolves from that archive alone,
so no manifest pins this mapping in this revision; it is published for
applications that resolve the public UBL schema URLs through an OASIS catalog.

The component is catalog-owned Apache-2.0 source (see the repository `LICENSE`;
the root `NOTICE` covers only the Python distribution). Its revision and
publication are independent of the
`pyxsd-catalog` Python package release: changes to these bytes require a new
component publication and, once a manifest pins them, a reviewed catalog
resource revision. It is not packaged in the Python wheel or source
distribution. Licensing of the UBL schemas it references is separate and
remains with their upstream owners.
