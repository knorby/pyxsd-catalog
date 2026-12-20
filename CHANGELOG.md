# Changelog

## 0.1.0

- Package the official pyxsd records, resources, and providers in an
  independent wheel and source distribution.
- Preserve installed discovery, provider entry points, and record revisions
  from the original in-tree catalog.
- Publish resource attribution and licensing, candidate verification commands,
  and the catalog's ownership and compatibility boundaries.
- Add deterministic release asset building and verification: a same-tag wheel
  with its strict `release.json` index, formula bundles for shipped content
  formulas, `SHA256SUMS`, and the catalog-owned `release-index.json` recording
  the tested core range, manifest/provider compatibility, record/resource
  identities, NOTICE digests, and upstream license files.
