"""Shared fixtures for the XRechnung family tests.

Every fixture here fails hard when a pinned upstream archive cannot be
acquired or ReportLab is missing: this family is the no-skip proof that the
installed catalog works with the real EN 16931 and XRechnung Schematron rules
and the real ReportLab renderer. The pinned archives are fetched once per
session through the public explicit-fetch interfaces; every pipeline run after
that is offline against the verified store.
"""

from __future__ import annotations

import base64
import hashlib
import io
import tempfile
from pathlib import Path

import pytest
from pypdf import PdfReader

from pyxsd.catalog import (
    Catalog,
    CatalogResourcePolicy,
    ExtensionGrant,
    FetchMode,
    ResourceCache,
    ResourceLimits,
    VerifiedResourceStore,
)
from pyxsd.pipeline import (
    DocumentProvenance,
    FormatRef,
    Pipeline,
    PipelineDocument,
    SourceRef,
)
from pyxsd.pipeline.xslt import XsltProvider
from pyxsd.providers import ProviderRegistry
from pyxsd.remote import RemoteLimits, RemoteResourcePolicy
from pyxsd.xdm.nodes import XdmDocument

NAMESPACE = "pyxsd-catalog"
NS = f"catalog:{NAMESPACE}"
COLLECTION_KEY = f"{NAMESPACE}:ubl@1"
ENTRY_VALUE = "pyxsd_catalog.ubl.extensions:ubl_extensions"

UBL_SCHEMA = f"{NS}/schema/ubl-invoice-2.3@1"
UBL_RESOURCE = f"{NS}/resource/ubl-invoice-2.3-xsd@2021-06-15"
UBL_FORMAT_ID = f"{NS}/format/ubl-invoice@1"
EN16931_SCHEMA = f"{NS}/schema/en16931-ubl-1.3.16@1"
EN16931_RESOURCE = f"{NS}/resource/en16931-ubl-validation@validation-1.3.16"
XRECHNUNG_SCHEMA = f"{NS}/schema/xrechnung-ubl-3.0.2@1"
XRECHNUNG_RESOURCE = f"{NS}/resource/xrechnung-ubl-validation@2.6.0"
SAMPLE_RESOURCE = f"{NS}/resource/kosit-xrechnung-sample@v2026-08-31"
SAMPLE_ENTRY = (
    "xrechnung-testsuite-2026-08-31/src/test/business-cases/standard/01.01a-INVOICE_ubl.xml"
)
SAMPLE_SHA256 = "74fb09c609d5fba15a8c543060998d3b92858f56a81fb5b0ed244d6794e498d1"
PROFILE = f"{NS}/profile/xrechnung-invoice@1"
FORMULA = f"{NS}/formula/xrechnung-invoice-pdf@1"
XSLT_PROVIDER = f"{NS}/provider/xslt@builtin-1"
REPORTLAB_PROVIDER = f"{NS}/provider/xrechnung-reportlab@1"
REPORTLAB_TRANSFORM = f"{NS}/transform/xrechnung-reportlab-pdf@1"
XHTML_TRANSFORM = f"{NS}/transform/ubl-invoice-xhtml@1"
XHTML_PACKAGE_TRANSFORM = f"{NS}/transform/xrechnung-invoice-xhtml-package@1"
XHTML_RESOURCES_PROVIDER = f"{NS}/provider/xhtml-resources@1"
XHTML_RESOURCES_TRANSFORM = f"{NS}/transform/xhtml-resources@1"
XSL_RESOURCE = f"{NS}/resource/ubl-invoice-xhtml-xsl@1"
CSS_RESOURCE = f"{NS}/resource/xrechnung-invoice-css@1"
XSL_PATH = "xrechnung/assets/invoice-xhtml.xsl"
XSL_SHA256 = "c5546bea0c4135cf210d8aac7507666bbe57acfa6487364d0f7e145dca2efb6b"
CSS_PATH = "xrechnung/assets/invoice.css"
CSS_SHA256 = "2de569a6f3e2bc5ccf30a1a570a4a83b3ffe6b4f2cfbd99a9f0f7913a2afade7"
EN16931_ORIGIN = (
    "https://github.com/ConnectingEurope/eInvoicing-EN16931/releases/download/"
    "validation-1.3.16/en16931-ubl-1.3.16.zip"
)
XRECHNUNG_ORIGIN = (
    "https://projekte.kosit.org/api/v4/projects/356/packages/maven/de/xeinkauf/"
    "xrechnung-3.0.2-schematron/2.6.0/xrechnung-3.0.2-schematron-2.6.0.zip"
)
SAMPLE_ORIGIN = (
    "https://github.com/itplr-kosit/xrechnung-testsuite/archive/refs/tags/v2026-08-31.zip"
)
REPORTLAB_UVX = "uvx --with 'pyxsd[mcp]' --with 'pyxsd-catalog[reportlab]' pyxsd-mcp"
PDF_SUBJECT = "Server-side invoice rendering"
VALIDATION_ACTIONS = ("ubl-xsd", "en16931", "xrechnung-rules")
VALIDATION_SCHEMAS = (UBL_SCHEMA, EN16931_SCHEMA, XRECHNUNG_SCHEMA)
VALIDATION_RESOURCES = {UBL_RESOURCE, EN16931_RESOURCE, XRECHNUNG_RESOURCE}

