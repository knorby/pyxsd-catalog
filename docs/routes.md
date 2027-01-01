# Route matrix

This document is generated from the installed catalog records by
`python scripts/generate_route_matrix.py`; verify it with
`python scripts/generate_route_matrix.py --check` and never edit it by hand.
It is derived only from declarations: discovery imports no provider or
supplier, runs no probe, reads no resource, and makes no network request.

Every formula lists every route core discovers for it, with no result-count
cap. **Eligibility** is structural: an `eligible` route satisfies the
formula's ports, profile, bindings, resources, guarantees, and preservation
in every environment; an `ineligible` route names the structural reason and
can never be selected. **Status** is declaration-only: an eligible route is
`declared` here whether or not this environment could run it. Run
`pyxsd catalog check FORMULA --installed-catalogs` for the local `available`
or `blocked` verdict; local readiness never changes eligibility.

## Summary

| Kind | Count |
| --- | --- |
| Formats | 19 |
| Transform edges | 19 |
| Providers | 9 |
| Runtime requirements | 10 |
| Profiles | 2 |
| Formulas | 6 |
| Route candidates | 9 (9 eligible, 0 ineligible) |
| Resources reached by routes | 8 |

## Format nodes

In and Out count the transform edges that name the format.

| Format | Description | Representation | Media type | Extensions | Recognized by | Suggested schemas | In | Out |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `catalog:pyxsd-catalog/format/bpmn@1` | — | `xdm-document` | application/xml | `bpmn` | `namespace http://www.omg.org/spec/BPMN/20100524/MODEL`, `root definitions` | `schema/bpmn-2.0@1` | 0 | 0 |
| `catalog:pyxsd-catalog/format/citygml@1` | — | `xdm-document` | application/xml | `gml` | `namespace http://www.opengis.net/citygml/2.0`, `root CityModel` | `schema/citygml-2.0@1` | 0 | 0 |
| `catalog:pyxsd-catalog/format/commonmark@1` | Schema-backed XML syntax tree for the markdown-it gfm-like preset. | `xdm-document` | application/vnd.pyxsd.commonmark+xml | — | `namespace urn:pyxsd-catalog:commonmark:1`, `root document` | `schema/commonmark-gfm@1` | 1 | 0 |
| `catalog:pyxsd-catalog/format/docbook@1` | DocBook XML document. | `xdm-document` | application/docbook+xml | `dbk`, `docbook` | — | — | 1 | 1 |
| `catalog:pyxsd-catalog/format/docx@1` | Office Open XML WordprocessingML document. | `binary` | application/vnd.openxmlformats-officedocument.wordprocessingml.document | `docx` | — | — | 1 | 1 |
| `catalog:pyxsd-catalog/format/html@1` | HTML document recovered into an XHTML-namespaced XDM node tree. | `xdm-document` | text/html | `html`, `htm` | — | — | 0 | 0 |
| `catalog:pyxsd-catalog/format/latex@1` | LaTeX document source. | `xdm-sequence` | application/x-latex | `tex`, `latex` | — | — | 1 | 0 |
| `catalog:pyxsd-catalog/format/markdown@1` | Markdown text document. | `xdm-sequence` | text/markdown | `md`, `markdown` | — | — | 0 | 3 |
| `catalog:pyxsd-catalog/format/musicxml@1` | — | `xdm-document` | application/vnd.recordare.musicxml+xml | `musicxml` | `root score-partwise`, `root score-timewise`, `root opus` | `schema/musicxml-4.0@1` | 0 | 0 |
| `catalog:pyxsd-catalog/format/mxl@1` | — | `binary` | application/vnd.recordare.musicxml | `mxl` | `member META-INF/container.xml` | `schema/musicxml-container-4.0@1` | 0 | 0 |
| `catalog:pyxsd-catalog/format/opendrive@1` | — | `xdm-document` | application/xml | `xodr` | `root OpenDRIVE` | `schema/opendrive-1.4@1`, `schema/opendrive-1.5@1`, `schema/opendrive-1.7@1` | 0 | 0 |
| `catalog:pyxsd-catalog/format/pandoc-json-ast@1` | Pandoc JSON AST as an XDM map. | `xdm-map` | application/vnd.pandoc.ast+json | — | — | — | 2 | 2 |
| `catalog:pyxsd-catalog/format/pandoc-xml-ast@1` | Pandoc XML AST with an unnamespaced Pandoc root and an api-version attribute. | `xdm-document` | application/vnd.pandoc.ast+xml | — | `root Pandoc` | — | 5 | 5 |
| `catalog:pyxsd-catalog/format/pdf@1` | Portable Document Format binary document. | `binary` | application/pdf | `pdf` | — | — | 2 | 0 |
| `catalog:pyxsd-catalog/format/png@1` | Portable Network Graphics raster image. | `binary` | image/png | `png` | — | — | 1 | 0 |
| `catalog:pyxsd-catalog/format/svg@1` | — | `xdm-document` | image/svg+xml | `svg` | `namespace http://www.w3.org/2000/svg`, `root svg` | `schema/svg-tiny-1.2@1` | 0 | 2 |
| `catalog:pyxsd-catalog/format/ubl-invoice@1` | — | `xdm-document` | application/xml | — | `namespace urn:oasis:names:specification:ubl:schema:xsd:Invoice-2`, `root Invoice` | `schema/ubl-invoice-2.3@1` | 0 | 2 |
| `catalog:pyxsd-catalog/format/xhtml-package@1` | Self-contained XHTML resource package: a primary XHTML member with its stylesheet and nested assets. | `resource-package` | application/vnd.pyxsd.xhtml-package | — | — | — | 2 | 1 |
| `catalog:pyxsd-catalog/format/xhtml@1` | XHTML document as an XDM node tree. | `xdm-document` | application/xhtml+xml | — | `namespace http://www.w3.org/1999/xhtml`, `root html` | — | 3 | 2 |

