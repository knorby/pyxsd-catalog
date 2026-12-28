"""Real WeasyPrint renders of one XHTML package on all three transports.

Nothing here is mocked or skipped for a missing renderer: the installed
WeasyPrint extra and its CLI must be present. The article's nested stylesheet,
figure, and metadata prove that the rendered PDF carries the page's real
content and colour, that changed input changes output, and that a broken
figure fails every transport instead of producing a blank PDF.
"""

from __future__ import annotations

import io
import os
import re
import sys

import pytest
from pypdf import PdfReader

from pyxsd.pipeline import (
    AdapterExecutionError,
    PipelineDocument,
    PipelineResource,
)
from pyxsd.pipeline.providers import ProviderExecutionContext
from pyxsd_catalog.xhtml.adapters import weasyprint as weasy_module
from xhtml.fakes import (
    ARTICLE_CSS,
    ARTICLE_MEMBER,
    ARTICLE_STYLESHEET,
    ARTICLE_SVG,
    ARTICLE_TITLE,
    ARTICLE_XHTML,
    FIGURE_COLOUR,
    NO_BACKGROUND,
    NO_IMG,
    PAGE_POINTS,
    PARAGRAPH_COLOUR,
    PDF_FORMAT,
    REFERENCE_FORMS,
    article_package,
    article_settings,
    compose,
    pdf_of,
    provider_record,
    resolved,
    run,
)

_REAL_CLI_SKIP = pytest.mark.skipif(
    sys.platform != "darwin" or not os.path.exists("/usr/bin/sandbox-exec"),
    reason="real confinement proof needs darwin sandbox-exec",
)


def _in_process_transform():
    html, response = weasy_module._load_renderer()
    return weasy_module.WeasyPrintTransform(
        html_factory=html,
        fetcher=weasy_module.PolicyUrlFetcher(),
        _response_factory=response,
    )


def _runner_transform(python: str):
    return weasy_module.WeasyPrintProvider().transform(
        provider_record(),
        resources={},
        context=ProviderExecutionContext(transport="runner", paths={"runner-python": python}),
    )


def _cli_transform(cli: str):
    return weasy_module.WeasyPrintCliTransform(
        cli=cli, profile_file=None, path_env=os.environ.get("PATH")
    )


def _streams(pdf: bytes) -> list[bytes]:
    """Return every decoded stream of *pdf*."""
    from pypdf.generic import IndirectObject, StreamObject

    reader = PdfReader(io.BytesIO(pdf))
    found = []
    for generation, entries in reader.xref.items():
        if generation == 65535:
            continue
        for number in entries:
            if number == 0:
                continue
            obj = reader.get_object(IndirectObject(number, generation, reader))
            if isinstance(obj, StreamObject):
                found.append(obj.get_data())
    return found


def assert_article_pdf(pdf: bytes, *, figure: bool) -> None:
    assert pdf.startswith(b"%PDF") and len(pdf) > 1000
    reader = PdfReader(io.BytesIO(pdf))
    (page,) = reader.pages
    # @page from the nested stylesheet: a square 8cm page.
    assert abs(float(page.mediabox.width) - PAGE_POINTS) < 0.5
    assert abs(float(page.mediabox.height) - PAGE_POINTS) < 0.5
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert "Sky notes" in text  # namespaced head content survives
    assert "Clouds" in text and "thin layers" in text  # mixed content survives
    assert "Page 1 of" not in text  # the packaged article has no invoice page footer
    streams = _streams(pdf)
    assert any(re.search(PARAGRAPH_COLOUR, stream) for stream in streams), (
        "packaged stylesheet colour is missing from the PDF"
    )
    assert any(re.search(FIGURE_COLOUR, stream) for stream in streams) is figure, (
        "the nested SVG effect does not match the package"
    )
    # The output belongs to the document: its title and description remain,
    # with no generator marker, library name, logical URI, or member path
    # anywhere.
    assert set(reader.metadata) == {"/Title", "/Subject"}
    assert reader.metadata.title == ARTICLE_TITLE
    assert reader.metadata.subject == "Notes on reading the sky"
    lowered = pdf.lower()
    assert b"producer" not in lowered
    assert b"weasyprint" not in lowered
    assert b"pyxsd" not in lowered
    assert b"articles.test" not in pdf and b"articles/guide" not in pdf


# ---------------------------------------------------------------------------
# In-process renders
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("xml", "css", "svg", "figure"),
    [
        (ARTICLE_XHTML, ARTICLE_CSS, ARTICLE_SVG, True),
        (NO_IMG, ARTICLE_CSS, ARTICLE_SVG, True),
        (ARTICLE_XHTML, NO_BACKGROUND, ARTICLE_SVG, True),
        (NO_IMG, NO_BACKGROUND, None, False),
    ],
    ids=["document-and-stylesheet", "stylesheet-only", "document-only", "without-figure"],
)
def test_real_in_process_article_pdf(renderer_python, xml, css, svg, figure):
    transform = _in_process_transform()
    result = run(transform, article_package(xml=xml, css=css, svg=svg))
    assert result.format == PDF_FORMAT
    assert_article_pdf(pdf_of(result), figure=figure)


