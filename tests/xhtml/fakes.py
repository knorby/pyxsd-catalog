"""Article package fixtures and transport doubles shared by the XHTML tests.

The article is not an invoice: its primary member is nested, its stylesheet is
reached through ``..``, and one figure is referenced from both the document and
that stylesheet. Doubles capture exactly what each transport hands to the
renderer, the confined CLI, and the prepared runner.
"""

from __future__ import annotations

import base64
import io
import re
import sys
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar
from urllib.parse import urljoin, urlsplit
from urllib.request import url2pathname

from pypdf import PdfReader

from pyxsd.catalog import CatalogId, TransformRecord
from pyxsd.formats.xhtml import inspect_xhtml_package
from pyxsd.pipeline import (
    AdapterContext,
    DocumentProvenance,
    FormatRef,
    PipelineDocument,
    PipelineResource,
    SourceRef,
    TransformInput,
)
from pyxsd.pipeline.providers import ProviderExecutionContext
from pyxsd.providers import ProviderContext
from pyxsd.providers.local import ProcessResult
from pyxsd_catalog.xhtml.adapters import _cli as cli_adapter
from pyxsd_catalog.xhtml.adapters import runner as weasy_runner_transport
from pyxsd_catalog.xhtml.adapters import weasyprint as weasy_module
from pyxsd_catalog.xhtml.adapters.resources import XhtmlResourcesProvider

NS = "catalog:pyxsd-catalog"
WEASY_CAPABILITY = "render.xhtml.pdf"
WEASY_PROVIDER_ID = f"{NS}/provider/weasyprint@1"
XHTML_RESOURCES_PROVIDER_ID = f"{NS}/provider/xhtml-resources@1"
XHTML_PDF_TRANSFORM_ID = f"{NS}/transform/xhtml-pdf@1"
XHTML_RESOURCES_TRANSFORM_ID = f"{NS}/transform/xhtml-resources@1"
XHTML_PACKAGE_FORMAT_ID = f"{NS}/format/xhtml-package@1"
PDF_FORMAT_ID = f"{NS}/format/pdf@1"
XHTML_FORMAT_ID = f"{NS}/format/xhtml@1"
# The provider defaults: the runtime formats of the two shared ports.
PDF_FORMAT = FormatRef("application/pdf", representation="binary")
PACKAGE_FORMAT = FormatRef(
    "application/vnd.pyxsd.xhtml-package",
    catalog_id=XHTML_PACKAGE_FORMAT_ID,
    representation="resource-package",
)
XHTML_FORMAT = FormatRef(
    "application/xhtml+xml", catalog_id=XHTML_FORMAT_ID, representation="xdm-document"
)

