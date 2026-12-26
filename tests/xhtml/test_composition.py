"""Shared XHTML package composition: settings, verified resources, and failures.

The composer is vocabulary-neutral. Which document member, stylesheet member,
logical base, and assets a package holds is declared by the transform record;
the bytes come from verified resources. Missing or unreadable resources fail
clearly before any package exists.
"""

from __future__ import annotations

import re
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest

import pyxsd_catalog
from pyxsd.catalog import CatalogId, CatalogResourcePolicy, FetchMode
from pyxsd.formats.xhtml import XhtmlPackageError, inspect_xhtml, inspect_xhtml_package
from pyxsd.pipeline import (
    AdapterContext,
    AdapterExecutionError,
    CapabilityUnavailable,
    DocumentProvenance,
    FormatRef,
    Pipeline,
    PipelineDocument,
    ResourceUriError,
    SourceRef,
    TransformInput,
)
from pyxsd.pipeline.providers import ProviderExecutionContext
from pyxsd.providers import ProviderRegistry
from pyxsd.remote import RemoteResourcePolicy
from pyxsd.xslt import XsltSerializationError
from pyxsd_catalog.xhtml import composition
from pyxsd_catalog.xhtml.adapters import resources
from pyxsd_catalog.xhtml.adapters.resources import (
    XhtmlPackageTransform,
    XhtmlResourcesProvider,
    provider,
)
from pyxsd_catalog.xhtml.composition import XHTML_PACKAGE_FORMAT
from xhtml.conftest import NS
from xhtml.fakes import (
    ARTICLE_CSS,
    ARTICLE_MEMBER,
    ARTICLE_SVG,
    ARTICLE_XHTML,
    NO_BACKGROUND,
    NO_IMG,
    PACKAGE_FORMAT,
    XHTML_FORMAT,
    XHTML_PACKAGE_FORMAT_ID,
    XHTML_RESOURCES_TRANSFORM_ID,
    article_settings,
    composition_record,
    resolved,
    xhtml_source,
)

# A plain document and stylesheet with no reference of their own.
PLAIN_XHTML = (
    b'<html xmlns="http://www.w3.org/1999/xhtml"><head><title>T</title></head>'
    b"<body><p>x</p></body></html>"
)
PLAIN_CSS = b"p { color: navy }"


def package_document(
    settings: dict,
    resolved_resources: dict,
    *,
    xml: bytes = PLAIN_XHTML,
    stylesheet: bytes = PLAIN_CSS,
):
    if "stylesheet" not in resolved_resources:
        resolved_resources = {
            "stylesheet": resolved(stylesheet, "package:test:stylesheet"),
            **resolved_resources,
        }
    transform = XhtmlResourcesProvider().transform(
        composition_record(settings),
        resources=resolved_resources,
        context=ProviderExecutionContext(),
    )
    return transform.transform(TransformInput(xhtml_source(xml), {}, {}), AdapterContext("compose"))


# ---------------------------------------------------------------------------
# Settings shape the package
# ---------------------------------------------------------------------------


def test_article_composition_uses_the_transform_settings():
    settings = {
        **article_settings(base_uri="https://articles.test/articles/guide/index.xhtml"),
        # A named resource that no member names is simply unused.
        "unused": "resource/article-svg@1",
    }
    package = package_document(
        settings,
        {
            "stylesheet": resolved(ARTICLE_CSS, source="package:test:styles/site.css"),
            "figure": resolved(ARTICLE_SVG, source="package:test:assets/images/figure.svg"),
        },
        xml=ARTICLE_XHTML,
    )
    assert package.format == PACKAGE_FORMAT
    inspection = inspect_xhtml_package(package)
    assert inspection.member_path == ARTICLE_MEMBER
    assert inspection.base_uri == "https://articles.test/articles/guide/index.xhtml"
    assert [member.uri for member in inspection.resources.resources] == [
        ARTICLE_MEMBER,
        "styles/site.css",
        "assets/images/figure.svg",
    ]
    assert inspection.resources.get("assets/images/figure.svg").read_bytes() == ARTICLE_SVG
    assert inspection.resources.get("assets/images/figure.svg").media_type == "image/svg+xml"
    assert inspection.resources.get("styles/site.css").media_type == "text/css"
    # Relative references in the document resolve from the nested member to
    # the package members the settings named, in document order.
    assert [(reference.href, reference.member_path) for reference in inspection.references][:2] == [
        ("../../styles/site.css", "styles/site.css"),
        ("../../assets/images/figure.svg", "assets/images/figure.svg"),
    ]
    # Resource origins keep the digest of the bytes they carry.
    figure = inspection.resources.get("assets/images/figure.svg")
    assert figure.sha256 == sha256(ARTICLE_SVG).hexdigest()
    assert package.provenance.action_id == "compose"
    # The input document's provenance is the parent of the package source.
    assert len(package.provenance.parents) == 1


