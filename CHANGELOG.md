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
- Establish vocabulary-oriented product guidance for three first-class
  deliverables: schema/resource collections, vocabulary-specific Python
  operations and extensions, and declarative formulas. Document family
  ownership, thin adapters, canonical versus presentation boundaries, private
  local formula authoring, selected dependency scope, ahead-of-time and
  authorized on-demand component acquisition, separately managed downloadable
  or offline-bundleable components, and licensing evidence for Python versus
  components.
