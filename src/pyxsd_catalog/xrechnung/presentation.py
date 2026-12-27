"""ReportLab presentation and PDF layout for XRechnung invoices.

This family module owns ReportLab loading, invoice fact formatting, and PDF
layout over the JSON-safe invoice facts built by
:func:`pyxsd_catalog.ubl.projections.invoice_facts` or
:func:`pyxsd_catalog.ubl.projections.selected_invoice_facts`. It depends on
no pipeline or adapter context: the ReportLab provider and its prepared runner
in :mod:`pyxsd_catalog.xrechnung.adapters.reportlab` and
:mod:`pyxsd_catalog.xrechnung.runners.reportlab` only transport those facts.

ReportLab is an optional dependency of the ``pyxsd_catalog[reportlab]`` extra
and is imported lazily, only when a public render operation is called or a
renderer is explicitly loaded; importing this module never imports ReportLab.
Rendering happens in memory (``BytesIO``) and returns a binary PDF document;
nothing is written to a path.

The output belongs to the invoice. ReportLab's default information entries
(producer, creator, author, keywords, trapping flag, and dates) and the
comment sentences it writes into the document header and trailer are
suppressed: the information dictionary holds only the document's title and
subject, and no byte of the file names the renderer. If the renderer's layout
changes so that one of its comment sentences no longer appears exactly once,
the render fails instead of publishing the renderer's name.

Monetary and quantity values arrive as the document's exact lexical strings
(``"336.9"`` is never converted to a float); two-decimal display formatting is
a render-time decision applied with :class:`~decimal.Decimal`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from importlib import import_module
from io import BytesIO
from typing import Any

from pyxsd import Document
from pyxsd_catalog.ubl.projections import invoice_facts

__all__ = ["money", "percent", "render_facts_pdf_bytes", "render_pdf_bytes"]

_DASH = "\u2014"
_INK = "#1f2933"
_ACCENT = "#1f4e79"
_MUTED = "#52606d"
_RULE = "#e4e9ef"
_PANEL = "#f8fafc"
_HEADER_FILL = "#eef2f6"
_SUBJECT = "Server-side invoice rendering"
# Comment sentences ReportLab hard-codes into its document header and trailer.
_RENDERER_COMMENTS = (
    b"ReportLab Generated PDF document (opensource)",
    b"ReportLab generated PDF document -- digest (opensource)",
)


@dataclass(frozen=True, slots=True)
class _Renderer:
    """The ReportLab callables this module uses, loaded on demand."""

    colors: Any
    ta_left: Any
    a4: Any
    paragraph_style: Any
    sample_styles: Any
    mm: Any
    paragraph: Any
    simple_doc_template: Any
    spacer: Any
    table: Any
    table_style: Any
    canvas: Any
    pdfdoc: Any


def _load_reportlab() -> _Renderer:
    """Import ReportLab's submodules and return the callables we use."""
    colors = import_module("reportlab.lib.colors")
    enums = import_module("reportlab.lib.enums")
    pagesizes = import_module("reportlab.lib.pagesizes")
    styles = import_module("reportlab.lib.styles")
    platypus = import_module("reportlab.platypus")
    units = import_module("reportlab.lib.units")
    canvas = import_module("reportlab.pdfgen.canvas")
    pdfdoc = import_module("reportlab.pdfbase.pdfdoc")
    return _Renderer(
        colors=colors,
        ta_left=enums.TA_LEFT,
        a4=pagesizes.A4,
        paragraph_style=styles.ParagraphStyle,
        sample_styles=styles.getSampleStyleSheet,
        mm=units.mm,
        paragraph=platypus.Paragraph,
        simple_doc_template=platypus.SimpleDocTemplate,
        spacer=platypus.Spacer,
        table=platypus.Table,
        table_style=platypus.TableStyle,
        canvas=canvas.Canvas,
        pdfdoc=pdfdoc,
    )


def _esc(text: object) -> str:
    """Escape text for XML character data and attribute values."""
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def money(value: str | None) -> str:
    """Format an exact decimal string with two decimals for display."""
    return _DASH if value is None else f"{Decimal(value):.2f}"


def percent(value: str | None) -> str:
    """Render a percentage without inventing precision (``19.0`` -> ``19``)."""
    return _DASH if value is None else f"{Decimal(value).normalize():f}"


# ---------------------------------------------------------------------------
# ReportLab layout (ported from the XRechnung example)
# ---------------------------------------------------------------------------


def _color(renderer: _Renderer, value: str) -> Any:
    return renderer.colors.HexColor(value)