def test_default_base_is_the_reserved_package_origin_of_the_document_member():
    package = package_document(
        article_settings(with_figure=False), {}, xml=NO_IMG, stylesheet=NO_BACKGROUND
    )
    inspection = inspect_xhtml_package(package)
    assert inspection.base_uri == f"https://pyxsd.invalid/{ARTICLE_MEMBER}"
    assert inspection.primary_bytes.startswith(b"\xef\xbb\xbf<!DOCTYPE html>")
    assert b"Content-Type" not in inspection.primary_bytes
    # The document already links the stylesheet member, so nothing was added.
    assert inspection.primary_bytes.count(b'rel="stylesheet"') == 1
    assert b'href="../../styles/site.css"' in inspection.primary_bytes


def test_a_matching_stylesheet_link_is_retained_and_duplicates_removed():
    duplicate = ARTICLE_XHTML.replace(
        b"</head>",
        b'<link rel="stylesheet" type="text/css" href="../../styles/site.css"/>'
        b'<link rel="alternate stylesheet" type="text/css" href="other.css"/></head>',
    )
    package = package_document(
        article_settings(with_figure=False), {}, xml=duplicate, stylesheet=ARTICLE_CSS
    )
    links = [reference.href for reference in inspect_xhtml(package).stylesheet_links]
    assert links == ["../../styles/site.css", "other.css"]
    # Only the duplicate non-alternate link to the package stylesheet is dropped.
    assert (
        package.resources.get(ARTICLE_MEMBER).read_bytes().count(b'href="../../styles/site.css"')
        == 1
    )
    assert b'href="other.css"' in package.resources.get(ARTICLE_MEMBER).read_bytes()


def test_a_document_without_a_stylesheet_link_gets_a_relative_one():
    settings = {"document_uri": "docs/guide/index.xhtml", "stylesheet_uri": "assets/site.css"}
    package = package_document(settings, {})
    inspection = inspect_xhtml_package(package)
    assert inspection.member_path == "docs/guide/index.xhtml"
    assert inspection.base_uri == "https://pyxsd.invalid/docs/guide/index.xhtml"
    # The appended link is relative to the nested document member.
    assert re.search(
        rb'<link rel="stylesheet" href="\.\./\.\./assets/site\.css" ?/>', inspection.primary_bytes
    )
    assert [(r.href, r.member_path) for r in inspection.references] == [
        ("../../assets/site.css", "assets/site.css")
    ]


@pytest.mark.parametrize(
    ("document_uri", "stylesheet_uri", "href"),
    [
        ("index.xhtml", "print.css", "print.css"),
        ("index.xhtml", "styles/print.css", "styles/print.css"),
        ("docs/index.xhtml", "styles/print.css", "../styles/print.css"),
        ("docs/guide/index.xhtml", "print.css", "../../print.css"),
    ],
)
def test_the_appended_link_is_relative_to_the_document_member(document_uri, stylesheet_uri, href):
    package = package_document({"document_uri": document_uri, "stylesheet_uri": stylesheet_uri}, {})
    assert re.search(
        rf'<link rel="stylesheet" href="{re.escape(href)}" ?/>'.encode(),
        inspect_xhtml_package(package).primary_bytes,
    ), href


