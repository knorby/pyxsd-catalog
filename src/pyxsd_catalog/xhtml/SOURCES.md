# XHTML sources, embedded assets, and rights evidence

The shared XHTML representation contributes one catalog-authored asset and no
upstream content. Nothing here is fetched implicitly or over the network.

## Embedded asset

The asset lives in `src/pyxsd_catalog/xhtml/assets/`, ships in the wheel and
sdist, and is declared as a package-relative `ResourceRecord.path` resource in
`src/pyxsd_catalog/xhtml/manifests/transforms/xhtml-resources.toml`. It is read lazily through
`importlib.resources` under the `pyxsd_catalog` package anchor and verified
against its SHA-256 and byte size on every read.

| Resource ID | Path | Bytes | SHA-256 | Media type |
| --- | --- | ---: | --- | --- |
| `catalog:pyxsd-catalog/resource/xhtml-package-css@1` | `xhtml/assets/package.css` | 291 | `32e7cf101b62f644a6113ae15d86ae130ff645d3e890476e3a4050e6182d0cbb` | `text/css` |

- `package.css` is the default stylesheet of the shared
  `catalog:pyxsd-catalog/transform/xhtml-resources@1` edge. It declares no CSS
  rules, so a document keeps the renderer's defaults and every stylesheet it
  links or inlines.
- A vocabulary producer can embed its own presentation in the generated
  XHTML. The XRechnung producer embeds its invoice print rules in `<style>`;
  the shared composer retains them when packaging the page.

## Provenance, license, and revision boundary

The stylesheet is catalog-owned Apache-2.0 source (see the repository
[LICENSE](../../../LICENSE)). It has no upstream origin and no external publication.
Its revision is independent of the `pyxsd-catalog` Python package release:
changing these bytes requires a new reviewed resource revision (and therefore a
new lock/provenance change), never an in-place edit of revision 1.
