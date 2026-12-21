"""XRechnung ReportLab catalog adapter package.

Provider discovery and in-process transform translation live in
:mod:`pyxsd_catalog.adapters.xrechnung_reportlab.adapter`, binding
reconstruction in :mod:`pyxsd_catalog.adapters.xrechnung_reportlab.binding`,
and prepared-runner transport in
:mod:`pyxsd_catalog.adapters.xrechnung_reportlab.runner`. This package
preserves the legacy ``pyxsd_catalog.adapters.xrechnung_reportlab`` import
path and exports.
"""

from __future__ import annotations

from pyxsd_catalog.ubl.invoice import _elements as _elements
from pyxsd_catalog.ubl.invoice import _key as _key
from pyxsd_catalog.ubl.invoice import _mapping as _mapping
from pyxsd_catalog.ubl.projections import _first as _first
from pyxsd_catalog.ubl.projections import _strings as _strings
from pyxsd_catalog.ubl.projections import _text as _text
from pyxsd_catalog.xrechnung.reportlab import money as money
from pyxsd_catalog.xrechnung.reportlab import percent as percent
from pyxsd_catalog.xrechnung.reportlab import (
    render_facts_pdf_bytes,
    render_pdf_bytes,
)

from .adapter import (
    ReportLabProvider,
    ReportLabRunnerTransform,
    ReportLabTransform,
    provider,
)
from .adapter import _load_reportlab as _load_reportlab
from .adapter import _Renderer as _Renderer
from .binding import _bind_document as _bind_document
from .binding import _bound_document as _bound_document
from .runner import _invoice_facts as _invoice_facts

__all__ = [
    "ReportLabProvider",
    "ReportLabRunnerTransform",
    "ReportLabTransform",
    "provider",
    "render_facts_pdf_bytes",
    "render_pdf_bytes",
]