## Transform edges

| Transform | Description | Input → Output | Provider · capability | Modes | Resources | Bindings | Guarantees | Preserves | Quality |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `catalog:pyxsd-catalog/transform/docbook-pandoc-xml-ast@1` | Read a DocBook document into the validated Pandoc XML AST. | `catalog:pyxsd-catalog/format/docbook@1` → `catalog:pyxsd-catalog/format/pandoc-xml-ast@1` | `catalog:pyxsd-catalog/provider/pandoc@1` · `transform.pandoc` | `cli`: `requirement/pandoc-xml@1` | `resource/pandoc-xml-rnc@3.8` | — | — | — | — |
| `catalog:pyxsd-catalog/transform/docx-pandoc-xml-ast@1` | Read a DOCX document into the validated Pandoc XML AST. | `catalog:pyxsd-catalog/format/docx@1` → `catalog:pyxsd-catalog/format/pandoc-xml-ast@1` | `catalog:pyxsd-catalog/provider/pandoc@1` · `transform.pandoc` | `cli`: `requirement/pandoc-xml@1` | `resource/pandoc-xml-rnc@3.8` | — | — | — | — |
| `catalog:pyxsd-catalog/transform/markdown-commonmark@1` | Parse Markdown into the schema-validated CommonMark/GFM XML AST. | `catalog:pyxsd-catalog/format/markdown@1` → `catalog:pyxsd-catalog/format/commonmark@1` | `catalog:pyxsd-catalog/provider/markdown-it@1` · `parse.commonmark.xdm` | `in-process`: `requirement/markdown-it-python@1` | `resource/commonmark-gfm-rnc@1` | — | — | — | — |
| `catalog:pyxsd-catalog/transform/markdown-pandoc-json-ast@1` | Read Markdown text into the Pandoc JSON AST. | `catalog:pyxsd-catalog/format/markdown@1` → `catalog:pyxsd-catalog/format/pandoc-json-ast@1` | `catalog:pyxsd-catalog/provider/pandoc@1` · `transform.pandoc` | `cli`: `requirement/pandoc@1` | — | — | — | — | — |
| `catalog:pyxsd-catalog/transform/markdown-pandoc-xml-ast@1` | Read Markdown text into the preferred validated Pandoc XML AST. | `catalog:pyxsd-catalog/format/markdown@1` → `catalog:pyxsd-catalog/format/pandoc-xml-ast@1` | `catalog:pyxsd-catalog/provider/pandoc@1` · `transform.pandoc` | `cli`: `requirement/pandoc-xml@1` | `resource/pandoc-xml-rnc@3.8` | — | — | — | — |
| `catalog:pyxsd-catalog/transform/pandoc-json-ast-pandoc-xml-ast@1` | Explicitly convert the Pandoc JSON AST into the validated XML AST format. | `catalog:pyxsd-catalog/format/pandoc-json-ast@1` → `catalog:pyxsd-catalog/format/pandoc-xml-ast@1` | `catalog:pyxsd-catalog/provider/pandoc@1` · `transform.pandoc` | `cli`: `requirement/pandoc-xml@1` | `resource/pandoc-xml-rnc@3.8` | — | — | — | — |
| `catalog:pyxsd-catalog/transform/pandoc-json-ast-xhtml@1` | Write the Pandoc JSON AST as a standalone XHTML document. | `catalog:pyxsd-catalog/format/pandoc-json-ast@1` → `catalog:pyxsd-catalog/format/xhtml@1` | `catalog:pyxsd-catalog/provider/pandoc@1` · `transform.pandoc` | `cli`: `requirement/pandoc@1` | — | — | — | — | — |
| `catalog:pyxsd-catalog/transform/pandoc-xml-ast-docbook@1` | Write the validated Pandoc XML AST as DocBook XML. | `catalog:pyxsd-catalog/format/pandoc-xml-ast@1` → `catalog:pyxsd-catalog/format/docbook@1` | `catalog:pyxsd-catalog/provider/pandoc@1` · `transform.pandoc` | `cli`: `requirement/pandoc-xml@1` | `resource/pandoc-xml-rnc@3.8` | — | — | — | — |
| `catalog:pyxsd-catalog/transform/pandoc-xml-ast-docx@1` | Write the validated Pandoc XML AST as a DOCX document. | `catalog:pyxsd-catalog/format/pandoc-xml-ast@1` → `catalog:pyxsd-catalog/format/docx@1` | `catalog:pyxsd-catalog/provider/pandoc@1` · `transform.pandoc` | `cli`: `requirement/pandoc-xml@1` | `resource/pandoc-xml-rnc@3.8` | — | — | — | — |
| `catalog:pyxsd-catalog/transform/pandoc-xml-ast-latex@1` | Write the validated Pandoc XML AST as LaTeX source. | `catalog:pyxsd-catalog/format/pandoc-xml-ast@1` → `catalog:pyxsd-catalog/format/latex@1` | `catalog:pyxsd-catalog/provider/pandoc@1` · `transform.pandoc` | `cli`: `requirement/pandoc-xml@1` | `resource/pandoc-xml-rnc@3.8` | — | — | — | — |
| `catalog:pyxsd-catalog/transform/pandoc-xml-ast-pandoc-json-ast@1` | Explicitly convert the validated Pandoc XML AST to the distinct JSON AST format. | `catalog:pyxsd-catalog/format/pandoc-xml-ast@1` → `catalog:pyxsd-catalog/format/pandoc-json-ast@1` | `catalog:pyxsd-catalog/provider/pandoc@1` · `transform.pandoc` | `cli`: `requirement/pandoc-xml@1` | `resource/pandoc-xml-rnc@3.8` | — | — | — | — |
| `catalog:pyxsd-catalog/transform/pandoc-xml-ast-xhtml@1` | Write the validated Pandoc XML AST as a standalone XHTML document. | `catalog:pyxsd-catalog/format/pandoc-xml-ast@1` → `catalog:pyxsd-catalog/format/xhtml@1` | `catalog:pyxsd-catalog/provider/pandoc@1` · `transform.pandoc` | `cli`: `requirement/pandoc-xml@1` | `resource/pandoc-xml-rnc@3.8` | — | — | — | — |
| `catalog:pyxsd-catalog/transform/svg-png-resvg@1` | Render a validated static SVG drawing to binary PNG through confined resvg. | `catalog:pyxsd-catalog/format/svg@1` → `catalog:pyxsd-catalog/format/png@1` | `catalog:pyxsd-catalog/provider/resvg@1` · `render.svg.png` | `cli`: `requirement/resvg-cli@1` | — | `svg` | `valid-svg` | — | — |
| `catalog:pyxsd-catalog/transform/svg-xhtml-package@1` | Compose the runtime checked SVG drawing into a minimal XHTML package with page-local print stylesheet. | `catalog:pyxsd-catalog/format/svg@1` → `catalog:pyxsd-catalog/format/xhtml-package@1` | `catalog:pyxsd-catalog/provider/svg-xhtml@1` · `compose.svg.xhtml` | `in-process` | — | `svg` | `valid-svg` | `resources` | — |
| `catalog:pyxsd-catalog/transform/ubl-invoice-xhtml@1` | Present the validated UBL invoice as XHTML with the embedded XRechnung stylesheet. | `catalog:pyxsd-catalog/format/ubl-invoice@1` → `catalog:pyxsd-catalog/format/xhtml@1` | `catalog:pyxsd/provider/xslt@1` · `transform.xslt` | `in-process` | `resource/ubl-invoice-xhtml-xsl@1` | — | `valid-invoice` | `lexical-values` | — |
| `catalog:pyxsd-catalog/transform/xhtml-pandoc-xml-ast@1` | Read an XHTML document into the validated Pandoc XML AST. | `catalog:pyxsd-catalog/format/xhtml@1` → `catalog:pyxsd-catalog/format/pandoc-xml-ast@1` | `catalog:pyxsd-catalog/provider/pandoc@1` · `transform.pandoc` | `cli`: `requirement/pandoc-xml@1` | `resource/pandoc-xml-rnc@3.8` | — | — | — | — |
| `catalog:pyxsd-catalog/transform/xhtml-pdf@1` | Render a self-contained XHTML resource package to PDF with WeasyPrint. | `catalog:pyxsd-catalog/format/xhtml-package@1` → `catalog:pyxsd-catalog/format/pdf@1` | `catalog:pyxsd-catalog/provider/weasyprint@1` · `render.xhtml.pdf` | `in-process`: `requirement/weasyprint-python@1`<br>`cli`: `requirement/weasyprint-cli@1`<br>`runner`: `requirement/weasyprint-runner@1` | — | — | — | `lexical-values`, `resources` | — |
| `catalog:pyxsd-catalog/transform/xhtml-resources@1` | Compose an XHTML document with the default package stylesheet into a resource package. | `catalog:pyxsd-catalog/format/xhtml@1` → `catalog:pyxsd-catalog/format/xhtml-package@1` | `catalog:pyxsd-catalog/provider/xhtml-resources@1` · `compose.xhtml.resources` | `in-process` | `resource/xhtml-package-css@1` | — | — | `lexical-values`, `resources` | — |
| `catalog:pyxsd-catalog/transform/xrechnung-reportlab-pdf@1` | Render the validated, bound UBL invoice to PDF with ReportLab. | `catalog:pyxsd-catalog/format/ubl-invoice@1` → `catalog:pyxsd-catalog/format/pdf@1` | `catalog:pyxsd-catalog/provider/xrechnung-reportlab@1` · `render.xrechnung.pdf` | `in-process`: `requirement/reportlab-python@1`<br>`runner`: `requirement/reportlab-runner@1` | — | `ubl` | `valid-invoice` | `lexical-values` | — |

