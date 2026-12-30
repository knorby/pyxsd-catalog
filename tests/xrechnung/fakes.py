"""Fakes and helpers shared by the ReportLab adapter and runner tests.

Renderer and prepared-runner fakes stand in for ReportLab and a configured
interpreter so transport selection, request shaping, and error mapping are
exercised without either being installed. Real rendering is covered in
``test_publication.py``.
"""

from __future__ import annotations

import base64
import shutil
import sys
from types import SimpleNamespace

from pyxsd import Document
from pyxsd.catalog import CatalogId
from pyxsd.pipeline import (
    AdapterContext,
    BindingView,
    DocumentProvenance,
    FormatRef,
    PipelineDocument,
    SourceRef,
    TransformInput,
    Validity,
)
from pyxsd.pipeline.providers import ProviderExecutionContext
from pyxsd.providers import ProviderContext
from pyxsd.validation import ValidationReport as DocumentReport
from pyxsd.xdm import XdmDocument
from pyxsd_catalog.ubl.invoice import (
    InvoiceMixin,
    invoice_lines,
    invoice_parties,
    monetary_total,
    tax_subtotals,
)
from pyxsd_catalog.xrechnung.adapters import reportlab as rl

CBC = "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"
CAC = "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
DASH = "\u2014"
CAPABILITY = "render.xrechnung.pdf"
ADAPTER_ID = "pyxsd-catalog-xrechnung-reportlab"
PROVIDER_ID = "catalog:pyxsd-catalog/provider/xrechnung-reportlab@1"
RUNNER_MODULE = "pyxsd_catalog.xrechnung.runners.reportlab"
PDF_FORMAT = FormatRef("application/pdf", representation="binary")
CATALOG_PDF = FormatRef(
    "application/pdf", catalog_id="catalog:pyxsd-catalog/format/pdf@1", representation="binary"
)

FAKE_RUNNER = """
import base64, json, os, sys, time
MODE = __MODE__
CAPABILITY = __CAPABILITY__
RECORD = __RECORD__
def emit(obj):
    sys.stdout.write(json.dumps(obj))
    sys.stdout.write("\\n")
if "--probe" in sys.argv:
    if MODE == "probe-sleep":
        time.sleep(10)
    elif MODE == "probe-wrong-protocol":
        emit({"protocol": 2, "capability": CAPABILITY, "ready": True})
    elif MODE == "probe-wrong-capability":
        emit({"protocol": 1, "capability": "render.other.pdf", "ready": True})
    elif MODE == "probe-not-ready":
        emit({"protocol": 1, "capability": CAPABILITY, "ready": False})
    elif MODE == "probe-garbage":
        sys.stdout.write("garbage")
    elif MODE == "probe-nonzero":
        sys.stderr.write("probe boom")
        raise SystemExit(3)
    else:
        emit({"protocol": 1, "capability": CAPABILITY, "ready": True, "version": "0-fake"})
else:
    data = sys.stdin.buffer.read()
    if MODE == "sleep":
        time.sleep(10)
    elif MODE == "flood":
        sys.stdout.buffer.write(b"x" * 8192)
        sys.stdout.buffer.flush()
    elif MODE == "nonzero":
        sys.stderr.write("runner boom\\n")
        raise SystemExit(3)
    elif MODE == "garbage":
        sys.stdout.write("not json\\n")
    elif MODE == "wrong-protocol":
        emit({"protocol": 2, "ok": True, "output": {"pdf": "JVBERi0="}})
    elif MODE == "error-conversion":
        emit({"protocol": 1, "ok": False, "error": {"code": "conversion-failed", "message": "fake conversion failed"}})
    elif MODE == "error-renderer":
        emit({"protocol": 1, "ok": False, "error": {"code": "renderer-unavailable", "message": "fake renderer missing"}})
    elif MODE == "bad-pdf":
        emit({"protocol": 1, "ok": True, "output": {"pdf": "!!!not-base64!!!"}})
    elif MODE == "missing-pdf":
        emit({"protocol": 1, "ok": True, "output": {}})
    elif MODE == "empty-pdf":
        emit({"protocol": 1, "ok": True, "output": {"pdf": ""}})
    else:
        request = json.loads(data.decode("utf-8"))
        with open(RECORD, "w", encoding="utf-8") as stream:
            json.dump({"argv": sys.argv, "environment": dict(os.environ), "request": request}, stream)
        emit({"protocol": 1, "ok": True, "output": {"pdf": base64.b64encode(b"%PDF-1.7 fake runner").decode("ascii")}})
"""

