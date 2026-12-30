"""Policy-mediated resource fetching and package inspection for WeasyPrint.

The fetcher serves one document's package bag first. Relative requests resolve
from the package origin, a matching member takes precedence over every other
source, misses at the reserved package origin are denied rather than fetched,
and any other read needs the caller's explicit resource policy.
"""

from __future__ import annotations

from hashlib import sha256

import pytest

from pyxsd.catalog import (
    Catalog,
    CatalogResourcePolicy,
    FileCatalogSource,
    ResourceCache,
    VerifiedResourceStore,
)
from pyxsd.formats.xhtml import XhtmlPackageError
from pyxsd.pipeline import AdapterExecutionError, PipelineResource, ResourceLimitError
from pyxsd.pipeline.providers import ProviderExecutionContext
from pyxsd.remote import RemoteResourcePolicy
from pyxsd.resource_policy import ResourceData, ResourcePolicyError
from pyxsd.xslt import XsltSerializationError
from pyxsd_catalog.xhtml.adapters import fetch as fetch_module
from pyxsd_catalog.xhtml.adapters import weasyprint as weasy_module
from pyxsd_catalog.xhtml.adapters.fetch import PolicyUrlFetcher, _inspect_package
from xhtml.fakes import (
    ARTICLE_BASE_URI,
    ARTICLE_CSS,
    ARTICLE_MEMBER,
    ARTICLE_SVG,
    ARTICLE_XHTML,
    FakeHTML,
    article_package,
    article_responses,
    install_fake_renderer,
    provider_record,
    run,
    xhtml_source,
)

EXTERNAL_BASE = "https://articles.test/articles/guide/index.xhtml"
EXTERNAL_CSS = b"@page { margin: 4mm; }\n"
EXTERNAL_XHTML = ARTICLE_XHTML.replace(
    b"</head>",
    b'<link rel="stylesheet" type="text/css" href="https://assets.test/print.css"/></head>',
)


class PolicySpy:
    """A resource policy recording every read it is asked for."""

    def __init__(self, content: bytes = b"") -> None:
        self.reads: list[tuple[str, str | None, str]] = []
        self.content = content

    def read(self, source: str, *, base: str | None, purpose: str) -> ResourceData:
        self.reads.append((source, base, purpose))
        return ResourceData(source, self.content)


@pytest.fixture
def pinned_print_css(tmp_path):
    """A catalog policy holding one pinned external stylesheet."""
    url = "https://assets.test/print.css"
    manifest = tmp_path / "resources.toml"
    manifest.write_text(
        f"""catalog_version = 1
namespace = "demo"
manifest_id = "demo/resources"
manifest_revision = "1"

[resources.print]
revision = "1"
url = "{url}"
media_type = "text/css"
sha256 = "{sha256(EXTERNAL_CSS).hexdigest()}"
""",
        encoding="utf-8",
    )
    catalog = Catalog.load([FileCatalogSource(manifest)])
    store = VerifiedResourceStore(ResourceCache(tmp_path / "cache"))
    record = catalog.get("catalog:demo/resource/print@1")
    store.put(record, ResourceData(url, EXTERNAL_CSS), provenance=record.provenance)
    remote = RemoteResourcePolicy(
        allowed_origins=("https://assets.test",),
        allow_local_remote=True,
        resolver=lambda _host: ("93.184.216.34",),
    )
    return CatalogResourcePolicy(catalog, remote, store=store)


def test_bag_members_are_served_before_any_other_source():
    package = article_package()
    spy = PolicySpy()
    fetcher = PolicyUrlFetcher(
        policy=spy, resource_bag=package.resources, base_uri=ARTICLE_BASE_URI
    )
    for url in (
        "https://pyxsd.invalid/styles/site.css",
        "https://pyxsd.invalid/styles/site.css?v=2",
        "https://pyxsd.invalid:443/styles/site.css",
    ):
        assert fetcher.fetch(url)["string"] == ARTICLE_CSS
    # Nested ``..`` references from a nested document stay in the bag.
    assert fetcher.fetch("../../assets/images/figure.svg")["string"] == ARTICLE_SVG
    assert (
        fetcher.fetch("https://pyxsd.invalid/assets/images/figure.svg#frag")["redirected_url"]
        == "https://pyxsd.invalid/assets/images/figure.svg"
    )
    assert spy.reads == []