## Providers

| Provider | Kind | Distribution | Entry point | Capabilities | Requirements | Description |
| --- | --- | --- | --- | --- | --- | --- |
| `catalog:pyxsd-catalog/provider/html5lib@1` | `python` | `pyxsd-catalog` | `html5lib` | `parse.html5.xdm` | — | Optional html5lib HTML5 parser that imports recovered HTML into XDM. |
| `catalog:pyxsd-catalog/provider/markdown-it@1` | `python` | `pyxsd-catalog` | `markdown-it` | `parse.commonmark.xdm` | — | Optional in-process markdown-it-py parser for the CommonMark/GFM XML AST. |
| `catalog:pyxsd-catalog/provider/pandoc@1` | `python` | `pyxsd-catalog` | `pandoc` | `transform.pandoc` | — | Sandboxed Pandoc CLI reader and writer provider. |
| `catalog:pyxsd-catalog/provider/resvg@1` | `python` | `pyxsd-catalog` | `resvg` | `render.svg.png` | — | Confined resvg CLI renderer for validated static SVG drawings. |
| `catalog:pyxsd-catalog/provider/svg-xhtml@1` | `python` | `pyxsd-catalog` | `svg-xhtml` | `compose.svg.xhtml` | — | In-process composer of validated static SVG drawings into minimal XHTML packages. |
| `catalog:pyxsd-catalog/provider/weasyprint@1` | `python` | `pyxsd-catalog` | `weasyprint` | `render.xhtml.pdf` | — | WeasyPrint renderer for self-contained XHTML resource packages. |
| `catalog:pyxsd-catalog/provider/xhtml-resources@1` | `python` | `pyxsd-catalog` | `xhtml-resources` | `compose.xhtml.resources` | — | In-process composer of XHTML documents and their verified stylesheet and assets. |
| `catalog:pyxsd-catalog/provider/xrechnung-reportlab@1` | `python` | `pyxsd-catalog` | `xrechnung-reportlab` | `render.xrechnung.pdf` | — | ReportLab PDF renderer for a validated, bound UBL invoice. |
| `catalog:pyxsd/provider/xslt@1` | `python` | `pyxsd` | `pyxsd.pipeline.xslt:XsltProvider` | `transform.xslt` | — | Run XSLT with the pyxsd processor. |