# The article: a nested primary member, a stylesheet reached through ``..``,
# and one figure referenced from both the document and that stylesheet.
ARTICLE_MEMBER = "articles/guide/index.xhtml"
ARTICLE_BASE_URI = "https://pyxsd.invalid/articles/guide/index.xhtml"
ARTICLE_TITLE = "A field guide to clouds"
ARTICLE_STYLESHEET = "../../styles/site.css"
ARTICLE_FIGURE = "../../assets/images/figure.svg"
CSS_FIGURE = "../assets/images/figure.svg"
ARTICLE_XHTML = (
    '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:edm="urn:editorial:metadata" '
    'xml:lang="en"><head>'
    f"<title>{ARTICLE_TITLE}</title>"
    '<edm:series volume="2">Sky notes</edm:series>'
    '<meta name="description" content="Notes on reading the sky"/>'
    f'<link rel="stylesheet" type="text/css" href="{ARTICLE_STYLESHEET}"/>'
    "</head><body>"
    '<article edm:edition="first"><h1>Clouds</h1>'
    "<p>Look for <em>thin layers</em> above the horizon.</p>"
    f'<img src="{ARTICLE_FIGURE}" alt="A layered cloud"/>'
    "</article></body></html>"
).encode()
# @page sets a square 8cm page, the paragraph carries a CSS colour, and the
# article paints the figure as a background through the nested stylesheet.
ARTICLE_CSS = (
    b"@page { size: 8cm 8cm; margin: 0; }\n"
    b"article { background-image: url('../assets/images/figure.svg'); }\n"
    b"p { color: #004488; }\n"
)
# The fill colour #c8005f occurs nowhere but inside this nested asset.
ARTICLE_SVG = (
    b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 80 20" '
    b'width="40pt" height="10pt">'
    b'<rect width="80" height="20" fill="#c8005f"/>'
    b'<path d="M 0 10 Q 40 0 80 10 Q 40 20 0 10 Z" fill="#ffffff"/></svg>'
)
PAGE_POINTS = 8 * 72 / 2.54  # 8cm
PARAGRAPH_COLOUR = rb"0 0\.266\d* 0\.533\d* rg"  # p { color: #004488 }
FIGURE_COLOUR = rb"0\.784\d* 0 0\.372\d* rg"  # SVG rect fill #c8005f
FAKE_PDF = b"%PDF-1.7 fake"
ROOT_RELATIVE_XHTML = ARTICLE_XHTML.replace(
    f'href="{ARTICLE_STYLESHEET}"'.encode(), b'href="/styles/site.css"'
).replace(f'src="{ARTICLE_FIGURE}"'.encode(), b'src="/assets/images/figure.svg"')
ABSOLUTE_XHTML = ARTICLE_XHTML.replace(
    f'href="{ARTICLE_STYLESHEET}"'.encode(),
    b'href="https://pyxsd.invalid/styles/site.css"',
).replace(
    f'src="{ARTICLE_FIGURE}"'.encode(),
    b'src="https://pyxsd.invalid/assets/images/figure.svg"',
)
SCHEME_RELATIVE_XHTML = ARTICLE_XHTML.replace(
    f'href="{ARTICLE_STYLESHEET}"'.encode(), b'href="//pyxsd.invalid/styles/site.css"'
).replace(f'src="{ARTICLE_FIGURE}"'.encode(), b'src="//pyxsd.invalid/assets/images/figure.svg"')
REFERENCE_FORMS = [
    (ARTICLE_XHTML, ARTICLE_STYLESHEET, ARTICLE_FIGURE),
    (ROOT_RELATIVE_XHTML, "/styles/site.css", "/assets/images/figure.svg"),
    (
        ABSOLUTE_XHTML,
        "https://pyxsd.invalid/styles/site.css",
        "https://pyxsd.invalid/assets/images/figure.svg",
    ),
    (
        SCHEME_RELATIVE_XHTML,
        "//pyxsd.invalid/styles/site.css",
        "//pyxsd.invalid/assets/images/figure.svg",
    ),
]
NO_IMG = ARTICLE_XHTML.replace(
    b'<img src="../../assets/images/figure.svg" alt="A layered cloud"/>', b""
)
NO_BACKGROUND = ARTICLE_CSS.replace(
    b"article { background-image: url('../assets/images/figure.svg'); }\n", b""
)


# ---------------------------------------------------------------------------
# Packages
# ---------------------------------------------------------------------------


def resolved(data: bytes, source: str):
    return SimpleNamespace(read_bytes=lambda: data, source=source, digest=sha256(data).hexdigest())


def xdm_tree(xml: bytes):
    """Parse *xml* through the supported pipeline resource XDM surface."""
    return PipelineResource.from_bytes(
        "source.xhtml",
        xml,
        media_type="application/xhtml+xml",
        origin=SourceRef("fixture"),
    ).to_xdm()


def xhtml_source(xml: bytes, source_id: str = "guide") -> PipelineDocument:
    return PipelineDocument(
        (xdm_tree(xml),),
        FormatRef("application/xhtml+xml", representation="xdm-document"),
        provenance=DocumentProvenance(SourceRef(source_id)),
    )


def composition_record(settings: dict) -> TransformRecord:
    """A transform record carrying *settings* through the shared composer."""
    return TransformRecord(
        "demo",
        "compose",
        "1",
        input="format/xhtml@1",
        output="format/xhtml-package@1",
        provider="provider/xhtml-resources@1",
        capability="compose.xhtml.resources",
        settings=settings,
    )


def compose(xml: bytes, settings: dict, resources: dict) -> PipelineDocument:
    """Compose through the shared ``xhtml-resources`` provider."""
    transform = XhtmlResourcesProvider().transform(
        composition_record(settings), resources=resources, context=ProviderExecutionContext()
    )
    return transform.transform(TransformInput(xhtml_source(xml), {}, {}), AdapterContext("compose"))