# Every host origin a pinned archive or one of its redirects uses. The
# catalog's declared acquisition origins narrow these; they never widen them.
ORIGINS = (
    "https://codeload.github.com",
    "https://docs.oasis-open.org",
    "https://github.com",
    "https://projekte.kosit.org",
    "https://release-assets.githubusercontent.com",
)
SOURCE_BYTES = 80 * 1024 * 1024
STORE_LIMITS = ResourceLimits(source_bytes=256 * 1024 * 1024, member_bytes=256 * 1024 * 1024)

UBL_FORMAT = FormatRef("application/xml", catalog_id=UBL_FORMAT_ID, representation="xdm-document")
XHTML_FORMAT = FormatRef(
    "application/xhtml+xml", catalog_id=f"{NS}/format/xhtml@1", representation="xdm-document"
)
PDF_FORMAT = FormatRef("application/pdf", catalog_id=f"{NS}/format/pdf@1", representation="binary")


def remote_policy() -> RemoteResourcePolicy:
    """A host policy that authorizes the catalog's declared upstream origins."""
    return RemoteResourcePolicy(
        allowed_origins=ORIGINS,
        limits=RemoteLimits(
            response_bytes=SOURCE_BYTES,
            closure_bytes=4 * SOURCE_BYTES,
            request_seconds=240.0,
        ),
    )


def offline_policy(catalog: Catalog, store: VerifiedResourceStore) -> CatalogResourcePolicy:
    return CatalogResourcePolicy(
        catalog, remote_policy(), store=store, fetch_mode=FetchMode.OFFLINE
    )


def granted(catalog: Catalog) -> Catalog:
    """Rediscover the catalog with a host grant for the declared UBL methods."""
    grant = ExtensionGrant(catalog, COLLECTION_KEY, entry_point_value=ENTRY_VALUE)
    return Catalog.discover(extension_grants=(grant,))


def make_pipeline(
    catalog: Catalog,
    store: VerifiedResourceStore,
    *,
    providers: ProviderRegistry | None = None,
    policy: CatalogResourcePolicy | None = None,
) -> Pipeline:
    """Build a pipeline over an offline verified store and the XSLT provider.

    The built-in XSLT provider is registered explicitly, exactly as core's CLI
    and trusted MCP worker bind a record naming ``pyxsd.pipeline.xslt``; the
    ReportLab provider arrives through its installed entry point.
    """
    if policy is None:
        policy = offline_policy(catalog, store)
    if providers is None:
        providers = ProviderRegistry(catalog=catalog)
        providers.register(catalog.get(XSLT_PROVIDER), XsltProvider)
    return Pipeline(catalog=catalog, providers=providers, resource_policy=policy)