@pytest.mark.parametrize(
    ("xml", "stylesheet_href", "figure_href"),
    REFERENCE_FORMS,
    ids=["relative", "root-relative", "absolute-same-origin", "scheme-relative-same-origin"],
)
def test_real_in_process_resolves_every_reference_form(
    renderer_python, xml, stylesheet_href, figure_href
):
    result = run(_in_process_transform(), article_package(xml=xml))
    assert result.format == PDF_FORMAT
    assert_article_pdf(pdf_of(result), figure=True)


# ---------------------------------------------------------------------------
# Prepared runner renders
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("xml", "stylesheet_href", "figure_href"),
    REFERENCE_FORMS,
    ids=["relative", "root-relative", "absolute-same-origin", "scheme-relative-same-origin"],
)
def test_real_prepared_runner_resolves_every_reference_form(
    renderer_python, xml, stylesheet_href, figure_href
):
    result = run(_runner_transform(renderer_python), article_package(xml=xml))
    assert result.format == PDF_FORMAT
    assert_article_pdf(pdf_of(result), figure=True)


def test_real_prepared_runner_article_pdf(renderer_python):
    result = run(_runner_transform(renderer_python), article_package())
    assert result.format == PDF_FORMAT
    assert_article_pdf(pdf_of(result), figure=True)


def test_real_prepared_runner_keeps_an_explicit_logical_base(renderer_python):
    base = "https://articles.test/articles/guide/index.xhtml"
    result = run(_runner_transform(renderer_python), article_package(base_uri=base))
    assert result.format == PDF_FORMAT
    pdf = pdf_of(result)
    assert_article_pdf(pdf, figure=True)


def test_real_prepared_runner_renders_the_style_only_without_a_figure(renderer_python):
    result = run(
        _runner_transform(renderer_python),
        article_package(xml=NO_IMG, css=ARTICLE_CSS, svg=ARTICLE_SVG),
    )
    assert_article_pdf(pdf_of(result), figure=True)


# ---------------------------------------------------------------------------
# Confined CLI renders
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "transport", ["in-process", "runner", pytest.param("cli", marks=_REAL_CLI_SKIP)]
)
def test_real_transports_use_declared_type_for_extensionless_stylesheet(
    renderer_python, real_weasyprint_cli, transport
):
    xml = NO_IMG.replace(ARTICLE_STYLESHEET.encode(), b"../../styles/site")
    settings = {**article_settings(), "stylesheet_uri": "styles/site"}
    package = compose(
        xml,
        settings,
        {
            "stylesheet": resolved(ARTICLE_CSS, "package:test:styles/site"),
            "figure": resolved(ARTICLE_SVG, "package:test:assets/images/figure.svg"),
        },
    )
    assert package.resources.get("styles/site").media_type == "text/css"
    if transport == "in-process":
        transform = _in_process_transform()
    elif transport == "runner":
        transform = _runner_transform(renderer_python)
    else:
        transform = _cli_transform(real_weasyprint_cli)
    assert_article_pdf(pdf_of(run(transform, package)), figure=True)


def test_real_confined_cli_article_pdf(real_weasyprint_cli, tmp_path):
    transform = weasy_module.WeasyPrintCliTransform(
        cli=real_weasyprint_cli,
        profile_file=None,
        path_env=os.environ.get("PATH"),
        denied_roots=(str(tmp_path),),
    )
    result = run(transform, article_package())
    assert result.format == PDF_FORMAT
    assert_article_pdf(pdf_of(result), figure=True)


@pytest.mark.parametrize(
    "base_uri", [None, "file:///" + ARTICLE_MEMBER], ids=["default-base", "file-base"]
)
def test_real_confined_cli_default_and_file_base(real_weasyprint_cli, base_uri):
    result = run(_cli_transform(real_weasyprint_cli), article_package(base_uri=base_uri))
    assert result.format == PDF_FORMAT
    assert_article_pdf(pdf_of(result), figure=True)


@pytest.mark.parametrize(
    ("xml", "stylesheet_href", "figure_href"),
    REFERENCE_FORMS,
    ids=["relative", "root-relative", "absolute-same-origin", "scheme-relative-same-origin"],
)
def test_real_confined_cli_resolves_every_reference_form(
    real_weasyprint_cli, xml, stylesheet_href, figure_href
):
    result = run(_cli_transform(real_weasyprint_cli), article_package(xml=xml))
    assert result.format == PDF_FORMAT
    assert_article_pdf(pdf_of(result), figure=True)