def article_settings(*, base_uri: str | None = None, with_figure: bool = True) -> dict:
    settings = {
        "document_uri": ARTICLE_MEMBER,
        "stylesheet_uri": "styles/site.css",
    }
    if base_uri is not None:
        settings["base_uri"] = base_uri
    if with_figure:
        settings["assets"] = {"assets/images/figure.svg": "figure"}
    return settings


def article_package(
    *,
    xml: bytes = ARTICLE_XHTML,
    css: bytes = ARTICLE_CSS,
    svg: bytes | None = ARTICLE_SVG,
    base_uri: str | None = None,
) -> PipelineDocument:
    """A composed article package with nested members."""
    resources = {"stylesheet": resolved(css, "package:test:styles/site.css")}
    if svg is not None:
        resources["figure"] = resolved(svg, "package:test:assets/images/figure.svg")
    settings = article_settings(base_uri=base_uri, with_figure=svg is not None)
    return compose(xml, settings, resources)


def primary_bytes(package: PipelineDocument) -> bytes:
    return inspect_xhtml_package(package).primary_bytes


def run(transform, package, **context) -> PipelineDocument:
    return transform.transform(
        TransformInput(package, {}, {}), AdapterContext("publish", **context)
    )


def pdf_of(result: PipelineDocument) -> bytes:
    return base64.b64decode(result.xdm[0].lexical)


def provider_record():
    return SimpleNamespace(provider=CatalogId.parse(WEASY_PROVIDER_ID))


def probe_context(paths=None, environment=None) -> ProviderContext:
    """A provider probe context for the WeasyPrint provider."""
    return ProviderContext(
        CatalogId.parse(WEASY_PROVIDER_ID),
        dict(paths or {}),
        (),
        dict(environment or {}),
        10.0,
        "token",
    )


def pdf_text(pdf: bytes) -> str:
    """Extract all text from a PDF (assertions only)."""
    reader = PdfReader(io.BytesIO(pdf))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


# ---------------------------------------------------------------------------
# Transport doubles
# ---------------------------------------------------------------------------


class FakeHTML:
    """A ``weasyprint.HTML`` stand-in resolving the article like the renderer."""

    pdf = FAKE_PDF
    error: Exception | None = None
    extra_urls: ClassVar[tuple[str, ...]] = ()
    stylesheet_href: ClassVar[str] = ARTICLE_STYLESHEET
    figure_href: ClassVar[str] = ARTICLE_FIGURE
    instances: ClassVar[list[FakeHTML]] = []

    def __init__(self, *, string: bytes, base_url: str, url_fetcher) -> None:
        self.string = string
        self.base_url = base_url
        self.url_fetcher = url_fetcher
        self.fetched: list[tuple[str, dict]] = []
        self.info: dict[str, str] | None = None
        FakeHTML.instances.append(self)

    def fetch(self, url: str) -> dict:
        response = self.url_fetcher(url)
        self.fetched.append((url, response))
        return response

    def write_pdf(self, finisher=None) -> bytes:
        # Document references resolve against the logical base; stylesheet
        # URLs resolve against the stylesheet's own response URL.
        for url in self.extra_urls:
            self.fetch(url)
        stylesheet = self.fetch(urljoin(self.base_url, self.stylesheet_href))
        self.fetch(urljoin(stylesheet["redirected_url"], CSS_FIGURE))
        self.fetch(urljoin(self.base_url, self.figure_href))
        if self.error is not None:
            raise self.error
        info = {
            "Producer": "WeasyPrint 0-fake",
            "Title": ARTICLE_TITLE,
            "Subject": "Notes on reading the sky",
        }
        if finisher is not None:
            finisher(self, SimpleNamespace(info=info))
        self.info = info
        return self.pdf


def install_fake_renderer(monkeypatch) -> None:
    FakeHTML.instances = []
    FakeHTML.pdf = FAKE_PDF
    FakeHTML.error = None
    FakeHTML.extra_urls = ()
    FakeHTML.stylesheet_href = ARTICLE_STYLESHEET
    FakeHTML.figure_href = ARTICLE_FIGURE
    monkeypatch.setattr(weasy_module, "import_module", lambda name: SimpleNamespace(HTML=FakeHTML))