def test_relative_requests_use_the_package_base_or_a_reserved_memory_base(tmp_path):
    package = article_package()
    fetcher = PolicyUrlFetcher(resource_bag=package.resources, base_uri=ARTICLE_BASE_URI)
    assert fetcher.base_url == ARTICLE_BASE_URI
    # Relative requests resolve against the document's own directory, so the
    # nested document reaches its stylesheet the way its markup does.
    assert fetcher.fetch("../../styles/site.css")["string"] == ARTICLE_CSS
    with pytest.raises(ResourcePolicyError, match="denied"):
        fetcher.fetch("styles/site.css")
    # Without a base (or with the anonymous memory base), relative requests
    # still reach the fetcher at the package root, where the members live.
    memory = PolicyUrlFetcher(resource_bag=package.resources, base_uri=None)
    anonymous = PolicyUrlFetcher(resource_bag=package.resources, base_uri="<memory>")
    for fetcher in (memory, anonymous):
        assert fetcher.base_url == "https://pyxsd.invalid/"
        assert fetcher.fetch("styles/site.css")["string"] == ARTICLE_CSS
        with pytest.raises(ResourcePolicyError, match="denied"):
            fetcher.fetch("missing.css")
    # A bare path base is a local file base.
    local = PolicyUrlFetcher(base_uri=str(tmp_path / "docs" / "index.xhtml"))
    assert local.base_url == (tmp_path / "docs" / "index.xhtml").resolve().as_uri()


def test_fetcher_matches_query_and_default_port_origins():
    package = article_package()
    fetcher = PolicyUrlFetcher(resource_bag=package.resources, base_uri=ARTICLE_BASE_URI)
    explicit = PolicyUrlFetcher(
        resource_bag=package.resources,
        base_uri="https://pyxsd.invalid:443/articles/guide/index.xhtml",
    )
    assert explicit.fetch("https://pyxsd.invalid/assets/images/figure.svg")["string"] == ARTICLE_SVG
    assert fetcher.fetch("https://pyxsd.invalid:443/styles/site.css")["string"] == ARTICLE_CSS
    # Another port or a malformed authority never matches the package origin.
    for url in (
        "https://pyxsd.invalid:8443/styles/site.css",
        "https://pyxsd.invalid:bad/styles/site.css",
        "http://pyxsd.invalid/styles/site.css",
        "https://other.invalid/styles/site.css",
    ):
        with pytest.raises(ResourcePolicyError, match="denied"):
            fetcher.fetch(url)
    # A bag member outside the member index is a miss, not an error.
    with pytest.raises(ResourcePolicyError, match="denied"):
        fetcher.fetch("https://pyxsd.invalid/missing.css")


def test_a_bag_without_the_base_still_serves_members_from_the_package_root():
    package = article_package()
    fetcher = PolicyUrlFetcher(resource_bag=package.resources, base_uri=None)
    assert fetcher.fetch("https://pyxsd.invalid/styles/site.css")["string"] == ARTICLE_CSS


def test_reserved_origin_miss_never_reaches_the_policy():
    package = article_package(svg=None)
    spy = PolicySpy()
    fetcher = PolicyUrlFetcher(
        policy=spy, resource_bag=package.resources, base_uri=ARTICLE_BASE_URI
    )
    with pytest.raises(ResourcePolicyError, match="denied"):
        fetcher.fetch("assets/images/figure.svg")
    with pytest.raises(ResourcePolicyError, match="denied"):
        fetcher.fetch("https://pyxsd.invalid/styles/other.css")
    assert spy.reads == []


def test_media_types_come_from_the_member_then_the_suffix():
    package = article_package()
    fetcher = PolicyUrlFetcher(resource_bag=package.resources, base_uri=ARTICLE_BASE_URI)
    assert fetch_module._media_type("styles/site.css") == "text/css"
    assert fetch_module._media_type("IMAGES/figure.svg") == "image/svg+xml"
    assert fetch_module._media_type("data/blob.bin") == "application/octet-stream"
    member = package.resources.get("assets/images/figure.svg")
    assert fetcher.fetch("https://pyxsd.invalid/assets/images/figure.svg")["mime_type"] == (
        member.media_type
    )
    # A member without a declared media type falls back to its suffix.
    untyped = PipelineResource.from_bytes(member.uri, member.read_bytes(), origin=member.origin)
    plain = PolicyUrlFetcher(
        resource_bag=package.resources.replace(untyped), base_uri=ARTICLE_BASE_URI
    )
    assert plain.fetch("https://pyxsd.invalid/assets/images/figure.svg")["mime_type"] == (
        "image/svg+xml"
    )


