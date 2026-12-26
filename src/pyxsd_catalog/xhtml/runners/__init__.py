"""Prepared Python conversion runner owned by the shared XHTML representation.

This package is intentionally import-free: importing it must not load a
renderer or any optional dependency. The runner module is executed explicitly
as ``python -m pyxsd_catalog.xhtml.runners.weasyprint`` by the WeasyPrint
adapter with a prepared interpreter; at most one conversion runs per process.
"""