## Runtime requirements

Setup text is display-only guidance for operators and agents; nothing evaluates it.

| Requirement | Layer / kind | Requires | Setup |
| --- | --- | --- | --- |
| `catalog:pyxsd-catalog/requirement/html5lib-python@1` | `python` / `extra` | `distribution` pyxsd-catalog, `extra` html5lib | Add the html5lib extra to the environment that runs pyxsd.<br>extra: html5lib<br>uvx: uvx --with 'pyxsd[mcp]' --with 'pyxsd-catalog[html5lib]' pyxsd-mcp |
| `catalog:pyxsd-catalog/requirement/markdown-it-python@1` | `python` / `extra` | `distribution` pyxsd-catalog, `extra` markdown-it | Add the markdown-it extra to the environment that runs pyxsd.<br>extra: markdown-it<br>uvx: uvx --with 'pyxsd[mcp]' --with 'pyxsd-catalog[markdown-it]' pyxsd-mcp |
| `catalog:pyxsd-catalog/requirement/pandoc-xml@1` | `non-python` / `executable` | `executable` pandoc, `version` >=3.8 | Install Pandoc 3.8 or later as a system executable with the xml reader and writer.<br>apt: apt-get install pandoc<br>brew: brew install pandoc<br>manual: https://pandoc.org/installing.html |
| `catalog:pyxsd-catalog/requirement/pandoc@1` | `non-python` / `executable` | `executable` pandoc, `version` >=3 | Install Pandoc 3 or later as a system executable where the executor can find it.<br>apt: apt-get install pandoc<br>brew: brew install pandoc<br>manual: https://pandoc.org/installing.html |
| `catalog:pyxsd-catalog/requirement/reportlab-python@1` | `python` / `extra` | `distribution` pyxsd-catalog, `extra` reportlab | Add the ReportLab extra to the environment that runs pyxsd.<br>extra: reportlab<br>uvx: uvx --with 'pyxsd[mcp]' --with 'pyxsd-catalog[reportlab]' pyxsd-mcp |
| `catalog:pyxsd-catalog/requirement/reportlab-runner@1` | `python` / `runner` | `distribution` pyxsd-catalog, `extra` reportlab, `module` pyxsd_catalog.xrechnung.runners.reportlab, `protocol` 1 | Prepare a Python environment with the ReportLab extra for the isolated runner.<br>extra: reportlab<br>uvx: uvx --with 'pyxsd[mcp]' --with 'pyxsd-catalog[reportlab]' pyxsd-mcp |
| `catalog:pyxsd-catalog/requirement/resvg-cli@1` | `non-python` / `executable` | `executable` resvg, `version` >=0.51.0,<0.52 | Install resvg >=0.51.0,<0.52 and ensure OS confinement (darwin sandbox-exec or linux bubblewrap) is available; resvg is never installed at runtime.<br>manual: https://github.com/linebender/resvg/releases<br>package: resvg |
| `catalog:pyxsd-catalog/requirement/weasyprint-cli@1` | `non-python` / `executable` | `executable` weasyprint, `version` >=70,<71 | Install the WeasyPrint CLI where the executor can find it; a confinement profile is required before it can be used.<br>apt: apt-get install weasyprint<br>homebrew: brew install weasyprint<br>manual: https://doc.courtbouillon.org/weasyprint/stable/first_steps.html<br>package: weasyprint |
| `catalog:pyxsd-catalog/requirement/weasyprint-python@1` | `python` / `extra` | `distribution` pyxsd-catalog, `extra` weasyprint | Add the WeasyPrint extra to the environment that runs pyxsd.<br>extra: weasyprint<br>uvx: uvx --with 'pyxsd[mcp]' --with 'pyxsd-catalog[weasyprint]' pyxsd-mcp |
| `catalog:pyxsd-catalog/requirement/weasyprint-runner@1` | `python` / `runner` | `distribution` pyxsd-catalog, `extra` weasyprint, `module` pyxsd_catalog.xhtml.runners.weasyprint, `protocol` 1 | Prepare a Python environment with the WeasyPrint extra for the isolated runner.<br>extra: weasyprint<br>uvx: uvx --with 'pyxsd[mcp]' --with 'pyxsd-catalog[weasyprint]' pyxsd-mcp |