def test_real_confined_cli_resolves_normalized_members(real_weasyprint_cli):
    xml = NO_IMG.replace(ARTICLE_STYLESHEET.encode(), b"/STYLES/site.css")
    css = ARTICLE_CSS.replace(b"figure.svg", b"%EF%BD%86igure.svg")
    package = article_package(xml=xml, css=css)
    # The page width and figure colour require both alias lookups to succeed.
    assert_article_pdf(pdf_of(run(_cli_transform(real_weasyprint_cli), package)), figure=True)


@pytest.mark.parametrize(
    ("base_port", "reference_port"),
    [(":8443", ":8443"), (":443", "")],
    ids=["nondefault", "default"],
)
def test_real_confined_cli_preserves_scheme_relative_authority(
    real_weasyprint_cli, base_port, reference_port
):
    origin = f"//docs.example{reference_port}"
    stylesheet = f"{origin}/styles/site.css?v=2"
    figure = f"{origin}/assets/images/figure.svg?v=2"
    # Only the stylesheet uses the figure, so its PDF colour proves the CSS
    # response kept the logical base for resolving the nested network path.
    xml = ARTICLE_XHTML.replace(ARTICLE_STYLESHEET.encode(), stylesheet.encode()).replace(
        b'<img src="../../assets/images/figure.svg" alt="A layered cloud"/>', b""
    )
    css = ARTICLE_CSS.replace(b"../assets/images/figure.svg", figure.encode())
    package = article_package(
        xml=xml, css=css, base_uri=f"https://docs.example{base_port}/{ARTICLE_MEMBER}"
    )
    assert_article_pdf(pdf_of(run(_cli_transform(real_weasyprint_cli), package)), figure=True)


@pytest.mark.parametrize(
    ("authority", "href"),
    [
        ("docs.example", "//other.example/styles/site.css"),
        ("docs.example:8443", "//docs.example/styles/site.css"),
        ("docs.example", "file://docs.example/styles/site.css"),
        ("docs.example", "file:///styles/site.css"),
        ("docs.example", "http://docs.example/styles/site.css"),
    ],
    ids=["different-host", "omitted-port", "file-host", "file-local", "different-scheme"],
)
def test_real_confined_cli_refuses_cross_origin_member_lookalikes(
    real_weasyprint_cli, authority, href
):
    link = f'<link rel="stylesheet" type="text/css" href="{href}"/>'.encode()
    package = article_package(
        xml=ARTICLE_XHTML.replace(b"</head>", link + b"</head>"),
        base_uri=f"https://{authority}/{ARTICLE_MEMBER}",
    )
    with pytest.raises(AdapterExecutionError, match="Failed to load"):
        run(_cli_transform(real_weasyprint_cli), package)


# ---------------------------------------------------------------------------
# A broken image fails every transport instead of publishing a blank PDF
# ---------------------------------------------------------------------------


def broken_package() -> PipelineDocument:
    package = article_package()
    broken = PipelineResource.from_bytes(
        "assets/images/figure.svg",
        b"<svg><broken",
        media_type="image/svg+xml",
        origin=package.provenance.source,
    )
    return PipelineDocument(
        package.xdm,
        package.format,
        provenance=package.provenance,
        resources=package.resources.replace(broken),
    )


def test_real_in_process_broken_image_fails_without_output(renderer_python):
    with pytest.raises(AdapterExecutionError) as caught:
        run(_in_process_transform(), broken_package())
    assert caught.value.reason == "conversion"
    assert "WeasyPrint reported resource errors" in str(caught.value)
    assert "Failed to load image" in str(caught.value)


def test_real_runner_broken_image_fails_without_output(renderer_python):
    with pytest.raises(AdapterExecutionError, match="conversion-failed") as caught:
        run(_runner_transform(renderer_python), broken_package())
    assert caught.value.reason == "conversion"


@_REAL_CLI_SKIP
def test_real_confined_cli_broken_image_fails_without_output(real_weasyprint_cli):
    with pytest.raises(AdapterExecutionError, match="Failed to load") as caught:
        run(_cli_transform(real_weasyprint_cli), broken_package())
    assert caught.value.reason == "conversion"


def _pdf_text(pdf: bytes) -> str:
    reader = PdfReader(io.BytesIO(pdf))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def test_real_in_process_changed_input_changes_visible_output(renderer_python):
    first = pdf_of(run(_in_process_transform(), article_package()))
    changed = ARTICLE_XHTML.replace(b"thin layers", b"thick layers")
    second = pdf_of(run(_in_process_transform(), article_package(xml=changed)))
    assert first != second
    assert "thick layers" in _pdf_text(second)
    assert "thin layers" not in _pdf_text(second)