FAKE_RUNNER = """
import base64, json, sys
MODE = __MODE__
CAPABILITY = __CAPABILITY__
RECORD = __RECORD__
LOG = __LOG__
def emit(obj):
    sys.stdout.write(json.dumps(obj))
    sys.stdout.write("\\n")
if "--probe" in sys.argv:
    emit({"protocol": 1, "capability": CAPABILITY, "ready": True})
else:
    with open(LOG, "a", encoding="utf-8") as stream:
        stream.write("run\\n")
    with open(RECORD, "w", encoding="utf-8") as stream:
        json.dump(json.loads(sys.stdin.buffer.read().decode("utf-8")), stream)
    if MODE == "error-conversion":
        emit({"protocol": 1, "ok": False, "error": {"code": "conversion-failed", "message": "fake conversion failed"}})
    elif MODE == "bad-pdf":
        emit({"protocol": 1, "ok": True, "output": {"pdf": "!!!not-base64!!!"}})
    elif MODE == "non-pdf":
        emit({"protocol": 1, "ok": True, "output": {"pdf": base64.b64encode(b"not-a-pdf").decode("ascii")}})
    elif MODE == "empty-pdf":
        emit({"protocol": 1, "ok": True, "output": {"pdf": ""}})
    else:
        emit({"protocol": 1, "ok": True, "output": {"pdf": base64.b64encode(b"%PDF-1.7 fake runner").decode("ascii")}})
"""


def write_fake_runner_root(tmp_path: Path, *, mode: str = "ok") -> Path:
    """Write a fake ``pyxsd_catalog.xhtml.runners`` package recording requests."""
    root = tmp_path / "fake-src"
    package = root / "pyxsd_catalog" / "xhtml" / "runners"
    package.mkdir(parents=True, exist_ok=True)
    for directory in (root / "pyxsd_catalog", root / "pyxsd_catalog" / "xhtml", package):
        (directory / "__init__.py").write_text("", encoding="utf-8")
    (package / "weasyprint.py").write_text(
        FAKE_RUNNER.replace("__MODE__", repr(mode))
        .replace("__CAPABILITY__", repr(WEASY_CAPABILITY))
        .replace("__RECORD__", repr(str(tmp_path / "request.json")))
        .replace("__LOG__", repr(str(tmp_path / "runner.log"))),
        encoding="utf-8",
    )
    return root