def test_package_members_keep_their_declared_media_types():
    settings = {
        "document_uri": "index.xhtml",
        "stylesheet_uri": "print.css",
        "assets": {
            "images/photo.JPG": "photo",
            "fonts/body.woff2": "font",
            "data/blob.bin": "blob",
        },
    }
    package = package_document(
        settings,
        {
            "photo": resolved(b"jpeg", "p"),
            "font": resolved(b"woff", "f"),
            "blob": resolved(b"\x00\x01", "b"),
        },
    )
    bag = package.resources
    assert bag.get("print.css").media_type == "text/css"
    assert bag.get("images/photo.JPG").media_type == "image/jpeg"
    assert bag.get("fonts/body.woff2").media_type == "font/woff2"
    # An unknown suffix keeps core's automatic content-type metadata.
    assert bag.get("data/blob.bin").media_type is None
    assert [member.uri for member in bag.resources] == [
        "index.xhtml",
        "print.css",
        "images/photo.JPG",
        "fonts/body.woff2",
        "data/blob.bin",
    ]


# ---------------------------------------------------------------------------
# Installed edge
# ---------------------------------------------------------------------------


def test_installed_edge_composes_a_document_with_the_default_stylesheet(catalog, tmp_path):
    from pyxsd.catalog import ResourceCache, VerifiedResourceStore

    store = VerifiedResourceStore(ResourceCache(tmp_path / "cache"))
    policy = CatalogResourcePolicy(
        catalog, RemoteResourcePolicy(), store=store, fetch_mode=FetchMode.OFFLINE
    )
    pipeline = Pipeline(
        catalog=catalog, providers=ProviderRegistry(catalog=catalog), resource_policy=policy
    )
    document = PipelineDocument(
        xhtml_source(PLAIN_XHTML, "notes.xhtml").xdm,
        XHTML_FORMAT,
        provenance=DocumentProvenance(SourceRef("notes.xhtml")),
    )
    result = pipeline.run_transforms(document, [XHTML_RESOURCES_TRANSFORM_ID], source=XHTML_FORMAT)
    final = result.final_document
    assert final.format == FormatRef(
        "application/vnd.pyxsd.xhtml-package",
        catalog_id=XHTML_PACKAGE_FORMAT_ID,
        representation="resource-package",
    )
    assert result.provenance.adapter_ids == (XHTML_RESOURCES_TRANSFORM_ID,)
    inspection = inspect_xhtml_package(final)
    assert inspection.member_path == "document.xhtml"
    assert inspection.base_uri == "https://pyxsd.invalid/document.xhtml"
    assert inspection.primary_bytes.startswith(b"\xef\xbb\xbf<!DOCTYPE html>")
    assert b"Content-Type" not in inspection.primary_bytes
    assert re.search(
        rb'<link rel="stylesheet" href="styles/package\.css" ?/>', inspection.primary_bytes
    )
    assert [member.uri for member in inspection.resources.resources] == [
        "document.xhtml",
        "styles/package.css",
    ]
    # The embedded stylesheet is read from the package through its canonical
    # resource ID and verified against its pin; it never enters the store.
    css = catalog.get(f"{NS}/resource/xhtml-package-css@1")
    stylesheet = inspection.resources.get("styles/package.css")
    installed = Path(pyxsd_catalog.__file__).resolve().parent / "xhtml" / "assets" / "package.css"
    assert stylesheet.read_bytes() == installed.read_bytes()
    assert stylesheet.sha256 == css.sha256 == sha256(installed.read_bytes()).hexdigest()
    assert not store.contains(css)


# ---------------------------------------------------------------------------
# Missing and unreadable verified resources fail clearly
# ---------------------------------------------------------------------------


