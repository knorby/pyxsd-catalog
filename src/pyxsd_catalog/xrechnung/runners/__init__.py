"""Prepared Python conversion runner owned by the XRechnung family.

This package is intentionally import-free: importing it must not load a
renderer or any optional dependency. The runner module is executed explicitly
as ``python -m pyxsd_catalog.xrechnung.runners.reportlab`` by the family's
adapter with a prepared interpreter; at most one conversion runs per process.
"""
