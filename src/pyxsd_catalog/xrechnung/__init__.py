"""XRechnung invoice validation, presentation assets, and ReportLab rendering.

The family owns its declarative records and package-embedded assets:

- ``manifests/validation.toml`` pins the EN 16931 and XRechnung UBL
  Schematron rule archives and declares the ``xrechnung-invoice`` validation
  profile over the UBL 2.3 Invoice schema.
- ``manifests/publication.toml`` declares the embedded presentation
  stylesheet and print stylesheet, the atomic UBL invoice to XHTML and PDF
  edges, and the ``xrechnung-invoice-pdf`` formula.
- :mod:`pyxsd_catalog.xrechnung.presentation` lays out invoice facts with
  ReportLab; :mod:`pyxsd_catalog.xrechnung.adapters.reportlab` is the thin
  provider and transport adapter, and
  ``python -m pyxsd_catalog.xrechnung.runners.reportlab`` is its prepared
  runner.

Importing this package loads no renderer.
"""