def test_missing_verified_stylesheet_fails_before_any_package():
    with pytest.raises(AdapterExecutionError) as caught:
        XhtmlResourcesProvider().transform(
            composition_record({"document_uri": "index.xhtml", "stylesheet_uri": "print.css"}),
            resources={},
            context=ProviderExecutionContext(),
        ).transform(TransformInput(xhtml_source(PLAIN_XHTML), {}, {}), AdapterContext("c"))
    assert caught.value.reason == "shape"
    assert caught.value.adapter_id == "pyxsd-catalog-xhtml-resources"
    assert str(caught.value) == (
        "XHTML composition requires a verified stylesheet resource named 'stylesheet'"
    )


def test_missing_verified_asset_fails_before_any_package():
    settings = {
        "document_uri": "index.xhtml",
        "stylesheet_uri": "print.css",
        "assets": {"a.svg": "f"},
    }
    with pytest.raises(AdapterExecutionError) as caught:
        package_document(settings, {})
    assert caught.value.reason == "shape"
    assert str(caught.value) == (
        "XHTML composition requires a verified asset resource 'f' for member 'a.svg'"
    )


class Unreadable:
    source = "package:test:unreadable"
    digest = "0" * 64

    def read_bytes(self) -> bytes:
        raise OSError("sealed")


def test_unreadable_stylesheet_is_a_conversion_failure():
    with pytest.raises(AdapterExecutionError) as caught:
        package_document(
            {"document_uri": "i.xhtml", "stylesheet_uri": "p.css"}, {"stylesheet": Unreadable()}
        )
    assert caught.value.reason == "conversion"
    assert "could not read the stylesheet: sealed" in str(caught.value)
    assert isinstance(caught.value.__cause__, OSError)


def test_unreadable_asset_is_a_conversion_failure():
    settings = {"document_uri": "i.xhtml", "stylesheet_uri": "p.css", "assets": {"a.svg": "f"}}
    with pytest.raises(AdapterExecutionError) as caught:
        package_document(settings, {"f": Unreadable()})
    assert caught.value.reason == "conversion"
    assert "could not read asset 'a.svg': sealed" in str(caught.value)
    assert isinstance(caught.value.__cause__, OSError)


# ---------------------------------------------------------------------------
# Record settings and target format
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["document_uri", "stylesheet_uri"])
@pytest.mark.parametrize(
    "value", [None, "", 7, ["x"], {}], ids=["missing", "blank", "int", "list", "table"]
)
def test_required_string_settings_are_validated(name, value):
    settings = {"document_uri": "index.xhtml", "stylesheet_uri": "print.css"}
    if value is None:
        del settings[name]
    else:
        settings[name] = value
    with pytest.raises(AdapterExecutionError) as caught:
        package_document(settings, {})
    assert caught.value.reason == "shape"
    assert str(caught.value) == f"XHTML composition requires a nonempty string {name!r} setting"


def test_base_uri_must_be_a_string_or_omitted():
    with pytest.raises(AdapterExecutionError, match="'base_uri' must be a string or omitted"):
        package_document({"document_uri": "i.xhtml", "stylesheet_uri": "p.css", "base_uri": 7}, {})
    with pytest.raises(AdapterExecutionError) as caught:
        package_document({"document_uri": "i.xhtml", "stylesheet_uri": "p.css", "base_uri": ""}, {})
    assert caught.value.reason == "shape"
    assert "invalid document base URI" in str(caught.value)


@pytest.mark.parametrize("value", [7, "figure.svg", ["figure"]], ids=["int", "text", "list"])
def test_assets_must_be_a_mapping(value):
    with pytest.raises(AdapterExecutionError) as caught:
        package_document(
            {"document_uri": "i.xhtml", "stylesheet_uri": "p.css", "assets": value}, {}
        )
    assert caught.value.reason == "shape"
    assert str(caught.value) == (
        "XHTML composition 'assets' must be a mapping of member paths to resource names"
    )