## Profiles

| Profile | Source format | Actions | Bindings | Outputs | Description |
| --- | --- | --- | --- | --- | --- |
| `catalog:pyxsd-catalog/profile/svg-tiny-1.2@1` | `catalog:pyxsd-catalog/format/svg@1` | `svg-rng` (validate), `svg` (bind), `svg-valid` (gate) | `svg` | — | Validate a captured SVG drawing against SVG Tiny 1.2, bind the checked SVG document as svg, and gate on svg-rng. |
| `catalog:pyxsd-catalog/profile/xrechnung-invoice@1` | `catalog:pyxsd-catalog/format/ubl-invoice@1` | `ubl-xsd` (validate), `en16931` (validate), `xrechnung-rules` (validate), `ubl` (bind), `invoice-valid` (gate) | `ubl` | — | Validate an XRechnung UBL invoice and bind its typed model. |

## Formulas and discovered routes

### `catalog:pyxsd-catalog/formula/commonmark@1`

Parse Markdown into a validated CommonMark/GFM document.

| Property | Value |
| --- | --- |
| Goal | `catalog:pyxsd-catalog/format/markdown@1` → `catalog:pyxsd-catalog/format/commonmark@1` |
| Profile | — |
| Required bindings | — |
| Resources | — |
| Guarantees (at least one edge) | — |
| Preserves (every edge) | — |
| Shared requirements | — |