RUNNER_ERROR_SCENARIOS = [
    # (fake runner mode, message fragment)
    ("garbage", "malformed"),
    ("wrong-protocol", "protocol"),
    ("error-conversion", "conversion-failed"),
    ("bad-pdf", "base64"),
    ("missing-pdf", "pdf"),
    ("empty-pdf", "pdf"),
    ("nonzero", "runner boom"),
]
PROBE_FAILURE_MODES = [
    "probe-wrong-protocol",
    "probe-wrong-capability",
    "probe-not-ready",
    "probe-garbage",
    "probe-nonzero",
]


def key(namespace: str, name: str) -> str:
    return f"{{{namespace}}}{name}"


# The renderer's own document comment lines, which the family layout blanks,
# and the fake document its fake canvas writes around the information dict.
# Blanking keeps each line's comment prefix and byte length, so every offset
# after it stays valid: 46 and 56 spaces replace the two branded sentences.
BRANDED_HEADER = b"%\x93\x8c\x8b\x9e ReportLab Generated PDF document (opensource)"
BRANDED_TRAILER = b"% ReportLab generated PDF document -- digest (opensource)"
BRANDED_COMMENTS = (BRANDED_HEADER, BRANDED_TRAILER)
BLANK_COMMENTS = (b"%\x93\x8c\x8b\x9e" + b" " * 46, b"%" + b" " * 56)
assert [len(line) for line in BLANK_COMMENTS] == [len(line) for line in BRANDED_COMMENTS]
FAKE_PDF_MAGIC = b"%PDF-fake-renderer"
FAKE_INFO = b"/Title (Invoice INV-42)\n/Subject (Server-side invoice rendering)\n"


def fake_pdf(info: bytes = FAKE_INFO, comments: tuple[bytes, ...] = BLANK_COMMENTS) -> bytes:
    """The fake document: its magic, *comments*, information, and trailer."""
    return b"\n".join((FAKE_PDF_MAGIC, *comments, info.rstrip(b"\n"))) + b"\ntrailer\n%%EOF\n"


def _pdf_string(value: object) -> str:
    return f"({value})"


class _FakeDictionary:
    def __init__(self, entries: dict[str, object]):
        self.entries = entries

    def format(self, document: object) -> bytes:
        return "".join(f"/{name} {value}\n" for name, value in self.entries.items()).encode("ascii")


class FakeInfo:
    """The renderer's information dictionary: every entry is always written."""

    title = "untitled"
    author = "anonymous"
    subject = "unspecified"
    creator = "anonymous"
    producer = "ReportLab PDF Library - (opensource)"
    keywords = ""

    def format(self, document: object) -> bytes:
        return _FakeDictionary(
            {
                "Title": _pdf_string(self.title),
                "Author": _pdf_string(self.author),
                "CreationDate": _pdf_string("D:20000101000000"),
                "ModDate": _pdf_string("D:20000101000000"),
                "Producer": _pdf_string(self.producer),
                "Creator": _pdf_string(self.creator),
                "Subject": _pdf_string(self.subject),
                "Keywords": _pdf_string(self.keywords),
                "Trapped": "/False",
            }
        ).format(document)


class FakeCanvas:
    """The canvas surface the layout hook relies on: ``_doc`` and setters."""

    def __init__(self, filename, **kwargs):
        self.filename = filename
        self.kwargs = kwargs
        self._doc = SimpleNamespace(info=FakeInfo())

    def setAuthor(self, author):
        self._doc.info.author = "(anonymous)" if author is None else author

    def setTitle(self, title):
        self._doc.info.title = "(anonymous)" if title is None else title

    def setSubject(self, subject):
        self._doc.info.subject = "(unspecified)" if subject is None else subject

    def setCreator(self, creator):
        self._doc.info.creator = "(unspecified)" if creator is None else creator

    def setProducer(self, producer):
        self._doc.info.producer = producer or "ReportLab PDF Library - (opensource)"

    def setKeywords(self, keywords):
        if keywords is None:
            keywords = ""
        elif isinstance(keywords, (list, tuple)):
            keywords = ", ".join(keywords)
        self._doc.info.keywords = keywords