@pytest.mark.parametrize(
    "assets",
    [{"": "figure"}, {"a.svg": ""}, {"a.svg": 7}],
    ids=["blank-member", "blank-name", "numeric-name"],
)
def test_assets_must_map_member_paths_to_resource_names(assets):
    with pytest.raises(AdapterExecutionError) as caught:
        package_document(
            {"document_uri": "i.xhtml", "stylesheet_uri": "p.css", "assets": assets},
            {"figure": resolved(ARTICLE_SVG, "f")},
        )
    assert caught.value.reason == "shape"
    assert str(caught.value) == (
        "XHTML composition 'assets' must map nonempty member paths to resource names"
    )


def test_empty_assets_table_composes_the_document_and_stylesheet_only():
    package = package_document(
        {"document_uri": "index.xhtml", "stylesheet_uri": "print.css", "assets": {}}, {}
    )
    assert [member.uri for member in package.resources.resources] == [
        "index.xhtml",
        "print.css",
    ]


@pytest.mark.parametrize("member", ["../escape.svg", "/abs.svg", "a//b.svg", "a/../b.svg"])
def test_unsafe_asset_member_paths_fail_as_shape_errors(member):
    with pytest.raises(AdapterExecutionError) as caught:
        package_document(
            {"document_uri": "index.xhtml", "stylesheet_uri": "print.css", "assets": {member: "f"}},
            {"f": resolved(ARTICLE_SVG, "f")},
        )
    assert caught.value.reason == "shape"
    assert "invalid package member path" in str(caught.value)
    assert isinstance(caught.value.__cause__, ResourceUriError)


def test_colliding_member_paths_fail_as_shape_errors():
    with pytest.raises(AdapterExecutionError) as caught:
        package_document(
            {
                "document_uri": "index.xhtml",
                "stylesheet_uri": "print.css",
                "assets": {"PRINT.css": "f"},
            },
            {"f": resolved(ARTICLE_SVG, "f")},
        )
    assert caught.value.reason == "shape"
    assert "XHTML composition failed" in str(caught.value)
    assert "supply distinct safe member paths" in str(caught.value)
    assert isinstance(caught.value.__cause__, XhtmlPackageError)


@pytest.mark.parametrize(
    ("xml", "message"),
    [
        (b"<root/>", "supply a strict XHTML tree with one html root"),
        (
            b'<html xmlns="http://www.w3.org/1999/xhtml"><body><p>x</p></body></html>',
            "supply an XHTML tree with a direct head element",
        ),
        (
            b"<html><body><p>x</p></body></html>",
            "supply a strict XHTML tree with one html root",
        ),
    ],
)
def test_documents_that_cannot_form_a_package_fail_as_shape_errors(xml, message):
    with pytest.raises(AdapterExecutionError) as caught:
        package_document(
            {"document_uri": "index.xhtml", "stylesheet_uri": "print.css"}, {}, xml=xml
        )
    assert caught.value.reason == "shape"
    assert message in str(caught.value)
    assert isinstance(caught.value.__cause__, XhtmlPackageError)


def test_a_markup_base_element_is_rejected():
    xml = (
        b'<html xmlns="http://www.w3.org/1999/xhtml"><head>'
        b'<base href="https://x.example/"/></head><body/></html>'
    )
    with pytest.raises(AdapterExecutionError, match="remove the XHTML base element") as caught:
        package_document(
            {"document_uri": "index.xhtml", "stylesheet_uri": "print.css"}, {}, xml=xml
        )
    assert caught.value.reason == "shape"


def test_a_base_uri_for_another_member_is_rejected():
    with pytest.raises(AdapterExecutionError) as caught:
        package_document(
            {
                "document_uri": "index.xhtml",
                "stylesheet_uri": "print.css",
                "base_uri": "https://pyxsd.invalid/other.xhtml",
            },
            {},
        )
    assert caught.value.reason == "shape"
    assert "invalid document base URI: base path does not identify the requested member" in str(
        caught.value
    )