def test_local_files_need_an_explicit_policy(tmp_path):
    (tmp_path / "site.css").write_bytes(EXTERNAL_CSS)
    base = (tmp_path / "index.xhtml").as_uri()
    spy = PolicySpy(EXTERNAL_CSS)
    fetcher = PolicyUrlFetcher(policy=spy, base_uri=base)
    response = fetcher.fetch((tmp_path / "site.css").as_uri())
    assert response == {
        "string": EXTERNAL_CSS,
        "mime_type": "text/css",
        "redirected_url": (tmp_path / "site.css").as_uri(),
    }
    assert spy.reads == [(str(tmp_path / "site.css"), str(tmp_path / "index.xhtml"), "text")]
    # Without a policy every read is denied.
    with pytest.raises(ResourcePolicyError, match="denied"):
        PolicyUrlFetcher(base_uri=base).fetch((tmp_path / "site.css").as_uri())
    # A local file URI from a remote base is denied before the policy.
    remote = PolicySpy(EXTERNAL_CSS)
    fetcher = PolicyUrlFetcher(policy=remote, base_uri="https://docs.example/index.xhtml")
    with pytest.raises(ResourcePolicyError, match="local file URI from remote input"):
        fetcher.fetch((tmp_path / "site.css").as_uri())
    assert remote.reads == []


@pytest.mark.parametrize(
    "url",
    [
        "file://host/etc/hosts",
        "file:///etc/hosts?x=1",
        "file:////etc/hosts",
        "file:///etc\\hosts",
        "file:///etc/hosts%00x",
        "file:etc/hosts",
    ],
    ids=["authority", "query", "double-slash", "backslash", "nul", "relative"],
)
def test_ambiguous_local_file_uris_are_denied(url):
    fetcher = PolicyUrlFetcher(policy=PolicySpy(), base_uri="file:///index.xhtml")
    with pytest.raises(ResourcePolicyError, match="nonlocal or ambiguous file URI"):
        fetcher.fetch(url)


def test_remote_and_catalog_reads_need_a_catalog_policy():
    fetcher = PolicyUrlFetcher(policy=PolicySpy(), base_uri=EXTERNAL_BASE)
    with pytest.raises(ResourcePolicyError, match="without a catalog policy"):
        fetcher.fetch("https://assets.test/print.css")


def test_a_fetcher_without_a_base_reads_an_explicit_policy_url(pinned_print_css):
    fetcher = PolicyUrlFetcher(policy=pinned_print_css)
    assert fetcher.base_url == "https://pyxsd.invalid/"
    response = fetcher.fetch("https://assets.test/print.css")
    assert response["string"] == EXTERNAL_CSS


def test_remote_reads_resolve_only_pinned_records(pinned_print_css):
    fetcher = PolicyUrlFetcher(policy=pinned_print_css, base_uri=EXTERNAL_BASE)
    response = fetcher.fetch("https://assets.test/print.css")
    assert response == {
        "string": EXTERNAL_CSS,
        "mime_type": "text/css",
        "redirected_url": "https://assets.test/print.css",
    }
    # The same bytes through the canonical catalog URL of the record.
    by_id = fetcher.fetch("catalog:demo/resource/print@1")
    assert by_id == response
    # An unpinned URL at an allowed origin is still denied.
    with pytest.raises(ResourcePolicyError, match="without a catalog pin"):
        fetcher.fetch("https://assets.test/other.css")


def test_a_catalog_resource_backed_by_a_local_file_reports_a_file_url(tmp_path):
    (tmp_path / "print.css").write_bytes(EXTERNAL_CSS)
    manifest = tmp_path / "resources.toml"
    manifest.write_text(
        f"""catalog_version = 1
namespace = "demo"
manifest_id = "demo/local"
manifest_revision = "1"

[resources.print]
revision = "1"
path = "print.css"
media_type = "text/css"
sha256 = "{sha256(EXTERNAL_CSS).hexdigest()}"
""",
        encoding="utf-8",
    )
    catalog = Catalog.load([FileCatalogSource(manifest)])
    store = VerifiedResourceStore(ResourceCache(tmp_path / "cache"))
    policy = CatalogResourcePolicy(catalog, RemoteResourcePolicy(), store=store)
    # A local document base may read a manifest-anchored local resource.
    fetcher = PolicyUrlFetcher(policy=policy, base_uri=(tmp_path / "index.xhtml").as_uri())
    response = fetcher.fetch("catalog:demo/resource/print@1")
    assert response["string"] == EXTERNAL_CSS
    assert response["redirected_url"] == (tmp_path / "print.css").resolve().as_uri()


def test_fetch_budgets_bound_requests_and_bytes():
    package = article_package()
    limited = PolicyUrlFetcher(
        resource_bag=package.resources,
        base_uri=ARTICLE_BASE_URI,
        budgets={"max_resource_fetches": 2},
    )
    limited.fetch("https://pyxsd.invalid/styles/site.css")
    limited.fetch("https://pyxsd.invalid/assets/images/figure.svg")
    with pytest.raises(ResourceLimitError, match="max_resource_fetches=2 exceeded"):
        limited.fetch("https://pyxsd.invalid/styles/site.css")
    sized = PolicyUrlFetcher(
        resource_bag=package.resources,
        base_uri=ARTICLE_BASE_URI,
        budgets={"max_resource_bytes": len(ARTICLE_CSS) - 1},
    )
    with pytest.raises(ResourceLimitError, match="max_resource_bytes"):
        sized.fetch("https://pyxsd.invalid/styles/site.css")
    total = PolicyUrlFetcher(
        resource_bag=package.resources,
        base_uri=ARTICLE_BASE_URI,
        budgets={"max_total_resource_bytes": len(ARTICLE_CSS) + len(ARTICLE_SVG)},
    )
    total.fetch("https://pyxsd.invalid/styles/site.css")
    total.fetch("https://pyxsd.invalid/assets/images/figure.svg")
    with pytest.raises(ResourceLimitError, match="max_total_resource_bytes"):
        total.fetch("https://pyxsd.invalid/assets/images/figure.svg")
    assert fetch_module._check_budget({"max_x": 5}, "max_x", 5) is None