def fake_reportlab(*, build_error=None, comments=BRANDED_COMMENTS):
    """A fake ReportLab renderer namespace plus its recording state.

    The fake template applies the template's document arguments through the
    canvas setters exactly as the real one does and writes a document whose
    only renderer markers are *comments* and the information dictionary.
    """
    state = {"paragraphs": [], "tables": [], "templates": [], "canvases": []}

    class FakeParagraph:
        def __init__(self, text, style=None):
            self.text = text
            self.style = style
            state["paragraphs"].append(self)

    class FakeSpacer:
        def __init__(self, width, height):
            self.width = width
            self.height = height

    class FakeTable:
        def __init__(self, rows, colWidths=None, repeatRows=0, hAlign=None):
            self.rows = rows
            self.col_widths = colWidths
            self.repeat_rows = repeatRows
            self.h_align = hAlign
            self.style = None
            state["tables"].append(self)

        def setStyle(self, style):
            self.style = style

    class FakeTableStyle:
        def __init__(self, commands):
            self.commands = list(commands)

    class FakeParagraphStyle:
        def __init__(self, name, parent=None, **kwargs):
            self.name = name
            self.parent = parent
            self.kwargs = kwargs

    class RecordingCanvas(FakeCanvas):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            state["canvases"].append(self)

    class FakeDocTemplate:
        def __init__(self, filename, **kwargs):
            self.filename = filename
            self.kwargs = kwargs
            self.story = None
            self.canvasmaker = None
            self.canvas = None
            state["templates"].append(self)

        def build(self, story, canvasmaker=None):
            self.story = story
            self.canvasmaker = canvasmaker
            self.canvas = canvasmaker(self.filename, pagesize=self.kwargs["pagesize"])
            for name in ("Author", "Title", "Subject", "Creator", "Producer", "Keywords"):
                getattr(self.canvas, "set" + name)(self.kwargs.get(name.lower()))
            if build_error is not None:
                raise build_error
            self.filename.write(fake_pdf(self.canvas._doc.info.format(None), comments))

    renderer = rl._Renderer(
        colors=SimpleNamespace(HexColor=lambda value: ("color", value)),
        ta_left="LEFT",
        a4="A4",
        paragraph_style=FakeParagraphStyle,
        sample_styles=lambda: {
            "Title": "title-sheet",
            "Normal": "normal-sheet",
            "Heading2": "h2-sheet",
        },
        mm=2,
        paragraph=FakeParagraph,
        simple_doc_template=FakeDocTemplate,
        spacer=FakeSpacer,
        table=FakeTable,
        table_style=FakeTableStyle,
        canvas=RecordingCanvas,
        pdfdoc=SimpleNamespace(
            PDFInfo=FakeInfo, PDFDictionary=_FakeDictionary, PDFString=_pdf_string
        ),
    )
    return renderer, state


def rich_root() -> dict:
    cbc, cac = CBC, CAC
    return {
        key(cbc, "ID"): "INV-42",
        key(cbc, "IssueDate"): "2026-01-01",
        key(cbc, "DueDate"): "2026-01-15",
        key(cbc, "InvoiceTypeCode"): "380",
        key(cbc, "DocumentCurrencyCode"): "EUR",
        key(cbc, "BuyerReference"): "buyer-7",
        key(cbc, "Note"): ["first note", "second note"],
        key(cac, "AccountingSupplierParty"): {
            key(cac, "Party"): {
                key(cac, "PartyName"): {key(cbc, "Name"): "Supplier GmbH"},
                key(cac, "PostalAddress"): {
                    key(cbc, "StreetName"): "Main 1",
                    key(cbc, "PostalZone"): "10115",
                    key(cbc, "CityName"): "Berlin",
                    key(cac, "Country"): {key(cbc, "IdentificationCode"): "DE"},
                },
                key(cac, "PartyTaxScheme"): {key(cbc, "CompanyID"): "DE123"},
                key(cbc, "EndpointID"): {"$": "supplier-endpoint", "@schemeID": "em"},
            }
        },
        key(cac, "AccountingCustomerParty"): {
            key(cac, "Party"): {
                key(cac, "PartyLegalEntity"): {key(cbc, "RegistrationName"): "Customer AG"},
                key(cac, "PostalAddress"): {key(cbc, "CityName"): "Paris"},
            }
        },
        key(cac, "LegalMonetaryTotal"): {
            key(cbc, "LineExtensionAmount"): "300.0",
            key(cbc, "TaxExclusiveAmount"): "300.0",
            key(cbc, "TaxInclusiveAmount"): "336.9",
            key(cbc, "PayableAmount"): "336.9",
        },
        key(cac, "AllowanceCharge"): [
            {
                key(cbc, "ChargeIndicator"): "true",
                key(cbc, "Amount"): "10",
                key(cbc, "AllowanceChargeReason"): "freight",
            },
            {key(cbc, "ChargeIndicator"): "false", key(cbc, "Amount"): "5"},
        ],
        key(cac, "TaxTotal"): {
            key(cac, "TaxSubtotal"): [
                {
                    key(cac, "TaxCategory"): {key(cbc, "ID"): "S", key(cbc, "Percent"): "19.0"},
                    key(cbc, "TaxableAmount"): "300.0",
                    key(cbc, "TaxAmount"): "36.9",
                },
                {
                    key(cac, "TaxCategory"): {},
                    key(cbc, "TaxableAmount"): "0",
                    key(cbc, "TaxAmount"): "0",
                },
            ]
        },
        key(cac, "InvoiceLine"): [
            {
                key(cbc, "ID"): "1",
                key(cac, "Item"): {key(cbc, "Description"): "Widget", key(cbc, "Name"): "ignored"},
                key(cbc, "InvoicedQuantity"): {"$": "2", "@unitCode": "C62"},
                key(cbc, "LineExtensionAmount"): "100",
                key(cac, "Price"): {key(cbc, "PriceAmount"): "50"},
            },
            {
                key(cac, "Item"): {key(cbc, "Name"): "Fallback item"},
                key(cbc, "InvoicedQuantity"): "3",
                key(cbc, "LineExtensionAmount"): "200",
                key(cac, "Price"): {key(cbc, "PriceAmount"): "100"},
            },
            {
                key(cac, "Item"): {},
                key(cbc, "LineExtensionAmount"): "0",
                key(cac, "Price"): {key(cbc, "PriceAmount"): "0"},
            },
        ],
    }


