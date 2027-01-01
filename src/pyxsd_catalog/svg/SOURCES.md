# SVG Tiny schema source and rights evidence

## Geometry operations

- [SVG 2 §13, fill-rule](https://www.w3.org/TR/2026/CR-SVG2-20261006/painting.html#FillRuleProperty)
  and Green's theorem: half-open winding counts and signed contour moments.

- [SVG 2 §8, Coordinate Systems, Transformations and Units](https://www.w3.org/TR/2026/CR-SVG2-20261006/coords.html):
  nested viewport mappings, alignment and user-unit context.
- [CSS Transforms Level 1](https://www.w3.org/TR/css-transforms-1/):
  affine list composition, homogeneous coordinates and 2D factorization.

- [SVG 2 Appendix B.2](https://www.w3.org/TR/2026/CR-SVG2-20261006/implnote.html#ArcImplementationNotes):
  ellipse endpoint-to-center conversion and radius correction.
- Gerald Farin, *Curves and Surfaces for CAGD*, 5th ed., chapters 3–5:
  de Casteljau subdivision, Bézier derivative control points and degree elevation.
- Kendall Atkinson, *An Introduction to Numerical Analysis*, 2nd ed.,
  interpolation chapter: linear and cubic Hermite remainder bounds.
  For Béziers, convexity bounds the distance to a finite chord by the greatest
  control-point distance to that chord.
- Kendall Atkinson, *An Introduction to Numerical Analysis*, 2nd ed.,
  numerical integration chapter: adaptive Simpson quadrature for curve speed.
- [NumPy broadcasting](https://numpy.org/doc/stable/user/basics.broadcasting.html)
  and [SciPy `brentq`](https://docs.scipy.org/doc/scipy/reference/generated/scipy.optimize.brentq.html):
  optional batch implementations for Bézier/ellipse evaluation and bracketed
  distance inversion. Both use the same geometry as the scalar operations.
- [SVG 2 §§9.3–9.5](https://www.w3.org/TR/2026/CR-SVG2-20261006/paths.html):
  path grammar, relative coordinates, reflected controls and degenerate arcs.
- [SVG Tiny 1.2 §8.3.8](https://www.w3.org/TR/SVGTiny12/paths.html):
  Tiny path grammar, which omits elliptical arcs.
- [SVG 2 §8.9, Units](https://www.w3.org/TR/2026/CR-SVG2-20261006/coords.html#Units):
  viewport-relative percentages and the normalized diagonal.
- [CSS Values and Units §6, Distance Units](https://www.w3.org/TR/css-values-4/#lengths):
  exact CSS absolute-unit ratios and separate font metrics for `em` and `ex`.

[svg.path](https://github.com/regebro/svg.path) and
[svgpathtools](https://github.com/mathandy/svgpathtools) informed the feature
comparison. The implementation does not use or incorporate either library.

The family uses the pinned upstream SVG Tiny 1.2 Recommendation archive.
The grammar and upstream sample payloads stay in that archive.

## Selected upstream grammar archive

- Resource ID: `catalog:pyxsd-catalog/resource/svg-tiny-1.2@2008-12-22`
- Schema ID: `catalog:pyxsd-catalog/schema/svg-tiny-1.2@1`
- URL: <https://www.w3.org/TR/2008/REC-SVGTiny12-20081222/REC-SVGTiny12-20081222.zip>
- Archive bytes: `6,331,910`
- Archive SHA-256: `658fc2ba70f56bc342276f229473944f2b0780e8cf0af41564b685261c22ae52`
- RELAX NG driver member: `REC-SVGTiny12-20081222/relaxng/Tiny-1.2.rng`
- Driver bytes: `2,051`
- Driver SHA-256: `e9048dbaa193573d3244a3c652a9a13c2be551990577d28c08d53448115d10e7`
- Driver includes: `36` direct relative includes (the full archive closure
  resolves inside verified archive bytes; all compilation after fetch is
  offline).

`Catalog.schema_source(...).fetch()` fetches the closure declared by
[`manifests/schema.toml`](manifests/schema.toml). Fetched bytes are
verified by SHA-256 and byte budget in the verified store before admission. A
digest mismatch fails closed and is never cached as valid.

## Rights and redistribution stance

The dated W3C SVG Tiny 1.2 Recommendation was published 2008-12-22. Its status
and rights document is <https://www.w3.org/TR/2008/REC-SVGTiny12-20081222/Overview.html>
with W3C document use rules <https://www.w3.org/Consortium/Legal/copyright-documents>,
[liability terms](https://www.w3.org/Consortium/Legal/ipr-notice#Legal_Disclaimer),
and [trademark rules](https://www.w3.org/Consortium/Legal/ipr-notice#W3C_Trademarks).

Whole-archive review covered all `824` members. The `40` RELAX NG grammar
modules carry no license headers. The archive's rights evidence includes:

- Dated Overview document: Copyright (c) 2008 W3C (MIT, ERCIM, Keio) under W3C
  document use rules and liability/trademark policies.
- `style/W3C-WD.css`: W3C copyright-software notice
  (<https://www.w3.org/Consortium/Legal/copyright-software>).
- Test examples `paint-opacity-201-t.svg` and `struct-image-201-t.svg`: inline
  W3C copyright comments citing <https://www.w3.org/Consortium/Legal/>.
- `examples/metadata-license.svg`: embedded CC BY-SA 3.0 declaration
  (<http://creativecommons.org/licenses/by-sa/3.0/>) recorded at face value as
  a CC BY-SA 3.0 self-declaration for that one example file.

Redistribution stance: the archive is downloaded from its pinned W3C origin
into the user's local verified store and is **not bundled** in the Python wheel,
source distribution, or repository. Selected version-1 locks and the SVG
formulas' schema closure pin its identity and digest for verified fetch, and
the selected-route offline content bundle (`pyxsd catalog bundle build` from
verified cache bytes) **does carry the complete archive** so the selection can
be imported offline. The bundle `NOTICE` carries the resource record's license
evidence verbatim: the W3C document use rules (Copyright (c) 2008 W3C, MIT,
ERCIM, Keio) and their URL, the W3C copyright-software notice in
`style/W3C-WD.css` and its URL, and the CC BY-SA 3.0 self-declaration in
`examples/metadata-license.svg` and its URL; the archived `Overview.html`,
`style/W3C-WD.css`, and `examples/metadata-license.svg` keep their notices
inside the archive. Publishing or redistributing such a bundle requires
separate clearance and must carry all notices above, including the W3C
liability and trademark notices and the CC BY-SA 3.0 attribution and
share-alike terms for `metadata-license.svg`.
# SVG author styles and resources

- [SVG 2 styling](https://www.w3.org/TR/SVG2/styling.html#PresentationAttributes)
  and [geometry properties](https://www.w3.org/TR/SVG2/geometry.html) govern
  presentation attributes and styled length projection.
- [CSS Cascade Level 5 §6](https://www.w3.org/TR/css-cascade-5/#cascading) and
  [Selectors Level 4 §15](https://www.w3.org/TR/selectors-4/#specificity-rules)
  govern precedence and specificity in the supported static subset.
- [SVG 2 §13](https://www.w3.org/TR/SVG2/painting.html#SpecifyingPaint)
  defines paint and fallback; [tinycss2 Color 4](https://doc.courtbouillon.org/tinycss2/v1.5.1/api_reference.html#color-level-4)
  parses literal colors.
