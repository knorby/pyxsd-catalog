# CityGML catalog component

`catalog.xml` is the OASIS XML catalog mapping legacy CityGML, GML, W3C XML/XLink,
and OASIS xAL schema URLs to verified `catalog:pyxsd.official` resources. The
manifest in `src/pyxsd_catalog/manifests/citygml.toml` pins it by immutable URL
and SHA-256 digest.

The component is catalog-owned Apache-2.0 source (see the repository `LICENSE`
and `NOTICE`). Its revision and publication are independent of the
`pyxsd-catalog` Python package release: changes to these bytes require a new
component publication and a reviewed catalog resource revision. It is not
packaged in the Python wheel or source distribution. Licensing of the XML
schemas it references is separate and remains with their upstream owners.
