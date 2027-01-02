"""XRechnung invoice validation, presentation assets, and ReportLab rendering.

The family owns its declarative records and package-embedded assets:

- ``manifests/schema.toml`` pins the EN 16931 and XRechnung UBL Schematron
  rule archives; ``manifests/profiles/`` declares the validation profile.
- ``manifests/transforms/`` declares the presentation stylesheet and atomic
  invoice edges; ``manifests/formulas/`` declares the PDF goal.
- :mod:`pyxsd_catalog.xrechnung.presentation` lays out invoice facts with
  ReportLab; :mod:`pyxsd_catalog.xrechnung.adapters.reportlab` is the thin
  provider and transport adapter, and
  ``python -m pyxsd_catalog.xrechnung.runners.reportlab`` is its prepared
  runner.

Importing this package loads no renderer.
"""