class RunLog:
    """Count the conversions a fake runner process performed."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def __len__(self) -> int:
        return len(self.path.read_text(encoding="utf-8").splitlines()) if self.path.exists() else 0


def activate_staged_hook(workspace: Path, pdf: bytes | None = None) -> None:
    """Emulate the hooked renderer writing its activation token and PDF digest."""
    source = (workspace / ".pyxsd-cli-hook" / "sitecustomize.py").read_text(encoding="utf-8")
    match = re.search(r"activation=\('([^']+)', '([0-9a-f]+)'\)", source)
    assert match is not None
    lines = [match.group(2), sha256(pdf if pdf is not None else b"%PDF-1.7 fake").hexdigest()]
    (workspace / ".pyxsd-cli-hook" / "active").write_text("\n".join(lines) + "\n", encoding="utf-8")


class FakeCli:
    """A fake confined ``run_local`` reading the staged package like WeasyPrint."""

    def __init__(
        self,
        *,
        stderr: bytes = b"",
        output: bytes | None = FAKE_PDF,
        error=None,
        skip_hook: bool = False,
    ):
        self.stderr = stderr
        self.output = output
        self.error = error
        self.skip_hook = skip_hook
        self.calls: list[dict] = []
        self.reads: list[tuple[str, bytes]] = []

    def __call__(self, spec, *, input, limits):
        workspace = spec.workspace
        files = {
            str(path.relative_to(workspace)): path.read_bytes()
            for path in sorted(workspace.rglob("*"))
            if path.is_file()
        }
        self.calls.append({"spec": spec, "input": input, "limits": limits, "files": files})
        if self.error is not None:
            raise self.error
        if "--version" in spec.argv:
            return ProcessResult(0, b"WeasyPrint version 0-fake\n", b"")
        if not self.skip_hook:
            activate_staged_hook(workspace, self.output)
        argv = spec.argv
        base_url = argv[argv.index("--base-url") + 1]
        source, output_path = Path(argv[-2]), Path(argv[-1])
        self.reads.append((base_url, source.read_bytes()))
        failed = []
        for url in (
            urljoin(base_url, ARTICLE_STYLESHEET),
            urljoin(urljoin(base_url, ARTICLE_STYLESHEET), CSS_FIGURE),
        ):
            staged = Path(url2pathname(urlsplit(url).path))
            # Like the CLI: a missing staged asset is logged, and the run
            # still exits zero with an unstyled document.
            if staged.is_file():
                self.reads.append((url, staged.read_bytes()))
            else:
                failed.append(f"ERROR: Failed to load resource at {url}\n".encode())
        if self.output is not None:
            output_path.write_bytes(self.output)
        return ProcessResult(0, b"", self.stderr + b"".join(failed))


def install_fake_cli(monkeypatch, tmp_path: Path, **options) -> tuple[FakeCli, Path]:
    fake = FakeCli(**options)
    monkeypatch.setattr(cli_adapter, "run_local", fake)
    monkeypatch.setattr(cli_adapter, "platform_name", lambda: "darwin")
    monkeypatch.setattr(cli_adapter, "_sandbox_exec", lambda: "/usr/bin/sandbox-exec")
    cli = tmp_path / "tools" / "weasyprint"
    cli.parent.mkdir(parents=True, exist_ok=True)
    cli.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    cli.chmod(0o755)
    return fake, cli


TRANSPORTS = ["in-process", "runner", "cli"]


def build_transport(name: str, monkeypatch, tmp_path: Path, *, budgets=None, mode="ok", **cli):
    """Prepare one transport over doubles; return its transform and run log."""
    context = {"budgets": budgets or {}}
    if name == "in-process":
        install_fake_renderer(monkeypatch)
        transform = weasy_module.WeasyPrintProvider().transform(
            provider_record(), resources={}, context=ProviderExecutionContext(**context)
        )
        return transform, FakeHTML.instances
    if name == "runner":
        root = write_fake_runner_root(tmp_path, mode=mode)
        monkeypatch.setattr(weasy_runner_transport, "_runner_package_root", lambda: root)
        transform = weasy_module.WeasyPrintProvider().transform(
            provider_record(),
            resources={},
            context=ProviderExecutionContext(
                transport="runner", paths={"runner-python": sys.executable}, **context
            ),
        )
        return transform, RunLog(tmp_path / "runner.log")
    fake, cli_path = install_fake_cli(monkeypatch, tmp_path, **cli)
    transform = weasy_module.WeasyPrintProvider().transform(
        provider_record(),
        resources={},
        context=ProviderExecutionContext(
            transport="cli", paths={"weasyprint-cli": str(cli_path)}, **context
        ),
    )
    return transform, fake.calls


def article_responses(origin: str = "https://pyxsd.invalid") -> list[tuple[str, dict]]:
    """The stylesheet and figure responses the renderer must receive."""
    stylesheet = {
        "string": ARTICLE_CSS,
        "mime_type": "text/css",
        "redirected_url": f"{origin}/styles/site.css",
    }
    figure = {
        "string": ARTICLE_SVG,
        "mime_type": "image/svg+xml",
        "redirected_url": f"{origin}/assets/images/figure.svg",
    }
    return [
        (f"{origin}/styles/site.css", stylesheet),
        (f"{origin}/assets/images/figure.svg", figure),
        (f"{origin}/assets/images/figure.svg", figure),
    ]


def runner_request_for(package: PipelineDocument) -> dict:
    """The version-1 request describing *package*, built without the adapter."""
    inspection = inspect_xhtml_package(package)
    return {
        "protocol": 1,
        "capability": WEASY_CAPABILITY,
        "input": {
            "document_uri": inspection.member_path,
            "base_uri": inspection.base_uri,
            "xhtml": base64.b64encode(inspection.primary_bytes).decode("ascii"),
            "sha256": sha256(inspection.primary_bytes).hexdigest(),
            "resources": [
                {
                    "uri": member.uri,
                    "media_type": member.media_type,
                    "data": base64.b64encode(member.read_bytes()).decode("ascii"),
                }
                for member in inspection.resources.resources
            ],
        },
    }


def cli_arguments(spec) -> tuple[Path, str, Path, Path]:
    """Return ``(workspace, base-url, input, output)`` of one confined run."""
    argv = spec.argv
    wrapper = next(
        index for index, item in enumerate(argv) if item.endswith(".pyxsd-weasyprint-cli")
    )
    assert argv[wrapper + 1] == "--base-url"
    return spec.workspace, argv[wrapper + 2], Path(argv[wrapper + 3]), Path(argv[wrapper + 4])
