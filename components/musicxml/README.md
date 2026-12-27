# MusicXML catalog component

`catalog.xml` is the OASIS XML catalog mapping absolute MusicXML XML and XLink
schema URLs to verified `catalog:pyxsd-catalog` resources. The family manifest
`src/pyxsd_catalog/musicxml/manifests/schema.toml` pins it by immutable URL and
SHA-256 digest as the declarative `oasis-xml-catalog` resolver of the MusicXML
4.0 schema record.

The component is catalog-owned Apache-2.0 source (see the repository `LICENSE`
and `NOTICE`). Its revision and publication are independent of the
`pyxsd-catalog` Python package release: changes to these bytes require a new
component publication and a reviewed catalog resource revision. It is not
packaged in the Python wheel or source distribution. Licensing of the MusicXML
schemas it references is separate and remains with their upstream owners.