| Route | Kind | Eligibility | Status | Steps (transport) | Format path | Resources | Structural remediation |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `formula-route-3534937de625a8172b9d95a502e0565006476d4bfff229b3e4bd8331523dd917` | direct (1 step) | `eligible` | `declared` | `catalog:pyxsd-catalog/transform/markdown-commonmark@1` (`in-process`) | `catalog:pyxsd-catalog/format/markdown@1` → `catalog:pyxsd-catalog/format/commonmark@1` | `catalog:pyxsd-catalog/resource/commonmark-gfm-rnc@1` | — |

### `catalog:pyxsd-catalog/formula/pandoc-xml-ast@1`

Parse Markdown into the preferred schema-validated Pandoc XML AST.

| Property | Value |
| --- | --- |
| Goal | `catalog:pyxsd-catalog/format/markdown@1` → `catalog:pyxsd-catalog/format/pandoc-xml-ast@1` |
| Profile | — |
| Required bindings | — |
| Resources | — |
| Guarantees (at least one edge) | — |
| Preserves (every edge) | — |
| Shared requirements | — |

| Route | Kind | Eligibility | Status | Steps (transport) | Format path | Resources | Structural remediation |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `formula-route-30981e0cb71e5f5dd1e95644b0445ebbe5f5512cff8e20a77e0d218670ec4d09` | indirect (3 steps) | `eligible` | `declared` | `catalog:pyxsd-catalog/transform/markdown-pandoc-json-ast@1` (`cli`) → `catalog:pyxsd-catalog/transform/pandoc-json-ast-xhtml@1` (`cli`) → `catalog:pyxsd-catalog/transform/xhtml-pandoc-xml-ast@1` (`cli`) | `catalog:pyxsd-catalog/format/markdown@1` → `catalog:pyxsd-catalog/format/pandoc-json-ast@1` → `catalog:pyxsd-catalog/format/xhtml@1` → `catalog:pyxsd-catalog/format/pandoc-xml-ast@1` | `catalog:pyxsd-catalog/resource/pandoc-xml-rnc@3.8` | — |
| `formula-route-49932b220cefd56f0666f63c1f07f8560d1d12d1c383c867dce2578b38bf90a6` | indirect (2 steps) | `eligible` | `declared` | `catalog:pyxsd-catalog/transform/markdown-pandoc-json-ast@1` (`cli`) → `catalog:pyxsd-catalog/transform/pandoc-json-ast-pandoc-xml-ast@1` (`cli`) | `catalog:pyxsd-catalog/format/markdown@1` → `catalog:pyxsd-catalog/format/pandoc-json-ast@1` → `catalog:pyxsd-catalog/format/pandoc-xml-ast@1` | `catalog:pyxsd-catalog/resource/pandoc-xml-rnc@3.8` | — |
| `formula-route-fe437bdc695c63f0b1b7c987fdda6236b022f18928dec4ba937591ac4c2557e0` | direct (1 step) | `eligible` | `declared` | `catalog:pyxsd-catalog/transform/markdown-pandoc-xml-ast@1` (`cli`) | `catalog:pyxsd-catalog/format/markdown@1` → `catalog:pyxsd-catalog/format/pandoc-xml-ast@1` | `catalog:pyxsd-catalog/resource/pandoc-xml-rnc@3.8` | — |

### `catalog:pyxsd-catalog/formula/svg-pdf@1`

Validate a self-contained static SVG Tiny 1.2 drawing and publish it to PDF through a discovered XHTML package and renderer chain.

| Property | Value |
| --- | --- |
| Goal | `catalog:pyxsd-catalog/format/svg@1` → `catalog:pyxsd-catalog/format/pdf@1` |
| Profile | `catalog:pyxsd-catalog/profile/svg-tiny-1.2@1` |
| Required bindings | `svg` |
| Resources | — |
| Guarantees (at least one edge) | `valid-svg` |
| Preserves (every edge) | `resources` |
| Shared requirements | — |

| Route | Kind | Eligibility | Status | Steps (transport) | Format path | Resources | Structural remediation |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `formula-route-c9047ed0ca1b2de2d6e56d6a70a8204f8eb743a36e09961cc082af287beedb48` | indirect (2 steps) | `eligible` | `declared` | `catalog:pyxsd-catalog/transform/svg-xhtml-package@1` (`in-process`) → `catalog:pyxsd-catalog/transform/xhtml-pdf@1` (`in-process`) | `catalog:pyxsd-catalog/format/svg@1` → `catalog:pyxsd-catalog/format/xhtml-package@1` → `catalog:pyxsd-catalog/format/pdf@1` | `catalog:pyxsd-catalog/resource/svg-tiny-1.2@2008-12-22` | — |