def single_root() -> dict:
    cbc, cac = CBC, CAC
    return {
        key(cbc, "ID"): "INV-SINGLE",
        key(cbc, "Note"): "only note",
        key(cac, "AccountingSupplierParty"): {
            key(cac, "Party"): {
                key(cac, "PostalAddress"): {
                    key(cbc, "StreetName"): "Only Street",
                    key(cac, "Country"): {key(cbc, "IdentificationCode"): "FR"},
                },
                key(cbc, "EndpointID"): "plain-endpoint",
            }
        },
        key(cac, "AccountingCustomerParty"): {
            key(cac, "Party"): {
                key(cac, "PartyName"): {key(cbc, "Name"): "Customer"},
                key(cac, "PostalAddress"): {key(cbc, "PostalZone"): "75001"},
            }
        },
        key(cac, "LegalMonetaryTotal"): {key(cbc, "PayableAmount"): "10"},
        key(cac, "AllowanceCharge"): {
            key(cbc, "ChargeIndicator"): "false",
            key(cbc, "Amount"): "1",
            key(cbc, "AllowanceChargeReason"): "discount",
        },
        key(cac, "TaxTotal"): {
            key(cac, "TaxSubtotal"): {
                key(cac, "TaxCategory"): {key(cbc, "ID"): "Z"},
                key(cbc, "TaxableAmount"): "10",
                key(cbc, "TaxAmount"): "0",
            }
        },
        key(cac, "InvoiceLine"): {
            key(cbc, "ID"): "9",
            key(cac, "Item"): {key(cbc, "Name"): "Single"},
            key(cbc, "InvoicedQuantity"): {"@unitCode": "HUR"},
            key(cbc, "LineExtensionAmount"): "10",
            key(cac, "Price"): {key(cbc, "PriceAmount"): "10"},
        },
    }


def invoice_root() -> dict:
    return {
        key(CBC, "ID"): "INV-42",
        key(CAC, "LegalMonetaryTotal"): {key(CBC, "PayableAmount"): "336.9"},
    }


class SelectedRoot(InvoiceMixin):
    """A bound root whose selected methods read the authoritative export."""

    __slots__ = ("calls", "document")

    def __init__(self, document):
        self.document = document
        self.calls = []

    def invoice_parties(self):
        self.calls.append("invoice_parties")
        return invoice_parties(self.document)

    def monetary_total(self):
        self.calls.append("monetary_total")
        return monetary_total(self.document)

    def tax_subtotals(self):
        self.calls.append("tax_subtotals")
        return tax_subtotals(self.document)

    def invoice_lines(self):
        self.calls.append("invoice_lines")
        return invoice_lines(self.document)


class SupplierNameOverride(SelectedRoot):
    """A compatible private override of one selected method."""

    __slots__ = ()

    def invoice_parties(self):
        self.calls.append("invoice_parties")
        parties = {role: dict(subtree) for role, subtree in invoice_parties(self.document).items()}
        supplier = dict(parties["supplier"])
        party = dict(supplier[key(CAC, "Party")])
        party[key(CAC, "PartyName")] = {key(CBC, "Name"): "Overridden Seller"}
        supplier[key(CAC, "Party")] = party
        parties["supplier"] = supplier
        return parties