def _styles(renderer: _Renderer) -> dict[str, Any]:
    sheet = renderer.sample_styles()
    return {
        "title": renderer.paragraph_style(
            "InvoiceTitle",
            parent=sheet["Title"],
            fontSize=22,
            leading=26,
            alignment=renderer.ta_left,
            textColor=_color(renderer, _ACCENT),
        ),
        "label": renderer.paragraph_style(
            "Label",
            parent=sheet["Normal"],
            fontSize=7.5,
            leading=10,
            textColor=_color(renderer, _MUTED),
        ),
        "value": renderer.paragraph_style(
            "Value",
            parent=sheet["Normal"],
            fontSize=10,
            leading=13,
            textColor=_color(renderer, _INK),
        ),
        "heading": renderer.paragraph_style(
            "Section",
            parent=sheet["Heading2"],
            fontSize=10,
            leading=12,
            spaceBefore=10,
            spaceAfter=4,
            textColor=_color(renderer, _ACCENT),
        ),
        "body": renderer.paragraph_style(
            "Body", parent=sheet["Normal"], fontSize=9, leading=12, textColor=_color(renderer, _INK)
        ),
        "small": renderer.paragraph_style(
            "Small",
            parent=sheet["Normal"],
            fontSize=7.5,
            leading=10,
            textColor=_color(renderer, _MUTED),
        ),
    }


def _amount(value: str | None, currency: str | None) -> str:
    text = money(value)
    return f"{text} {currency}" if currency else text


def _party_cell(renderer: _Renderer, title: str, party: dict, styles: dict[str, Any]) -> list:
    """One party block as a list of flowables for a table cell."""
    block = [
        renderer.paragraph(_esc(title), styles["label"]),
        renderer.paragraph(_esc(party["name"] or _DASH), styles["value"]),
    ]
    block.extend(renderer.paragraph(_esc(line), styles["body"]) for line in party["address"])
    if party["tax_id"]:
        block.append(renderer.paragraph("Tax ID: " + _esc(party["tax_id"]), styles["small"]))
    if party["endpoint"]:
        scheme = f" ({_esc(party['endpoint_scheme'])})" if party["endpoint_scheme"] else ""
        block.append(
            renderer.paragraph(
                "E-invoicing endpoint: " + _esc(party["endpoint"]) + scheme, styles["small"]
            )
        )
    return block


def _meta_line(renderer: _Renderer, facts: dict, styles: dict[str, Any]) -> Any:
    parts = []
    for label, value in (
        ("Issue date", facts["issue_date"]),
        ("Due date", facts["due_date"]),
        ("Invoice type", facts["type_code"]),
        ("Buyer reference", facts["buyer_reference"]),
        ("Currency", facts["currency"]),
    ):
        if value:
            parts.append(f"<b>{_esc(label)}:</b> {_esc(value)}")
    return renderer.paragraph(" &nbsp;&nbsp;|&nbsp;&nbsp; ".join(parts), styles["small"])


def _grid_style(renderer: _Renderer, row_count: int, *, numeric: tuple[int, ...]) -> Any:
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), _color(renderer, _HEADER_FILL)),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("TEXTCOLOR", (0, 0), (-1, 0), _color(renderer, _MUTED)),
        ("FONTSIZE", (0, 0), (-1, 0), 7.5),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 0), (-1, 0), 1, _color(renderer, _ACCENT)),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]
    style.extend(
        ("LINEBELOW", (0, row), (-1, row), 0.4, _color(renderer, _RULE))
        for row in range(1, row_count)
    )
    style.extend(("ALIGN", (column, 0), (column, -1), "RIGHT") for column in numeric)
    return renderer.table_style(style)