### `catalog:pyxsd-catalog/formula/svg-png@1`

Validate a self-contained static SVG Tiny 1.2 drawing and render it to PNG with resvg.

| Property | Value |
| --- | --- |
| Goal | `catalog:pyxsd-catalog/format/svg@1` → `catalog:pyxsd-catalog/format/png@1` |
| Profile | `catalog:pyxsd-catalog/profile/svg-tiny-1.2@1` |
| Required bindings | `svg` |
| Resources | — |
| Guarantees (at least one edge) | `valid-svg` |
| Preserves (every edge) | — |
| Shared requirements | — |

| Route | Kind | Eligibility | Status | Steps (transport) | Format path | Resources | Structural remediation |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `formula-route-ac46fa2593d01fd6453f71f5639c1426200bb18b5f8d993295fb1be5822b1094` | direct (1 step) | `eligible` | `declared` | `catalog:pyxsd-catalog/transform/svg-png-resvg@1` (`cli`) | `catalog:pyxsd-catalog/format/svg@1` → `catalog:pyxsd-catalog/format/png@1` | `catalog:pyxsd-catalog/resource/svg-tiny-1.2@2008-12-22` | — |

### `catalog:pyxsd-catalog/formula/xhtml-docx@1`

Convert an XHTML document to DOCX through every compatible discovered Pandoc route.

| Property | Value |
| --- | --- |
| Goal | `catalog:pyxsd-catalog/format/xhtml@1` → `catalog:pyxsd-catalog/format/docx@1` |
| Profile | — |
| Required bindings | — |
| Resources | — |
| Guarantees (at least one edge) | — |
| Preserves (every edge) | — |
| Shared requirements | — |

| Route | Kind | Eligibility | Status | Steps (transport) | Format path | Resources | Structural remediation |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `formula-route-9d61af2e9bc9f780a19899cf762ae3a298bd3f15916163f368b83eb18ab9cef8` | indirect (2 steps) | `eligible` | `declared` | `catalog:pyxsd-catalog/transform/xhtml-pandoc-xml-ast@1` (`cli`) → `catalog:pyxsd-catalog/transform/pandoc-xml-ast-docx@1` (`cli`) | `catalog:pyxsd-catalog/format/xhtml@1` → `catalog:pyxsd-catalog/format/pandoc-xml-ast@1` → `catalog:pyxsd-catalog/format/docx@1` | `catalog:pyxsd-catalog/resource/pandoc-xml-rnc@3.8` | — |

### `catalog:pyxsd-catalog/formula/xrechnung-invoice-pdf@1`

Render a validated XRechnung invoice to PDF.

| Property | Value |
| --- | --- |
| Goal | `catalog:pyxsd-catalog/format/ubl-invoice@1` → `catalog:pyxsd-catalog/format/pdf@1` |
| Profile | `catalog:pyxsd-catalog/profile/xrechnung-invoice@1` |
| Required bindings | `ubl` |
| Resources | — |
| Guarantees (at least one edge) | `valid-invoice` |
| Preserves (every edge) | `lexical-values` |
| Shared requirements | — |

| Route | Kind | Eligibility | Status | Steps (transport) | Format path | Resources | Structural remediation |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `formula-route-1c9fb2ba456011f366efbb93b181212b8702d30ecba10513ed69e482432ec4db` | indirect (3 steps) | `eligible` | `declared` | `catalog:pyxsd-catalog/transform/ubl-invoice-xhtml@1` (`in-process`) → `catalog:pyxsd-catalog/transform/xhtml-resources@1` (`in-process`) → `catalog:pyxsd-catalog/transform/xhtml-pdf@1` (`in-process`) | `catalog:pyxsd-catalog/format/ubl-invoice@1` → `catalog:pyxsd-catalog/format/xhtml@1` → `catalog:pyxsd-catalog/format/xhtml-package@1` → `catalog:pyxsd-catalog/format/pdf@1` | `catalog:pyxsd-catalog/resource/en16931-ubl-validation@validation-1.3.16`, `catalog:pyxsd-catalog/resource/ubl-invoice-2.3-xsd@2021-06-15`, `catalog:pyxsd-catalog/resource/ubl-invoice-xhtml-xsl@1`, `catalog:pyxsd-catalog/resource/xhtml-package-css@1`, `catalog:pyxsd-catalog/resource/xrechnung-ubl-validation@2.6.0` | — |
| `formula-route-24d64a38c5aa64b4c8abfc674c28804a1042f132f515af7462236493a1c30bf0` | direct (1 step) | `eligible` | `declared` | `catalog:pyxsd-catalog/transform/xrechnung-reportlab-pdf@1` (`in-process`) | `catalog:pyxsd-catalog/format/ubl-invoice@1` → `catalog:pyxsd-catalog/format/pdf@1` | `catalog:pyxsd-catalog/resource/en16931-ubl-validation@validation-1.3.16`, `catalog:pyxsd-catalog/resource/ubl-invoice-2.3-xsd@2021-06-15`, `catalog:pyxsd-catalog/resource/xrechnung-ubl-validation@2.6.0` | — |