def grammar_only_schema():
    return SimpleNamespace(extension_snapshot=SimpleNamespace(registrations=()))


def extended_schema(mixin):
    return SimpleNamespace(
        extension_snapshot=SimpleNamespace(registrations=(SimpleNamespace(mixin=mixin),))
    )


def bound_document(root: dict, *, schema=None, root_type=None) -> Document:
    """A document-shaped ``Document`` exporting *root* untyped.

    ``schema`` carries the extension snapshot a real compiled schema would
    expose, and ``root_type`` the bound root class its registrations name.
    """
    document = Document(schema, None, None, DocumentReport())
    document.to_dict = lambda typed=False, _root=root: _root  # type: ignore[method-assign]
    if root_type is not None:
        document.root = root_type(document)
    return document


def ubl_document() -> PipelineDocument:
    return PipelineDocument(
        (XdmDocument.parse(b"<Invoice/>"),),
        FormatRef("application/xml", representation="xdm-document"),
        provenance=DocumentProvenance(SourceRef("ubl-invoice")),
    )


def binding(value, *, validity=Validity.VALID, **extra) -> BindingView:
    return BindingView(name="ubl", value=value, validity=validity, source_action="ubl-xsd", **extra)


def run_transform(transform, document, *, bindings=None, action_id="publish", **context):
    return transform.transform(
        TransformInput(document, bindings or {}, {}), AdapterContext(action_id, **context)
    )


def pdf_of(result) -> bytes:
    return base64.b64decode(result.xdm[0].lexical)


def texts_of(state) -> str:
    return "\n".join(paragraph.text for paragraph in state["paragraphs"])


def provider_context(paths=None, environment=None) -> ProviderContext:
    return ProviderContext(
        CatalogId.parse(PROVIDER_ID), paths or {}, (), environment or {}, 10.0, "adapter-test"
    )


def record_stub():
    return SimpleNamespace(provider=CatalogId.parse(PROVIDER_ID), settings={})


def runner_context(**overrides) -> ProviderExecutionContext:
    values = {"transport": "runner", "paths": {"runner-python": sys.executable}}
    values.update(overrides)
    return ProviderExecutionContext(**values)


def in_process_transform(monkeypatch, *, renderer=None, context=None):
    if renderer is None:
        renderer, _state = fake_reportlab()
    monkeypatch.setattr(rl, "_load_reportlab", lambda: renderer)
    return rl.provider().transform(
        record_stub(),
        resources={},
        context=ProviderExecutionContext() if context is None else context,
    )


def drop_reportlab(monkeypatch):
    """Make ``import reportlab`` fail exactly as an absent extra would."""
    for name in [item for item in sys.modules if item.split(".")[0] == "reportlab"]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setitem(sys.modules, "reportlab", None)


def write_fake_runner_root(tmp_path, *, mode="ok"):
    """Write a fake family runner package that records each request.

    The fake shadows ``pyxsd_catalog.xrechnung.runners.reportlab`` for the
    prepared interpreter; the real distribution stays untouched.
    """
    root = tmp_path / "fake-src"
    runners = root / "pyxsd_catalog" / "xrechnung" / "runners"
    runners.mkdir(parents=True, exist_ok=True)
    for package in (root / "pyxsd_catalog", root / "pyxsd_catalog" / "xrechnung", runners):
        (package / "__init__.py").write_text("", encoding="utf-8")
    record = tmp_path / "recorded.json"
    text = (
        FAKE_RUNNER.replace("__MODE__", repr(mode))
        .replace("__CAPABILITY__", repr(CAPABILITY))
        .replace("__RECORD__", repr(str(record)))
    )
    (runners / "reportlab.py").write_text(text, encoding="utf-8")
    # Same-size rewrites within one wall-clock second would reuse stale
    # timestamp-validated bytecode; drop caches from earlier invocations.
    for cache in root.rglob("__pycache__"):
        shutil.rmtree(cache, ignore_errors=True)
    return root, record


def runner_transform(monkeypatch, tmp_path, *, mode="ok", **context_overrides):
    """Prepare the runner transport against a fake runner root."""
    root, record = write_fake_runner_root(tmp_path, mode=mode)
    monkeypatch.setattr(rl, "_runner_package_root", lambda: root)
    transform = rl.provider().transform(
        record_stub(), resources={}, context=runner_context(**context_overrides)
    )
    return transform, record