def _parties_table(renderer: _Renderer, facts: dict, styles: dict[str, Any]) -> Any:
    table = renderer.table(
        [
            [
                _party_cell(renderer, "Supplier", facts["supplier"], styles),
                _party_cell(renderer, "Customer", facts["customer"], styles),
            ]
        ],
        colWidths=[87 * renderer.mm, 87 * renderer.mm],
    )
    table.setStyle(
        renderer.table_style(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("BACKGROUND", (0, 0), (-1, -1), _color(renderer, _PANEL)),
                ("BOX", (0, 0), (-1, -1), 0.5, _color(renderer, _RULE)),
                ("INNERGRID", (0, 0), (-1, -1), 0.5, _color(renderer, _RULE)),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    return table


def _lines_table(renderer: _Renderer, facts: dict, styles: dict[str, Any]) -> Any:
    rows: list[Any] = [["Line", "Description", "Quantity", "Unit price", "Line total"]]
    for index, line in enumerate(facts["lines"], start=1):
        quantity = line["quantity"] or _DASH
        if line["unit_code"]:
            quantity = f"{quantity} {line['unit_code']}"
        rows.append(
            [
                renderer.paragraph(_esc(line["id"] or str(index)), styles["body"]),
                renderer.paragraph(_esc(line["description"] or _DASH), styles["body"]),
                quantity,
                _amount(line["price"], facts["currency"]),
                _amount(line["line_extension"], facts["currency"]),
            ]
        )
    if len(rows) == 1:
        rows.append(["-", "No invoice lines in this document.", "", "", ""])
    table = renderer.table(
        rows,
        colWidths=[
            30 * renderer.mm,
            74 * renderer.mm,
            24 * renderer.mm,
            23 * renderer.mm,
            23 * renderer.mm,
        ],
        repeatRows=1,
    )
    table.setStyle(_grid_style(renderer, len(rows), numeric=(2, 3, 4)))
    return table


def _allowance_table(renderer: _Renderer, facts: dict, styles: dict[str, Any]) -> Any:
    rows: list[Any] = [["Kind", "Reason", "Amount"]]
    for entry in facts["allowances"]:
        rows.append(
            [
                "Charge" if entry["charge"] else "Allowance",
                renderer.paragraph(_esc(entry["reason"] or _DASH), styles["body"]),
                _amount(entry["amount"], facts["currency"]),
            ]
        )
    table = renderer.table(
        rows, colWidths=[35 * renderer.mm, 105 * renderer.mm, 34 * renderer.mm], repeatRows=1
    )
    table.setStyle(_grid_style(renderer, len(rows), numeric=(2,)))
    return table


def _tax_table(renderer: _Renderer, facts: dict) -> Any:
    rows: list[Any] = [["Category", "Rate", "Taxable amount", "Tax amount"]]
    for subtotal in facts["tax_subtotals"]:
        rows.append(
            [
                subtotal["category"] or _DASH,
                f"{percent(subtotal['percent'])} %",
                _amount(subtotal["taxable_amount"], facts["currency"]),
                _amount(subtotal["tax_amount"], facts["currency"]),
            ]
        )
    table = renderer.table(
        rows,
        colWidths=[30 * renderer.mm, 24 * renderer.mm, 60 * renderer.mm, 60 * renderer.mm],
        repeatRows=1,
    )
    table.setStyle(_grid_style(renderer, len(rows), numeric=(1, 2, 3)))
    return table


def _totals_table(renderer: _Renderer, facts: dict) -> Any:
    totals = facts["totals"]
    rows = [
        ["Line extension", _amount(totals["line_extension"], facts["currency"])],
        ["Tax exclusive", _amount(totals["tax_exclusive"], facts["currency"])],
        ["Tax inclusive", _amount(totals["tax_inclusive"], facts["currency"])],
        ["Payable", _amount(totals["payable"], facts["currency"])],
    ]
    table = renderer.table(rows, colWidths=[110 * renderer.mm, 64 * renderer.mm], hAlign="RIGHT")
    table.setStyle(
        renderer.table_style(
            [
                ("ALIGN", (1, 0), (1, -1), "RIGHT"),
                ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
                ("TEXTCOLOR", (0, -1), (-1, -1), _color(renderer, _ACCENT)),
                ("LINEABOVE", (0, -1), (-1, -1), 1, _color(renderer, _ACCENT)),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    return table


def _document_title(facts: dict) -> str:
    return f"Invoice {facts['id']}" if facts["id"] else "Invoice"


def _story(renderer: _Renderer, facts: dict, styles: dict[str, Any]) -> list:
    story = [
        renderer.paragraph(_esc(_document_title(facts)), styles["title"]),
        _meta_line(renderer, facts, styles),
        renderer.spacer(1, 5 * renderer.mm),
        _parties_table(renderer, facts, styles),
        renderer.paragraph("Invoice lines", styles["heading"]),
        _lines_table(renderer, facts, styles),
    ]
    if facts["allowances"]:
        story.extend(
            [
                renderer.paragraph("Allowances and charges", styles["heading"]),
                _allowance_table(renderer, facts, styles),
            ]
        )
    if facts["tax_subtotals"]:
        story.extend(
            [renderer.paragraph("Tax breakdown", styles["heading"]), _tax_table(renderer, facts)]
        )
    story.extend(
        [
            renderer.paragraph("Totals", styles["heading"]),
            _totals_table(renderer, facts),
        ]
    )
    if facts["notes"]:
        story.extend(
            [
                renderer.paragraph("Notes", styles["heading"]),
                renderer.paragraph(
                    "<br/>".join(_esc(note) for note in facts["notes"]), styles["small"]
                ),
            ]
        )
    return story


# ---------------------------------------------------------------------------
# Document-owned output: the renderer leaves no information of its own
# ---------------------------------------------------------------------------


def _document_canvas(renderer: _Renderer) -> type:
    """Return the canvas class the layout hands to ``SimpleDocTemplate.build``.

    ReportLab's document template instantiates the canvas for every build and
    then applies the document's title and subject through its ordinary
    setters. The canvas keeps a document-owned information dictionary that
    writes only those two entries, instead of the renderer's default
    producer, creator, author, keyword, trapping, and date entries.

    The information object is the public ``info`` attribute of the canvas's
    own document, reached exactly as ReportLab's template reaches it, and
    ``PDFInfo.format`` is the serialization hook ReportLab calls when it
    writes the dictionary.
    """

    class _DocumentInfo(renderer.pdfdoc.PDFInfo):
        def format(self, document: object) -> bytes:
            return renderer.pdfdoc.PDFDictionary(
                {
                    "Title": renderer.pdfdoc.PDFString(self.title),
                    "Subject": renderer.pdfdoc.PDFString(self.subject),
                }
            ).format(document)

    class _DocumentCanvas(renderer.canvas):
        def __init__(self, *args: object, **kwargs: object) -> None:
            super().__init__(*args, **kwargs)
            self._doc.info = _DocumentInfo()

    return _DocumentCanvas


def _without_renderer_comments(pdf: bytes) -> bytes:
    """Blank the renderer's hard-coded comment sentences in *pdf*.

    ReportLab writes its name into the binary header comment and into a
    trailer comment beside ``/ID``; no template or canvas option removes
    them. Comment text is ignored by PDF readers, and replacing each sentence
    with spaces of the same length keeps every ``xref`` byte offset intact.
    Each sentence must appear exactly once: an unexpected layout fails the
    render instead of publishing the renderer's name.

    :raises RuntimeError: A renderer comment sentence is missing or repeated.
    """
    for sentence in _RENDERER_COMMENTS:
        if pdf.count(sentence) != 1:
            raise RuntimeError(
                f"ReportLab document layout changed: its comment {sentence!r} "
                "does not appear exactly once"
            )
        pdf = pdf.replace(sentence, b" " * len(sentence))
    return pdf


def _render_facts_pdf_bytes(facts: Mapping[str, object], renderer: _Renderer) -> bytes:
    """Render JSON-safe invoice *facts* to in-memory PDF bytes.

    The document information holds only the invoice title and the
    presentation subject; the renderer's default information entries and its
    header and trailer comment sentences are not written.

    :raises RuntimeError: The renderer's layout no longer carries each of its
        comment sentences exactly once, so the comments cannot be blanked.
    """
    facts = dict(facts)
    styles = _styles(renderer)
    buffer = BytesIO()
    template = renderer.simple_doc_template(
        buffer,
        pagesize=renderer.a4,
        title=_document_title(facts),
        subject=_SUBJECT,
        leftMargin=18 * renderer.mm,
        rightMargin=18 * renderer.mm,
        topMargin=18 * renderer.mm,
        bottomMargin=18 * renderer.mm,
    )
    template.build(_story(renderer, facts, styles), canvasmaker=_document_canvas(renderer))
    return _without_renderer_comments(buffer.getvalue())


def _render_pdf_bytes(document: Document, renderer: _Renderer) -> bytes:
    """Render *document* to in-memory PDF bytes with the loaded renderer."""
    return _render_facts_pdf_bytes(invoice_facts(document), renderer)


def render_pdf_bytes(document: Document) -> bytes:
    """Render a bound UBL invoice to PDF bytes with ReportLab."""
    return _render_pdf_bytes(document, _load_reportlab())


def render_facts_pdf_bytes(facts: Mapping[str, object]) -> bytes:
    """Render JSON-safe invoice *facts* to PDF bytes with ReportLab.

    This is the layout path shared by the in-process adapter and the
    prepared runner: *facts* has the shape
    :func:`pyxsd_catalog.ubl.projections.invoice_facts` builds from a bound
    document (exact lexical strings, nested plain mappings).
    """
    return _render_facts_pdf_bytes(dict(facts), _load_reportlab())