def test_an_unsupported_base_scheme_is_rejected():
    with pytest.raises(AdapterExecutionError) as caught:
        package_document(
            {
                "document_uri": "index.xhtml",
                "stylesheet_uri": "print.css",
                "base_uri": "ftp://x.example/index.xhtml",
            },
            {},
        )
    assert caught.value.reason == "shape"
    assert "invalid document base URI" in str(caught.value)


def test_serialization_failures_are_conversion_errors(monkeypatch):
    def fail(*args, **kwargs):
        try:
            raise XsltSerializationError("cannot write")
        except XsltSerializationError as exc:
            raise XhtmlPackageError("cannot serialize strict XHTML") from exc

    monkeypatch.setattr(composition, "compose_xhtml", fail)
    with pytest.raises(AdapterExecutionError) as caught:
        package_document({"document_uri": "index.xhtml", "stylesheet_uri": "print.css"}, {})
    assert caught.value.reason == "conversion"
    assert "XHTML composition failed: cannot serialize strict XHTML" in str(caught.value)


def test_only_in_process_transport_is_supported():
    record = composition_record({"document_uri": "index.xhtml", "stylesheet_uri": "print.css"})
    for transport in ("cli", "runner", "http"):
        with pytest.raises(CapabilityUnavailable) as caught:
            XhtmlResourcesProvider().transform(
                record,
                resources={},
                context=ProviderExecutionContext(transport=transport),
            )
        assert caught.value.code == "capability-unavailable"
        assert caught.value.capabilities == ("compose.xhtml.resources",)
        assert (
            caught.value.remediation.summary == "XHTML resource composition runs in-process only."
        )
    # The entry point names the adapter factory: the registry calls it to
    # obtain one provider instance.
    assert callable(provider) and provider is XhtmlResourcesProvider
    probe = provider().probe(
        SimpleNamespace(provider_id=CatalogId.parse(f"{NS}/provider/xhtml-resources@1"))
    )
    assert probe.available
    assert probe.capabilities == frozenset({"compose.xhtml.resources"})
    assert probe.remediation is None
    assert provider().supports_transport("in-process")
    assert not provider().supports_transport("cli")
    assert not provider().supports_transport("runner")


@pytest.mark.parametrize(
    "target",
    [
        FormatRef("application/pdf", representation="binary"),
        FormatRef("application/xhtml+xml", representation="xdm-document"),
        FormatRef("application/vnd.pyxsd.xhtml-package", representation="binary"),
        FormatRef("application/zip", representation="resource-package"),
    ],
)
def test_the_target_must_be_the_package_port(target):
    record = composition_record({"document_uri": "index.xhtml", "stylesheet_uri": "print.css"})
    with pytest.raises(AdapterExecutionError) as caught:
        XhtmlResourcesProvider().transform(
            record,
            resources={},
            context=ProviderExecutionContext(output_format=target),
        )
    assert caught.value.reason == "shape"
    assert "resource-package output format" in str(caught.value)


def test_the_callers_package_port_reference_is_the_output_format():
    record = composition_record({"document_uri": "index.xhtml", "stylesheet_uri": "print.css"})
    transform = XhtmlResourcesProvider().transform(
        record,
        resources={"stylesheet": resolved(PLAIN_CSS, "s")},
        context=ProviderExecutionContext(output_format=PACKAGE_FORMAT),
    )
    assert isinstance(transform, XhtmlPackageTransform)
    assert transform.output_format is PACKAGE_FORMAT
    package = transform.transform(
        TransformInput(xhtml_source(PLAIN_XHTML), {}, {}), AdapterContext("c")
    )
    assert package.format is PACKAGE_FORMAT
    assert transform.config_digest is None
    assert XhtmlPackageTransform.adapter_id == "pyxsd-catalog-xhtml-resources"
    assert resources.__all__ == ["XhtmlPackageTransform", "XhtmlResourcesProvider", "provider"]
    assert composition.__all__ == ["XHTML_PACKAGE_FORMAT", "build_package"]
    assert composition.XHTML_PACKAGE_FORMAT == XHTML_PACKAGE_FORMAT == PACKAGE_FORMAT