## Resources reached by routes

Only content resources in a discovered route's closure appear here; each
names the formulas whose routes reach it.

| Resource | Role | Origin | Media type | License | Reached by |
| --- | --- | --- | --- | --- | --- |
| `catalog:pyxsd-catalog/resource/commonmark-gfm-rnc@1` | Catalog-authored CommonMark/GFM AST grammar | package path `commonmark/assets/commonmark-gfm.rnc` | application/relax-ng-compact-syntax | Apache-2.0 | `catalog:pyxsd-catalog/formula/commonmark@1` |
| `catalog:pyxsd-catalog/resource/en16931-ubl-validation@validation-1.3.16` | EN 16931 UBL Schematron rules | https://github.com/ConnectingEurope/eInvoicing-EN16931/releases/download/validation-1.3.16/en16931-ubl-1.3.16.zip | application/zip | Apache-2.0 | `catalog:pyxsd-catalog/formula/xrechnung-invoice-pdf@1` |
| `catalog:pyxsd-catalog/resource/pandoc-xml-rnc@3.8` | Upstream Pandoc XML grammar | https://raw.githubusercontent.com/jgm/pandoc/3.8/tools/pandoc-xml.rnc | application/relax-ng-compact-syntax | GPL-2.0-or-later | `catalog:pyxsd-catalog/formula/pandoc-xml-ast@1`, `catalog:pyxsd-catalog/formula/xhtml-docx@1` |
| `catalog:pyxsd-catalog/resource/svg-tiny-1.2@2008-12-22` | SVG Tiny 1.2 grammar archive and RELAX NG closure | https://www.w3.org/TR/2008/REC-SVGTiny12-20081222/REC-SVGTiny12-20081222.zip | application/zip | W3C document use rules (Copyright (c) 2008 W3C, MIT, ERCIM, Keio) https://www.w3.org/Consortium/Legal/copyright-documents; W3C copyright-software notice in style/W3C-WD.css https://www.w3.org/Consortium/Legal/copyright-software; CC BY-SA 3.0 self-declaration in examples/metadata-license.svg http://creativecommons.org/licenses/by-sa/3.0/; redistribution requires separate clearance and retention of all notices, including W3C liability https://www.w3.org/Consortium/Legal/ipr-notice#Legal_Disclaimer and trademark https://www.w3.org/Consortium/Legal/ipr-notice#W3C_Trademarks notices and the CC BY-SA attribution and share-alike terms | `catalog:pyxsd-catalog/formula/svg-pdf@1`, `catalog:pyxsd-catalog/formula/svg-png@1` |
| `catalog:pyxsd-catalog/resource/ubl-invoice-2.3-xsd@2021-06-15` | UBL 2.3 Invoice schema closure | https://docs.oasis-open.org/ubl/os-UBL-2.3/UBL-2.3.zip | application/zip | OASIS copyright notice; unmodified redistribution permitted with the notice retained | `catalog:pyxsd-catalog/formula/xrechnung-invoice-pdf@1` |
| `catalog:pyxsd-catalog/resource/ubl-invoice-xhtml-xsl@1` | XHTML presentation stylesheet | package path `xrechnung/assets/invoice-xhtml.xsl` | application/xslt+xml | Apache-2.0 | `catalog:pyxsd-catalog/formula/xrechnung-invoice-pdf@1` |
| `catalog:pyxsd-catalog/resource/xhtml-package-css@1` | Default package stylesheet | package path `xhtml/assets/package.css` | text/css | Apache-2.0 | `catalog:pyxsd-catalog/formula/xrechnung-invoice-pdf@1` |
| `catalog:pyxsd-catalog/resource/xrechnung-ubl-validation@2.6.0` | XRechnung UBL Schematron rules | https://projekte.kosit.org/api/v4/projects/356/packages/maven/de/xeinkauf/xrechnung-3.0.2-schematron/2.6.0/xrechnung-3.0.2-schematron-2.6.0.zip | application/zip | Apache-2.0 | `catalog:pyxsd-catalog/formula/xrechnung-invoice-pdf@1` |