def invoice_document(xml: bytes, name: str = "01.01a-INVOICE_ubl.xml") -> PipelineDocument:
    """Wrap invoice bytes as a UBL pipeline document."""
    return PipelineDocument(
        (XdmDocument.parse(xml),),
        UBL_FORMAT,
        provenance=DocumentProvenance(SourceRef(name, sha256=hashlib.sha256(xml).hexdigest())),
    )


def invalid_invoice(sample_xml: bytes) -> bytes:
    """The sample with both ``336.9`` amounts changed, which breaks BR-CO-10."""
    mutated = sample_xml.replace(b">336.9<", b">999.9<")
    assert mutated != sample_xml and mutated.count(b"999.9") == 2
    return mutated


def pdf_bytes(result: object) -> bytes:
    """Extract the binary PDF payload from a pipeline result."""
    return base64.b64decode(result.final_document.xdm[0].lexical)  # type: ignore[attr-defined]


def pdf_text(pdf: bytes) -> str:
    """Extract all text from a PDF with pypdf (assertions only)."""
    reader = PdfReader(io.BytesIO(pdf))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


# Renderer-owned information ReportLab writes by default (producer, creator,
# author, keyword, trapping entries, its header and trailer comment lines) and
# the project's own name must not appear anywhere in an invoice PDF.
LIBRARY_MARKERS = (
    b"pyxsd",
    b"reportlab",
    b"producer",
    b"creator",
    b"generator",
    b"/author",
    b"anonymous",
    b"unspecified",
    b"keywords",
    b"trapped",
)


def assert_document_owned_pdf(pdf: bytes, title: str) -> str:
    """Assert a ReportLab invoice PDF carries only its document's information.

    The information dictionary holds exactly the invoice title and the
    presentation's subject, no raw byte names the renderer, and no page
    content names the project. Returns the extracted page text.
    """
    assert pdf.startswith(b"%PDF") and len(pdf) > 1000
    reader = PdfReader(io.BytesIO(pdf))
    assert dict(reader.metadata or {}) == {"/Title": title, "/Subject": PDF_SUBJECT}
    lowered = pdf.lower()
    for marker in LIBRARY_MARKERS:
        assert marker not in lowered, marker
    text = pdf_text(pdf)
    assert "pyxsd" not in text.lower()
    for page in reader.pages:
        contents = page.get_contents()
        if contents is not None:
            assert b"pyxsd" not in contents.get_data().lower()
    return text


@pytest.fixture(scope="session")
def catalog() -> Catalog:
    """The installed catalog, discovered through its single entry point."""
    return Catalog.discover()


@pytest.fixture(scope="session")
def granted_catalog(catalog: Catalog) -> Catalog:
    """The installed catalog with the declared UBL collection granted."""
    return granted(catalog)


@pytest.fixture(scope="session")
def store(catalog: Catalog) -> VerifiedResourceStore:
    """A shared verified store holding the pinned archives, fetched once.

    The schema closures are acquired through ``SchemaSource.fetch()`` under
    their declared acquisition origins; the sample invoice is acquired through
    ``Catalog.fetch()``. Both are explicit, verified, and network-only here.
    """
    root = Path(tempfile.gettempdir()) / "pyxsd-catalog-xrechnung-test-cache"
    store = VerifiedResourceStore(ResourceCache(root), STORE_LIMITS)
    remote = remote_policy()
    on_demand = CatalogResourcePolicy(catalog, remote, store=store, fetch_mode=FetchMode.ON_DEMAND)
    for schema in VALIDATION_SCHEMAS:
        catalog.schema_source(schema, resource_policy=on_demand).fetch()
    catalog.fetch([SAMPLE_RESOURCE], store, remote)
    return store


@pytest.fixture(scope="session")
def sample_xml(catalog: Catalog, store: VerifiedResourceStore) -> bytes:
    """The pinned KoSIT sample invoice member."""
    record = catalog.get(SAMPLE_RESOURCE)
    view = store.cached(
        record, provenance=record.provenance, authorize=lambda _record, _origins: None
    )
    assert view is not None and view.archive is not None
    xml = view.archive.read_member(SAMPLE_ENTRY).read_bytes()
    assert hashlib.sha256(xml).hexdigest() == SAMPLE_SHA256
    return xml
