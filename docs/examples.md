# Catalog applications

These family applications reuse pinned schemas and resources to validate real documents, render artifacts, and serve curated samples.

## The families

| Family | Data source | Artifacts | One caveat |
| --- | --- | --- | --- |
| [CityGML](../examples/citygml) | OGC CityGML 2.0 LOD1/LOD2 buildings | SVG plan, 3D PNG | known schema findings; uses Matplotlib |
| [BPMN](../examples/bpmn) | BPMN 2.0 with diagram interchange | SVG diagram | draws the saved layout; not an auto-layout engine |
| [OpenDRIVE](../examples/opendrive) | ASAM OpenDRIVE 1.4–1.7 roads | SVG map, profile PNG | schema picked from the header revision; uses Matplotlib |
| [XRechnung invoices](../examples/xrechnung) | UBL 2.3 / EN 16931 invoices | HTML, PDF | keeps lexical amounts; XSD validity is not business-rule conformance |
| [MusicXML](../examples/musicxml) | MusicXML 4.0 scores | WAV, SVG preview | merged ties, fixed tempo; not an engraver |

Each README has the commands, the binding details that family
demonstrates, and its full list of limitations.

## FastAPI: serve each family

Each of the five pinned XML families (CityGML, BPMN, OpenDRIVE,
XRechnung, MusicXML) owns its own local FastAPI use beside its CLI
renderers. A server reuses only that family's pinned sources, schema,
samples, and render functions:

```console
$ uv run --with fastapi --with uvicorn uvicorn examples.bpmn.server:app --port 8000
$ uv run --with fastapi --with uvicorn --with matplotlib \
    uvicorn examples.citygml.server:app --port 8000
$ uv run --with fastapi --with uvicorn --with matplotlib \
    uvicorn examples.opendrive.server:app --port 8000
$ uv run --with fastapi --with uvicorn --extra reportlab \
    uvicorn examples.xrechnung.server:app --port 8000
$ uv run --with fastapi --with uvicorn uvicorn examples.musicxml.server:app --port 8000
```

Every family server exposes the same single-source routes:

| Method and route | Purpose |
| --- | --- |
| `GET /` | Browse that family's sample inventory. |
| `GET /api/samples` | Read that inventory as JSON. |
| `GET /render/{sample}` | Render a curated sample; `?format=` selects an optional artifact. |
| `POST /validate` | Submit XML for diagnostics and family-specific facts. |

Run one family at a time, or give each uvicorn process a different port.
These are local examples, not deployment recipes for untrusted uploads;
see [XML parser policies](https://knorby.github.io/pyxsd/xml-security.html) for parser policies and resource limits. Each
family README documents its run command, samples, output formats, and
caveats.

## Sources and licensing

BPMN, CityGML, OpenDRIVE, XRechnung, and MusicXML resolve their pinned
resources through verified catalog resources; see their `SOURCES.md` and the
`pyxsd-catalog` family manifests for provenance, attribution, and license evidence.
Default artifacts go in `out/`. Keep downloaded schemas, sample corpora, and generated
artifacts out of version control.

The CityGML and MusicXML catalog-owned OASIS mappings pin component URLs that
are publication-gated until the `pyxsd-catalog` component publication commit is
live. Until then a fresh cache cannot fetch them over HTTPS: set
`PYXSD_CATALOG_COMPONENT_ROOT` to a local `pyxsd-catalog` checkout (or pass
`--component-root PATH` to the family `download_sources.py`) to seed their
verified bytes offline, and real-schema tests skip with that publication-gate
reason when the mapping is absent.