# ---------------------------------------------------------------------------
# Package inspection at the transport boundary
# ---------------------------------------------------------------------------


def test_inspection_maps_package_errors_to_shape_and_conversion():
    package = article_package()
    inspected = _inspect_package(package, "pyxsd-catalog-weasyprint")
    assert inspected.member_path == ARTICLE_MEMBER
    for bare, message in (
        (xhtml_source(ARTICLE_XHTML), "no resource bag; recompose the XHTML package"),
        (xhtml_source(b"<root/>"), "supply a strict XHTML tree with one html root"),
    ):
        with pytest.raises(AdapterExecutionError) as caught:
            _inspect_package(bare, "pyxsd-catalog-weasyprint")
        assert caught.value.reason == "shape"
        assert caught.value.adapter_id == "pyxsd-catalog-weasyprint"
        assert message in str(caught.value)
        assert isinstance(caught.value.__cause__, XhtmlPackageError)


def test_inspection_reports_a_serialization_failure_as_a_conversion_error(monkeypatch):
    def raising(document):
        try:
            raise XsltSerializationError("cannot write")
        except XsltSerializationError as exc:
            raise XhtmlPackageError("cannot retain strict XHTML") from exc

    monkeypatch.setattr(fetch_module, "inspect_xhtml_package", raising)
    with pytest.raises(AdapterExecutionError) as caught:
        _inspect_package(article_package(), "pyxsd-catalog-weasyprint")
    assert caught.value.reason == "conversion"
    assert "cannot retain strict XHTML" in str(caught.value)


def test_in_process_reads_an_external_asset_only_through_the_policy(monkeypatch, pinned_print_css):
    package = article_package(xml=EXTERNAL_XHTML, base_uri=EXTERNAL_BASE)
    install_fake_renderer(monkeypatch)
    FakeHTML.extra_urls = ("https://assets.test/print.css",)
    # Without the caller's policy the external reference is denied.
    transform = weasy_module.WeasyPrintProvider().transform(
        provider_record(), resources={}, context=ProviderExecutionContext()
    )
    with pytest.raises(
        AdapterExecutionError, match=r"could not fetch 'https://assets.test/print.css'"
    ):
        run(transform, package)
    # The catalog policy admits exactly the pinned bytes.
    transform = weasy_module.WeasyPrintProvider().transform(
        provider_record(),
        resources={},
        context=ProviderExecutionContext(resource_policy=pinned_print_css),
    )
    run(transform, package)
    (_denied, allowed) = FakeHTML.instances
    assert allowed.fetched[0] == (
        "https://assets.test/print.css",
        {
            "string": EXTERNAL_CSS,
            "mime_type": "text/css",
            "redirected_url": "https://assets.test/print.css",
        },
    )
    assert allowed.fetched[1:] == article_responses("https://articles.test")


def test_in_process_denied_external_asset_is_a_conversion_failure(monkeypatch, pinned_print_css):
    class DenyingPrint(CatalogResourcePolicy):
        """The caller's catalog policy, refusing this one external asset."""

        def read(self, source, *, base, purpose):
            if "resource/print" in str(source):
                raise ResourcePolicyError("fixture policy denied the external stylesheet")
            return super().read(source, base=base, purpose=purpose)

    policy = DenyingPrint(
        pinned_print_css.catalog, pinned_print_css.policy, store=pinned_print_css.store
    )
    install_fake_renderer(monkeypatch)
    FakeHTML.extra_urls = ("https://assets.test/print.css",)
    transform = weasy_module.WeasyPrintProvider().transform(
        provider_record(),
        resources={},
        context=ProviderExecutionContext(resource_policy=policy),
    )
    with pytest.raises(AdapterExecutionError, match="denied the external stylesheet") as caught:
        run(transform, article_package(xml=EXTERNAL_XHTML, base_uri=EXTERNAL_BASE))
    assert caught.value.reason == "conversion"
    assert isinstance(caught.value.__cause__, ResourcePolicyError)
    (html,) = FakeHTML.instances
    assert html.fetched == []
